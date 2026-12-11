#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Enregistrements DNS Cloudflare A/AAAA d'un domaine, par l'API REST.

Même logique que script/deployment/cloudflare_dns.py — trouver la zone,
lister les enregistrements du nom, modifier le premier ou en créer un, avec
un commentaire qui signale l'outil — mais sur `urllib` seul : le moteur ne
dépend que de la bibliothèque standard. La zone se trouve sans liste de
suffixes publics, en essayant les suffixes successifs du nom, du plus long
au plus court, jusqu'à deux étiquettes.

Le jeton n'apparaît que dans l'en-tête Authorization d'une requête : il
n'est ni journalisé ni recopié dans un message d'erreur, que `http_json`
passe par `redact`.

Chaque appel réseau accepte un `opener` injectable (la signature de
`urllib.request.urlopen`) : les tests n'atteignent jamais le réseau.

Compatible Python 3.8, bibliothèque standard seulement.
"""

from __future__ import annotations

import http.client
import json
import socket
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional, Tuple

from .common import (
    DeployLocalError,
    Secret,
    ValidationError,
    base_domain,
    check_ip,
    is_valid_domain,
    redact,
)

API = "https://api.cloudflare.com/client/v4"
IPV4_URL = "https://api.ipify.org"
IPV6_URL = "https://api6.ipify.org"
USER_AGENT = "erplibre-deploy-local"
COMMENT = "Managed by ERPLibre"

RECORD_TYPES = {"A": 4, "AAAA": 6}


class CloudflareError(DeployLocalError):
    """L'API Cloudflare a refusé la requête, ou n'a rien trouvé."""


class CloudflareUnreachable(CloudflareError):
    """L'API Cloudflare ne répond pas : hôte hors ligne, DNS, délai."""


def _open(opener, request, timeout):
    """Le corps de la réponse en octets ; ferme la réponse dans tous les cas."""
    response = (opener or urllib.request.urlopen)(request, timeout=timeout)
    try:
        return response.read()
    finally:
        close = getattr(response, "close", None)
        if close:
            close()


def _errors_text(raw: bytes) -> str:
    """Les messages d'erreur d'un corps de réponse Cloudflare, joints."""
    try:
        data = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return ""
    if not isinstance(data, dict):
        return ""
    messages = []
    for err in data.get("errors") or []:
        if isinstance(err, dict) and err.get("message"):
            messages.append(str(err["message"]))
    return "; ".join(messages)


def http_json(
    method: str,
    url: str,
    token: Optional[Secret] = None,
    body: Optional[dict] = None,
    timeout: float = 10,
    opener=None,
) -> dict:
    """Une requête JSON ; rend le corps décodé ou lève CloudflareError.

    Un code HTTP d'erreur, un corps illisible ou `success: false` lèvent
    CloudflareError("Cloudflare API error: …") ; une panne réseau lève
    CloudflareUnreachable, comme une réponse qui n'est pas du HTTP ou qui
    est tronquée (http.client.HTTPException, que urlopen ne convertit
    pas). Chaque texte d'erreur passe par `redact` avec le
    jeton.
    """
    secrets = [token] if token else []
    headers = {
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        url, data=data, headers=headers, method=method
    )
    if token:
        request.add_header("Authorization", "Bearer " + token.reveal())
    try:
        raw = _open(opener, request, timeout)
    except urllib.error.HTTPError as err:
        # L'erreur porte la réponse ouverte : la fermer libère la socket.
        try:
            detail = _errors_text(err.read() or b"")
        except OSError:
            detail = ""
        finally:
            err.close()
        raise CloudflareError(
            "Cloudflare API error: {status} {reason}",
            status=err.code,
            reason=redact(detail or str(err.reason or ""), secrets),
        ) from None
    except (
        urllib.error.URLError,
        socket.timeout,
        OSError,
        http.client.HTTPException,
    ) as err:
        reason = getattr(err, "reason", None) or err
        raise CloudflareUnreachable(
            "Cloudflare API unreachable: {reason}",
            reason=redact(str(reason), secrets),
        ) from None
    try:
        result = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        raise CloudflareError(
            "Cloudflare API error: {status} {reason}",
            status=200,
            reason="invalid JSON",
        ) from None
    if not isinstance(result, dict):
        raise CloudflareError(
            "Cloudflare API error: {status} {reason}",
            status=200,
            reason="invalid JSON",
        )
    if result.get("success") is False:
        raise CloudflareError(
            "Cloudflare API error: {status} {reason}",
            status=200,
            reason=redact(_errors_text(raw), secrets),
        )
    return result


def verify_token(token: Secret, opener=None) -> bool:
    """Vrai si Cloudflare dit le jeton actif.

    Un refus de l'API (jeton inconnu, révoqué) rend faux ; une panne réseau
    lève CloudflareUnreachable, pour que l'appelant distingue « jeton
    mauvais » de « hors ligne ».
    """
    try:
        data = http_json(
            "GET", API + "/user/tokens/verify", token, opener=opener
        )
    except CloudflareUnreachable:
        raise
    except CloudflareError:
        return False
    result = data.get("result") or {}
    return isinstance(result, dict) and result.get("status") == "active"


