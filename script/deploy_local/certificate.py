#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Certificats TLS d'un vhost : argv, contenus de fichiers, échéances.

Ce module n'exécute rien : il rend les argv de certbot et d'openssl, le
contenu du fichier d'identifiants Cloudflare et le script de l'autorité
interne, que le plan place dans ses étapes et que l'exécuteur lance, en
local ou sur l'hôte SSH. Il relit aussi la date d'expiration d'un
certificat pour la vue des workspaces.

certbot n'obtient que le certificat (`certonly`, authentificateur nginx ou
Cloudflare) ; le TLS du vhost vient du seul gabarit de nginx_vhost, si bien
qu'un nouveau rendu du vhost ne le perd jamais. Le crochet de déploiement
recharge nginx à chaque renouvellement.

Le jeton Cloudflare ne traverse ce module que dans un `Secret` : il n'entre
dans aucun argv, et `ini_content` le rend lui-même en Secret, pour une
écriture en 0600 que l'exécuteur fait par stdin.

Compatible Python 3.8, bibliothèque standard seulement.
"""

from __future__ import annotations

import math
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Tuple

from . import firewall, nginx_vhost
from .common import (
    HostFacts,
    Message,
    MissingDependency,
    ProbeError,
    Secret,
    ValidationError,
    base_domain,
    check_abs_path,
    check_email,
    check_identifier,
    is_valid_domain,
    is_wildcard,
    pop_env_secret,
)

LE_LIVE = nginx_vhost.LE_LIVE
LE_RENEWAL = "/etc/letsencrypt/renewal"
CF_DIR = "/etc/letsencrypt/erplibre"
DEFAULT_CF_INI = CF_DIR + "/cloudflare.ini"
SSL_DIR = nginx_vhost.SSL_DIR
INTERNAL_CA_DIR = SSL_DIR + "/ca"
# Copie 0644 du certificat de l'autorité interne, à importer dans les
# navigateurs ; la clé de l'autorité reste dans INTERNAL_CA_DIR, en 0700.
PUBLIC_CA_CERT = SSL_DIR + "/ca.crt"
PROPAGATION_SECONDS = 30
# Les navigateurs refusent un certificat serveur valide plus de 398 jours.
SELF_SIGNED_DAYS = 397
# Première version de certbot (et de ses greffons DNS, publiés ensemble)
# qui lit dns_cloudflare_api_token.
MIN_CF_TOKEN_CERTBOT = (0, 39)
RELOAD_HOOK = "systemctl reload nginx"

CRED_SOURCES = ("ini", "kdbx", "env")
CERT_MODES = tuple(m for m in nginx_vhost.SSL_MODES if m != "none")
# Les modes qui savent couvrir « *.domaine » : le défi HTTP-01 ne le peut
# pas, Let's Encrypt n'émet un joker que par le défi DNS.
WILDCARD_MODES = ("certbot_dns", "internal_ca", "selfsigned")

INI_KEY = "dns_cloudflare_api_token"
INI_HEADER = (
    "# Jeton API Cloudflare pour certbot-dns-cloudflare, relu au"
    " renouvellement.\n"
)

# La source de l'autorité interne, relue comme TEXTE et envoyée à l'hôte
# cible : script/reverse_proxy/local_cert.py, à côté de ce paquet.
LOCAL_CERT_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "reverse_proxy",
    "local_cert.py",
)
_MAIN_GUARD = 'if __name__ == "__main__":'

_MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()


# --------------------------------------------------------------------------- #
# Identifiants Cloudflare
# --------------------------------------------------------------------------- #
@dataclass
class CloudflareCredential:
    """D'où vient le jeton API Cloudflare.

    - « ini » : le fichier d'identifiants de certbot-dns-cloudflare, root
      0600, déjà en place ; certbot le relit à chaque renouvellement.
    - « kdbx » : le mot de passe d'une entrée du coffre KeePass, écrit dans
      ce même fichier au moment de l'émission.
    - « env » : une variable d'environnement, retirée de l'environnement à la
      lecture, puis écrite dans ce même fichier.
    """

    source: str = "ini"
    ini_path: str = DEFAULT_CF_INI
    kdbx_entry: str = "cloudflare_api_token"
    env_var: str = "CLOUDFLARE_API_TOKEN"

    def validate(self) -> "CloudflareCredential":
        if self.source not in CRED_SOURCES:
            raise ValidationError(
                "Unknown Cloudflare credential source: {source}",
                source=self.source,
            )
        self.ini_path = check_abs_path(self.ini_path)
        self.kdbx_entry = check_identifier(self.kdbx_entry)
        self.env_var = check_identifier(self.env_var)
        return self

    def to_dict(self) -> dict:
        return {
            "source": self.source,
            "ini_path": self.ini_path,
            "kdbx_entry": self.kdbx_entry,
            "env_var": self.env_var,
        }

    @classmethod
    def from_dict(cls, data: Optional[dict]) -> "CloudflareCredential":
        known = set(cls.__dataclass_fields__)
        return cls(**{k: v for k, v in (data or {}).items() if k in known})


# --------------------------------------------------------------------------- #
# Demande de certificat
# --------------------------------------------------------------------------- #
@dataclass
class CertRequest:
    """Une émission de certificat pour `domains`, selon `mode`.

    `force_renewal` est posé par le plan quand la lignée existante vient de
    l'environnement de test de Let's Encrypt et que la demande ne l'est
    plus : sans lui, certbot garderait le certificat de test.
    """

    domains: List[str]
    mode: str
    email: Optional[str] = None
    staging: bool = False
    dry_run: bool = False
    force_renewal: bool = False
    propagation_seconds: int = PROPAGATION_SECONDS
    credential: Optional[CloudflareCredential] = None
    cert_path: Optional[str] = None
    key_path: Optional[str] = None

    def cert_name(self) -> str:
        return nginx_vhost.cert_name(self.domains)

    def validate(self) -> "CertRequest":
        """Normalise les domaines et vérifie la combinaison ; rend self."""
        self.domains = _check_domains(self.domains)
        if self.mode not in CERT_MODES:
            raise ValidationError("Unknown SSL mode: {mode}", mode=self.mode)
        if any(is_wildcard(d) for d in self.domains) and (
            self.mode not in WILDCARD_MODES
        ):
            raise ValidationError(
                "A wildcard certificate needs the DNS challenge (certbot DNS)"
            )
        if self.email is not None and self.email != "":
            self.email = check_email(self.email)
        else:
            self.email = None
        if self.mode == "certbot_dns":
            if self.credential is None:
                raise ValidationError(
                    "The DNS challenge needs a Cloudflare credential"
                )
            self.credential.validate()
        if self.mode == "existing":
            if not (self.cert_path and self.key_path):
                raise ValidationError(
                    "An existing certificate needs its certificate and key"
                    " paths"
                )
            self.cert_path = check_abs_path(self.cert_path)
            self.key_path = check_abs_path(self.key_path)
        try:
            seconds = int(self.propagation_seconds)
        except (TypeError, ValueError):
            seconds = -1
        if not 0 <= seconds <= 3600:
            raise ValidationError(
                "Invalid DNS propagation delay: {seconds}",
                seconds=self.propagation_seconds,
            )
        self.propagation_seconds = seconds
        return self

    def to_dict(self) -> dict:
        return {
            "domains": list(self.domains),
            "mode": self.mode,
            "email": self.email,
            "staging": self.staging,
            "dry_run": self.dry_run,
            "force_renewal": self.force_renewal,
            "propagation_seconds": self.propagation_seconds,
            "credential": (
                self.credential.to_dict() if self.credential else None
            ),
            "cert_path": self.cert_path,
            "key_path": self.key_path,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "CertRequest":
        known = set(cls.__dataclass_fields__)
        kwargs = {k: v for k, v in (data or {}).items() if k in known}
        kwargs["domains"] = list(kwargs.get("domains") or [])
        if kwargs.get("credential") is not None:
            kwargs["credential"] = CloudflareCredential.from_dict(
                kwargs["credential"]
            )
        return cls(**kwargs)


def _check_domains(domains: List[str]) -> List[str]:
    """Domaines valides, en minuscules, sans doublon ; lève sinon.

    Un domaine valide ne commence jamais par « - » : il ne peut pas se
    faire passer pour une option dans l'argv de certbot ou d'openssl.
    """
    if not domains:
        raise ValidationError("At least one domain is required")
    out: List[str] = []
    for domain in domains:
        if not isinstance(domain, str) or not is_valid_domain(domain):
            raise ValidationError("Invalid domain: {domain}", domain=domain)
        domain = domain.lower().rstrip(".")
        if domain in out:
            raise ValidationError(
                "Domain listed twice: {domain}", domain=domain
            )
        out.append(domain)
    return out


# --------------------------------------------------------------------------- #
# Jeton Cloudflare
# --------------------------------------------------------------------------- #
def _check_token(value: str) -> str:
    """Le jeton sans blancs autour ; lève sans jamais citer sa valeur.

    Un retour de ligne, un NUL ou un blanc intérieur ajouterait une clé au
    fichier ini ; l'erreur ne porte aucun paramètre, pour qu'aucun journal
    ne reçoive le jeton.
    """
    value = (value or "").strip()
    if not value or re.search(r"[\s\x00]", value):
        raise ValidationError("Invalid Cloudflare token")
    return value


def ini_content(token: Secret) -> Secret:
    """Le texte du fichier d'identifiants, dans un Secret."""
    value = token.reveal() if isinstance(token, Secret) else token
    value = _check_token(value)
    return Secret(f"{INI_HEADER}{INI_KEY} = {value}\n", label="cloudflare_ini")


