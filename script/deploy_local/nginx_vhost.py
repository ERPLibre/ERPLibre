#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Vhost nginx d'un workspace : rendu, chemins, et relecture des vhosts.

`render_vhost` rend le texte complet d'un vhost à partir d'un `VhostSpec` ;
rien n'est écrit ici, le plan s'en charge. Chaque nom que nginx partage
entre tous les fichiers du niveau http — upstreams, variable de `map` — porte
le préfixe `erplibre_dl_` suivi du nom de base du vhost : plusieurs
workspaces cohabitent ainsi entre eux et avec les vhosts des anciens
gabarits de script/nginx/, qui nomment leurs upstreams `erplibre_<nom>`.

Le vhost TLS sert le port 443 ; le serveur du port 80 répond aux défis ACME
et redirige tout le reste par un `return 301` placé dans `location /`, et
non au niveau du serveur : un `return` de niveau serveur s'exécute avant le
choix de la location, et l'authentificateur nginx de certbot ne pourrait
plus y glisser la location exacte de son défi au renouvellement.

`parse_vhost` relit n'importe quel fichier de vhost, généré ici ou écrit à
la main, pour que la découverte associe un vhost aux ports d'un workspace.

Compatible Python 3.8, bibliothèque standard seulement.
"""

from __future__ import annotations

import ipaddress
import re
import string
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .common import (
    HostFacts,
    Message,
    ValidationError,
    base_domain,
    check_abs_path,
    check_ip,
    check_size,
    is_valid_domain,
    is_valid_port,
    is_wildcard,
    odoo_major,
    slug,
)

SSL_MODES = (
    "none",
    "certbot_nginx",
    "certbot_dns",
    "existing",
    "selfsigned",
    "internal_ca",
)
CERTBOT_MODES = ("certbot_nginx", "certbot_dns")

# Préfixe des upstreams, de la variable de map et des fichiers de vhost.
PREFIX = "erplibre_dl_"

# Racine servie sous /.well-known/acme-challenge/ par le serveur du port 80.
# certbot_nginx n'en a pas besoin (son authentificateur ajoute sa propre
# location) ; elle reste pour qui émet par webroot sans toucher au vhost.
ACME_ROOT = "/var/www/erplibre-acme"

# Les chemins de certificat ; certificate.py les reprend sous les mêmes noms.
LE_LIVE = "/etc/letsencrypt/live"
SSL_DIR = "/etc/ssl/erplibre"

# La ligne d'en-tête d'un vhost généré, suivie du nom de base. La relecture
# s'en sert pour distinguer un vhost géré d'un vhost écrit à la main.
HEADER = "# Généré par ERPLibre deploy_local — "

# proxy_cookie_flags n'existe qu'à partir de cette version de nginx.
COOKIE_FLAGS_VERSION = (1, 19, 8)

NGINX_DIR = "/etc/nginx"

_BASE_RE = re.compile(r"^[a-z0-9_]+$")
_HEADER_RE = re.compile(
    r"^# Généré par ERPLibre deploy_local — (\S+)\s*$", re.M
)


# --------------------------------------------------------------------------- #
# Spécification d'un vhost
# --------------------------------------------------------------------------- #
@dataclass
class VhostSpec:
    """Ce que le rendu d'un vhost demande.

    `http_port` et `longpolling_port` sont les ports HÔTE du workspace. Un
    Odoo sans workers (mode threadé) sert /websocket et /longpolling sur son
    port HTTP : le plan passe alors `longpolling_port = http_port`. Quand le
    nombre de workers n'est pas connu, `chat_backup_port` (le port HTTP)
    devient le serveur de secours de l'amont temps réel : nginx s'y replie
    dès que le port longpolling refuse la connexion, ce qui est le cas d'un
    Odoo threadé.
    """

    domains: List[str]
    http_port: int = 8069
    longpolling_port: int = 8072
    odoo_version: str = "18.0"
    ssl_mode: str = "none"
    cert_path: Optional[str] = None
    key_path: Optional[str] = None
    upstream_host: str = "127.0.0.1"
    name: Optional[str] = None
    client_max_body_size: str = "0"
    hsts: Optional[bool] = None
    nginx_version: Optional[str] = None
    ipv6: bool = True
    chat_backup_port: Optional[int] = None

    def validate(self) -> "VhostSpec":
        """Normalise et vérifie chaque champ ; rend self ou lève.

        Les domaines passent en minuscules, sans point final. Un champ
        valide ne peut plus rien injecter dans une directive nginx : les
        chemins passent `check_abs_path`, l'hôte amont `check_ip`, la
        taille `check_size`.
        """
        if not self.domains:
            raise ValidationError("At least one domain is required")
        domains = []
        for domain in self.domains:
            if not isinstance(domain, str) or not is_valid_domain(domain):
                raise ValidationError(
                    "Invalid domain: {domain}", domain=domain
                )
            domain = domain.lower().rstrip(".")
            if domain in domains:
                raise ValidationError(
                    "Domain listed twice: {domain}", domain=domain
                )
            domains.append(domain)
        self.domains = domains
        for role, port in (
            ("http", self.http_port),
            ("longpolling", self.longpolling_port),
        ):
            if not is_valid_port(port):
                raise ValidationError(
                    "Invalid port for {role}: {port}", role=role, port=port
                )
        self.http_port = int(self.http_port)
        self.longpolling_port = int(self.longpolling_port)
        if self.chat_backup_port is not None:
            if not is_valid_port(self.chat_backup_port):
                raise ValidationError(
                    "Invalid port for {role}: {port}",
                    role="http",
                    port=self.chat_backup_port,
                )
            self.chat_backup_port = int(self.chat_backup_port)
            if self.chat_backup_port == self.longpolling_port:
                self.chat_backup_port = None
        odoo_major(self.odoo_version)
        if self.ssl_mode not in SSL_MODES:
            raise ValidationError(
                "Unknown SSL mode: {mode}", mode=self.ssl_mode
            )
        if self.ssl_mode == "certbot_nginx" and any(
            is_wildcard(d) for d in self.domains
        ):
            raise ValidationError(
                "A wildcard certificate needs the DNS challenge (certbot DNS)"
            )
        if self.cert_path is not None:
            self.cert_path = check_abs_path(self.cert_path)
        if self.key_path is not None:
            self.key_path = check_abs_path(self.key_path)
        if self.ssl_mode == "existing" and not (
            self.cert_path and self.key_path
        ):
            raise ValidationError(
                "An existing certificate needs its certificate and key paths"
            )
        self.upstream_host = check_ip(self.upstream_host)
        self.client_max_body_size = check_size(str(self.client_max_body_size))
        if self.ipv6 is None:
            self.ipv6 = True
        base = self.base_name()
        if not _BASE_RE.match(base) or base == "ca":
            raise ValidationError("Invalid nginx name: {name}", name=base)
        return self

    def base_name(self) -> str:
        """`name`, ou le slug du domaine principal (« *. » retiré)."""
        return self.name if self.name else slug(self.domains[0])

    def hsts_enabled(self) -> bool:
        """HSTS par défaut pour un certificat qu'un navigateur reconnaît.

        Un certificat auto-signé ou d'autorité interne reste hors HSTS : le
        navigateur refuserait ensuite toute exception, et le site deviendrait
        inaccessible tant que l'autorité n'est pas importée.
        """
        if self.hsts is not None:
            return bool(self.hsts)
        return self.ssl_mode in CERTBOT_MODES + ("existing",)

    def to_dict(self) -> dict:
        return {
            "domains": list(self.domains),
            "http_port": self.http_port,
            "longpolling_port": self.longpolling_port,
            "odoo_version": self.odoo_version,
            "ssl_mode": self.ssl_mode,
            "cert_path": self.cert_path,
            "key_path": self.key_path,
            "upstream_host": self.upstream_host,
            "name": self.name,
            "client_max_body_size": self.client_max_body_size,
            "hsts": self.hsts,
            "nginx_version": self.nginx_version,
            "ipv6": self.ipv6,
            "chat_backup_port": self.chat_backup_port,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "VhostSpec":
        known = set(cls.__dataclass_fields__)
        kwargs = {k: v for k, v in (data or {}).items() if k in known}
        kwargs["domains"] = list(kwargs.get("domains") or [])
        if kwargs.get("ipv6", True) is None:
            kwargs["ipv6"] = True
        return cls(**kwargs)


def cert_name(domains: List[str]) -> str:
    """Le nom de lignée certbot : le domaine principal sans « *. »."""
    return base_domain(domains[0].lower().rstrip("."))


def cert_paths(spec: VhostSpec) -> Tuple[Optional[str], Optional[str]]:
    """(certificat complet, clé) que le vhost de `spec` sert."""
    mode = spec.ssl_mode
    if mode in CERTBOT_MODES:
        live = f"{LE_LIVE}/{cert_name(spec.domains)}"
        return f"{live}/fullchain.pem", f"{live}/privkey.pem"
    if mode == "selfsigned":
        directory = f"{SSL_DIR}/{spec.base_name()}"
        return f"{directory}/fullchain.pem", f"{directory}/privkey.pem"
    if mode == "internal_ca":
        directory = f"{SSL_DIR}/{spec.base_name()}"
        return f"{directory}/server.crt", f"{directory}/server.key"
    if mode == "existing":
        return spec.cert_path, spec.key_path
    return None, None


def _version(text: Optional[str]) -> Optional[Tuple[int, ...]]:
    match = re.search(r"\d+(?:\.\d+)*", text or "")
    if not match:
        return None
    return tuple(int(p) for p in match.group(0).split("."))


def supports_cookie_flags(nginx_version: Optional[str]) -> bool:
    """Vrai si `proxy_cookie_flags` existe dans cette version de nginx.

    Une version inconnue rend faux : la directive inconnue ferait échouer
    `nginx -t`, alors que son absence ne fait que laisser le cookie de
    session sans attribut `secure`.
    """
    version = _version(nginx_version)
    return version is not None and version >= COOKIE_FLAGS_VERSION


# --------------------------------------------------------------------------- #
# Rendu
# --------------------------------------------------------------------------- #
class _Template(string.Template):
    # « @ » et non « $ » : les variables nginx ($host, $http_upgrade…)
    # traversent ainsi le gabarit telles quelles.
    delimiter = "@"


_UPSTREAMS = _Template("""\
upstream @{upstream} {
    server @{http};
}
upstream @{upstream}_chat {
    server @{chat};@{chat_backup}
}

