# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Joindre une autre adresse en gardant le nom public : `--connect-to`.

`--connect-to HOTE[:PORT]` dit où ouvrir la connexion TCP vers l'hôte d'une
URL ; l'en-tête Host, le SNI de TLS et la vérification du certificat
gardent le nom de l'URL. Le proxy inverse local se teste ainsi depuis le
serveur même, quand le nom public ne se joint pas d'ici (pas de DNS
interne, NAT sans retour en épingle).

Seules les connexions vers les noms de `Detour.noms` sont détournées : une
redirection vers un autre nom part vers ce nom. `PORT` remplace le port de
l'URL ; une connexion vers le même nom sur un autre port (`http://hote/`,
qui doit rediriger vers https) garde son port et part vers `HOTE`.

Le détour passe par `_create_connection` de `http.client`, l'attribut que
`HTTPConnection.connect` appelle depuis Python 3.4 : `host`, qui donne le
Host et le SNI, reste le nom de l'URL.

Ce module ne traduit rien : les messages sont des modèles anglais marqués
par `N_()`, que l'outil traduit par sa propre fonction `t`.

Bibliothèque standard seulement, sans syntaxe postérieure à Python 3.7.
"""

from __future__ import annotations

import http.client
import ipaddress
import re
import socket
import urllib.request

# Un nom d'hôte DNS : des étiquettes de lettres, chiffres et tirets.
RE_NOM = re.compile(
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*\.?"
)


def N_(texte):
    """Marque un modèle de message à traduire par l'outil appelant."""
    return texte


def _port(texte):
    if not texte.isdigit() or not 1 <= int(texte) <= 65535:
        raise ValueError(N_("invalid port in --connect-to"))
    return int(texte)


def _hote(texte):
    """`texte` s'il est une adresse IP ou un nom DNS ; ValueError sinon."""
    try:
        return str(ipaddress.ip_address(texte))
    except ValueError:
        pass
    if len(texte) > 253 or RE_NOM.fullmatch(texte) is None:
        raise ValueError(N_("invalid host in --connect-to"))
    return texte.rstrip(".")


def analyser(valeur):
    """`HOTE`, `HOTE:PORT`, `[IPv6]` ou `[IPv6]:PORT` : (hôte, port ou
    None). Une IPv6 nue s'écrit sans port. ValueError (modèle anglais) sur
    une forme refusée."""
    texte = (valeur or "").strip()
    if not texte:
        raise ValueError(N_("empty --connect-to value"))
    if texte.startswith("["):
        fin = texte.find("]")
        if fin < 0:
            raise ValueError(N_("unclosed [ in --connect-to"))
        hote, reste = texte[1:fin], texte[fin + 1 :]
        try:
            hote = str(ipaddress.IPv6Address(hote))
        except ValueError:
            raise ValueError(N_("invalid IPv6 address in --connect-to"))
        if not reste:
            return hote, None
        if not reste.startswith(":"):
            raise ValueError(N_("unexpected text after ] in --connect-to"))
        return hote, _port(reste[1:])
    if texte.count(":") > 1:
        return _hote(texte), None
    hote, deux_points, port = texte.partition(":")
    return _hote(hote), _port(port) if deux_points else None


def joindre(hote, port=None):
    """La forme affichée de (hôte, port) : `hote`, `hote:port`,
    `[ipv6]:port`."""
    if port is None:
        return hote
    return f"[{hote}]:{port}" if ":" in hote else f"{hote}:{port}"


class Detour:
    """Où ouvrir la connexion vers chaque nom de `noms` ({nom: port de
    l'URL}, ou des couples (nom, port de l'URL) quand un nom vient de
    plusieurs URL) : vers `hote`, au port `port` quand la connexion vise
    l'un des ports d'URL de ce nom, à son propre port sinon.

    `noms` garde, par nom, l'ensemble de ses ports d'URL : deux URL d'un
    même nom sur deux ports prennent toutes deux `port`."""

    def __init__(self, hote, port=None, noms=None):
        self.hote = hote
        self.port = port
        self.noms = {}
        couples = noms.items() if isinstance(noms, dict) else noms or ()
        for nom, port_url in couples:
            self.ajouter(nom, port_url)

    def ajouter(self, nom, port_url):
        cle = (nom or "").lower().rstrip(".")
        self.noms.setdefault(cle, set()).add(port_url)

    def adresse(self, nom, port):
        """(hôte, port) où se connecter pour joindre `nom:port`, ou None
        quand `nom` n'est pas détourné."""
        cle = (nom or "").lower().rstrip(".")
        if cle not in self.noms:
            return None
        if self.port is not None and port in self.noms[cle]:
            return self.hote, self.port
        return self.hote, port

    def connexion(self, nom, port, delai):
        """Un socket TCP ouvert vers `nom:port`, détourné s'il y a lieu."""
        cible = self.adresse(nom, port) or (nom, port)
        return socket.create_connection(cible, timeout=delai)

    def _fabrique(self, classe):
        detour = self

        def creer(host, **kwargs):
            connexion = classe(host, **kwargs)
            cible = detour.adresse(connexion.host, connexion.port)
            if cible is not None:
                origine = connexion._create_connection

                def ouvrir(_adresse, *args, **kw):
                    return origine(cible, *args, **kw)

                connexion._create_connection = ouvrir
            return connexion

        return creer

    def gestionnaires(self, contexte=None):
        """Les gestionnaires urllib http et https qui appliquent le détour ;
        `contexte` est le contexte TLS (vérification par défaut sans
        lui). `build_opener` les met à la place des siens."""
        fabrique_http = self._fabrique(http.client.HTTPConnection)
        fabrique_https = self._fabrique(http.client.HTTPSConnection)

        class Http(urllib.request.HTTPHandler):
            def http_open(self, req):
                return self.do_open(fabrique_http, req)

        class Https(urllib.request.HTTPSHandler):
            def https_open(self, req):
                return self.do_open(fabrique_https, req, context=self._context)

        return [Http(), Https(context=contexte)]