def parse_ini_token(text: Optional[str]) -> Optional[Secret]:
    """Le jeton lu dans un fichier d'identifiants, ou None.

    Lit la ligne `dns_cloudflare_api_token = …` (« : » accepté aussi, comme
    configobj), guillemets retirés ; un commentaire « # » ou « ; » est
    ignoré.
    """
    for line in (text or "").splitlines():
        line = line.strip()
        if not line or line[0] in "#;":
            continue
        match = re.match(r"^" + INI_KEY + r"\s*[=:]\s*(.*?)\s*$", line)
        if not match:
            continue
        value = match.group(1)
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if value:
            return Secret(value, label="cloudflare")
    return None


def _read_local(path: str) -> Optional[str]:
    try:
        with open(path, encoding="utf-8") as handle:
            return handle.read()
    except (OSError, UnicodeDecodeError):
        return None


def resolve_token(
    cred: CloudflareCredential,
    *,
    environ=None,
    kdbx_lookup: Optional[Callable[[str], Optional[str]]] = None,
    read_file: Optional[Callable[[str], Optional[str]]] = None,
) -> Secret:
    """Le jeton Cloudflare selon la source de `cred`, dans un Secret.

    - ini : `read_file(cred.ini_path)` ; l'appelant passe la lecture de son
      exécuteur (avec sudo, le fichier est root 0600). Sans `read_file`,
      lecture locale directe.
    - kdbx : `kdbx_lookup(cred.kdbx_entry)`, le mot de passe de l'entrée.
    - env : `pop_env_secret`, qui retire la variable de `environ`
      (os.environ par défaut).

    Un jeton introuvable ou vide lève ValidationError, qui nomme le chemin,
    l'entrée ou la variable, jamais une valeur.
    """
    cred.validate()
    token: Optional[Secret] = None
    if cred.source == "ini":
        reader = read_file or _read_local
        token = parse_ini_token(reader(cred.ini_path))
        where = cred.ini_path
    elif cred.source == "kdbx":
        value = kdbx_lookup(cred.kdbx_entry) if kdbx_lookup else None
        if isinstance(value, Secret):
            value = value.reveal()
        token = Secret(value, label="cloudflare") if value else None
        where = cred.kdbx_entry
    else:
        token = pop_env_secret(cred.env_var, environ, label="cloudflare")
        where = cred.env_var
    if not token:
        raise ValidationError(
            "Cloudflare token not found in {source}", source=where
        )
    _check_token(token.reveal())
    return Secret(token.reveal().strip(), label="cloudflare")


