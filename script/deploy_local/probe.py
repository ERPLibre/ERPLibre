#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Sondes de l'assistant de déploiement et liste de contrôle des réponses.

Ce qui se sonde, et où :

- l'HÔTE cible, par l'exécuteur (local ou SSH) : ses faits (`facts()`),
  puis HOST_PROBE_SCRIPT en un seul aller-retour (`sh -s` sur stdin),
  l'état du pare-feu et de fail2ban (`workspace.host_security`, sans
  privilège) et son adresse publique (curl, sinon wget, lancés sur lui) ;
- CETTE machine : la liste des branches du dépôt (`git ls-remote`), les
  versions d'Odoo d'une branche (fichier brut de GitHub), le jeton et les
  zones Cloudflare (API), le coffre KeePass, l'évaluation de
  ~/.ssh/config (`ssh -G`) et l'accès externe (HTTPS et TCP).

Bornes : 60 s pour le script de l'hôte, dont chaque commande susceptible
de bloquer passe par `timeout 5` ; sans `timeout(1)` elle n'est PAS lancée
et sa clé vaut « ? ». Au plus une quinzaine de ces appels bornés se
suivent : la fin du script peut être coupée par les 60 s, d'où l'ordre
(les lectures de fichiers d'abord). 20 s pour `ls-remote`, 10 s par
requête HTTP, 30 s pour toutes celles de Cloudflare, 5 s par connexion
TCP. Pire cas avant le formulaire : environ cinq minutes ; un cas courant
prend quelques secondes.

Aucune sonde ne pose de question : sudo ne passe que par `sudo -n`, git
et ssh tournent sans invite, KeePass n'est lu que s'il s'ouvre sans
saisie. Une sonde qui échoue rend « inconnu » (UNKNOWN) au lieu de lever ;
seule la lecture des faits de l'hôte lève ProbeError, sans laquelle rien
d'autre n'a de sens. Le jeton Cloudflare n'entre dans aucun item, aucun
message ni aucune sortie : chaque texte venu de l'API passe par `redact`.

`assess` est pure et rapide : des réponses, un rapport de sondes et les
workspaces découverts, elle tire la liste de contrôle des neuf sections de
l'assistant (complète, réponse manquante, avertissement, bloquant).

Compatible Python 3.8, bibliothèque standard seulement.
"""

from __future__ import annotations

import errno
import fnmatch
import http.client
import ipaddress
import json
import os
import posixpath
import re
import socket
import ssl
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import (
    Callable,
    Dict,
    Iterable,
    List,
    Optional,
    Tuple,
)

from . import (
    certificate,
    dns_record,
    dockerhub,
    firewall,
    nginx_vhost,
    plan,
)
from . import workspace as wsmod
from .common import (
    DEFAULT_IMAGE_REPO,
    HUB_REPO,
    DeployLocalError,
    HostFacts,
    Message,
    Ports,
    Secret,
    check_email,
    check_ip,
    check_workspace_path,
    is_valid_domain,
    is_valid_port,
    is_wildcard,
    json_safe,
    redact,
    run_capture,
    strip_registry,
)

# --------------------------------------------------------------------------- #
# Constantes
# --------------------------------------------------------------------------- #
CATEGORIES = (
    "host",
    "versions",
    "branch",
    "dns",
    "keepass",
    "ai",
    "security",
    "external",
)
# Libellés traduits par t() (table lue par test_deploy_local_i18n).
CATEGORY_LABELS = {
    "host": "Host",
    "versions": "Versions",
    "branch": "Git branch",
    "dns": "DNS and Cloudflare",
    "keepass": "KeePass vault",
    "ai": "AI tools",
    "security": "Security",
    "external": "External access",
}
OK, WARN, BLOCK, UNKNOWN = "ok", "warn", "block", "unknown"
STATUSES = (OK, WARN, BLOCK, UNKNOWN)
# Chaque icône est UN caractère de chasse double (East Asian Width « W »)
# sans sélecteur de variante : rich et un terminal wcwidth lui donnent tous
# deux 2 cases. « ⚠️ » (U+26A0 + U+FE0F) vaut 2 cases pour rich et 1 pour la
# plupart des terminaux, ce qui décale d'une colonne le reste de la ligne
# dans le formulaire Textual. 🔶 et 📝 datent d'Unicode 6.0 : même une
# vieille table wcwidth les compte larges.
STATUS_ICONS = {OK: "✅", WARN: "🔶", BLOCK: "❌", UNKNOWN: "❔"}
# Rang de gravité : `worst` rend le statut de rang le plus haut.
_SEVERITY = {OK: 0, UNKNOWN: 1, WARN: 2, BLOCK: 3}

SECTIONS = (
    "target",
    "mode",
    "branch",
    "ports",
    "workers",
    "web",
    "ssl_dns",
    "security",
    "plan",
)
# Libellés traduits par t() (table lue par test_deploy_local_i18n).
SECTION_LABELS = {
    "target": "Target",
    "mode": "Mode",
    "branch": "Branch",
    "ports": "Ports",
    "workers": "Workers",
    "web": "Web",
    "ssl_dns": "SSL / DNS",
    "security": "Security",
    "plan": "Plan",
}
COMPLETE, MISSING = "complete", "missing"
STATES = (COMPLETE, MISSING, WARN, BLOCK)
STATE_ICONS = {COMPLETE: "✅", MISSING: "📝", WARN: "🔶", BLOCK: "❌"}
NOT_APPLICABLE_ICON = "➖"

STANDARD_ARCHES = ("amd64", "arm64")
HOST_TIMEOUT = 60  # HOST_PROBE_SCRIPT entier
CMD_TIMEOUT = 5  # chaque commande bornée du script
LS_REMOTE_TIMEOUT = 20
HTTP_TIMEOUT = 10
CF_BUDGET = 30  # toutes les requêtes Cloudflare d'une sonde
PUBLIC_IP_TIMEOUT = 10  # par famille, sur l'hôte
TCP_TIMEOUT = 5
SSH_G_TIMEOUT = 5
# Seuils durables : une image ERPLibre et sa base occupent plusieurs Gio,
# un clone git avec venv et addons davantage.
MIN_DISK_MB = 4096  # en dessous : bloquant
WARN_DISK_MB = 15360  # en dessous : avertissement
WARN_RAM_MB = 2048
CERT_WARN_DAYS = 15
TOOLS = (
    "git",
    "python3",
    "docker",
    "podman",
    "nginx",
    "certbot",
    "certbot_dns_cloudflare",
    "fail2ban",
    "curl",
    "wget",
)
BUILD_TOOLS = ("gcc", "make", "python3_headers")
AI_TOOLS = ("claude", "opencode")
USER_AGENT = "erplibre-deploy-local"
RAW_GITHUB = (
    "https://raw.githubusercontent.com/{repo}/refs/heads/{branch}/{path}"
)
SUPPORTED_VERSIONS_PATH = "conf/supported_version_erplibre.json"
# Réponses de Cloudflare quand l'ORIGINE est en faute (documentées par
# Cloudflare) : 520 à 526.
CF_ORIGIN_ERRORS = range(520, 527)

# Le nom affiché d'un outil de TOOLS, quand il diffère de sa clé.
_TOOL_NAMES = {"certbot_dns_cloudflare": "certbot-dns-cloudflare"}
# Familles de distributions qui ont un mécanisme connu de mises à jour
# automatiques : unattended-upgrades, dnf-automatic, et pour SUSE
# transactional-update (variantes transactionnelles), os-update.timer ou
# la tâche cron online_update que pose YaST (Leap, SLES).
_UPDATE_FAMILIES = ("debian", "ubuntu", "fedora", "rhel", "centos", "suse")
_VERSION_RE = re.compile(r"\d+(?:\.\d+)+")
_USERINFO_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://)[^/@\s]+@")
_GITHUB_RE = re.compile(
    r"^https://(?:[^/@\s]+@)?(?:www\.)?github\.com/"
    r"([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)$"
)

# Les réseaux qui ne se joignent pas depuis Internet : privés, partagés
# (CGNAT), bouclage, lien local, ULA, multidiffusion, non spécifiés. Les
# plages de documentation (RFC 5737, RFC 3849) n'y sont pas : elles
# tiennent lieu d'adresses publiques dans les exemples et les tests.
_NON_PUBLIC = tuple(
    ipaddress.ip_network(net)
    for net in (
        "0.0.0.0/8",
        "10.0.0.0/8",
        "100.64.0.0/10",
        "127.0.0.0/8",
        "169.254.0.0/16",
        "172.16.0.0/12",
        "192.168.0.0/16",
        "224.0.0.0/4",
        "240.0.0.0/4",
        "::/128",
        "::1/128",
        "fc00::/7",
        "fe80::/10",
        "ff00::/8",
    )
)

# Une recherche KeePass peut rendre LOCKED : le coffre n'est pas ouvert.
LOCKED = object()
# « Argument non donné », distinct de None (« la sonde a échoué »).
_UNSET = object()


# --------------------------------------------------------------------------- #
# Modèle : items et rapport
# --------------------------------------------------------------------------- #
def render_value(value) -> str:
    """Le texte d'une valeur d'item ; ne lève jamais.

    None → « ? », booléen → « yes »/« no », liste → éléments joints par
    « , », dict → « clé=valeur » triés, sans les valeurs None ni la clé
    « input » (l'entrée pour laquelle la sonde a tourné).
    """
    try:
        if value is None:
            return "?"
        if isinstance(value, bool):
            return "yes" if value else "no"
        if isinstance(value, (list, tuple)):
            return ", ".join(render_value(v) for v in value)
        if isinstance(value, dict):
            parts = []
            for name in sorted(value, key=str):
                if name == "input" or value[name] is None:
                    continue
                parts.append("%s=%s" % (name, render_value(value[name])))
            return ", ".join(parts)
        return str(value)
    except Exception:  # noqa: BLE001 — un affichage ne lève jamais
        return "?"


@dataclass
class ProbeItem:
    """Un résultat de sonde : clé stable, valeur JSON, statut, message.

    `value` ne porte jamais de Secret ni son texte. `message` est un
    Message non traduit, ou None.
    """

    category: str
    key: str
    value: object = None
    status: str = UNKNOWN
    message: Optional[Message] = None

    def line(self, translate=None) -> str:
        """« <icône> <clé>: <valeur>[ — <message>] » : le seul format
        d'une ligne d'item, pour le menu, la CLI et le rapport."""
        text = "%s %s: %s" % (
            STATUS_ICONS.get(self.status, STATUS_ICONS[UNKNOWN]),
            self.key,
            render_value(self.value),
        )
        if self.message is not None:
            text += " — " + self.message.render(translate)
        return text

    def to_dict(self) -> dict:
        return {
            "category": self.category,
            "key": self.key,
            "value": json_safe(self.value),
            "status": self.status,
            "message": self.message.to_dict() if self.message else None,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "ProbeItem":
        message = data.get("message")
        return cls(
            category=str(data.get("category") or ""),
            key=str(data.get("key") or ""),
            value=data.get("value"),
            status=data.get("status") or UNKNOWN,
            message=Message.from_dict(message) if message else None,
        )


@dataclass
class ProbeReport:
    """Les items d'une ou plusieurs sondes, dans l'ordre d'ajout.

    Une clé n'y figure qu'une fois : un nouvel item de même clé remplace
    l'ancien à sa place (sonde relancée).
    """

    target: str = "local"
    items: List[ProbeItem] = field(default_factory=list)

    def add(
        self,
        category: str,
        item_key: str,
        value=None,
        status: str = OK,
        message: Optional[Message] = None,
    ) -> ProbeItem:
        item = ProbeItem(category, item_key, value, status, message)
        return self._put(item)

    def _put(self, item: ProbeItem) -> ProbeItem:
        for index, old in enumerate(self.items):
            if old.key == item.key:
                self.items[index] = item
                return item
        self.items.append(item)
        return item

    def get(self, item_key: str) -> Optional[ProbeItem]:
        for item in self.items:
            if item.key == item_key:
                return item
        return None

    def value(self, item_key: str, default=None):
        item = self.get(item_key)
        return default if item is None else item.value

    def status(self, item_key: str) -> str:
        item = self.get(item_key)
        return UNKNOWN if item is None else item.status

    def by_category(self) -> List[Tuple[str, List[ProbeItem]]]:
        """[(catégorie, items)] dans l'ordre de CATEGORIES, sans les
        catégories vides ; une catégorie inconnue suit, à la fin."""
        groups: Dict[str, List[ProbeItem]] = {}
        for item in self.items:
            groups.setdefault(item.category, []).append(item)
        order = list(CATEGORIES) + [c for c in groups if c not in CATEGORIES]
        return [(c, groups[c]) for c in order if groups.get(c)]

    def worst(self, category: Optional[str] = None) -> str:
        """Le statut le plus grave : block > warn > unknown > ok ; OK sans
        item."""
        worst = OK
        for item in self.items:
            if category is not None and item.category != category:
                continue
            if _SEVERITY.get(item.status, 1) > _SEVERITY[worst]:
                worst = item.status
        return worst

    def counts(self) -> Dict[str, int]:
        counts = {status: 0 for status in STATUSES}
        for item in self.items:
            counts[item.status] = counts.get(item.status, 0) + 1
        return counts

    def merge(self, other: "ProbeReport") -> "ProbeReport":
        """Ajoute les items de `other`, qui l'emportent ; rend self."""
        for item in other.items:
            self._put(item)
        return self

    def lines(
        self, translate=None, category: Optional[str] = None
    ) -> List[str]:
        return [
            item.line(translate)
            for item in self.items
            if category is None or item.category == category
        ]

    def to_dict(self) -> dict:
        return json_safe(
            {
                "target": self.target,
                "items": [item.to_dict() for item in self.items],
            }
        )

    @classmethod
    def from_dict(cls, data: dict) -> "ProbeReport":
        data = data or {}
        return cls(
            target=str(data.get("target") or "local"),
            items=[ProbeItem.from_dict(i) for i in data.get("items") or []],
        )


# --------------------------------------------------------------------------- #
# Modèle : liste de contrôle
# --------------------------------------------------------------------------- #
def _append_once(messages: List[Message], message: Message) -> None:
    if message not in messages:
        messages.append(message)


@dataclass
class SectionState:
    """L'état d'une section de l'assistant : ce qui manque, avertit ou
    bloque. Une section non applicable (branche hors git, SSL/DNS sans
    nginx) est complète. `infos` : ce que le plan fera de lui-même (un
    paquet qu'il installe), sans effet sur l'état."""

    section: str
    applicable: bool = True
    missing: List[Message] = field(default_factory=list)
    warnings: List[Message] = field(default_factory=list)
    blocks: List[Message] = field(default_factory=list)
    infos: List[Message] = field(default_factory=list)

    @property
    def state(self) -> str:
        if not self.applicable:
            return COMPLETE
        if self.blocks:
            return BLOCK
        if self.missing:
            return MISSING
        if self.warnings:
            return WARN
        return COMPLETE

    def miss(self, message: Message) -> None:
        _append_once(self.missing, message)

    def warn(self, message: Message) -> None:
        _append_once(self.warnings, message)

    def block(self, message: Message) -> None:
        _append_once(self.blocks, message)

    def note(self, message: Message) -> None:
        _append_once(self.infos, message)

    def to_dict(self) -> dict:
        return {
            "section": self.section,
            "applicable": self.applicable,
            "state": self.state,
            "missing": [m.to_dict() for m in self.missing],
            "warnings": [m.to_dict() for m in self.warnings],
            "blocks": [m.to_dict() for m in self.blocks],
            "infos": [m.to_dict() for m in self.infos],
        }


@dataclass
class Checklist:
    """Les neuf sections de SECTIONS, dans cet ordre."""

    sections: List[SectionState] = field(default_factory=list)

    def get(self, section: str) -> SectionState:
        for state in self.sections:
            if state.section == section:
                return state
        state = SectionState(section)
        self.sections.append(state)
        return state

    @property
    def blocked(self) -> bool:
        return any(s.state == BLOCK for s in self.sections)

    def blocking(self) -> List[Message]:
        """Tous les bloquants des sections applicables, dans leur ordre."""
        out: List[Message] = []
        for state in self.sections:
            if state.applicable:
                for message in state.blocks:
                    _append_once(out, message)
        return out

    def missing_count(self) -> int:
        """Les réponses manquantes, hors la section « plan » qui les
        résume."""
        return sum(
            len(s.missing)
            for s in self.sections
            if s.applicable and s.section != "plan"
        )

    def lines(self, translate=None) -> List[str]:
        """« <icône> <section> » puis « <icône> <message> » en retrait,
        bloquants, manquants, avertissements puis infos (icône ✅)."""
        tr = translate or (lambda text: text)
        out = []
        for state in self.sections:
            label = tr(SECTION_LABELS.get(state.section, state.section))
            if not state.applicable:
                out.append("%s %s" % (NOT_APPLICABLE_ICON, label))
                continue
            out.append("%s %s" % (STATE_ICONS[state.state], label))
            for icon, messages in (
                (STATE_ICONS[BLOCK], state.blocks),
                (STATE_ICONS[MISSING], state.missing),
                (STATE_ICONS[WARN], state.warnings),
                (STATE_ICONS[COMPLETE], state.infos),
            ):
                for message in messages:
                    out.append("    %s %s" % (icon, message.render(translate)))
        return out

    def to_dict(self) -> dict:
        return json_safe(
            {
                "sections": [s.to_dict() for s in self.sections],
                "blocked": self.blocked,
                "missing_count": self.missing_count(),
            }
        )


# --------------------------------------------------------------------------- #
# Sonde de l'hôte
# --------------------------------------------------------------------------- #
# POSIX sh, sur stdin : `sh -s -- <workspace> <cf_ini>`. Une ligne
# « clé=valeur » par fait. `t` borne une commande à 5 s ; sans timeout(1)
# il rend 125 sans rien lancer (un client Docker sur un socket mort
# garderait le tube ouvert et la capture ne rendrait jamais), et la clé
# vaut « ? ». Chaque commande finit par 2>/dev/null : la capture mêle
# stderr à la sortie lue. `S` (vide pour root, « sudo -n », ou none) ne
# sert qu'à sshd -T, à la lecture de la config de sshd et au test du .ini
# Cloudflare. Ordre = priorité : les lectures de fichiers d'abord, puis
# les commandes bornées, que les 60 s peuvent couper en fin de script.
_SCRIPT_HEAD = (
    'PATH="$PATH:/usr/local/sbin:/usr/sbin:/sbin:$HOME/.local/bin"; '
    "LC_ALL=C; export PATH LC_ALL\n"
)
# Réglages de sshd lus dans ses fichiers quand `sshd -T` ne tourne pas.
# `inc` aplatit le fichier principal comme sshd le lit : chaque ligne
# Include (sans casse, motifs relatifs au répertoire du fichier) est
# remplacée par les fichiers qu'elle désigne, encadrés de « @@in » et
# « @@out » ; un drop-in que rien n'inclut n'est pas lu, un réglage placé
# avant l'Include passe avant lui. Un seul niveau d'Include. `A` garde la
# première valeur de chaque clé, comme sshd ; un Match ferme le reste
# d'un fichier inclus, mais tout le reste du fichier principal (ses
# Include suivants compris, qui en dépendent alors). `rd` lit un fichier,
# avec sudo -n s'il le faut ; il est défini par le script qui l'inclut.
SSHD_CONFIG_SCRIPT = r"""A='$0 == "@@in" { d = 1; s = 0; next }
$0 == "@@out" { d = 0; s = 0; next }
s { next }
{ k = tolower($1) }
k == "match" { if (d) { s = 1; next }; exit }
k == "passwordauthentication" && !p {
  p = 1; print "sshd_password=" tolower($2) }
k ~ /^(kbdinteractive|challengeresponse)authentication$/ && !b {
  b = 1; print "sshd_kbd=" tolower($2) }
k == "usepam" && !u { u = 1; print "sshd_pam=" tolower($2) }
k == "permitrootlogin" && !r { r = 1; print "sshd_root=" tolower($2) }'
inc() {
  rd "$1" 2>/dev/null | while IFS= read -r l || [ -n "$l" ]; do
    w=${l#"${l%%[![:space:]]*}"}
    case $w in
      [Ii][Nn][Cc][Ll][Uu][Dd][Ee][[:space:]]*) ;;
      *) printf '%s\n' "$l"; continue ;;
    esac
    set -f; p=
    for g in ${w#*[[:space:]]}; do
      case $g in /*) ;; *) g=${1%/*}/$g ;; esac
      p="$p $g"
    done
    set +f
    for f in $p; do
      if [ -f "$f" ]; then echo "@@in"; rd "$f" 2>/dev/null; echo "@@out"; fi
    done
  done
}
"""
# `t` lance une commande bornée à 5 s (rend 125 sans `timeout`) ; `has`
# dit si une commande existe.
_SCRIPT_FUNCS = r"""if command -v timeout >/dev/null 2>/dev/null
then t() { timeout 5 "$@"; }
else t() { return 125; }
fi
has() { command -v "$1" >/dev/null 2>/dev/null; }
"""
# Les outils de compilation de BUILD_TOOLS : b_gcc, b_make, b_pyh, à
# 1 (présent), 0 (absent) ou ? (indéterminé). Communs à HOST_PROBE_SCRIPT
# et à BUILD_PROBE_SCRIPT, sur `t` et `has` de _SCRIPT_FUNCS.
_BUILD_CHECKS = r"""if has gcc; then echo "b_gcc=1"; else echo "b_gcc=0"; fi
if has make; then echo "b_make=1"; else echo "b_make=0"; fi
if has python3; then
  i=$(t python3 -c 'import sysconfig
print(sysconfig.get_paths()["include"])' 2>/dev/null)
  if [ -z "$i" ]; then echo "b_pyh=?"
  elif [ -r "$i/Python.h" ]; then echo "b_pyh=1"
  else echo "b_pyh=0"; fi
else echo "b_pyh=0"
fi
"""
# Les seuls outils de compilation, sans le reste de l'hôte : le menu du
# terminal, qui n'a pas de rapport des sondes, en tire son défaut.
BUILD_PROBE_SCRIPT = _SCRIPT_HEAD + _SCRIPT_FUNCS + _BUILD_CHECKS
BUILD_TIMEOUT = 30
HOST_PROBE_SCRIPT = (
    _SCRIPT_HEAD
    + _SCRIPT_FUNCS
    + r"""first() { sed -n '1{s/[[:cntrl:]]//g;p;}' 2>/dev/null; }
ws=$1; ini=$2
case $ws in "~") ws=$HOME;; "~/"*) ws=$HOME/${ws#"~/"};; esac
echo "probe=1"
f=/etc/os-release; [ -r "$f" ] || f=/usr/lib/os-release
if [ -r "$f" ]; then (. "$f" 2>/dev/null; echo "os_pretty=$PRETTY_NAME"); fi
echo "kernel=$(uname -r 2>/dev/null)"
mach=$(uname -m 2>/dev/null)
d=/sys/class/dmi/id
if [ -r $d/sys_vendor ]; then
  echo "dmi_vendor=$(first < $d/sys_vendor 2>/dev/null)"
fi
if [ -r $d/product_name ]; then
  echo "dmi_product=$(first < $d/product_name 2>/dev/null)"
fi
case $mach in s390*)
  grep -E '^(Manufacturer|Type|Model|VM[0-9]+ Control Program):' \
    /proc/sysinfo 2>/dev/null | sed 's/^/sysinfo=/' 2>/dev/null ;;
esac
p=$ws; [ -n "$p" ] || p=.
case $p in /*) ;; *) p=./$p;; esac
while [ ! -d "$p" ]; do
  p=$(dirname "$p" 2>/dev/null); [ -n "$p" ] || break
done
if [ -n "$p" ] && [ -d "$p" ]; then
  echo "disk_path=$p"
  df -Pk "$p" 2>/dev/null | awk 'NR == 2 {
    print "disk_total_kb=" $2; print "disk_free_kb=" $4 }' 2>/dev/null
fi
if [ -r /proc/net/tcp ]; then echo "tcp_table=1"; fi
for f in /proc/net/tcp /proc/net/tcp6; do
  [ -r "$f" ] || continue
  awk 'NR > 1 && $4 == "0A" {
    n = split($2, a, ":"); print "listen=" a[n] }' "$f" 2>/dev/null
done
f=/sys/module/apparmor/parameters/enabled
if [ -r $f ]; then echo "apparmor=$(first < $f 2>/dev/null)"; fi
"""
    + _BUILD_CHECKS
    + r"""if has wget; then echo "c_wget=1"; else echo "c_wget=0"; fi
uid=$(id -u 2>/dev/null)
if [ "$uid" = 0 ]; then S=
elif t sudo -n true >/dev/null 2>/dev/null; then S="sudo -n"
else S=none
fi
rd() {
  if [ -z "$S" ] || [ "$S" = none ]; then cat "$@" 2>/dev/null
  else t $S cat "$@" 2>/dev/null; fi
}
"""
    + SSHD_CONFIG_SCRIPT
    + r"""src=none
if [ "$S" != none ]; then
  o=$(t $S sshd -T 2>/dev/null)
  if [ -n "$o" ]; then
    src=sshd-T; printf '%s\n' "$o" | awk "$A" 2>/dev/null
  fi
fi
if [ "$src" = none ]; then
  e=/etc/ssh; u=/usr/etc/ssh
  if [ -e $e/sshd_config ]; then m=$e/sshd_config
  elif [ -e $u/sshd_config ]; then m=$u/sshd_config
  else m=; src=absent
  fi
  if [ -n "$m" ] && rd "$m" >/dev/null 2>/dev/null; then
    src=config; inc "$m" 2>/dev/null | awk "$A" 2>/dev/null
  fi
fi
echo "sshd_source=$src"
if [ -n "$ini" ]; then
  case $ini in
    /*)
      if [ "$S" != none ]; then
        if [ -z "$S" ]; then test -e "$ini"
        else t $S test -e "$ini" 2>/dev/null; fi
        case $? in
          0) echo "cf_ini=1";; 1) echo "cf_ini=0";; *) echo "cf_ini=?";;
        esac
      elif [ -x "$(dirname "$ini" 2>/dev/null)" ]; then
        if [ -e "$ini" ]; then echo "cf_ini=1"; else echo "cf_ini=0"; fi
      else echo "cf_ini=?"
      fi ;;
    *) echo "cf_ini=?";;
  esac
fi
en() { t systemctl is-enabled "$1" 2>/dev/null; }
upd="?"
if has systemctl && has timeout; then
  upd=none
  f=/etc/apt/apt.conf.d/20auto-upgrades
  if grep -qs 'Unattended-Upgrade *"1"' $f 2>/dev/null; then
    s=$(t dpkg-query -W -f='${Status}' unattended-upgrades 2>/dev/null)
    case $s in *" installed") ;; *) s=;; esac
    case $(en apt-daily-upgrade.timer 2>/dev/null) in
      disabled|masked) s=;;
    esac
    if [ -n "$s" ]; then upd=apt; fi
  fi
  if [ "$upd" = none ]; then
    for u in dnf-automatic.timer dnf-automatic-install.timer \
      dnf5-automatic.timer; do
      if [ "$(en $u 2>/dev/null)" = enabled ]; then
        upd=dnf-automatic; break
      fi
    done
  fi
  if [ "$upd" = none ] \
    && [ "$(en transactional-update.timer 2>/dev/null)" = enabled ]; then
    upd=transactional-update
  fi
  if [ "$upd" = none ] \
    && [ "$(en os-update.timer 2>/dev/null)" = enabled ]; then
    upd=os-update
  fi
  if [ "$upd" = none ]; then
    for f in /etc/cron.daily/*online_update* \
      /etc/cron.weekly/*online_update* /etc/cron.monthly/*online_update*; do
      if [ -e "$f" ]; then upd=online-update; break; fi
    done
  fi
fi
echo "unattended=$upd"
v() {
  if has "$1"; then x=$(t "$@" 2>/dev/null | first 2>/dev/null)
    echo "${x:-?}"
  else echo "-"; fi
}
echo "v_git=$(v git --version 2>/dev/null)"
echo "v_docker=$(v docker --version 2>/dev/null)"
echo "v_podman=$(v podman --version 2>/dev/null)"
echo "v_fail2ban=$(v fail2ban-client --version 2>/dev/null)"
H='Chassis|Virtualization|Hardware (Vendor|Model)|Firmware Version'
if has hostnamectl; then
  o=$(t hostnamectl status 2>/dev/null); rc=$?
  if [ $rc = 125 ]; then echo "hctl=?"
  else printf '%s\n' "$o" | grep -E "$H" 2>/dev/null \
    | sed 's/^ *//; s/^/hctl=/' 2>/dev/null
  fi
fi
if has systemd-detect-virt; then
  o=$(t systemd-detect-virt 2>/dev/null); rc=$?
  case $rc in 0|1) echo "virt=${o:-none}";; *) echo "virt=?";; esac
fi
if has docker; then
  o=$(t docker version --format '{{.Server.Version}}' 2>/dev/null \
    | first 2>/dev/null)
  echo "v_docker_server=${o:-?}"
fi
for a in claude opencode; do
  p=$(command -v "$a" 2>/dev/null)
  for c in "$HOME/.local/bin/$a" "$HOME/.claude/local/$a" \
    "$HOME/.opencode/bin/$a" "$HOME/.npm-global/bin/$a"; do
    if [ -z "$p" ] && [ -x "$c" ]; then p=$c; fi
  done
  if [ -z "$p" ]; then echo "ai_$a=none"
  else
    o=$(t "$p" --version 2>/dev/null | first 2>/dev/null)
    echo "ai_$a=${o:-?}"
  fi
done
true
"""
)

# Les clés que HOST_PROBE_SCRIPT écrit ; une autre est ignorée.
_SINGLE_KEYS = (
    "probe",
    "os_pretty",
    "kernel",
    "dmi_vendor",
    "dmi_product",
    "disk_path",
    "disk_free_kb",
    "disk_total_kb",
    "tcp_table",
    "apparmor",
    "b_gcc",
    "b_make",
    "b_pyh",
    "c_wget",
    "sshd_source",
    "sshd_password",
    "sshd_kbd",
    "sshd_pam",
    "sshd_root",
    "cf_ini",
    "unattended",
    "v_git",
    "v_docker",
    "v_podman",
    "v_fail2ban",
    "python3_include",
    "virt",
    "v_docker_server",
    "ai_claude",
    "ai_opencode",
)
_LIST_KEYS = ("hctl", "sysinfo", "listen")


def host_probe_argv(workspace: str, cf_ini: str = "") -> List[str]:
    """L'argv qui lance HOST_PROBE_SCRIPT (passé sur stdin)."""
    return ["sh", "-s", "--", workspace or "~", cf_ini or ""]


def parse_host_probe(text: str) -> Dict[str, object]:
    """Les clés de HOST_PROBE_SCRIPT lues dans `text` ; ne lève jamais.

    Une ligne sans « = » ou de clé inconnue est ignorée ; une clé simple
    garde sa première valeur ; hctl, sysinfo, listen (et toute clé
    sshd_*_files) forment des listes.
    """
    raw: Dict[str, object] = {}
    for line in (text or "").splitlines():
        if "=" not in line:
            continue
        name, value = line.split("=", 1)
        name = name.strip()
        value = value.strip()
        if name in _LIST_KEYS or (
            name.startswith("sshd_") and name.endswith("_files")
        ):
            if value and value != "?":
                raw.setdefault(name, []).append(value)
            else:
                raw.setdefault(name, [])
        elif name in _SINGLE_KEYS and name not in raw:
            raw[name] = value
    return raw


def _text(raw: Dict[str, object], name: str) -> Optional[str]:
    """La valeur simple `name`, None quand elle est absente, vide ou « ? »."""
    value = raw.get(name)
    if not isinstance(value, str) or value in ("", "?"):
        return None
    return value


def _int(value) -> Optional[int]:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return None


def _version(text: str):
    """Le numéro de version d'une ligne « outil version 1.2.3 », sinon la
    ligne."""
    match = _VERSION_RE.search(text or "")
    return match.group(0) if match else text


def _script_tool(raw: Dict[str, object], name: str):
    """(valeur, connue) d'une clé v_* : « - » absent (None, True), « ? »
    présent sans version (True, True), clé absente (None, False)."""
    text = raw.get(name)
    if not isinstance(text, str) or text == "":
        return None, False
    if text == "-":
        return None, True
    if text == "?":
        return True, True
    return _version(text), True


def _tool_state(raw, facts: HostFacts, tool: str):
    """(valeur, connue) de l'outil `tool` de TOOLS."""
    commands = getattr(facts, "commands", None) or {}
    if tool in ("git", "docker", "podman", "fail2ban"):
        key = "v_fail2ban" if tool == "fail2ban" else "v_" + tool
        value, known = _script_tool(raw, key)
        if not known and tool in commands:
            return (True if commands[tool] else None), True
        return value, known
    if tool == "python3":
        return (getattr(facts, "python3", None) or None), True
    if tool == "nginx":
        version = getattr(facts, "nginx_version", None)
        return (version or (True if commands.get("nginx") else None)), True
    if tool == "certbot":
        version = getattr(facts, "certbot_version", None)
        present = getattr(facts, "certbot_path", None) or commands.get(
            "certbot"
        )
        return (version or (True if present else None)), True
    if tool == "certbot_dns_cloudflare":
        plugins = getattr(facts, "certbot_plugins", None) or []
        return (True if "dns-cloudflare" in plugins else None), True
    if tool == "curl":
        if "curl" not in commands:
            return None, False
        return (True if commands["curl"] else None), True
    if tool == "wget":
        flag = raw.get("c_wget")
        if flag not in ("0", "1"):
            return None, False
        return (True if flag == "1" else None), True
    return None, False


def _system(raw: Dict[str, object]) -> Dict[str, str]:
    """Le matériel et la virtualisation : hostnamectl d'abord, puis
    systemd-detect-virt, DMI et /proc/sysinfo (s390x) pour ce qui manque.
    Jamais de numéro de série ni de nom de machine."""
    labels = {
        "chassis": "chassis",
        "virtualization": "virtualization",
        "hardware vendor": "vendor",
        "hardware model": "model",
        "firmware version": "firmware",
    }
    system: Dict[str, str] = {}
    for line in raw.get("hctl") or []:
        label, _sep, value = str(line).partition(":")
        name = labels.get(label.strip().lower())
        value = value.strip()
        if name == "chassis":
            # systemd ajoute un pictogramme au type, même sous LC_ALL=C.
            value = (value.split() or [""])[0]
        if name and value and name not in system:
            system[name] = value
    fallbacks = (
        ("virtualization", _text(raw, "virt")),
        ("vendor", _text(raw, "dmi_vendor")),
        ("model", _text(raw, "dmi_product")),
    )
    for name, value in fallbacks:
        if value and name not in system:
            system[name] = value
    for line in raw.get("sysinfo") or []:
        label, _sep, value = str(line).partition(":")
        label = label.strip()
        value = " ".join(value.split())
        if not value:
            continue
        if label == "Manufacturer":
            system.setdefault("manufacturer", value)
        elif label == "Type":
            system.setdefault("type", value)
        elif label == "Model":
            system.setdefault("model", value)
        elif re.match(r"^VM\d+ Control Program$", label):
            system.setdefault("control_program", value)
    return system


def _listen_ports(raw: Dict[str, object]) -> Optional[List[int]]:
    """Les ports en écoute lus dans /proc/net/tcp*, None si illisible."""
    ports = set()
    for value in raw.get("listen") or []:
        try:
            ports.add(int(str(value), 16))
        except ValueError:
            continue
    ports.discard(0)
    if raw.get("tcp_table") != "1" and not ports:
        return None
    return sorted(ports)


def _expand(path: Optional[str], home: Optional[str]) -> str:
    """« ~ » et « ~/x » développés avec `home` quand il est connu."""
    path = (path or "").strip()
    if home and (path == "~" or path.startswith("~/")):
        return home.rstrip("/") + path[1:]
    return path


def _families(facts: Optional[HostFacts]) -> List[str]:
    if facts is None:
        return []
    ids = [(facts.os_id or "").lower()]
    ids += [x.lower() for x in facts.os_like or []]
    return [i for i in ids if i]


def _updates_item(raw, facts: HostFacts) -> ProbeItem:
    mechanism = _text(raw, "unattended")
    os_name = (getattr(facts, "os_id", "") or "") or "?"
    families = _families(facts)
    known = any(
        f in _UPDATE_FAMILIES or f.startswith("opensuse") or f == "sles"
        for f in families
    )
    if mechanism and mechanism != "none":
        return ProbeItem("security", "security.updates", mechanism, OK)
    if mechanism == "none" and known:
        return ProbeItem(
            "security",
            "security.updates",
            "none",
            WARN,
            Message("Automatic security updates are not enabled"),
        )
    if mechanism == "none":
        return ProbeItem(
            "security",
            "security.updates",
            "unknown",
            UNKNOWN,
            Message(
                "No known automatic update mechanism for {os}",
                {"os": os_name},
            ),
        )
    return ProbeItem("security", "security.updates", "unknown", UNKNOWN)


def _sshd_item(raw) -> ProbeItem:
    source = _text(raw, "sshd_source")
    if source is None:
        return ProbeItem("security", "security.sshd", None, UNKNOWN)
    if source == "absent":
        return ProbeItem("security", "security.sshd", {"source": source}, OK)
    if source == "none":
        return ProbeItem(
            "security",
            "security.sshd",
            {"source": "none"},
            UNKNOWN,
            Message("Cannot read the SSH server settings without root"),
        )
    # Les défauts d'OpenSSH quand la clé n'est pas posée.
    password = _text(raw, "sshd_password") or "yes"
    kbd = _text(raw, "sshd_kbd") or "yes"
    pam = _text(raw, "sshd_pam") or "no"
    root = _text(raw, "sshd_root") or "prohibit-password"
    logins = password == "yes" or (kbd == "yes" and pam == "yes")
    value = {
        "source": source,
        "password_logins": logins,
        "permit_root_login": root,
    }
    if logins:
        return ProbeItem(
            "security",
            "security.sshd",
            value,
            WARN,
            Message("SSH accepts password logins"),
        )
    if root == "yes":
        return ProbeItem(
            "security",
            "security.sshd",
            value,
            WARN,
            Message("SSH accepts root logins"),
        )
    return ProbeItem("security", "security.sshd", value, OK)


def host_items(
    raw: Dict[str, object], facts: HostFacts, workspace: str
) -> List[ProbeItem]:
    """Les items des catégories host, versions (Docker), ai et security
    (SELinux, AppArmor, sshd, mises à jour), tirés de la sortie du script
    et des faits. Pure."""
    items: List[ProbeItem] = []

    def add(category, name, value=None, status=OK, message=None):
        items.append(ProbeItem(category, name, value, status, message))

    target = getattr(facts, "target", "local") or "local"
    arch = getattr(facts, "arch", None)
    add("host", "host.arch", arch, OK if arch else UNKNOWN)
    os_value = {
        "id": getattr(facts, "os_id", "") or None,
        "version": getattr(facts, "os_version", "") or None,
        "pretty": _text(raw, "os_pretty"),
    }
    add(
        "host",
        "host.os",
        os_value,
        OK if any(os_value.values()) else UNKNOWN,
    )
    kernel = _text(raw, "kernel")
    add("host", "host.kernel", kernel, OK if kernel else UNKNOWN)
    system = _system(raw)
    add("host", "host.system", system or None, OK if system else UNKNOWN)
    home = getattr(facts, "home", "") or None
    add("host", "host.home", home, OK if home else UNKNOWN)
    add("host", "host.cpu", getattr(facts, "cpu_count", None), OK)
    ram = getattr(facts, "ram_mb", 0) or 0
    if not ram:
        add("host", "host.ram_mb", None, UNKNOWN)
    elif ram < WARN_RAM_MB:
        add(
            "host",
            "host.ram_mb",
            ram,
            WARN,
            Message("Little memory on the host: {ram} MiB", {"ram": ram}),
        )
    else:
        add("host", "host.ram_mb", ram, OK)
    items.append(_disk_item(raw, workspace))
    if getattr(facts, "uid", None) == 0:
        add("host", "host.sudo", "root", OK)
    elif getattr(facts, "sudo_nopasswd", None):
        add("host", "host.sudo", "nopasswd", OK)
    elif target != "local":
        add(
            "host",
            "host.sudo",
            "password",
            WARN,
            Message(
                "sudo asks for a password on {target}: the plan runs in"
                " the terminal",
                {"target": target},
            ),
        )
    else:
        add("host", "host.sudo", "password", OK)
    for tool in TOOLS:
        value, known = _tool_state(raw, facts, tool)
        if not known:
            add("host", "host.tool." + tool, None, UNKNOWN)
        elif value is None:
            add(
                "host",
                "host.tool." + tool,
                None,
                WARN,
                Message(
                    "{tool} is not installed on the host",
                    {"tool": _TOOL_NAMES.get(tool, tool)},
                ),
            )
        else:
            add("host", "host.tool." + tool, value, OK)
    items.append(_build_item(raw))
    items.append(_ports_item(raw, facts))
    server = _text(raw, "v_docker_server")
    add(
        "versions",
        "versions.docker",
        _version(server) if server else None,
        OK if server else UNKNOWN,
    )
    for tool in AI_TOOLS:
        text = raw.get("ai_" + tool)
        if not isinstance(text, str) or text == "":
            add("ai", "ai." + tool, None, UNKNOWN)
        elif text == "none":
            add(
                "ai",
                "ai." + tool,
                None,
                UNKNOWN,
                Message("{tool} is not installed on the host", {"tool": tool}),
            )
        else:
            add("ai", "ai." + tool, True if text == "?" else _version(text))
    selinux = getattr(facts, "selinux", None)
    if selinux == "enforcing":
        add(
            "security",
            "security.selinux",
            selinux,
            WARN,
            Message(
                "SELinux is enforcing: nginx needs the"
                " httpd_can_network_connect boolean to reach Odoo"
            ),
        )
    else:
        add(
            "security", "security.selinux", selinux, OK if selinux else UNKNOWN
        )
    apparmor = {"Y": "enabled", "N": "disabled"}.get(
        str(raw.get("apparmor") or "").strip().upper()
    )
    add("security", "security.apparmor", apparmor, OK if apparmor else UNKNOWN)
    items.append(_sshd_item(raw))
    items.append(_updates_item(raw, facts))
    return items


def _disk_item(raw, workspace: str) -> ProbeItem:
    free_kb = _int(raw.get("disk_free_kb"))
    total_kb = _int(raw.get("disk_total_kb"))
    path = _text(raw, "disk_path")
    if free_kb is None:
        return ProbeItem(
            "host", "host.disk", {"path": path, "input": workspace}, UNKNOWN
        )
    free = free_kb // 1024
    value = {
        "path": path,
        "free_mb": free,
        "total_mb": None if total_kb is None else total_kb // 1024,
        "input": workspace,
    }
    if free < MIN_DISK_MB:
        return ProbeItem(
            "host",
            "host.disk",
            value,
            BLOCK,
            Message(
                "Not enough free disk space for {path}: {free} MiB"
                " (at least {minimum} MiB)",
                {"path": path, "free": free, "minimum": MIN_DISK_MB},
            ),
        )
    if free < WARN_DISK_MB:
        return ProbeItem(
            "host",
            "host.disk",
            value,
            WARN,
            Message(
                "Little free disk space for {path}: {free} MiB",
                {"path": path, "free": free},
            ),
        )
    return ProbeItem("host", "host.disk", value, OK)


def _build_item(raw) -> ProbeItem:
    flags = {"gcc": "b_gcc", "make": "b_make", "python3_headers": "b_pyh"}
    value = {}
    for name, key in flags.items():
        text = raw.get(key)
        value[name] = (text == "1") if text in ("0", "1") else None
    if all(v is None for v in value.values()):
        return ProbeItem("host", "host.build", None, UNKNOWN)
    missing = [name for name in BUILD_TOOLS if value[name] is False]
    if missing:
        return ProbeItem(
            "host",
            "host.build",
            value,
            WARN,
            Message(
                "Build tools missing on the host: {tools}",
                {"tools": ", ".join(missing)},
            ),
        )
    if any(v is None for v in value.values()):
        return ProbeItem("host", "host.build", value, UNKNOWN)
    return ProbeItem("host", "host.build", value, OK)


def probe_build_tools(runner) -> ProbeItem:
    """L'item host.build de la cible, lu par BUILD_PROBE_SCRIPT seul.

    Ne lève jamais : une cible qui ne répond pas donne un item UNKNOWN de
    valeur None, comme une sonde complète muette.
    """
    _rc, out = runner.capture(
        ["sh", "-s"], stdin=BUILD_PROBE_SCRIPT, timeout=BUILD_TIMEOUT
    )
    return _build_item(parse_host_probe(out))


def install_os_default(build) -> bool:
    """Le défaut de « Install the system build dependencies (make
    install_os) » pour la valeur `build` de l'item host.build (dict outil
    -> True / False / None).

    Vrai dès qu'un outil de BUILD_TOOLS est sondé absent ; faux quand tous
    sont sondés présents ; vrai quand la sonde ne dit rien (`build` None
    ou un outil indéterminé) : l'étape est idempotente, la compilation
    qui échoue faute d'en-têtes ne l'est pas.
    """
    if not isinstance(build, dict):
        return True
    return not all(build.get(name) is True for name in BUILD_TOOLS)


def missing_build_tools(build) -> List[str]:
    """Les outils de BUILD_TOOLS que la valeur `build` de host.build
    donne absents, dans l'ordre de BUILD_TOOLS ; [] sans valeur."""
    if not isinstance(build, dict):
        return []
    return [name for name in BUILD_TOOLS if build.get(name) is False]


def _ports_item(raw, facts: HostFacts) -> ProbeItem:
    commands = getattr(facts, "commands", None) or {}
    if commands.get("ss"):
        ports = sorted(set(getattr(facts, "listening", None) or []))
    else:
        ports = _listen_ports(raw)
    if ports is None:
        return ProbeItem(
            "host",
            "host.ports",
            None,
            UNKNOWN,
            Message("Cannot list the listening ports on the host"),
        )
    return ProbeItem("host", "host.ports", ports, OK)


def public_ip_argvs(version: int) -> List[List[str]]:
    """Les argv qui affichent l'adresse publique de l'hôte, curl puis
    wget. Chaque URL ne répond que dans sa famille : wget n'a donc besoin
    ni de -4 ni de -6, que celui de busybox n'a pas."""
    url = dns_record.IPV4_URL if version == 4 else dns_record.IPV6_URL
    return [
        dns_record.public_ip_argv(version),
        ["wget", "-q", "-O", "-", "-T", "5", url],
    ]


def _security_items(security) -> List[ProbeItem]:
    if security is None:
        return [
            ProbeItem(
                "security",
                "security.firewall",
                None,
                UNKNOWN,
                Message(
                    "Cannot tell whether the firewall is active without root"
                ),
            ),
            ProbeItem("security", "security.fail2ban", None, UNKNOWN),
        ]
    fw = security.firewall
    tools = [
        name
        for name, attr in (
            ("ufw", "ufw"),
            ("firewalld", "firewalld"),
            ("nftables", "nft"),
        )
        if getattr(fw, attr, False)
    ]
    fw_value = {
        "backend": security.backend,
        "active": security.active,
        "tools": tools,
    }
    if security.active is True:
        fw_item = ProbeItem("security", "security.firewall", fw_value, OK)
    elif security.active is False:
        fw_item = ProbeItem(
            "security",
            "security.firewall",
            fw_value,
            WARN,
            Message("No active firewall on the host"),
        )
    else:
        fw_item = ProbeItem(
            "security",
            "security.firewall",
            fw_value,
            UNKNOWN,
            Message("Cannot tell whether the firewall is active without root"),
        )
    f2b = security.fail2ban
    running = getattr(f2b, "running", None)
    installed = bool(getattr(f2b, "installed", False))
    f2b_value = {
        "installed": installed,
        "running": running,
        "jails": [j.name for j in getattr(f2b, "jails", None) or []],
    }
    if running is True:
        f2b_item = ProbeItem("security", "security.fail2ban", f2b_value, OK)
    elif running is False or not installed:
        f2b_item = ProbeItem(
            "security",
            "security.fail2ban",
            f2b_value,
            WARN,
            Message("fail2ban is not running on the host"),
        )
    else:
        f2b_item = ProbeItem(
            "security", "security.fail2ban", f2b_value, UNKNOWN
        )
    return [fw_item, f2b_item]


def _workspace_versions(records) -> List[dict]:
    out = []
    for record in records or []:
        if not getattr(record, "managed", True):
            continue
        out.append(
            {
                "path": record.path,
                "mode": getattr(record, "mode", None),
                "odoo": getattr(record, "odoo_version", None),
                "erplibre": getattr(record, "erplibre_version", None),
                "branch": getattr(record, "git_branch", None),
            }
        )
    return out


def _public_ip(runner, raw, facts: HostFacts, version: int):
    """(adresse, outil trouvé) : la première commande de public_ip_argvs
    dont l'outil est présent sur l'hôte, lancée sur lui."""
    commands = getattr(facts, "commands", None) or {}
    present = {
        "curl": bool(commands.get("curl")),
        "wget": raw.get("c_wget") == "1",
    }
    for argv in public_ip_argvs(version):
        if not present.get(argv[0]):
            continue
        rc, out = runner.capture(argv, timeout=PUBLIC_IP_TIMEOUT)
        if rc != 0:
            return None, True
        try:
            return check_ip((out or "").strip(), version), True
        except DeployLocalError:
            return None, True
    return None, False


def probe_host(
    runner,
    *,
    workspace: Optional[str] = None,
    cf_ini: Optional[str] = None,
    records: Optional[list] = None,
    facts: Optional[HostFacts] = None,
    security=_UNSET,
    progress: Optional[Callable[[Message], None]] = None,
) -> ProbeReport:
    """Les sondes de l'hôte cible, par `runner`.

    `facts` donnés ne sont pas relus ; sinon `facts(refresh=True)`, dont
    seule la ProbeError remonte. `security` donné (un HostSecurity, ou
    None quand sa lecture a échoué) n'est jamais relu. Les versions des
    workspaces viennent de `records`, sans nouvelle découverte.
    """

    def step(key):
        if progress is not None:
            progress(Message(key))

    step("Reading the host facts…")
    if facts is None:
        facts = runner.facts(refresh=True)
    target = getattr(facts, "target", None) or getattr(
        runner, "target", "local"
    )
    report = ProbeReport(target=target)

    step("Probing the host…")
    given = workspace or "~"
    _rc, out = runner.capture(
        host_probe_argv(given, cf_ini or ""),
        stdin=HOST_PROBE_SCRIPT,
        timeout=HOST_TIMEOUT,
    )
    raw = parse_host_probe(out)
    for item in host_items(raw, facts, given):
        report._put(item)
    report.add(
        "versions", "versions.workspaces", _workspace_versions(records), OK
    )

    step("Reading the firewall and fail2ban state…")
    if security is _UNSET:
        try:
            security = wsmod.host_security(
                runner,
                [r for r in records or [] if getattr(r, "managed", True)],
                facts,
                privileged=False,
            )
        except Exception:  # noqa: BLE001 — une sonde ne lève jamais
            security = None
    for item in _security_items(security):
        report._put(item)

    if cf_ini:
        flag = raw.get("cf_ini")
        value = {"path": cf_ini, "present": None}
        if flag == "1":
            value["present"] = True
            report.add("dns", "dns.ini", value, OK)
        elif flag == "0":
            value["present"] = False
            report.add(
                "dns",
                "dns.ini",
                value,
                WARN,
                Message(
                    "Cloudflare .ini file missing on the host: {path}",
                    {"path": cf_ini},
                ),
            )
        else:
            report.add("dns", "dns.ini", value, UNKNOWN)

    step("Reading the public address of the host…")
    for version in (4, 6):
        name = "dns.public_ipv%d" % version
        if version == 6 and getattr(facts, "ipv6", None) is False:
            report.add("dns", name, None, UNKNOWN)
            continue
        address, tried = _public_ip(runner, raw, facts, version)
        if not tried:
            report.add(
                "dns",
                name,
                None,
                UNKNOWN,
                Message("Neither curl nor wget is installed on the host"),
            )
        else:
            report.add("dns", name, address, OK if address else UNKNOWN)
    return report


# --------------------------------------------------------------------------- #
# Sondes de cette machine : branches, Cloudflare, KeePass
# --------------------------------------------------------------------------- #
def mask_url(url: str) -> str:
    """`url` (ou un texte qui en contient) sans identifiants :
    « https://user:secret@host/x » → « https://***@host/x »."""
    if not isinstance(url, str):
        return url
    return _USERINFO_RE.sub(r"\1***@", url)


def _last_line(text: str, limit: int = 200) -> str:
    lines = [line.strip() for line in (text or "").splitlines()]
    lines = [line for line in lines if line]
    return (lines[-1] if lines else "")[:limit]


# Options ajoutées à la commande ssh de git pour une lecture sans invite.
_SSH_BATCH = " -o BatchMode=yes -o ConnectTimeout=10"


def _git_ssh_command(url, capture, environ) -> str:
    """La commande ssh que git emploierait pour `url`, BatchMode ajouté.

    GIT_SSH_COMMAND l'emporte sur core.sshCommand chez git : la poser
    telle quelle masquerait l'identité ou le ProxyCommand que l'une ou
    l'autre donne. La commande de l'appelant est donc reprise, sinon
    core.sshCommand (lu seulement pour une URL git@, la seule qui passe
    par ssh), sinon « ssh » ; les options viennent APRÈS, et ssh garde
    la première valeur d'une option : un BatchMode posé par l'utilisateur
    reste le sien."""
    base = str((environ or {}).get("GIT_SSH_COMMAND") or "").strip()
    if not base and url.startswith("git@"):
        rc, out = capture(
            ["git", "config", "--get", "core.sshCommand"],
            timeout=10,
            input="",
        )
        if rc == 0:
            base = _last_line(out) or ""
    return (base or "ssh") + _SSH_BATCH


def list_branches(
    git_url: str,
    *,
    capture=run_capture,
    timeout: float = LS_REMOTE_TIMEOUT,
    environ=None,
) -> Tuple[Optional[List[str]], Optional[str]]:
    """(branches triées, None) ou (None, raison) ; `git ls-remote` lancé
    sur CETTE machine, sans aucune invite possible.

    L'URL est d'abord vérifiée (https:// ou git@, comme le plan) ; stdin
    est fermé, les assistants d'identification sont coupés, ssh tourne en
    BatchMode (`_git_ssh_command`, `environ` : os.environ par défaut). Un
    délai dépassé rend la raison « timeout », une URL refusée « invalid
    URL » (`branch_list_message` les traduit). Toute raison passe par
    mask_url.
    """
    url = (git_url or "").strip()
    if not url or not plan._GIT_URL_RE.match(url):
        return None, "invalid URL"
    if environ is None:
        environ = os.environ
    argv = [
        "git",
        "-c",
        "credential.helper=",
        "-c",
        "core.askPass=true",
        "ls-remote",
        "--heads",
        "--",
        url,
    ]
    env = {
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "true",
        "SSH_ASKPASS_REQUIRE": "never",
        "GCM_INTERACTIVE": "never",
        "GIT_SSH_COMMAND": _git_ssh_command(url, capture, environ),
    }
    rc, out = capture(argv, timeout=timeout, input="", env=env)
    if rc == 124:
        return None, "timeout"
    if rc != 0:
        return None, mask_url(_last_line(out) or "exit %d" % rc)
    names = set()
    for line in (out or "").splitlines():
        _sha, _sep, ref = line.partition("\t")
        ref = ref.strip()
        if ref.startswith("refs/heads/") and len(ref) > len("refs/heads/"):
            names.add(ref[len("refs/heads/") :])
    return sorted(names), None


def branch_list_message(shown: str, reason: Optional[str]) -> Message:
    """Le message d'une liste de branches illisible pour l'URL masquée
    `shown`. Les raisons que `list_branches` choisit ont chacune leur
    clé, donc leur traduction ; toute autre (la dernière ligne de git)
    passe telle quelle, masquée, dans {reason}."""
    if reason == "invalid URL":
        return Message(
            "Cannot list the branches of {url}: invalid URL", {"url": shown}
        )
    if reason == "timeout":
        return Message(
            "Cannot list the branches of {url}: no answer in time",
            {"url": shown},
        )
    return Message(
        "Cannot list the branches of {url}: {reason}",
        {"url": shown, "reason": mask_url(reason or "")},
    )


def needs_arch_branch(arch: Optional[str]) -> bool:
    """Une architecture sans image publiée : hors STANDARD_ARCHES."""
    return bool(arch) and arch not in STANDARD_ARCHES


def suggest_branch(
    branches: Optional[List[str]],
    arch: Optional[str],
    odoo_version: Optional[str] = None,
) -> Optional[str]:
    """La branche à proposer pour `arch`, ou None.

    Parmi les noms qui contiennent l'arch (sans casse) : ceux qui portent
    aussi `odoo_version` d'abord, puis le plus court, puis l'ordre
    alphabétique. Rien hors needs_arch_branch. Pure.
    """
    if not needs_arch_branch(arch) or not branches:
        return None
    needle = arch.lower()
    candidates = [b for b in branches if needle in b.lower()]
    if not candidates:
        return None
    version = (odoo_version or "").strip()

    def rank(name):
        has_version = bool(version) and version in name
        return (0 if has_version else 1, len(name), name)

    return sorted(candidates, key=rank)[0]


def github_repo(git_url: str) -> Optional[str]:
    """« propriétaire/nom » d'une URL https de github.com, « .git » et
    « / » finaux retirés ; None sinon."""
    url = (git_url or "").strip().rstrip("/")
    if url.endswith(".git"):
        url = url[: -len(".git")].rstrip("/")
    match = _GITHUB_RE.match(url)
    if not match:
        return None
    return "%s/%s" % (match.group(1), match.group(2))


def _versions_of(keys) -> List[str]:
    """Les versions d'Odoo des clés « odooX.Y_pythonZ », de la plus
    récente à la plus ancienne (même lecture que l'assistant)."""
    found: List[str] = []
    for key in keys:
        match = re.match(r"^odoo(\d+\.\d+)_", str(key))
        if match and match.group(1) not in found:
            found.append(match.group(1))
    found.sort(key=lambda v: tuple(int(p) for p in v.split(".")), reverse=True)
    return found


def branch_odoo_versions(
    git_url: str,
    branch: str,
    *,
    opener=None,
    timeout: float = HTTP_TIMEOUT,
) -> Optional[List[str]]:
    """Les versions d'Odoo que `branch` déclare dans
    conf/supported_version_erplibre.json, lu sur GitHub ; None sur tout
    échec ou hors GitHub."""
    repo = github_repo(git_url)
    if repo is None or not branch:
        return None
    url = RAW_GITHUB.format(
        repo=repo,
        branch=urllib.parse.quote(branch, safe="/"),
        path=SUPPORTED_VERSIONS_PATH,
    )
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        response = (opener or urllib.request.urlopen)(request, timeout=timeout)
        try:
            raw = response.read()
        finally:
            close = getattr(response, "close", None)
            if close:
                close()
        data = json.loads(raw.decode("utf-8", "replace"))
    except Exception:  # noqa: BLE001 — une sonde ne lève jamais
        return None
    if not isinstance(data, dict):
        return None
    return _versions_of(data) or None


def is_hub_image(image: Optional[str]) -> bool:
    """Vrai pour l'image ERPLibre de Docker Hub, étiquetée ou non : les
    étiquettes sondées ne parlent que pour ce dépôt."""
    if not image:
        return False
    repo, _tag = dockerhub.split_image(str(image).strip())
    return repo in (strip_registry(DEFAULT_IMAGE_REPO), HUB_REPO)


def _norm_version(version: Optional[str]) -> Optional[str]:
    if not version:
        return None
    version = str(version).strip()
    return version if "." in version else version + ".0"


def image_available(tags, odoo_version: Optional[str] = None):
    """L'image publiée convient-elle à l'arch de l'hôte ?

    `tags` : les couples (Tag, arch_ok) de dockerhub.filter_tags, limités
    ici à `odoo_version` (étiquette de cette version, ou sans version).
    True si l'un convient, False si tous sont refusés, None sinon (rien à
    juger, ou arch inconnue).
    """
    wanted = _norm_version(odoo_version)
    verdicts = []
    for pair in tags or []:
        try:
            tag, arch_ok = pair
        except (TypeError, ValueError):
            continue
        parsed = tag.parsed() if hasattr(tag, "parsed") else None
        version = (parsed or {}).get("odoo")
        if wanted and version and version != wanted:
            continue
        verdicts.append(arch_ok)
    if any(v is True for v in verdicts):
        return True
    if verdicts and all(v is False for v in verdicts):
        return False
    return None


def split_domains(text) -> List[str]:
    """Une liste ou « a, b c » → noms en minuscules, sans vide ni
    doublon, dans l'ordre."""
    if text is None:
        return []
    parts = text if isinstance(text, (list, tuple)) else [text]
    out: List[str] = []
    for part in parts:
        for name in re.split(r"[,\s]+", str(part or "")):
            name = name.strip().lower().rstrip(".")
            if name and name not in out:
                out.append(name)
    return out


def _redacted(message: Message, secrets) -> Message:
    params = {
        k: redact(v, secrets) if isinstance(v, str) else v
        for k, v in (message.params or {}).items()
    }
    return Message(message.key, params)


def probe_cloudflare(
    token: Optional[Secret],
    *,
    source: str,
    domains: List[str] = (),
    public_ips: Optional[Dict[int, str]] = None,
    opener=None,
    clock=time.monotonic,
    budget: float = CF_BUDGET,
) -> List[ProbeItem]:
    """Le jeton, les zones et les enregistrements des `domains`, vus par
    l'API Cloudflare.

    Une API injoignable arrête tout appel suivant ; passé `budget`
    secondes, ce qui reste devient inconnu. Le jeton n'apparaît dans
    aucun item : chaque texte passe par `redact`.
    """
    secrets = [token] if token else []
    names = [n for n in split_domains(list(domains or []))]
    items: List[ProbeItem] = []
    token_value = {"input": source, "found": bool(token), "active": None}
    if not token:
        items.append(
            ProbeItem(
                "dns",
                "dns.token",
                token_value,
                UNKNOWN,
                Message(
                    "Cloudflare token not found in {source}",
                    {"source": source},
                ),
            )
        )
        return items
    start = clock()
    state = {"stop": None}

    def call(url):
        """Le corps JSON de `url`, ou lève ; arrête après une panne ou
        passé le budget (state["stop"] porte alors le message)."""
        if state["stop"] is not None:
            raise _Stopped()
        if clock() - start > budget:
            state["stop"] = Message(
                "Skipped: the Cloudflare checks took too long"
            )
            raise _Stopped()
        try:
            return dns_record.http_json(
                "GET", url, token, timeout=HTTP_TIMEOUT, opener=opener
            )
        except dns_record.CloudflareUnreachable as err:
            state["stop"] = _redacted(Message(err.key, err.params), secrets)
            raise _Stopped() from None
        except DeployLocalError:
            raise
        except Exception as err:  # noqa: BLE001 - une sonde ne lève jamais
            # Une réponse qui n'est pas du HTTP, ou tronquée, lève
            # http.client.HTTPException : traitée comme une API muette.
            state["stop"] = _redacted(
                Message(
                    "Cloudflare API unreachable: {reason}",
                    {"reason": type(err).__name__},
                ),
                secrets,
            )
            raise _Stopped() from None

    zones: Dict[str, Optional[Tuple[str, str]]] = {}

    def zone_for(name):
        """(id, nom) de la zone de `name` ; None si aucune. Chaque
        suffixe essayé est gardé pour les noms suivants."""
        for candidate in dns_record.zone_candidates(name):
            if candidate not in zones:
                query = urllib.parse.urlencode(
                    {"name": candidate, "status": "active"}
                )
                data = call("%s/zones?%s" % (dns_record.API, query))
                found = None
                for zone in data.get("result") or []:
                    if isinstance(zone, dict) and zone.get("id"):
                        found = (
                            str(zone["id"]),
                            str(zone.get("name") or candidate),
                        )
                        break
                zones[candidate] = found
            if zones[candidate] is not None:
                return zones[candidate]
        return None

    # 1. le jeton
    rejected = Message("The Cloudflare token is rejected by Cloudflare")
    token_item = ProbeItem("dns", "dns.token", token_value, UNKNOWN)
    items.append(token_item)
    try:
        data = call(dns_record.API + "/user/tokens/verify")
        result = data.get("result") or {}
        status = result.get("status") if isinstance(result, dict) else None
        token_value["active"] = status == "active"
        if status == "active":
            token_item.status = OK
        else:
            token_item.status = BLOCK
            token_item.message = rejected
    except _Stopped:
        token_item.message = state["stop"]
    except dns_record.CloudflareError as err:
        code = (err.params or {}).get("status")
        if code in (401, 403):
            token_item.status = BLOCK
            token_item.message = rejected
            # Un jeton de compte se vérifie ailleurs : trouver une zone
            # prouve qu'il sert à ce que le plan fait.
            concrete = [n for n in names if is_valid_domain(n)]
            if concrete:
                try:
                    zone = zone_for(concrete[0])
                except _Stopped:
                    zone = None
                except (dns_record.CloudflareError, DeployLocalError):
                    zone = None
                if zone is not None:
                    token_value["active"] = True
                    token_item.status = OK
                    token_item.message = Message(
                        "Token accepted for zone {zone}", {"zone": zone[1]}
                    )
        else:
            token_item.message = _redacted(
                Message(err.key, err.params), secrets
            )
    if token_item.status == BLOCK:
        return items

    # 2. zones et enregistrements, nom par nom
    ips = {k: v for k, v in (public_ips or {}).items() if v}
    seen_zones = set()
    for name in names:
        if not is_valid_domain(name):
            continue
        record_key = "dns.record." + name
        if state["stop"] is not None:
            items.append(
                ProbeItem("dns", record_key, None, UNKNOWN, state["stop"])
            )
            continue
        try:
            zone = zone_for(name)
        except _Stopped:
            items.append(
                ProbeItem("dns", record_key, None, UNKNOWN, state["stop"])
            )
            continue
        except DeployLocalError as err:
            items.append(
                ProbeItem(
                    "dns",
                    record_key,
                    None,
                    UNKNOWN,
                    _redacted(Message(err.key, err.params), secrets),
                )
            )
            continue
        if zone is None:
            items.append(
                ProbeItem(
                    "dns",
                    "dns.zone." + name,
                    None,
                    BLOCK,
                    Message("No Cloudflare zone for {name}", {"name": name}),
                )
            )
            continue
        if zone[1] not in seen_zones:
            seen_zones.add(zone[1])
            items.append(ProbeItem("dns", "dns.zone." + zone[1], zone[1], OK))
        query = urllib.parse.urlencode({"name": name})
        url = "%s/zones/%s/dns_records?%s" % (
            dns_record.API,
            urllib.parse.quote(zone[0]),
            query,
        )
        try:
            data = call(url)
        except _Stopped:
            items.append(
                ProbeItem("dns", record_key, None, UNKNOWN, state["stop"])
            )
            continue
        except DeployLocalError as err:
            items.append(
                ProbeItem(
                    "dns",
                    record_key,
                    None,
                    UNKNOWN,
                    _redacted(Message(err.key, err.params), secrets),
                )
            )
            continue
        items.append(_record_item(name, data, ips))
    return items


class _Stopped(Exception):
    """Interne à probe_cloudflare : plus aucun appel ne part."""


def _record_item(name: str, data: dict, ips: Dict[int, str]) -> ProbeItem:
    value = {"A": [], "AAAA": [], "proxied": False}
    for record in data.get("result") or []:
        if not isinstance(record, dict):
            continue
        rtype = record.get("type")
        if rtype in ("A", "AAAA") and record.get("content"):
            value[rtype].append(str(record["content"]))
            if record.get("proxied"):
                value["proxied"] = True
    key = "dns.record." + name
    if value["proxied"]:
        return ProbeItem(
            "dns",
            key,
            value,
            OK,
            Message("{name} is proxied by Cloudflare", {"name": name}),
        )
    current = value["A"] + value["AAAA"]
    if not current:
        return ProbeItem(
            "dns",
            key,
            value,
            WARN,
            Message("No DNS record for {name}", {"name": name}),
        )
    if not ips:
        return ProbeItem(
            "dns",
            key,
            value,
            UNKNOWN,
            Message("The public address of the host is unknown"),
        )
    if (ips.get(4) and ips[4] in value["A"]) or (
        ips.get(6) and ips[6] in value["AAAA"]
    ):
        return ProbeItem("dns", key, value, OK)
    return ProbeItem(
        "dns",
        key,
        value,
        WARN,
        Message(
            "{name} points to {current}, not to the host ({public})",
            {
                "name": name,
                "current": ", ".join(current),
                "public": ", ".join(ips[v] for v in sorted(ips)),
            },
        ),
    )


def probe_keepass(
    path: Optional[str],
    *,
    isfile=os.path.isfile,
    access=os.access,
    lookup=None,
    entry: Optional[str] = None,
) -> List[ProbeItem]:
    """Le coffre KeePass du TODO, et l'entrée `entry` quand `lookup` le
    permet sans question. La valeur trouvée est jetée aussitôt."""
    items: List[ProbeItem] = []
    expanded = os.path.expanduser(path) if path else ""
    if not expanded:
        items.append(
            ProbeItem(
                "keepass",
                "keepass.file",
                None,
                UNKNOWN,
                Message("No KeePass vault configured"),
            )
        )
    elif not isfile(expanded):
        items.append(
            ProbeItem(
                "keepass",
                "keepass.file",
                expanded,
                WARN,
                Message("KeePass vault not found: {path}", {"path": expanded}),
            )
        )
    elif not access(expanded, os.R_OK):
        items.append(
            ProbeItem(
                "keepass",
                "keepass.file",
                expanded,
                WARN,
                Message(
                    "KeePass vault not readable: {path}", {"path": expanded}
                ),
            )
        )
    else:
        items.append(ProbeItem("keepass", "keepass.file", expanded, OK))
    if lookup is not None and entry:
        try:
            found = lookup(entry)
        except Exception:  # noqa: BLE001 — une sonde ne lève jamais
            found = LOCKED
        if found is LOCKED:
            items.append(
                ProbeItem(
                    "keepass",
                    "keepass.entry",
                    {"entry": entry, "found": None},
                    UNKNOWN,
                    Message("The KeePass vault is locked"),
                )
            )
        elif found is None:
            items.append(
                ProbeItem(
                    "keepass",
                    "keepass.entry",
                    {"entry": entry, "found": False},
                    WARN,
                    Message(
                        "KeePass entry not found: {entry}", {"entry": entry}
                    ),
                )
            )
        else:
            items.append(
                ProbeItem(
                    "keepass",
                    "keepass.entry",
                    {"entry": entry, "found": True},
                    OK,
                )
            )
        found = None
    return items


def probe_local(
    report: ProbeReport,
    *,
    git_url: Optional[str] = None,
    branch: Optional[str] = None,
    arch: Optional[str] = None,
    odoo_version: Optional[str] = None,
    token: Optional[Secret] = None,
    token_source: str = "",
    domains: List[str] = (),
    kdbx_path: Optional[str] = None,
    kdbx_lookup=None,
    kdbx_entry: Optional[str] = None,
    capture=run_capture,
    opener=None,
    isfile=os.path.isfile,
    progress=None,
) -> ProbeReport:
    """Les sondes qui tournent sur CETTE machine, ajoutées à `report` :
    branches du dépôt, versions d'Odoo de la branche, Cloudflare, KeePass.
    Rend `report`."""

    def step(key, **params):
        if progress is not None:
            progress(Message(key, params))

    if git_url:
        shown = mask_url(git_url)
        step("Listing the branches of {url}…", url=shown)
        names, reason = list_branches(git_url, capture=capture)
        if names is not None:
            report.add(
                "branch",
                "branch.list",
                names,
                OK,
                Message(
                    "{count} branch(es) in {url}",
                    {"count": len(names), "url": shown},
                ),
            )
        else:
            report.add(
                "branch",
                "branch.list",
                None,
                UNKNOWN,
                branch_list_message(shown, reason),
            )
        suggested = suggest_branch(names, arch, odoo_version)
        report.add(
            "branch",
            "branch.suggested",
            {"branch": suggested, "input": odoo_version},
            OK,
            Message(
                "Suggested branch for {arch}: {branch}",
                {"arch": arch, "branch": suggested},
            )
            if suggested
            else None,
        )
        wanted = (branch or "").strip() or suggested
        if wanted and reason == "timeout":
            report.add(
                "versions",
                "versions.branch",
                {"branch": wanted, "odoo": None},
                UNKNOWN,
                Message("Skipped: listing the branches timed out"),
            )
        elif wanted:
            versions = branch_odoo_versions(git_url, wanted, opener=opener)
            report.add(
                "versions",
                "versions.branch",
                {"branch": wanted, "odoo": versions},
                OK if versions else UNKNOWN,
            )
    if token_source or token:
        step("Checking the Cloudflare token…")
        public_ips = {}
        for version in (4, 6):
            address = report.value("dns.public_ipv%d" % version)
            if address:
                public_ips[version] = address
        for item in probe_cloudflare(
            token,
            source=token_source,
            domains=list(domains or []),
            public_ips=public_ips,
            opener=opener,
        ):
            report._put(item)
    if kdbx_path is not None or kdbx_lookup is not None:
        step("Checking the KeePass vault…")
        for item in probe_keepass(
            kdbx_path, isfile=isfile, lookup=kdbx_lookup, entry=kdbx_entry
        ):
            report._put(item)
    return report


# --------------------------------------------------------------------------- #
# Accès externe, depuis cette machine
# --------------------------------------------------------------------------- #
@dataclass
class HttpsResult:
    status: Optional[int] = None
    verified: Optional[bool] = None
    not_after: Optional[str] = None  # ISO 8601 UTC
    days_left: Optional[int] = None
    error: Optional[str] = None


def _now(now) -> float:
    if now is None:
        return time.time()
    if callable(now):
        return float(now())
    return float(now)


def https_get(
    host: str,
    *,
    connect_to: Optional[str] = None,
    port: int = 443,
    timeout: float = HTTP_TIMEOUT,
    now=None,
    connect=socket.create_connection,
    context=None,
) -> HttpsResult:
    """Une requête HEAD « / » en HTTPS sur `host` ; ne lève jamais.

    La connexion TCP va à `connect_to` quand il est donné (l'origine),
    mais SNI et vérification portent toujours sur `host` : le certificat
    de l'origine se juge sans dépendre du DNS ni d'un mandataire. Le
    certificat se lit juste après la poignée de main, avant la requête.
    """
    result = HttpsResult()
    raw = None
    sock = None
    try:
        raw = connect((connect_to or host, port), timeout)
        ctx = context or ssl.create_default_context()
        try:
            sock = ctx.wrap_socket(raw, server_hostname=host)
        except ssl.SSLCertVerificationError as err:
            result.verified = False
            result.error = (
                str(getattr(err, "verify_message", None) or err)
                or type(err).__name__
            )
            return result
        result.verified = True
        cert = sock.getpeercert() or {}
        not_after = cert.get("notAfter") if isinstance(cert, dict) else None
        if not_after:
            seconds = ssl.cert_time_to_seconds(not_after)
            result.not_after = (
                datetime.fromtimestamp(seconds, tz=timezone.utc)
                .replace(microsecond=0)
                .isoformat()
            )
            result.days_left = int((seconds - _now(now)) // 86400)
        conn = http.client.HTTPSConnection(host, port, timeout=timeout)
        conn.sock = sock
        conn.request(
            "HEAD", "/", headers={"Host": host, "User-Agent": USER_AGENT}
        )
        response = conn.getresponse()
        result.status = response.status
        response.close()
    except (OSError, ssl.SSLError, http.client.HTTPException) as err:
        result.error = str(err) or type(err).__name__
    except ValueError as err:
        result.error = str(err) or type(err).__name__
    finally:
        for handle in (sock, raw):
            if handle is not None:
                try:
                    handle.close()
                except OSError:
                    pass
    return result


def tcp_check(
    host: str,
    port: int,
    *,
    timeout: float = TCP_TIMEOUT,
    connect=socket.create_connection,
    banner: bool = False,
) -> str:
    """L'état du port vu d'ici, en UNE connexion, sans nouvel essai.

    « open », « closed » (refus), « rejected » (EHOSTUNREACH : le REJECT
    icmp-host-prohibited de firewalld), « filtered » (délai dépassé),
    « error » (réseau injoignable, nom inconnu…). `banner` : « open »
    seulement si le service commence par « SSH- », sinon « not-ssh ».
    """
    try:
        sock = connect((host, port), timeout)
    except ConnectionRefusedError:
        return "closed"
    except socket.timeout:
        return "filtered"
    except socket.gaierror:
        return "error"
    except OSError as err:
        if err.errno == errno.EHOSTUNREACH:
            return "rejected"
        if err.errno == errno.ETIMEDOUT:
            return "filtered"
        return "error"
    try:
        if not banner:
            return "open"
        try:
            sock.settimeout(timeout)
            data = sock.recv(255)
        except OSError:
            return "not-ssh"
        return "open" if (data or b"").startswith(b"SSH-") else "not-ssh"
    finally:
        try:
            sock.close()
        except OSError:
            pass


@dataclass
class SshEndpoint:
    hostname: str
    port: int = 22
    via: Optional[str] = None  # "proxyjump" / "proxycommand" / None


def ssh_endpoint(
    host: str,
    port: Optional[int] = None,
    user: Optional[str] = None,
    *,
    capture=run_capture,
) -> SshEndpoint:
    """Où mène vraiment l'hôte SSH `host` : `ssh -G` évalue ~/.ssh/config
    sans se connecter. Tout échec rend SshEndpoint(host, port or 22)."""
    fallback = SshEndpoint(host, int(port) if port else 22)
    argv = ["ssh", "-G"]
    if port:
        argv += ["-p", str(port)]
    if user:
        argv += ["-l", str(user)]
    argv += ["--", host]
    try:
        rc, out = capture(argv, timeout=SSH_G_TIMEOUT, input="")
    except Exception:  # noqa: BLE001 — une sonde ne lève jamais
        return fallback
    if rc != 0:
        return fallback
    values: Dict[str, str] = {}
    for line in (out or "").splitlines():
        name, _sep, value = line.strip().partition(" ")
        name = name.lower()
        if name and name not in values:
            values[name] = value.strip()
    hostname = values.get("hostname") or host
    try:
        found_port = int(values.get("port") or fallback.port)
    except ValueError:
        found_port = fallback.port
    via = None
    if values.get("proxyjump", "none").lower() not in ("", "none"):
        via = "proxyjump"
    elif values.get("proxycommand", "none").lower() not in ("", "none"):
        via = "proxycommand"
    return SshEndpoint(hostname, found_port, via)


def has_route(
    host: str,
    family: int,
    *,
    resolve=socket.getaddrinfo,
    sock_factory=socket.socket,
) -> bool:
    """Ce poste a-t-il une route vers une adresse `family` (4 ou 6) de
    `host` ? Le connect() d'un socket UDP consulte seulement la table de
    routage, sans rien émettre. Faux quand le nom ne se résout pas dans
    cette famille ou qu'aucune de ses adresses n'a de route (réseau IPv6
    seul qui atteint l'IPv4 par NAT64)."""
    af = socket.AF_INET if family == 4 else socket.AF_INET6
    try:
        infos = resolve(
            (host or "").strip().strip("[]"), 22, af, socket.SOCK_STREAM
        )
    except (OSError, UnicodeError):
        return False
    for info in infos or []:
        try:
            sock = sock_factory(af, socket.SOCK_DGRAM)
        except OSError:
            return False
        try:
            sock.connect(info[4])
            return True
        except (OSError, IndexError, TypeError):
            continue
        finally:
            sock.close()
    return False


def _addresses(name: str, resolve) -> Optional[List[str]]:
    """Les adresses de `name` (littéral IP ou nom résolu), None si la
    résolution échoue."""
    text = (name or "").strip().strip("[]")
    try:
        return [str(ipaddress.ip_address(text))]
    except ValueError:
        pass
    try:
        infos = resolve(text, None)
    except (OSError, UnicodeError):
        return None
    found = []
    for info in infos or []:
        try:
            address = str(ipaddress.ip_address(info[4][0].split("%")[0]))
        except (IndexError, TypeError, ValueError):
            continue
        if address not in found:
            found.append(address)
    return found or None


def _is_public_ip(address: str) -> bool:
    ip = ipaddress.ip_address(address)
    return not any(
        ip.version == net.version and ip in net for net in _NON_PUBLIC
    )


def is_public_address(
    address: str, *, resolve=socket.getaddrinfo
) -> Optional[bool]:
    """Joignable depuis Internet ? Ni privé, ni CGNAT (100.64/10), ni ULA,
    ni bouclage, ni lien local. Un nom n'est public que si TOUTES ses
    adresses le sont ; None quand il ne se résout pas."""
    found = _addresses(address, resolve)
    if found is None:
        return None
    return all(_is_public_ip(a) for a in found)


def external_address(
    endpoint: Optional[SshEndpoint],
    public_ipv4: Optional[str],
    *,
    local_public_ipv4: Optional[str] = None,
    resolve=socket.getaddrinfo,
) -> Tuple[Optional[str], List[ProbeItem]]:
    """(adresse à tester de l'extérieur, items external.address).

    L'adresse SSH quand elle est publique et directe ; sinon l'adresse
    publique de l'hôte, avec un avertissement ; sinon None. Un poste qui
    partage l'adresse publique de la cible (même NAT) l'avertit aussi.
    """
    items: List[ProbeItem] = []
    address = None
    # Chaque raison a sa phrase entière, donc sa traduction ; l'adresse
    # s'y ajoute une fois connue.
    reason = Message(
        "The SSH address of the target goes through a proxy jump:"
        " checking its public address {address}"
    )
    if endpoint is not None and not endpoint.via:
        verdict = is_public_address(endpoint.hostname, resolve=resolve)
        if verdict is False:
            reason = Message(
                "The SSH address of the target is private: checking its"
                " public address {address}"
            )
        else:
            reason = Message(
                "The SSH address of the target does not resolve: checking"
                " its public address {address}"
            )
        if verdict is True:
            address = endpoint.hostname
            items.append(
                ProbeItem("external", "external.address", address, OK)
            )
    if address is None:
        public = public_ipv4 and is_public_address(public_ipv4) is True
        if public and endpoint is None:
            address = public_ipv4
            items.append(
                ProbeItem("external", "external.address", address, OK)
            )
        elif public:
            address = public_ipv4
            items.append(
                ProbeItem(
                    "external",
                    "external.address",
                    address,
                    WARN,
                    Message(reason.key, {"address": address}),
                )
            )
        else:
            items.append(
                ProbeItem(
                    "external",
                    "external.address",
                    None,
                    WARN,
                    Message(
                        "No public address to check: the SSH and Odoo"
                        " checks are skipped"
                    ),
                )
            )
    if address and local_public_ipv4:
        same = local_public_ipv4 == address or local_public_ipv4 in (
            _addresses(address, resolve) or []
        )
        if same:
            items.append(
                ProbeItem(
                    "external",
                    "external.nat",
                    local_public_ipv4,
                    WARN,
                    Message(
                        "This machine and the target share the public"
                        " address {address}: the check goes through the"
                        " same NAT",
                        {"address": local_public_ipv4},
                    ),
                )
            )
    return address, items


def _https_item(
    report, item_key, domain, result: HttpsResult, lenient: bool = False
):
    value = {
        "status": result.status,
        "verified": result.verified,
        "not_after": result.not_after,
        "days_left": result.days_left,
    }
    if result.verified is False:
        report.add(
            "external",
            item_key,
            value,
            WARN if lenient else BLOCK,
            Message(
                "The certificate of {domain} is not valid: {reason}",
                {"domain": domain, "reason": result.error or "?"},
            ),
        )
        return None
    if result.status is None:
        report.add(
            "external",
            item_key,
            value,
            BLOCK,
            Message(
                "{domain} does not answer on HTTPS: {reason}",
                {"domain": domain, "reason": result.error or "?"},
            ),
        )
        return None
    return value


def local_ssh_port(facts) -> Optional[int]:
    """Le port SSH à éprouver de l'extérieur sur une cible LOCALE, où
    aucune connexion SSH ne le donne : 22, sauf quand `ss` a lu les
    écoutes de l'hôte et que 22 n'y est pas (pas de sshd, ou un autre
    port qu'une écoute seule ne désigne pas) ; None alors, et SSH n'est
    pas vérifié. Écoutes inconnues : 22."""
    commands = getattr(facts, "commands", None) or {}
    listening = list(getattr(facts, "listening", None) or [])
    if not commands.get("ss") or not listening:
        return 22
    return 22 if 22 in listening else None


def check_external(
    address: Optional[str],
    *,
    domains: List[str] = (),
    odoo_ports: List[int] = (),
    ssh_port: Optional[int] = 22,
    from_target: bool = False,
    address_items: List[ProbeItem] = (),
    public_ipv6: Optional[str] = None,
    proxied: Iterable[str] = (),
    https=https_get,
    tcp=tcp_check,
    now=None,
    progress=None,
) -> ProbeReport:
    """L'accès à la cible vu de cette machine : HTTPS des domaines, port
    80, ports Odoo (attendus fermés) et SSH (attendu ouvert).

    Une seule connexion par port, sans nouvel essai. `address` None :
    SSH, 80 et Odoo restent inconnus, HTTPS passe par le DNS. `ssh_port`
    None : aucun sshd connu sur la cible (`local_ssh_port`), SSH reste
    inconnu au lieu d'un refus bloquant.
    """

    def step(key, **params):
        if progress is not None:
            progress(Message(key, params))

    report = ProbeReport(target="external")
    for item in address_items or ():
        report._put(item)
    if not address_items:
        report.add(
            "external",
            "external.address",
            address,
            OK if address else UNKNOWN,
            None if address else Message("No public address to check"),
        )
    if from_target:
        report.add(
            "external",
            "external.from_target",
            True,
            WARN,
            Message(
                "Checked from the target itself: a cloud firewall or NAT"
                " may answer differently from outside"
            ),
        )
    proxied = set(split_domains(list(proxied or [])))
    concrete = [
        d for d in split_domains(list(domains or [])) if not is_wildcard(d)
    ]
    if not concrete:
        report.add(
            "external",
            "external.https",
            None,
            UNKNOWN,
            Message("No concrete domain to check"),
        )
    for domain in concrete:
        step("Checking HTTPS of {domain}…", domain=domain)
        key = "external.https." + domain
        if address:
            result = https(domain, connect_to=address, now=now)
        else:
            result = https(domain, now=now)
        value = _https_item(
            report, key, domain, result, lenient=domain in proxied
        )
        if value is not None:
            _https_status(report, key, domain, result, value)
        if domain in proxied:
            edge = https(domain, now=now)
            edge_key = "external.edge." + domain
            value = _https_item(report, edge_key, domain, edge)
            if value is None:
                continue
            if edge.status in CF_ORIGIN_ERRORS:
                report.add(
                    "external",
                    edge_key,
                    value,
                    BLOCK,
                    Message(
                        "Cloudflare cannot reach the origin of {domain}:"
                        " HTTP {status}",
                        {"domain": domain, "status": edge.status},
                    ),
                )
            elif edge.status >= 500:
                report.add(
                    "external",
                    edge_key,
                    value,
                    WARN,
                    Message(
                        "{domain} answers HTTP {status}",
                        {"domain": domain, "status": edge.status},
                    ),
                )
            else:
                report.add(
                    "external",
                    edge_key,
                    value,
                    OK,
                    Message(
                        "{domain} answers through Cloudflare",
                        {"domain": domain},
                    ),
                )

    no_address = Message("No public address to check")
    if not address:
        report.add("external", "external.web.80", None, UNKNOWN, no_address)
        for port in odoo_ports or ():
            report.add(
                "external",
                "external.odoo.%d" % port,
                None,
                UNKNOWN,
                no_address,
            )
        report.add("external", "external.ssh", None, UNKNOWN, no_address)
    else:
        step("Checking the ports of {address}…", address=address)
        state = tcp(address, 80)
        if state == "open":
            report.add("external", "external.web.80", state, OK)
        else:
            report.add(
                "external",
                "external.web.80",
                state,
                WARN,
                Message(
                    "Port 80 does not answer on {address}",
                    {"address": address},
                ),
            )
        for port in odoo_ports or ():
            _odoo_item(report, "external.odoo.%d" % port, address, port, tcp)
        if ssh_port:
            _ssh_item(report, address, ssh_port, tcp)
        else:
            report.add(
                "external",
                "external.ssh",
                None,
                UNKNOWN,
                Message(
                    "No SSH server listens on port 22 of the target: SSH"
                    " is not checked"
                ),
            )
    if public_ipv6:
        for port in odoo_ports or ():
            _odoo_item(
                report, "external.odoo6.%d" % port, public_ipv6, port, tcp
            )
    return report


def _https_status(report, item_key, domain, result: HttpsResult, value):
    if result.status >= 500:
        report.add(
            "external",
            item_key,
            value,
            WARN,
            Message(
                "{domain} answers HTTP {status}",
                {"domain": domain, "status": result.status},
            ),
        )
    elif result.days_left is not None and result.days_left < CERT_WARN_DAYS:
        report.add(
            "external",
            item_key,
            value,
            WARN,
            Message(
                "The certificate of {domain} expires in {days} days",
                {"domain": domain, "days": result.days_left},
            ),
        )
    else:
        report.add("external", item_key, value, OK)


def _odoo_item(report, item_key, address, port, tcp) -> None:
    state = tcp(address, port)
    if state in ("closed", "rejected", "filtered"):
        report.add("external", item_key, state, OK)
    elif state == "open":
        report.add(
            "external",
            item_key,
            state,
            BLOCK,
            Message(
                "Odoo port {port} answers from outside on {address}",
                {"port": port, "address": address},
            ),
        )
    else:
        report.add("external", item_key, state, UNKNOWN)


def _ssh_item(report, address, port, tcp) -> None:
    state = tcp(address, port, banner=True)
    params = {"port": port, "address": address}
    if state == "open":
        report.add("external", "external.ssh", state, OK)
    elif state == "not-ssh":
        report.add(
            "external",
            "external.ssh",
            state,
            WARN,
            Message(
                "Port {port} answers on {address} but not with an SSH banner",
                params,
            ),
        )
    elif state == "filtered":
        report.add(
            "external",
            "external.ssh",
            state,
            BLOCK,
            Message(
                "SSH port {port} does not answer on {address}: a cloud"
                " security group or a firewall drops it",
                params,
            ),
        )
    elif state in ("closed", "rejected"):
        report.add(
            "external",
            "external.ssh",
            state,
            BLOCK,
            Message(
                "SSH port {port} refuses connections on {address}", params
            ),
        )
    else:
        report.add("external", "external.ssh", state, UNKNOWN)


# --------------------------------------------------------------------------- #
# Liste de contrôle
# --------------------------------------------------------------------------- #
ASSESS_KEYS = (
    "workspace",
    "mode",
    "odoo_version",
    "image",
    "build_local",
    "git_url",
    "git_branch",
    "install",
    "http",
    "longpolling",
    "xmlrpcs",
    "nginx",
    "domains",
    "list_db",
    "admin_passwd_set",
    "ssl_mode",
    "cert_email",
    "cert_path",
    "key_path",
    "cf_source",
    "cf_ini",
    "cf_kdbx",
    "cf_env",
    "cf_token_set",
    "dns_record",
    "dns_ipv4",
    "dns_ipv6",
    "fw",
    "fw_backend",
    "fw_ssh_restrict",
    "fw_ssh_allow",
    "f2b",
    "install_nginx",
    "install_os",
    "tuning_error",
    "tuning_notes",
)
# Les valeurs ne portent jamais de mot de passe : admin_passwd_set est un
# booléen. tuning_error : Optional[Message] ; tuning_notes : List[Message].
# install_nginx absent vaut vrai, install_os absent vaut faux, fw_backend
# vide vaut « auto ».
_BOOL_KEYS = (
    "build_local",
    "install_os",
    "nginx",
    "list_db",
    "admin_passwd_set",
    "cf_token_set",
    "dns_record",
    "fw",
    "fw_ssh_restrict",
    "f2b",
)
_TEXT_KEYS = (
    "mode",
    "odoo_version",
    "image",
    "git_url",
    "git_branch",
    "ssl_mode",
    "cert_email",
    "cert_path",
    "key_path",
    "cf_source",
    "cf_ini",
    "cf_kdbx",
    "cf_env",
    "dns_ipv4",
    "dns_ipv6",
    "fw_backend",
)


def cf_token_source(values: Dict[str, object]) -> str:
    """La chaîne « source:détail » du jeton Cloudflare des réponses :
    « env:<variable> », « kdbx:<entrée> » ou « ini:<chemin> ». C'est
    l'entrée que dns.token garde pour juger un rapport périmé."""
    defaults = certificate.CloudflareCredential()
    source = str(values.get("cf_source") or "ini").strip() or "ini"
    if source == "env":
        detail = str(values.get("cf_env") or "").strip() or defaults.env_var
    elif source == "kdbx":
        detail = str(values.get("cf_kdbx") or "").strip()
        detail = detail or defaults.kdbx_entry
    else:
        detail = str(values.get("cf_ini") or "").strip() or defaults.ini_path
    return "%s:%s" % (source, detail)


def values_from_config(cfg: "plan.DeployConfig") -> Dict[str, object]:
    """Le dict ASSESS_KEYS d'une DeployConfig (CLI --config)."""
    ports = cfg.ports
    if not isinstance(ports, Ports):
        ports = Ports.from_dict(ports)
    cred = cfg.cloudflare or certificate.CloudflareCredential()
    fw = cfg.firewall
    tun = cfg.tuning
    return {
        "workspace": cfg.workspace,
        "mode": cfg.mode,
        "odoo_version": cfg.odoo_version,
        "image": cfg.image,
        "build_local": bool(cfg.build_local),
        "git_url": cfg.git_url,
        "git_branch": cfg.git_branch or "",
        "install": bool(cfg.install),
        "http": ports.http,
        "longpolling": ports.longpolling,
        "xmlrpcs": ports.xmlrpcs,
        "nginx": bool(cfg.nginx),
        "domains": list(cfg.domains or []),
        "list_db": bool(cfg.database_list()),
        "admin_passwd_set": bool(cfg.admin_passwd),
        "ssl_mode": cfg.ssl_mode,
        "cert_email": cfg.cert_email or "",
        "cert_path": cfg.cert_path or "",
        "key_path": cfg.key_path or "",
        "cf_source": cred.source,
        "cf_ini": cred.ini_path,
        "cf_kdbx": cred.kdbx_entry,
        "cf_env": cred.env_var,
        "cf_token_set": cfg.cloudflare_token is not None,
        "dns_record": bool(cfg.dns_record),
        "dns_ipv4": cfg.dns_ipv4 or "",
        "dns_ipv6": cfg.dns_ipv6 or "",
        "fw": fw is not None,
        "fw_backend": fw.backend if fw is not None else "auto",
        "fw_ssh_restrict": bool(fw is not None and fw.ssh_allow),
        "fw_ssh_allow": list(fw.ssh_allow) if fw is not None else [],
        "f2b": cfg.fail2ban is not None,
        "install_nginx": bool(cfg.install_nginx),
        "install_os": bool(cfg.install_os),
        "tuning_error": None,
        "tuning_notes": list(tun.notes) if tun is not None else [],
    }


def _port_value(raw):
    """int, None (vide), ou la valeur brute illisible (refusée plus loin)."""
    if raw is None:
        return None
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int):
        return raw
    text = str(raw).strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    return raw


def _split_list(raw) -> List[str]:
    if raw is None:
        return []
    parts = raw if isinstance(raw, (list, tuple)) else [raw]
    out: List[str] = []
    for part in parts:
        for item in re.split(r"[,\s]+", str(part or "")):
            item = item.strip()
            if item and item not in out:
                out.append(item)
    return out


def _normalize(values, facts, report) -> Dict[str, object]:
    """Les réponses normalisées UNE fois, avant toute règle : ports en
    int, domaines et réseaux en listes, workspace développé, booléens."""
    v = dict(values or {})
    for role in ("http", "longpolling", "xmlrpcs"):
        v[role] = _port_value(v.get(role))
    v["domains"] = split_domains(v.get("domains"))
    v["fw_ssh_allow"] = _split_list(v.get("fw_ssh_allow"))
    home = getattr(facts, "home", "") if facts is not None else ""
    if not home and report is not None:
        home = report.value("host.home") or ""
    v["home"] = home or ""
    v["workspace"] = _expand(str(v.get("workspace") or ""), home)
    for name in _BOOL_KEYS:
        v[name] = bool(v.get(name))
    v["install"] = bool(v.get("install", True))
    v["install_nginx"] = bool(v.get("install_nginx", True))
    for name in _TEXT_KEYS:
        value = v.get(name)
        v[name] = "" if value is None else str(value).strip()
    v["fw_backend"] = v["fw_backend"] or "auto"
    notes = v.get("tuning_notes") or []
    v["tuning_notes"] = list(notes) if isinstance(notes, (list, tuple)) else []
    return v


def _norm_path(path: Optional[str]) -> str:
    return posixpath.normpath(path) if path else ""


def _record_at(records, path: str):
    target = _norm_path(path)
    for record in records or []:
        if target and _norm_path(record.path) == target:
            return record
    return None


def _glob_match(path: str, pattern: str) -> bool:
    """Le motif shell `pattern` couvre-t-il `path` ? Composante par
    composante : « * » ne traverse pas « / », comme dans le shell."""
    parts = _norm_path(path).split("/")
    wanted = _norm_path(pattern).split("/")
    if len(parts) != len(wanted):
        return False
    return all(fnmatch.fnmatchcase(p, w) for p, w in zip(parts, wanted))


def _as_message(value) -> Optional[Message]:
    if value is None:
        return None
    if isinstance(value, Message):
        return value
    if isinstance(value, DeployLocalError):
        return Message(value.key, value.params)
    if isinstance(value, dict) and "key" in value:
        return Message.from_dict(value)
    return Message("Cannot check the answers: {error}", {"error": str(value)})


class _Rules:
    """Le contexte partagé des règles d'`assess`."""

    def __init__(self, v, report, records, facts, tags, record, roots):
        self.v = v
        self.report = report
        self.all_records = list(records or [])
        self.records = [
            r for r in self.all_records if getattr(r, "managed", True)
        ]
        self.facts = facts
        self.tags = tags
        self.record = record
        self.roots = roots
        arch = getattr(facts, "arch", None) if facts is not None else None
        if not arch and report is not None:
            arch = report.value("host.arch")
        self.arch = arch
        self.checklist = Checklist([SectionState(s) for s in SECTIONS])

    def item(self, item_key) -> Optional[ProbeItem]:
        if self.report is None:
            return None
        return self.report.get(item_key)

    def section(self, name) -> SectionState:
        return self.checklist.get(name)

    def stale(self, section: SectionState, what: str) -> None:
        section.warn(
            Message(
                "Changed since the probes ({what}): re-run probes",
                {"what": what},
            )
        )

    def cannot_install(self) -> bool:
        """Aucun gestionnaire de paquets connu sur la cible ? Faux sans
        faits : rien ne permet alors de le dire."""
        return (
            self.facts is not None
            and firewall.package_manager(self.facts) is None
        )

    def tool_warning(self, tool) -> Optional[Message]:
        """Le message de l'item host.tool.<tool> quand il manque."""
        item = self.item("host.tool." + tool)
        if item is not None and item.status == WARN:
            return item.message
        return None


def _rule_target(r: _Rules) -> None:
    s = r.section("target")
    ws = r.v["workspace"]
    if not ws:
        s.miss(Message("Workspace directory missing"))
        return
    if not ws.startswith("~"):
        try:
            check_workspace_path(ws)
        except DeployLocalError as err:
            s.block(Message(err.key, err.params))
    disk = r.item("host.disk")
    if disk is not None:
        given = (disk.value or {}).get("input") if disk.value else None
        if _norm_path(_expand(given, r.v["home"])) != _norm_path(ws):
            r.stale(s, "workspace")
        elif disk.status == BLOCK and disk.message:
            s.block(disk.message)
        elif disk.status == WARN and disk.message:
            s.warn(disk.message)
    ram = r.item("host.ram_mb")
    if ram is not None and ram.status == WARN and ram.message:
        s.warn(ram.message)
    existing = _record_at(r.all_records, ws)
    if existing is not None and not (
        r.record is not None
        and _norm_path(r.record.path) == _norm_path(existing.path)
    ):
        s.warn(
            Message(
                "{path} is already a workspace: the plan reconfigures it",
                {"path": ws},
            )
        )
    if r.roots:
        patterns = []
        for root in r.roots:
            root = str(root or "").strip()
            if root.startswith("~") and not r.v["home"]:
                patterns = None
                break
            patterns.append(_expand(root, r.v["home"]))
        if patterns is not None and not any(
            _glob_match(ws, p) or _glob_match(posixpath.dirname(ws), p)
            for p in patterns
            if p
        ):
            s.warn(
                Message(
                    "{path} is outside the searched roots: later firewall"
                    " and fail2ban runs will not see it",
                    {"path": ws},
                )
            )


def _rule_mode(r: _Rules) -> None:
    s = r.section("mode")
    v = r.v
    version = v["odoo_version"]
    if not version:
        s.miss(Message("Odoo version missing"))
    if v["mode"] == "docker":
        image = v["image"]
        if not image and not v["build_local"]:
            s.miss(Message("Docker image missing"))
        if r.tags is not None and not v["build_local"] and image:
            available = image_available(r.tags, version or None)
            if available is False:
                params = {"arch": r.arch, "version": version, "image": image}
                if is_hub_image(image):
                    s.block(
                        Message(
                            "No published Docker image for {arch} (Odoo"
                            " {version}): choose git clone or build the"
                            " image",
                            params,
                        )
                    )
                else:
                    s.warn(
                        Message(
                            "Check that the image {image} exists for {arch}",
                            params,
                        )
                    )
        if (
            not v["build_local"]
            and is_hub_image(image)
            and needs_arch_branch(r.arch)
            and image_available(r.tags, version or None) is None
        ):
            # Étiquettes illisibles ou muettes : rien ne confirme une image
            # pour une arch hors des images publiées.
            s.warn(
                Message(
                    "Cannot confirm a published Docker image for {arch}:"
                    " git clone is the safe choice",
                    {"arch": r.arch},
                )
            )
        if v["build_local"] and needs_arch_branch(r.arch):
            s.warn(
                Message(
                    "Building the image on {arch} needs base images for"
                    " that architecture",
                    {"arch": r.arch},
                )
            )
        docker = r.item("host.tool.docker")
        podman = r.item("host.tool.podman")
        if (
            docker is not None
            and podman is not None
            and docker.status == WARN
            and podman.status == WARN
        ):
            s.warn(
                Message("Neither Docker nor Podman is installed on the host")
            )
    elif v["mode"] == "git":
        for tool in ("git", "python3"):
            message = r.tool_warning(tool)
            if message is not None:
                s.warn(message)
        _rule_build_tools(r, s)
    elif v["mode"]:
        s.block(
            Message("Unknown deployment mode: {mode}", {"mode": v["mode"]})
        )
    else:
        s.miss(Message("Deployment mode missing"))


def _rule_build_tools(r: _Rules, s: SectionState) -> None:
    """Outils de compilation sondés absents (host.build), en mode git.

    Installation demandée : avec `install_os`, le plan les pose (make
    install_os), une info ; sans, un avertissement qui nomme la case de
    l'onglet Git clone. Sans installation, seule une arch sans wheel
    publié en garde un avertissement : la compilation y est certaine. La
    raison citée est l'absence de wheel sur une telle arch, la
    compilation elle-même ailleurs.
    """
    build = r.item("host.build")
    missing = missing_build_tools(build.value if build is not None else None)
    if not missing:
        return
    params = {"arch": r.arch, "tools": ", ".join(missing)}
    no_wheels = needs_arch_branch(r.arch)
    if not r.v["install"]:
        if no_wheels:
            s.warn(
                Message(
                    "No prebuilt wheels for {arch}: the install compiles,"
                    " and needs {tools}",
                    params,
                )
            )
        return
    if r.v["install_os"]:
        s.note(
            Message(
                "{tools} will be installed by the plan (make install_os)",
                params,
            )
        )
        return
    if no_wheels:
        s.warn(
            Message(
                "No prebuilt wheels for {arch}: the install compiles, and"
                " needs {tools}: enable Install the system build"
                " dependencies in the Git clone tab",
                params,
            )
        )
    else:
        s.warn(
            Message(
                "The install compiles, and needs {tools}: enable Install"
                " the system build dependencies in the Git clone tab",
                params,
            )
        )


def _rule_branch(r: _Rules) -> None:
    s = r.section("branch")
    v = r.v
    s.applicable = v["mode"] == "git"
    if not s.applicable:
        return
    url = v["git_url"]
    branch = v["git_branch"]
    shown = mask_url(url)
    if not url:
        s.miss(Message("Git repository URL missing"))
    listing = r.item("branch.list")
    names = None
    if listing is not None and url:
        listed_for = (
            (listing.message.params or {}).get("url")
            if listing.message is not None
            else None
        )
        if listed_for is not None and listed_for != shown:
            r.stale(s, "Git repository URL")
        elif listing.status != OK:
            if listing.message is not None:
                s.warn(listing.message)
        elif isinstance(listing.value, list):
            names = listing.value
    if names is not None and branch and branch not in names:
        s.block(
            Message(
                "Branch {branch} does not exist in {url}",
                {"branch": branch, "url": shown},
            )
        )
    if needs_arch_branch(r.arch):
        if branch and r.arch.lower() not in branch.lower():
            s.warn(
                Message(
                    "Branch {branch} does not mention {arch}",
                    {"branch": branch, "arch": r.arch},
                )
            )
        elif not branch:
            s.warn(
                Message(
                    "The default branch does not mention {arch}",
                    {"arch": r.arch},
                )
            )
    versions = r.item("versions.branch")
    if versions is not None and branch and isinstance(versions.value, dict):
        if versions.value.get("branch") != branch:
            r.stale(s, "branch")
        else:
            offered = versions.value.get("odoo")
            version = v["odoo_version"]
            if offered and version and version not in offered:
                s.warn(
                    Message(
                        "Branch {branch} does not offer Odoo {version}",
                        {"branch": branch, "version": version},
                    )
                )
    if (
        url.startswith("git@")
        and r.report is not None
        and r.report.target != "local"
    ):
        s.warn(
            Message(
                "The branch list was read from this machine: the host"
                " needs its own access to {url}",
                {"url": shown},
            )
        )
    existing = r.record
    if existing is None or _norm_path(existing.path) != _norm_path(
        v["workspace"]
    ):
        existing = _record_at(r.all_records, v["workspace"]) or r.record
    current = getattr(existing, "git_branch", None) if existing else None
    if (
        existing is not None
        and getattr(existing, "mode", None) == "git"
        and current
        and branch
        and current != branch
    ):
        params = {
            "path": existing.path,
            "current": current,
            "branch": branch,
        }
        s.warn(
            Message(
                "{path} is on {current}: the plan switches it to {branch}",
                params,
            )
        )
        if not v["install"]:
            s.block(
                Message(
                    "Switching the branch of {path} needs the install step",
                    params,
                )
            )


def _rule_ports(r: _Rules) -> None:
    s = r.section("ports")
    v = r.v
    if v["http"] is None:
        s.miss(Message("HTTP port missing"))
    if v["longpolling"] is None:
        s.miss(Message("Longpolling port missing"))
    valid = True
    for role in ("http", "longpolling", "xmlrpcs"):
        port = v[role]
        if port is None:
            continue
        if isinstance(port, bool) or not is_valid_port(port):
            s.block(
                Message(
                    "Invalid port for {role}: {port}",
                    {"role": role, "port": port},
                )
            )
            valid = False
    if not valid or v["http"] is None or v["longpolling"] is None:
        return
    ports = Ports(
        http=int(v["http"]),
        longpolling=int(v["longpolling"]),
        xmlrpcs=None if v["xmlrpcs"] is None else int(v["xmlrpcs"]),
    )
    try:
        ports.validate()
    except DeployLocalError as err:
        s.block(Message(err.key, err.params))
        return
    ws = v["workspace"]
    others = wsmod.collect_ports(r.records, exclude=ws or None)
    own_record = r.record
    if own_record is None or _norm_path(own_record.path) != _norm_path(ws):
        own_record = _record_at(r.all_records, ws)
    own = plan._own_ports(own_record) if own_record is not None else None
    listening = None
    host_ports = r.item("host.ports")
    if host_ports is not None and isinstance(host_ports.value, list):
        listening = host_ports.value
    elif r.facts is not None:
        listening = list(getattr(r.facts, "listening", None) or [])
    view = HostFacts(listening=list(listening or []))
    for message in plan.check_ports(ports, view, others, own):
        s.block(message)


def _rule_workers(r: _Rules) -> None:
    s = r.section("workers")
    error = _as_message(r.v.get("tuning_error"))
    if error is not None:
        s.block(error)
    for note in r.v["tuning_notes"]:
        message = _as_message(note)
        if message is not None:
            s.warn(message)


def _rule_web(r: _Rules) -> None:
    s = r.section("web")
    v = r.v
    if v["nginx"]:
        if not v["domains"]:
            s.miss(Message("Domain missing"))
        for domain in v["domains"]:
            if not is_valid_domain(domain):
                s.block(
                    Message("Invalid domain: {domain}", {"domain": domain})
                )
        _rule_nginx_install(r, s)
    if v["list_db"] and not v["admin_passwd_set"]:
        s.warn(
            Message("The database manager is open without a master password")
        )


def _rule_nginx_install(r: _Rules, s: SectionState) -> None:
    """nginx absent (sonde ou faits) : le plan l'installe, ou l'utilisateur
    l'a refusé, ou rien ne peut l'installer."""
    if r.tool_warning("nginx") is None and not certificate.nginx_missing(
        r.facts
    ):
        return
    if not r.v["install_nginx"]:
        s.warn(
            Message(
                "nginx is not installed on the host: enable Install nginx"
                " in the Web tab"
            )
        )
    elif r.cannot_install():
        s.block(
            Message(
                "{tool} is missing and no known package manager can install"
                " it: install it on the host, then re-run probes",
                {"tool": "nginx"},
            )
        )
    else:
        s.note(Message("nginx will be installed by the plan"))


def _rule_certbot_install(r: _Rules, s: SectionState, mode: str) -> None:
    """certbot ou le greffon du mode manquants : le plan les installe, ou
    rien ne peut les installer. Sans faits, l'item de la sonde du greffon
    Cloudflare reste un avertissement."""
    plugin = certificate.SSL_PLUGINS.get(mode)
    if plugin is None:
        return
    if r.facts is None:
        if (
            mode == "certbot_dns"
            and r.tool_warning("certbot_dns_cloudflare") is not None
        ):
            s.warn(
                Message(
                    "The certbot dns-cloudflare plugin is not installed on"
                    " the host"
                )
            )
        return
    missing = certificate.certbot_missing(r.facts, (plugin,))
    if not missing:
        return
    try:
        argvs, _packages = certificate.certbot_install(r.facts, (plugin,))
    except DeployLocalError:
        s.block(
            Message(
                "{tool} is missing and no known package manager can install"
                " it: install it on the host, then re-run probes",
                {
                    "tool": " ".join(
                        p if p == "certbot" else "certbot-" + p
                        for p in missing
                    )
                },
            )
        )
        return
    if not argvs:
        return
    if "certbot" in missing:
        s.note(
            Message(
                "certbot and its {plugin} plugin will be installed by the"
                " plan",
                {"plugin": plugin},
            )
        )
    else:
        s.note(
            Message(
                "The certbot {plugin} plugin will be installed by the plan",
                {"plugin": plugin},
            )
        )


def _rule_ssl_dns(r: _Rules) -> None:
    s = r.section("ssl_dns")
    v = r.v
    s.applicable = v["nginx"]
    if not s.applicable:
        return
    mode = v["ssl_mode"] or "none"
    if mode in nginx_vhost.CERTBOT_MODES:
        if not v["cert_email"]:
            s.miss(Message("Certbot e-mail missing"))
        else:
            try:
                check_email(v["cert_email"])
            except DeployLocalError as err:
                s.block(Message(err.key, err.params))
    if mode == "existing":
        if not v["cert_path"]:
            s.miss(Message("Certificate path missing"))
        if not v["key_path"]:
            s.miss(Message("Key path missing"))
    if mode in nginx_vhost.CERTBOT_MODES and r.facts is not None:
        for message in certificate.certbot_warnings(r.facts, mode):
            s.warn(message)
    _rule_certbot_install(r, s, mode)
    names = [d for d in v["domains"] if is_valid_domain(d)]
    if mode == "certbot_dns" or v["dns_record"]:
        _rule_cloudflare(r, s, names)
    if v["dns_record"]:
        _rule_dns_record(r, s)
    else:
        for name in names:
            record = r.item("dns.record." + name)
            if record is not None and record.status == WARN and record.message:
                s.warn(record.message)


def _rule_cloudflare(r: _Rules, s: SectionState, names) -> None:
    v = r.v
    source = v["cf_source"] or "ini"
    token = r.item("dns.token")
    if source in ("env", "kdbx") and token is not None:
        given = (token.value or {}).get("input") if token.value else None
        if given != cf_token_source(v):
            r.stale(s, "token source")
            token = None
    if source in ("env", "kdbx") and token is not None:
        found = (token.value or {}).get("found")
        entry = r.item("keepass.entry")
        if token.status == BLOCK and token.message:
            s.block(token.message)
        elif not found:
            if (
                source == "kdbx"
                and entry is not None
                and entry.status == UNKNOWN
            ):
                s.warn(
                    Message(
                        "The KeePass vault is locked: the token will be"
                        " asked in the terminal"
                    )
                )
            elif token.message is not None:
                s.miss(token.message)
        elif token.status == UNKNOWN and token.message:
            s.warn(token.message)
    if source == "ini":
        ini = r.item("dns.ini")
        if ini is not None:
            path = (ini.value or {}).get("path") if ini.value else None
            if path != v["cf_ini"]:
                r.stale(s, "Cloudflare .ini")
            elif v["cf_token_set"]:
                s.note(
                    Message(
                        "The plan writes {path} (root, 600) with the typed"
                        " token",
                        {"path": v["cf_ini"]},
                    )
                )
            elif ini.status == WARN and ini.message:
                s.miss(ini.message)
    for name in names:
        zone = r.item("dns.zone." + name)
        if zone is not None and zone.status == BLOCK and zone.message:
            s.block(zone.message)
    if (
        token is not None
        and token.status == OK
        and (token.value or {}).get("found")
    ):
        for name in names:
            if (
                r.item("dns.record." + name) is None
                and r.item("dns.zone." + name) is None
            ):
                r.stale(s, "domains")
                break


def _rule_dns_record(r: _Rules, s: SectionState) -> None:
    v = r.v
    ipv4 = v["dns_ipv4"]
    public = r.report.value("dns.public_ipv4") if r.report else None
    if not ipv4:
        if r.report is not None and not public:
            s.miss(Message("IPv4 address of the DNS record missing"))
    else:
        try:
            ipv4 = check_ip(ipv4, 4)
        except DeployLocalError as err:
            s.block(Message(err.key, err.params))
            ipv4 = None
        if ipv4 and public and ipv4 != public:
            s.warn(
                Message(
                    "The DNS record points to {address}, the host's public"
                    " address is {public}",
                    {"address": ipv4, "public": public},
                )
            )
    detects = not v["dns_ipv4"] or v["dns_ipv6"] == "auto"
    commands = getattr(r.facts, "commands", None) or {}
    if detects and r.facts is not None and commands.get("curl") is False:
        s.warn(
            Message(
                "curl is not installed on the host: the DNS record step"
                " needs it"
            )
        )


def _rule_firewall(r: _Rules, s: SectionState) -> None:
    """Pare-feu inactif ou absent : ce que le plan installe et active
    quand la case est cochée, sinon l'avertissement et où l'activer.

    L'outil est celui forcé dans les réponses, sinon celui que
    `detect_backend` a retenu à la sonde (le gestionnaire de paquets le
    choisit sur un hôte qui n'en a aucun) ; « installé » se lit dans les
    outils présents de l'item.
    """
    item = r.item("security.firewall")
    if item is None:
        return
    if not r.v["fw"]:
        if item.status == WARN:
            s.warn(
                Message(
                    "No active firewall on the host: enable it in the"
                    " Security tab"
                )
            )
        return
    value = item.value if isinstance(item.value, dict) else {}
    if not value:
        return
    tools = list(value.get("tools") or [])
    forced = r.v["fw_backend"]
    backend = forced if forced in firewall.BACKENDS else value.get("backend")
    if backend is None:
        if not tools and r.cannot_install():
            s.block(
                Message(
                    "No firewall tool on the host and none can be"
                    " installed: install ufw, firewalld or nftables"
                )
            )
        return
    if backend not in tools:
        s.note(
            Message(
                "{backend} will be installed and enabled by the plan",
                {"backend": backend},
            )
        )
    elif item.status == WARN:
        s.note(
            Message(
                "{backend} will be enabled by the plan", {"backend": backend}
            )
        )


def _rule_fail2ban(r: _Rules, s: SectionState) -> None:
    """fail2ban arrêté ou absent : même logique que `_rule_firewall`."""
    item = r.item("security.fail2ban")
    if item is None:
        return
    if not r.v["f2b"]:
        if item.status == WARN:
            s.warn(
                Message(
                    "fail2ban is not running on the host: enable it in the"
                    " Security tab"
                )
            )
        return
    value = item.value if isinstance(item.value, dict) else {}
    if not value:
        return
    if not value.get("installed"):
        if r.cannot_install():
            s.block(
                Message(
                    "{tool} is missing and no known package manager can"
                    " install it: install it on the host, then re-run"
                    " probes",
                    {"tool": "fail2ban"},
                )
            )
        else:
            s.note(
                Message("fail2ban will be installed and enabled by the plan")
            )
    elif value.get("running") is False:
        s.note(Message("fail2ban will be enabled by the plan"))


def _rule_security(r: _Rules) -> None:
    s = r.section("security")
    v = r.v
    if v["fw"] and v["fw_ssh_restrict"]:
        if not v["fw_ssh_allow"]:
            s.miss(Message("Networks allowed to reach SSH missing"))
        for value in v["fw_ssh_allow"]:
            try:
                firewall.check_cidr(value)
            except DeployLocalError as err:
                s.block(Message(err.key, err.params))
    _rule_firewall(r, s)
    _rule_fail2ban(r, s)
    checks = (
        ("security.sshd", True),
        ("security.selinux", v["nginx"]),
        ("security.updates", True),
    )
    for item_key, wanted in checks:
        item = r.item(item_key)
        if wanted and item is not None and item.status == WARN:
            if item.message is not None:
                s.warn(item.message)


def _rule_plan(r: _Rules) -> None:
    s = r.section("plan")
    others = [x for x in r.checklist.sections if x.section != "plan"]
    if any(x.state == BLOCK for x in others):
        s.block(Message("Fix the blocking items first"))
    elif r.checklist.missing_count():
        s.miss(
            Message(
                "{count} answer(s) missing",
                {"count": r.checklist.missing_count()},
            )
        )


_RULES = (
    _rule_target,
    _rule_mode,
    _rule_branch,
    _rule_ports,
    _rule_workers,
    _rule_web,
    _rule_ssl_dns,
    _rule_security,
)


def assess(
    values: Dict[str, object],
    report: Optional[ProbeReport],
    records=(),
    *,
    facts: Optional[HostFacts] = None,
    tags=None,
    record=None,
    roots: Optional[List[str]] = None,
) -> Checklist:
    """La liste de contrôle des réponses `values` (clés ASSESS_KEYS).

    Pure, sans entrée-sortie, et ne lève jamais : une valeur illisible
    devient un bloquant de sa section, une règle qui lèverait bloque la
    section « plan ». `report` None saute les règles tirées des sondes ;
    `record` est le workspace reconfiguré (ses ports ne sont pas des
    conflits) ; `roots` les motifs de découverte.
    """
    try:
        v = _normalize(values, facts, report)
    except Exception as err:  # noqa: BLE001 — assess ne lève jamais
        checklist = Checklist([SectionState(s) for s in SECTIONS])
        checklist.get("plan").block(
            Message("Cannot check the answers: {error}", {"error": str(err)})
        )
        return checklist
    rules = _Rules(v, report, records, facts, tags, record, roots)
    for rule in _RULES:
        try:
            rule(rules)
        except Exception as err:  # noqa: BLE001 — assess ne lève jamais
            rules.section("plan").block(
                Message(
                    "Cannot check the answers: {error}", {"error": str(err)}
                )
            )
    _rule_plan(rules)
    return rules.checklist