map $http_upgrade @{upgrade} {
    default upgrade;
    ''      close;
}
""")

# Le corps commun au serveur TLS et au serveur HTTP seul. Les en-têtes
# X-Forwarded-* posés au niveau du serveur valent pour chaque location qui
# n'en pose aucun ; la location du canal temps réel en pose (Upgrade,
# Connection) et doit donc les répéter tous, nginx n'héritant d'aucun
# proxy_set_header dès qu'un niveau en définit un.
_BODY = _Template("""\
    access_log /var/log/nginx/@{upstream}-access.log;
    error_log /var/log/nginx/@{upstream}-error.log;

    # En-têtes du mode proxy d'Odoo (proxy_mode = True)
    proxy_set_header X-Forwarded-Host $http_host;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_set_header X-Real-IP $remote_addr;
    add_header X-Frame-Options "SAMEORIGIN";
    add_header X-XSS-Protection "1; mode=block";
@{security}
    proxy_buffers 16 64k;
    proxy_buffer_size 128k;

    proxy_read_timeout 900s;
    proxy_connect_timeout 900s;
    proxy_send_timeout 900s;

    # Un amont qui tombe fait passer la requête au suivant, s'il y en a un
    proxy_next_upstream error timeout invalid_header http_500 http_502
    http_503;

    gzip on;
    gzip_min_length 1100;
    gzip_buffers 4 32k;
    gzip_types text/css text/less text/plain text/xml application/xml application/json application/javascript application/pdf image/jpeg image/png;
    gzip_vary on;
    client_header_buffer_size 4k;
    large_client_header_buffers 4 64k;
    client_max_body_size @{body_size};

    location / {
        proxy_pass http://@{upstream};
        proxy_redirect off;
    }

    location @{chat_path} {
        proxy_pass http://@{upstream}_chat;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection @{upgrade};
        proxy_set_header X-Forwarded-Host $http_host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header X-Real-IP $remote_addr;
    }

    # Sauvegardes de base. Au-delà de proxy_max_temp_file_size (1024m par
    # défaut), nginx cesse de lire la réponse tant que le client n'a pas
    # rattrapé ; le worker Odoo abandonne alors après 2 s de socket muet et
    # le client reçoit un zip tronqué. Ici nginx met toute la sauvegarde en
    # tampon dans son répertoire temporaire, qui doit avoir la place. La
    # directive prend k ou m, pas g.
    location /web/database/backup {
        proxy_pass http://@{upstream};
        proxy_redirect off;
        proxy_max_temp_file_size 20480m;
        proxy_read_timeout 1800s;
    }

    # Les fichiers statiques passent par le tampon et le navigateur les
    # garde dix jours.
    location ~ /[a-zA-Z0-9_-]*/static/ {
        proxy_buffering on;
        expires 864000;
        proxy_pass http://@{upstream};
    }