# --------------------------------------------------------------------------- #
# certbot
# --------------------------------------------------------------------------- #
def _common(req: CertRequest) -> List[str]:
    argv = ["--non-interactive", "--agree-tos"]
    if req.email:
        argv += ["--email", req.email]
    else:
        argv.append("--register-unsafely-without-email")
    argv += ["--cert-name", req.cert_name()]
    for domain in req.domains:
        argv += ["-d", domain]
    argv.append("--keep-until-expiring")
    if req.force_renewal:
        argv.append("--force-renewal")
    argv += ["--deploy-hook", RELOAD_HOOK]
    if req.staging:
        argv.append("--test-cert")
    if req.dry_run:
        argv.append("--dry-run")
    return argv


def certbot_nginx_argv(req: CertRequest) -> List[str]:
    """certbot avec l'authentificateur nginx seul, sans installateur.

    `certonly --nginx` répond au défi HTTP-01 par une location temporaire,
    puis laisse le vhost intact : pas de `--redirect`, le gabarit redirige
    déjà.
    """
    req.validate()
    if req.mode != "certbot_nginx":
        raise ValidationError("Unknown SSL mode: {mode}", mode=req.mode)
    return ["certbot", "certonly", "--nginx"] + _common(req)


def certbot_dns_argv(req: CertRequest, ini_path: str) -> List[str]:
    """certbot avec l'authentificateur Cloudflare (DNS-01, joker permis).

    Le jeton reste dans `ini_path` : l'argv n'en porte que le chemin.
    """
    req.validate()
    if req.mode != "certbot_dns":
        raise ValidationError("Unknown SSL mode: {mode}", mode=req.mode)
    return [
        "certbot",
        "certonly",
        "--dns-cloudflare",
        "--dns-cloudflare-credentials",
        check_abs_path(ini_path),
        "--dns-cloudflare-propagation-seconds",
        str(req.propagation_seconds),
    ] + _common(req)


