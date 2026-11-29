#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les étiquettes de l'image ERPLibre publiées sur Docker Hub.

L'API publique de hub.docker.com se lit sans compte, par urllib : la liste
des étiquettes est paginée, chaque page donne le lien de la suivante. Ce
lien n'est suivi que s'il reste sur hub.docker.com, et le nombre de pages
est borné. L'en-tête User-Agent est générique.

`opener` est injectable : les tests passent une fonction qui rend un objet
fichier, sans réseau. Les menus appellent `list_tags_safe`, qui rend
l'erreur au lieu de la lever : hors ligne, ils proposent l'image du
docker-compose.yml du checkout et une saisie libre.

Le nom des étiquettes suit script/docker/docker_build.sh :
« <semver>[_ALPHA|_BETA]_odoo_<version>_<commit>[-<arch>] », ou la seule
version pour une publication.
"""

from __future__ import annotations

import json
import os
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from .common import (
    DEFAULT_IMAGE_REPO,
    HUB_REPO,
    DeployLocalError,
    ProbeError,
    ValidationError,
    strip_registry,
)

HUB_TAGS_URL = "https://hub.docker.com/v2/repositories/{repo}/tags"
HUB_PREFIX = "https://hub.docker.com/"
USER_AGENT = "erplibre-deploy-local"
TAG_RE = re.compile(
    r"^(?P<erplibre>\d+\.\d+\.\d+)(?:_(?P<channel>ALPHA|BETA))?"
    r"(?:_odoo_(?P<odoo>\d+\.\d+))?(?:_(?P<commit>[0-9a-f]{7,40}))?"
    r"(?:-(?P<arch>[a-z0-9_]+))?$"
)
# Une étiquette Docker : 128 caractères au plus, sans « - » ni « . » de tête.
_DOCKER_TAG_RE = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$")
# Un dépôt Docker Hub « organisation/nom », en minuscules.
_HUB_REPO_RE = re.compile(
    r"^[a-z0-9]+(?:[._-][a-z0-9]+)*/[a-z0-9]+(?:[._-][a-z0-9]+)*$"
)


class DockerHubError(DeployLocalError):
    """Docker Hub n'a pas rendu de liste lisible."""


@dataclass
class Tag:
    """Une étiquette telle que l'API la décrit."""

    name: str
    last_updated: Optional[str] = None
    size: Optional[int] = None
    architectures: List[str] = field(default_factory=list)
    digest: Optional[str] = None

    def parsed(self) -> Optional[Dict[str, Optional[str]]]:
        """Les groupes de TAG_RE, None si le nom n'est pas celui d'ERPLibre."""
        match = TAG_RE.match(self.name or "")
        return match.groupdict() if match else None

    def arch_ok(self, arch: Optional[str]) -> Optional[bool]:
        """L'image convient-elle à l'architecture `arch` de l'hôte ?

        None quand on ne sait pas : arch inconnue, ou aucune architecture
        publiée. Un suffixe « -arm64 » du nom l'emporte sur la liste.
        """
        if not arch:
            return None
        parsed = self.parsed()
        if parsed and parsed.get("arch"):
            return parsed["arch"] == arch
        if not self.architectures:
            return None
        return arch in self.architectures

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "last_updated": self.last_updated,
            "size": self.size,
            "architectures": list(self.architectures),
            "digest": self.digest,
        }

    @classmethod
    def from_api(cls, item: dict) -> "Tag":
        """Une entrée de « results » ; les manifestes « unknown » (les
        attestations de construction) ne comptent pas comme architecture."""
        archs = []
        for image in item.get("images") or []:
            if not isinstance(image, dict):
                continue
            arch = image.get("architecture")
            if arch and arch != "unknown" and arch not in archs:
                archs.append(str(arch))
        size = item.get("full_size")
        return cls(
            name=str(item.get("name") or ""),
            last_updated=item.get("last_updated") or None,
            size=size if isinstance(size, int) else None,
            architectures=archs,
            digest=item.get("digest") or None,
        )


def _default_opener(request, timeout):
    return urllib.request.urlopen(request, timeout=timeout)