""")


def _host_port(host: str, port: int) -> str:
    """« hôte:port », l'adresse IPv6 entre crochets comme nginx l'exige."""
    if ipaddress.ip_address(host).version == 6:
        return f"[{host}]:{port}"
    return f"{host}:{port}"


def _listen(port: int, ipv6: bool, ssl: bool = False) -> List[str]:
    suffix = " ssl" if ssl else ""
    lines = [f"    listen {port}{suffix};"]
    if ipv6:
        lines.append(f"    listen [::]:{port}{suffix};")
    return lines


def render_vhost(spec: VhostSpec, tls: Optional[bool] = None) -> str:
    """Le texte complet du vhost de `spec`, prêt à écrire.

    `tls` None suit `spec.ssl_mode` ; le plan force False tant que le
    certificat certbot n'existe pas encore, pour que nginx démarre et que
    l'authentificateur réponde au défi HTTP-01. Avec TLS : un serveur sur 80
    (défis ACME, redirection) et un sur 443 ; sans TLS : un seul serveur sur
    80 qui sert Odoo.
    """
    spec.validate()
    if tls is None:
        tls = spec.ssl_mode != "none"
    if tls and spec.ssl_mode == "none":
        raise ValidationError("TLS needs an SSL mode other than none")
    base = spec.base_name()
    upstream = PREFIX + base
    upgrade = f"${upstream}_upgrade"
    server_name = " ".join(spec.domains)
    # Odoo 16 a remplacé le long polling par un websocket.
    if odoo_major(spec.odoo_version) >= 16:
        chat_path = "/websocket"
    else:
        chat_path = "/longpolling"

    security = []
    if tls:
        if spec.hsts_enabled():
            # includeSubDomains seulement quand un joker couvre déjà chaque
            # sous-domaine en TLS : sinon il condamnerait un sous-domaine
            # servi ailleurs en HTTP.
            value = "max-age=31536000"
            if any(is_wildcard(d) for d in spec.domains):
                value += "; includeSubDomains"
            security.append(
                f'    add_header Strict-Transport-Security "{value}" always;'
            )
        if supports_cookie_flags(spec.nginx_version):
            security.append(
                "    proxy_cookie_flags session_id samesite=lax secure;"
            )
    body = _BODY.substitute(
        upstream=upstream,
        upgrade=upgrade,
        chat_path=chat_path,
        body_size=spec.client_max_body_size,
        security="\n".join(security) + ("\n" if security else ""),
    )

    parts = [HEADER + base, ""]
    parts.append(
        _UPSTREAMS.substitute(
            upstream=upstream,
            upgrade=upgrade,
            http=_host_port(spec.upstream_host, spec.http_port),
            chat=_host_port(spec.upstream_host, spec.longpolling_port),
            chat_backup=(
                "\n    server %s backup;"
                % _host_port(spec.upstream_host, spec.chat_backup_port)
                if spec.chat_backup_port
                else ""
            ),
        )
    )
    if tls:
        cert, key = cert_paths(spec)
        parts.append("server {")
        parts.extend(_listen(80, spec.ipv6))
        parts.append(f"    server_name {server_name};")
        parts.append("")
        parts.append("    location /.well-known/acme-challenge/ {")
        parts.append(f"        root {ACME_ROOT};")
        parts.append("    }")
        parts.append("")
        parts.append("    location / {")
        parts.append("        return 301 https://$host$request_uri;")
        parts.append("    }")
        parts.append("}")
        parts.append("")
        parts.append("server {")
        parts.extend(_listen(443, spec.ipv6, ssl=True))
        parts.append(f"    server_name {server_name};")
        parts.append("")
        parts.append(f"    ssl_certificate {cert};")
        parts.append(f"    ssl_certificate_key {key};")
        parts.append("    ssl_protocols TLSv1.2 TLSv1.3;")
        parts.append("    ssl_session_cache shared:SSL_erplibre:10m;")
        parts.append("    ssl_session_timeout 1d;")
        parts.append("")
    else:
        parts.append("server {")
        parts.extend(_listen(80, spec.ipv6))
        parts.append(f"    server_name {server_name};")
        parts.append("")
    parts.append(body.rstrip("\n"))
    parts.append("}")
    return "\n".join(parts) + "\n"


def render_acme_vhost(spec: VhostSpec) -> str:
    """Le vhost d'amorçage de certbot --nginx : un serveur sur 80 qui ne
    répond qu'aux défis ACME et rend 503 partout ailleurs.

    L'authentificateur de certbot n'a besoin que d'un bloc `server` du port
    80 qui porte le server_name : il y ajoute sa propre location exacte du
    défi, qui l'emporte sur `location /`. Odoo n'est jamais servi en clair,
    même si l'émission échoue et que ce vhost reste en place.
    """
    spec.validate()
    base = spec.base_name()
    parts = [HEADER + base, "", "server {"]
    parts.extend(_listen(80, spec.ipv6))
    parts.append(f"    server_name {' '.join(spec.domains)};")
    parts.append("")
    parts.append("    location /.well-known/acme-challenge/ {")
    parts.append(f"        root {ACME_ROOT};")
    parts.append("    }")
    parts.append("")
    parts.append("    location / {")
    parts.append("        return 503;")
    parts.append("    }")
    parts.append("}")
    return "\n".join(parts) + "\n"


def vhost_paths(
    layout: Optional[str], spec: VhostSpec
) -> Tuple[str, Optional[str]]:
    """(fichier écrit, lien d'activation) selon la disposition de nginx.

    Debian sépare sites-available et sites-enabled ; un lien active le
    vhost. Ailleurs, un fichier de conf.d est actif dès qu'il existe.
    """
    filename = f"{PREFIX}{spec.base_name()}.conf"
    if layout == "debian":
        return (
            f"{NGINX_DIR}/sites-available/{filename}",
            f"{NGINX_DIR}/sites-enabled/{filename}",
        )
    return f"{NGINX_DIR}/conf.d/{filename}", None


def layout_warning(facts: HostFacts) -> Optional[Message]:
    """Un avertissement quand nginx.conf n'inclut pas le répertoire visé.

    Rien quand les inclusions sont inconnues (nginx.conf illisible ou nginx
    absent). Le vhost s'écrit dans sites-enabled pour la disposition debian
    et dans conf.d sinon ; si nginx.conf n'inclut aucun des deux, la
    clé « neither » le dit, et si seul l'autre est inclus, la clé
    « does not include » nomme celui qui manque.
    """
    includes = list(getattr(facts, "nginx_includes", None) or [])
    if not includes:
        return None
    enabled = f"{NGINX_DIR}/sites-enabled"
    confd = f"{NGINX_DIR}/conf.d"

    def included(directory: str) -> bool:
        tail = directory.rsplit("/", 1)[1]
        for inc in includes:
            inc = inc.strip().strip("\"'")
            if inc.startswith(directory + "/") or inc.startswith(tail + "/"):
                return True
        return False

    has_enabled, has_confd = included(enabled), included(confd)
    if not has_enabled and not has_confd:
        return Message(
            "nginx.conf includes neither {a} nor {b}: add the include line",
            {"a": enabled, "b": confd},
        )
    wanted = enabled if facts.nginx_layout == "debian" else confd
    if not included(wanted):
        return Message(
            "nginx.conf does not include {dir}: add the include line",
            {"dir": wanted},
        )
    return None


# --------------------------------------------------------------------------- #
# Relecture d'un vhost existant
# --------------------------------------------------------------------------- #
@dataclass
class VhostInfo:
    """Un bloc `server` relu, qui mandate vers un amont."""

    path: str
    server_names: List[str] = field(default_factory=list)
    upstream_ports: List[int] = field(default_factory=list)
    # Les ports d'un amont en boucle locale (127.0.0.0/8, ::1, localhost) ;
    # None : inconnu (index relu d'une version qui ne le portait pas).
    local_ports: Optional[List[int]] = None
    tls: bool = False
    cert_path: Optional[str] = None
    key_path: Optional[str] = None
    managed: bool = False
    base: Optional[str] = None

    def to_dict(self) -> dict:
        return {
            "path": self.path,
            "server_names": list(self.server_names),
            "upstream_ports": list(self.upstream_ports),
            "local_ports": (
                None if self.local_ports is None else list(self.local_ports)
            ),
            "tls": self.tls,
            "cert_path": self.cert_path,
            "key_path": self.key_path,
            "managed": self.managed,
            "base": self.base,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "VhostInfo":
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in (data or {}).items() if k in known})


def _tokens(text: str) -> List[str]:
    """Les jetons de `text` : mots, « { », « } », « ; ».

    Un commentaire va de « # » à la fin de la ligne hors guillemets ; une
    chaîne entre guillemets forme un seul jeton, guillemets retirés.
    """
    tokens = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i += 1
        elif c == "#":
            end = text.find("\n", i)
            i = n if end < 0 else end + 1
        elif c in "{};":
            tokens.append(c)
            i += 1
        elif c in "\"'":
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if text[j] == "\\" else 1
            tokens.append(text[i + 1 : j])
            i = j + 1
        else:
            j = i
            while j < n and not text[j].isspace() and text[j] not in "{};#":
                j += 1
            tokens.append(text[i:j])
            i = j
    return tokens


def _tree(tokens: List[str]) -> list:
    """Les directives imbriquées : [nom, args, enfants|None] par directive.

    Tolérant : une accolade fermante orpheline est ignorée, un bloc non
    refermé se termine à la fin du texte.
    """
    root: list = []
    stack = [root]
    words: List[str] = []
    for tok in tokens:
        if tok == ";":
            if words:
                stack[-1].append([words[0], words[1:], None])
            words = []
        elif tok == "{":
            node = [words[0] if words else "", words[1:], []]
            stack[-1].append(node)
            stack.append(node[2])
            words = []
        elif tok == "}":
            words = []
            if len(stack) > 1:
                stack.pop()
        else:
            words.append(tok)
    return root


def _walk(nodes: list):
    for node in nodes:
        yield node
        if node[2]:
            yield from _walk(node[2])


def _port_of(hostport: str) -> Optional[int]:
    match = re.match(r"^(?:\[[^\]]*\]|[^:/]*):(\d+)$", hostport)
    if match and is_valid_port(match.group(1)):
        return int(match.group(1))
    return None


def _local_host(hostport: str) -> bool:
    """« 127.0.0.1:8069 », « [::1]:8069 », « localhost:8069 » : un amont
    en boucle locale ; une autre adresse, un nom ou un port seul, non."""
    host = hostport.rsplit(":", 1)[0] if ":" in hostport else hostport
    host = host.strip("[]").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def parse_vhost(text: str, path: str = "") -> List[VhostInfo]:
    """Un VhostInfo par bloc `server` de `text` qui mandate quelque part.

    Les blocs `upstream` se lisent dans tout le fichier, à quelque niveau
    qu'ils soient. Un `proxy_pass http://nom` se résout par l'upstream du
    même nom ; un `proxy_pass http://127.0.0.1:8069` donne son port
    directement ; un proxy_pass par variable n'est pas résolu. Un serveur
    qui ne mandate rien (la redirection du port 80) est omis. Ne lève
    jamais.
    """
    text = text or ""
    header = _HEADER_RE.search(text)
    tree = _tree(_tokens(text))
    # nom d'upstream → [(port, en boucle locale)]
    upstreams: Dict[str, List[Tuple[int, bool]]] = {}
    for node in _walk(tree):
        if node[0] == "upstream" and node[1] and node[2] is not None:
            ports = []
            for child in node[2]:
                if child[0] == "server" and child[1]:
                    port = _port_of(child[1][0])
                    item = (port, _local_host(child[1][0]))
                    if port and item not in ports:
                        ports.append(item)
            upstreams[node[1][0]] = ports

    infos = []
    for node in _walk(tree):
        if node[0] != "server" or node[2] is None:
            continue
        names: List[str] = []
        ports: List[int] = []
        local: List[int] = []
        proxies = False
        tls = False
        cert = key = None
        for child in _walk(node[2]):
            name, args = child[0], child[1]
            if name == "server_name":
                names.extend(a for a in args if a not in names)
            elif name == "listen" and "ssl" in args[1:]:
                tls = True
            elif name == "ssl" and args[:1] == ["on"]:
                tls = True
            elif name == "ssl_certificate" and args:
                cert = args[0]
            elif name == "ssl_certificate_key" and args:
                key = args[0]
            elif name == "proxy_pass" and args:
                proxies = True
                hostport = re.sub(r"^[a-z]+://", "", args[0]).split("/")[0]
                found = upstreams.get(hostport)
                if found is None:
                    port = _port_of(hostport)
                    found = [(port, _local_host(hostport))] if port else []
                for port, loopback in found:
                    if port not in ports:
                        ports.append(port)
                    if loopback and port not in local:
                        local.append(port)
        if not proxies:
            continue
        infos.append(
            VhostInfo(
                path=path,
                server_names=names,
                upstream_ports=ports,
                local_ports=local,
                tls=tls or bool(cert),
                cert_path=cert,
                key_path=key,
                managed=header is not None,
                base=header.group(1) if header else None,
            )
        )
    return infos


def same_names(spec: VhostSpec, index: List[VhostInfo]) -> List[VhostInfo]:
    """Les vhosts NON gérés qui déclarent un server_name de `spec`.

    nginx ne sert qu'un seul de deux blocs qui partagent un nom (« conflicting
    server name ») : le plan en fait un avertissement.
    """
    wanted = {d.lower().rstrip(".") for d in spec.domains}
    found = []
    for info in index or []:
        if info.managed:
            continue
        names = {n.lower().rstrip(".") for n in info.server_names}
        if names & wanted:
            found.append(info)
    return found