def _check_cert_name(name: str) -> str:
    if not isinstance(name, str) or not is_valid_domain(
        name, allow_wildcard=False
    ):
        raise ValidationError("Invalid certificate name: {name}", name=name)
    return name.lower().rstrip(".")


def renewal_is_staging_argv(cert_name: str) -> List[str]:
    """Code 0 si la lignée `cert_name` vient de l'environnement de test."""
    name = _check_cert_name(cert_name)
    return [
        "grep",
        "-qs",
        "^server *=.*staging",
        f"{LE_RENEWAL}/{name}.conf",
    ]


def renew_argv(
    cert_name: Optional[str] = None, dry_run: bool = False
) -> List[str]:
    """`certbot renew`, d'une lignée ou de toutes.

    Le rechargement de nginx vient du crochet de déploiement enregistré
    dans la lignée à l'émission.
    """
    argv = ["certbot", "renew"]
    if cert_name:
        argv += ["--cert-name", _check_cert_name(cert_name)]
    if dry_run:
        argv.append("--dry-run")
    return argv


# --------------------------------------------------------------------------- #
# openssl : auto-signé, autorité interne, vérifications
# --------------------------------------------------------------------------- #
def selfsigned_argv(
    domains: List[str],
    cert_path: str,
    key_path: str,
    days: int = SELF_SIGNED_DAYS,
) -> List[str]:
    """openssl req -x509 : un certificat auto-signé pour tous `domains`.

    Le premier domaine est le CN ; chacun, joker compris, entre dans le
    subjectAltName, que les navigateurs sont seuls à lire. `-addext`
    demande OpenSSL 1.1.1.
    """
    domains = _check_domains(domains)
    if not isinstance(days, int) or not 1 <= days <= 3650:
        raise ValidationError(
            "Invalid certificate duration: {days}", days=days
        )
    san = ",".join(f"DNS:{d}" for d in domains)
    return [
        "openssl",
        "req",
        "-x509",
        "-newkey",
        "rsa:2048",
        "-nodes",
        "-days",
        str(days),
        "-keyout",
        check_abs_path(key_path),
        "-out",
        check_abs_path(cert_path),
        "-subj",
        f"/CN={domains[0]}",
        "-addext",
        f"subjectAltName={san}",
    ]


def internal_ca_names(domains: List[str]) -> List[str]:
    """Les noms du certificat interne : chaque domaine de base, puis les
    jokers demandés, sans doublon."""
    domains = _check_domains(domains)
    names: List[str] = []
    for domain in domains:
        base = base_domain(domain)
        if base not in names:
            names.append(base)
    for domain in domains:
        if is_wildcard(domain) and domain not in names:
            names.append(domain)
    return names