def _fetch_json(url: str, timeout: float, opener: Callable) -> dict:
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    try:
        response = opener(request, timeout)
        try:
            raw = response.read()
        finally:
            close = getattr(response, "close", None)
            if close:
                close()
    except urllib.error.HTTPError as err:
        # L'erreur porte la réponse ouverte : la fermer libère la socket.
        err.close()
        raise DockerHubError(
            "Docker Hub unreachable: {reason}", reason="HTTP %s" % err.code
        )
    except urllib.error.URLError as err:
        raise DockerHubError(
            "Docker Hub unreachable: {reason}", reason=str(err.reason)
        )
    except (socket.timeout, TimeoutError):
        raise DockerHubError(
            "Docker Hub unreachable: {reason}", reason="timeout"
        )
    except OSError as err:
        raise DockerHubError(
            "Docker Hub unreachable: {reason}", reason=str(err)
        )
    try:
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8")
        data = json.loads(raw)
    except (UnicodeDecodeError, ValueError):
        raise DockerHubError(
            "Docker Hub unreachable: {reason}", reason="invalid JSON"
        )
    if not isinstance(data, dict):
        raise DockerHubError(
            "Docker Hub unreachable: {reason}", reason="invalid JSON"
        )
    return data


def list_tags(
    repo: str = HUB_REPO,
    limit: int = 100,
    page_size: int = 100,
    timeout: float = 10,
    max_pages: int = 5,
    opener: Optional[Callable] = None,
) -> List[Tag]:
    """Les étiquettes de `repo`, la plus récente d'abord, `limit` au plus.

    Lève DockerHubError si une page ne se lit pas ; ValidationError si
    `repo` n'est pas un dépôt Docker Hub.
    """
    if not _HUB_REPO_RE.match(repo or ""):
        raise ValidationError(
            "Invalid Docker Hub repository: {repo}", repo=repo
        )
    opener = opener or _default_opener
    query = urllib.parse.urlencode(
        {"page_size": int(page_size), "ordering": "last_updated"}
    )
    url = "%s?%s" % (HUB_TAGS_URL.format(repo=repo), query)
    tags = []
    pages = 0
    while url and pages < max_pages and len(tags) < limit:
        data = _fetch_json(url, timeout, opener)
        pages += 1
        for item in data.get("results") or []:
            if isinstance(item, dict) and item.get("name"):
                tags.append(Tag.from_api(item))
        nxt = data.get("next")
        url = (
            nxt
            if isinstance(nxt, str) and nxt.startswith(HUB_PREFIX)
            else None
        )
    tags = tags[:limit]
    # La plus récente d'abord, les dates absentes en dernier. Les dates ISO
    # 8601 de l'API se comparent comme du texte.
    dated = [t for t in tags if t.last_updated]
    undated = [t for t in tags if not t.last_updated]
    dated.sort(key=lambda t: t.last_updated, reverse=True)
    return dated + undated


def list_tags_safe(**kw) -> Tuple[List[Tag], Optional[DockerHubError]]:
    """list_tags qui rend ([], erreur) au lieu de lever."""
    try:
        return list_tags(**kw), None
    except DockerHubError as err:
        return [], err


def _norm_version(version: Optional[str]) -> Optional[str]:
    if not version:
        return None
    version = str(version).strip()
    return version if "." in version else version + ".0"


def filter_tags(
    tags: List[Tag],
    odoo_version: Optional[str] = None,
    erplibre_only: bool = True,
    arch: Optional[str] = None,
) -> List[Tuple[Tag, Optional[bool]]]:
    """Les étiquettes qui conviennent, chacune avec son `arch_ok(arch)`.

    Garde celles dont la version d'Odoo est `odoo_version` ou absente (les
    étiquettes de publication) ; `erplibre_only` écarte les noms que TAG_RE
    refuse (« latest »…). L'architecture ne filtre pas : le menu marque.
    """
    wanted = _norm_version(odoo_version)
    result = []
    for tag in tags:
        parsed = tag.parsed()
        if parsed is None and erplibre_only:
            continue
        if wanted and parsed and parsed.get("odoo"):
            if parsed["odoo"] != wanted:
                continue
        result.append((tag, tag.arch_ok(arch)))
    return result