def _check_name(fqdn: str) -> str:
    if not isinstance(fqdn, str) or not is_valid_domain(fqdn):
        raise ValidationError("Invalid domain: {domain}", domain=fqdn)
    return fqdn.lower().rstrip(".")


def zone_candidates(fqdn: str) -> List[str]:
    """Les suffixes de `fqdn` à essayer comme zone, du plus long au plus
    court, jusqu'à deux étiquettes ; « *. » retiré."""
    labels = base_domain(_check_name(fqdn)).split(".")
    return [".".join(labels[i:]) for i in range(0, len(labels) - 1)]


def find_zone(token: Secret, fqdn: str, opener=None) -> Tuple[str, str]:
    """(identifiant, nom) de la zone active qui contient `fqdn`."""
    for candidate in zone_candidates(fqdn):
        query = urllib.parse.urlencode({"name": candidate, "status": "active"})
        data = http_json("GET", f"{API}/zones?{query}", token, opener=opener)
        for zone in data.get("result") or []:
            if isinstance(zone, dict) and zone.get("id"):
                return str(zone["id"]), str(zone.get("name") or candidate)
    raise CloudflareError("No Cloudflare zone for {name}", name=fqdn)


def upsert_record(
    token: Secret,
    fqdn: str,
    content: str,
    rtype: str = "A",
    proxied: bool = False,
    ttl: int = 1,
    opener=None,
) -> Dict[str, str]:
    """Fait pointer `fqdn` vers `content` ; crée, modifie ou ne touche rien.

    L'adresse est validée selon le type (IPv4 pour A, IPv6 pour AAAA) avant
    tout appel. Un enregistrement de même contenu et même mode proxy rend
    « unchanged » ; sinon le premier enregistrement du nom est modifié, ou
    un nouveau est créé. `ttl` 1 est la valeur « automatique » de
    Cloudflare.
    """
    if rtype not in RECORD_TYPES:
        raise ValidationError(
            "Unsupported DNS record type: {type}", type=rtype
        )
    content = check_ip(content, RECORD_TYPES[rtype])
    name = _check_name(fqdn)
    zone_id, _zone_name = find_zone(token, name, opener=opener)
    records_url = f"{API}/zones/{urllib.parse.quote(zone_id)}/dns_records"
    query = urllib.parse.urlencode({"type": rtype, "name": name})
    data = http_json("GET", f"{records_url}?{query}", token, opener=opener)
    records = [r for r in (data.get("result") or []) if isinstance(r, dict)]
    result = {"name": name, "type": rtype, "content": content}
    for record in records:
        if record.get("content") == content and bool(
            record.get("proxied")
        ) == bool(proxied):
            result.update(action="unchanged", id=str(record.get("id", "")))
            return result
    body = {
        "type": rtype,
        "name": name,
        "content": content,
        "ttl": ttl,
        "proxied": bool(proxied),
        "comment": COMMENT,
    }
    if records:
        record_id = str(records[0].get("id", ""))
        http_json(
            "PATCH",
            f"{records_url}/{urllib.parse.quote(record_id)}",
            token,
            body=body,
            opener=opener,
        )
        result.update(action="updated", id=record_id)
        return result
    created = http_json("POST", records_url, token, body=body, opener=opener)
    new = created.get("result") or {}
    result.update(
        action="created",
        id=str(new.get("id", "")) if isinstance(new, dict) else "",
    )
    return result


def records_for(domains: List[str]) -> List[str]:
    """Les noms à publier : chaque domaine tel que donné, joker compris,
    sans doublon, dans l'ordre."""
    names: List[str] = []
    for domain in domains or []:
        name = _check_name(domain)
        if name not in names:
            names.append(name)
    return names


def public_ip_argv(version: int = 4) -> List[str]:
    """curl qui affiche l'adresse publique de l'hôte CIBLE (lancé sur lui)."""
    if version not in (4, 6):
        raise ValidationError("Invalid IP version: {version}", version=version)
    url = IPV4_URL if version == 4 else IPV6_URL
    return ["curl", f"-{version}", "-fsS", "--max-time", "5", url]


def public_ip(
    version: int = 4, opener=None, timeout: float = 5
) -> Optional[str]:
    """L'adresse publique de CETTE machine, validée, ou None.

    None sur toute panne : hors ligne, réponse illisible, adresse de l'autre
    famille.
    """
    if version not in (4, 6):
        return None
    url = IPV4_URL if version == 4 else IPV6_URL
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        raw = _open(opener, request, timeout)
        return check_ip(raw.decode("ascii", "replace").strip(), version)
    except (DeployLocalError, OSError, ValueError, socket.timeout):
        return None