def internal_ca_script(
    domains: List[str],
    directory: str,
    ca_dir: str = INTERNAL_CA_DIR,
    local_cert_path: Optional[str] = None,
) -> str:
    """La source Python qui émet le certificat signé par l'autorité interne.

    Elle se lance par `python3 -` avec cette source sur stdin : l'hôte cible
    n'a besoin ni du dépôt ni du moteur. C'est le TEXTE de local_cert.py,
    coupé avant son bloc `if __name__ == "__main__":`, suivi d'un appel à
    `issue()` dont chaque argument est un littéral `repr` de valeurs déjà
    validées. Une source sans ce bloc lève ProbeError : la coupe ne saurait
    plus où s'arrêter.
    """
    path = local_cert_path or LOCAL_CERT_PATH
    try:
        with open(path, encoding="utf-8") as handle:
            source = handle.read()
    except OSError:
        raise ProbeError("Cannot read {path}", path=path) from None
    index = source.find(_MAIN_GUARD)
    if index < 0:
        raise ProbeError("No main guard to cut in {path}", path=path)
    names = internal_ca_names(domains)
    directory = check_abs_path(directory)
    ca_dir = check_abs_path(ca_dir)
    return (
        source[:index].rstrip()
        + "\n\n"
        + f"\nissue({directory!r}, {names!r}, ca_dir={ca_dir!r})\n"
    )


def internal_ca_paths(
    directory: str, ca_dir: str = INTERNAL_CA_DIR
) -> Dict[str, str]:
    """Les fichiers qu'`internal_ca_script` produit, par rôle."""
    return {
        "cert": directory + "/server.crt",
        "key": directory + "/server.key",
        "ca": ca_dir + "/ca.crt",
        "ca_public": PUBLIC_CA_CERT,
    }


def publish_ca_argv(ca_dir: str = INTERNAL_CA_DIR) -> List[str]:
    """Copie le certificat de l'autorité en 0644, hors du répertoire 0700."""
    return [
        "install",
        "-m",
        "0644",
        "-o",
        "root",
        "-g",
        "root",
        check_abs_path(ca_dir) + "/ca.crt",
        PUBLIC_CA_CERT,
    ]


def check_pair_argv(cert_path: str, key_path: str) -> List[str]:
    """Code 0 si la clé publique du certificat est celle de la clé privée.

    Les chemins arrivent en arguments positionnels ($1, $2) : le texte du
    script ne contient jamais une valeur saisie.
    """
    return [
        "sh",
        "-c",
        '[ "$(openssl x509 -in "$1" -noout -pubkey)"'
        ' = "$(openssl pkey -in "$2" -pubout)" ]',
        "sh",
        check_abs_path(cert_path),
        check_abs_path(key_path),
    ]


def check_ini_argv(ini_path: str) -> List[str]:
    """`stat` du fichier d'identifiants : « mode propriétaire:groupe »."""
    return ["stat", "-c", "%a %U:%G", check_abs_path(ini_path)]


def ini_mode_ok(stat_output: str) -> bool:
    """Vrai pour un fichier root:root lisible par root seul (600 ou 400)."""
    parts = (stat_output or "").split()
    if len(parts) != 2:
        return False
    return parts[0] in ("600", "400") and parts[1] == "root:root"


def expiry_argv(cert_path: str) -> List[str]:
    return [
        "openssl",
        "x509",
        "-enddate",
        "-noout",
        "-in",
        check_abs_path(cert_path),
    ]


def parse_enddate(text: Optional[str]) -> Optional[datetime]:
    """La date de `notAfter=Mar  1 12:00:00 2027 GMT`, en UTC, ou None.

    Le mois se lit dans une table anglaise et non par `strptime("%b")`,
    qui suit la locale du processus : en français, « Mar » ne se lirait
    pas.
    """
    match = re.search(
        r"(?:notAfter=)?\s*([A-Za-z]{3})\s+(\d{1,2})\s+"
        r"(\d{1,2}):(\d{2}):(\d{2})\s+(\d{4})",
        text or "",
    )
    if not match:
        return None
    month = match.group(1).lower()
    if month not in _MONTHS:
        return None
    try:
        return datetime(
            int(match.group(6)),
            _MONTHS.index(month) + 1,
            int(match.group(2)),
            int(match.group(3)),
            int(match.group(4)),
            int(match.group(5)),
            tzinfo=timezone.utc,
        )
    except ValueError:
        return None