def image_ref(tag: str, repo: str = DEFAULT_IMAGE_REPO) -> str:
    """« docker.io/technolibre/erplibre:<tag> »."""
    if not isinstance(tag, str) or not _DOCKER_TAG_RE.match(tag):
        raise ValidationError("Invalid image tag: {tag}", tag=tag)
    return "%s:%s" % (repo, tag)


def split_image(image: str) -> Tuple[str, Optional[str]]:
    """(dépôt, étiquette) d'une référence, registre docker.io retiré.

    Le « : » d'un port de registre n'est pas une étiquette ; une référence
    par condensé (« @sha256: ») rend une étiquette None.
    """
    image = strip_registry(image or "")
    if "@" in image:
        return image.split("@", 1)[0], None
    head, sep, last = image.rpartition("/")
    if ":" in last:
        name, tag = last.rsplit(":", 1)
        return (head + sep + name), (tag or None)
    return image, None


def _has_registry(image: str) -> bool:
    first = image.split("/", 1)[0]
    return "/" in image and (
        "." in first or ":" in first or first == "localhost"
    )


def default_image(checkout_root: str) -> Optional[str]:
    """L'image du service ERPLibre du docker-compose.yml du checkout.

    Qualifiée par « docker.io/ » quand elle ne nomme aucun registre ; None
    si le fichier manque, ne se lit pas ou ne nomme pas d'image fixe.
    """
    from .compose import parse_compose

    path = os.path.join(checkout_root or "", "docker-compose.yml")
    try:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        info = parse_compose(text)
    except (OSError, UnicodeDecodeError, ProbeError):
        return None
    service = info.odoo_service()
    if service is None or not service.image or "$" in service.image:
        return None
    image = service.image.strip()
    if _has_registry(image):
        return image
    return "docker.io/" + image


def image_odoo_version(image: Optional[str]) -> Optional[str]:
    """La version d'Odoo que nomme l'étiquette de `image` (groupe « odoo »
    de TAG_RE), None quand l'étiquette n'en porte pas : une étiquette de
    publication seule, un nom hors ERPLibre, un condensé."""
    _repo, tag = split_image(image or "")
    match = TAG_RE.match(tag or "")
    return match.group("odoo") if match else None


def image_matches(image: Optional[str], odoo_version: Optional[str]) -> bool:
    """Faux seulement quand l'étiquette nomme une AUTRE version d'Odoo :
    une étiquette muette sur la version ne se juge pas."""
    found = image_odoo_version(image)
    return found is None or found == _norm_version(odoo_version)


def default_image_for(
    checkout_root: str, odoo_version: Optional[str]
) -> Optional[str]:
    """`default_image`, seulement si son étiquette convient à
    `odoo_version` : le docker-compose.yml du checkout ne nomme qu'une
    version d'Odoo, et une autre se choisit parmi les étiquettes."""
    image = default_image(checkout_root)
    if image is None or not image_matches(image, odoo_version):
        return None
    return image


def local_build_ref(semver: str, odoo_version: str, short_commit: str) -> str:
    """Le nom que docker_build.sh donne à une image construite ici.

    « technolibre/erplibre:<semver>_odoo_<odoo>_<commit> », sans registre :
    l'image n'existe que dans le magasin local du moteur de conteneurs.
    """
    semver = (semver or "").strip()
    odoo_version = (odoo_version or "").strip()
    short_commit = (short_commit or "").strip()
    if not re.match(r"^\d+\.\d+\.\d+$", semver):
        raise ValidationError(
            "Invalid ERPLibre version: {version}", version=semver
        )
    if not re.match(r"^\d+\.\d+$", odoo_version):
        raise ValidationError(
            "Invalid Odoo version: {version}", version=odoo_version
        )
    if not re.match(r"^[0-9a-f]{7,40}$", short_commit):
        raise ValidationError("Invalid commit: {commit}", commit=short_commit)
    return "%s:%s_odoo_%s_%s" % (HUB_REPO, semver, odoo_version, short_commit)