def days_left(not_after: datetime, now: Optional[datetime] = None) -> int:
    """Jours entiers restants, arrondis vers le bas ; négatif si expiré.

    Une date sans fuseau est prise en UTC.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    if not_after.tzinfo is None:
        not_after = not_after.replace(tzinfo=timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return math.floor((not_after - now).total_seconds() / 86400)


def version_tuple(text: Optional[str]) -> Optional[Tuple[int, ...]]:
    """« certbot 2.1.0 » → (2, 1, 0) ; None si aucun numéro."""
    match = re.search(r"\d+(?:\.\d+)*", text or "")
    if not match:
        return None
    return tuple(int(p) for p in match.group(0).split("."))


# --------------------------------------------------------------------------- #
# Avertissements et commandes d'installation, selon la distribution
# --------------------------------------------------------------------------- #
def certbot_warnings(facts: HostFacts, mode: str) -> List[Message]:
    """Ce qui empêchera certbot d'émettre ou de renouveler en `mode`.

    Le minuteur absent n'est pas signalé quand certbot est sondé absent et
    que son paquet en installe un connu (`renewal_timer`) : le plan qui
    installe certbot l'active.
    """
    if mode not in nginx_vhost.CERTBOT_MODES:
        return []
    warnings: List[Message] = []
    version_text = getattr(facts, "certbot_version", None)
    version = version_tuple(version_text)
    if (
        mode == "certbot_dns"
        and version is not None
        and version < MIN_CF_TOKEN_CERTBOT
    ):
        warnings.append(
            Message(
                "certbot {version} is too old for an API token"
                " (0.39 or newer)",
                {"version": version_text},
            )
        )
    planned = "certbot" in certbot_missing(facts, ()) and bool(
        renewal_timer(facts)
    )
    if not getattr(facts, "certbot_timer", None) and not planned:
        warnings.append(
            Message(
                "No certbot renewal timer: certificates will not renew by"
                " themselves"
            )
        )
    return warnings


# Le greffon certbot de chaque mode SSL qui en demande un.
SSL_PLUGINS = {"certbot_nginx": "nginx", "certbot_dns": "dns-cloudflare"}
NGINX_PACKAGE = "nginx"


def _is_snap_certbot(facts: HostFacts) -> bool:
    """certbot vient-il de snap ? Seul son chemin (`/snap/bin/certbot`) le
    dit : la commande snap seule ne prouve rien, Ubuntu l'embarque à côté
    d'un certbot installé par apt ou pip, qui ne voit pas les greffons
    snap et a besoin des paquets de la distribution."""
    path = getattr(facts, "certbot_path", None) or ""
    return path.startswith("/snap/")


# Le paquet de chaque pièce de certbot, par gestionnaire de paquets
# (`firewall.package_manager`).
_PACKAGES = {
    "apt": {
        "certbot": "certbot",
        "nginx": "python3-certbot-nginx",
        "dns-cloudflare": "python3-certbot-dns-cloudflare",
    },
    "dnf": {
        "certbot": "certbot",
        "nginx": "python3-certbot-nginx",
        "dns-cloudflare": "python3-certbot-dns-cloudflare",
    },
    "pacman": {
        "certbot": "certbot",
        "nginx": "certbot-nginx",
        "dns-cloudflare": "certbot-dns-cloudflare",
    },
    "zypper": {
        "certbot": "python3-certbot",
        "nginx": "python3-certbot-nginx",
        "dns-cloudflare": "python3-certbot-dns-cloudflare",
    },
}


def _known_absent(facts: Optional[HostFacts], command: str, *fields) -> bool:
    """`command` est-il sondé absent de l'hôte ?

    Faux quand la commande n'a pas été sondée (clé absente de
    `facts.commands` : « indéterminé », jamais « non ») ou quand l'un des
    champs `fields` de `facts` la dit présente.
    """
    if facts is None:
        return False
    commands = getattr(facts, "commands", None) or {}
    if command not in commands or commands[command]:
        return False
    return not any(getattr(facts, name, None) for name in fields)


def nginx_missing(facts: Optional[HostFacts]) -> bool:
    """nginx est-il sondé absent de l'hôte ? Faux s'il est là ou inconnu."""
    return _known_absent(facts, "nginx", "nginx_version")


def certbot_missing(facts: Optional[HostFacts], plugins) -> List[str]:
    """Ce qui manque à certbot pour servir `plugins`, dans cet ordre :
    « certbot » s'il est sondé absent (et alors chaque greffon), sinon les
    greffons absents de `facts.certbot_plugins`. [] quand rien ne manque
    ou que certbot n'a pas été sondé."""
    if _known_absent(facts, "certbot", "certbot_path", "certbot_version"):
        return ["certbot"] + list(plugins)
    if facts is None:
        return []
    present = (
        facts.has("certbot")
        or getattr(facts, "certbot_path", None)
        or getattr(facts, "certbot_version", None)
    )
    if not present:
        return []
    have = set(getattr(facts, "certbot_plugins", None) or [])
    return [p for p in plugins if p not in have]


def certbot_install(
    facts: HostFacts, plugins=("nginx", "dns-cloudflare")
) -> Tuple[List[List[str]], List[str]]:
    """(argv à lancer avec sudo, paquets de la distribution) qui installent
    ce que `certbot_missing` signale.

    Le certbot de snap embarque le greffon nginx et reçoit celui de
    Cloudflare par snap (aucun paquet de la distribution) ; sinon certbot
    et les greffons manquants viennent du gestionnaire de paquets, par
    `firewall.install_argv`. ([], []) quand rien ne manque. Lève
    MissingDependency quand il manque quelque chose et qu'aucun
    gestionnaire connu ne peut l'installer.
    """
    missing = certbot_missing(facts, plugins)
    if not missing:
        return [], []
    if "certbot" not in missing and _is_snap_certbot(facts):
        if "dns-cloudflare" not in missing:
            return [], []
        return [
            ["snap", "set", "certbot", "trust-plugin-with-root=ok"],
            ["snap", "install", "certbot-dns-cloudflare"],
            ["snap", "connect", "certbot:plugin", "certbot-dns-cloudflare"],
        ], []
    manager = firewall.package_manager(facts)
    if manager is None:
        raise MissingDependency(
            "{packages} not installed and no known package manager:"
            " install it first",
            packages=" ".join(
                p if p == "certbot" else "certbot-" + p for p in missing
            ),
        )
    names = _PACKAGES[manager]
    packages = [names["certbot"]] + [
        names[p] for p in missing if p != "certbot"
    ]
    return [firewall.install_argv(facts, packages)], packages


def install_hint(
    facts: HostFacts, plugins=("nginx", "dns-cloudflare")
) -> Optional[List[List[str]]]:
    """Les argv de `certbot_install`, ou None quand rien ne manque ou
    qu'aucun gestionnaire de paquets connu ne peut l'installer."""
    try:
        argvs, _packages = certbot_install(facts, plugins)
    except MissingDependency:
        return None
    return argvs or None


def nginx_install_hint(facts: HostFacts) -> Optional[List[List[str]]]:
    """L'argv (sudo) qui installe nginx ; None s'il est là, s'il n'a pas
    été sondé ou si le gestionnaire de paquets est inconnu."""
    if not nginx_missing(facts) or firewall.package_manager(facts) is None:
        return None
    return [firewall.install_argv(facts, [NGINX_PACKAGE])]


# Le minuteur de renouvellement que le paquet certbot de chaque
# gestionnaire installe, sans toujours l'activer.
_TIMERS = {
    "apt": "certbot.timer",
    "dnf": "certbot-renew.timer",
    "zypper": "certbot-renew.timer",
}


def renewal_timer(facts: HostFacts) -> Optional[str]:
    """Le minuteur de renouvellement du paquet certbot de cette
    distribution, ou None quand il n'en installe aucun de connu."""
    return _TIMERS.get(firewall.package_manager(facts) or "")


def timer_hint(facts: HostFacts) -> Optional[List[str]]:
    """`systemctl enable --now <minuteur>` quand certbot n'en a aucun d'actif.

    Le nom vient de `facts.certbot_timer_units` (unités présentes mais
    inactives) quand la sonde le fournit, sinon du paquet de la famille de
    distribution. None quand un minuteur ou une tâche cron tourne déjà
    (`facts.certbot_timer`), quand certbot ou systemd manque, ou quand le
    nom est inconnu.
    """
    if getattr(facts, "certbot_timer", None):
        return None
    if not facts.has("certbot") or not facts.has("systemctl"):
        return None
    if _is_snap_certbot(facts):
        return None
    units = list(getattr(facts, "certbot_timer_units", None) or [])
    unit = units[0] if units else renewal_timer(facts)
    if not unit:
        return None
    return ["systemctl", "enable", "--now", unit]
