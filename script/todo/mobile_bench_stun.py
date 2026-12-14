#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le répondeur STUN du banc d'essai mobile : Binding seul (RFC 5389).

Les appels d'Odoo 18 donnent à chaque client la liste `mail.ice.server` ;
sans rangée, ils se rabattent sur des serveurs STUN publics, qu'un banc
hors ligne ne joint pas. Ce module répond à chaque requête Binding reçue
en UDP par l'adresse et le port d'où elle vient (XOR-MAPPED-ADDRESS), et
ignore tout autre datagramme sans lever. Ni authentification, ni relais
(TURN), ni TCP : sur un seul réseau local, l'adresse réflexive vaut
l'adresse de l'hôte, et c'est tout ce qu'un client en attend.

Bibliothèque standard seule : `python -m script.todo.mobile_bench_stun
--host <adresse LAN> --port 3478`, lancé par mobile_bench_server.start_stun.
"""

import argparse
import ipaddress
import os
import socket
import struct
import sys

#: Le cookie magique de l'en-tête STUN (RFC 5389 § 6).
MAGIC = 0x2112A442

BINDING_REQUEST = 0x0001
BINDING_SUCCESS = 0x0101
XOR_MAPPED_ADDRESS = 0x0020
FAMILY_IPV4 = 0x01

_ENTETE = struct.Struct("!HHI12s")

#: Le plus grand datagramme lu ; une requête Binding en fait quelques
#: dizaines d'octets.
_TAILLE_MAX = 2048

#: Période, en secondes, à laquelle serve regarde son événement d'arrêt.
_POLL = 0.5


def parse_binding_request(data):
    """L'identifiant de transaction (12 octets) de la requête Binding
    `data`, ou None.

    Une requête valide a les deux bits de tête nuls, le type 0x0001, le
    cookie MAGIC, et une longueur multiple de 4 égale à ce qui suit
    l'en-tête de 20 octets. Les attributs ne sont pas lus : un Binding
    n'en exige aucun."""
    if len(data) < _ENTETE.size:
        return None
    genre, longueur, cookie, txid = _ENTETE.unpack_from(data)
    if genre != BINDING_REQUEST or cookie != MAGIC:
        return None
    if longueur % 4 or len(data) != _ENTETE.size + longueur:
        return None
    return txid


def binding_success(txid, host, port):
    """La réponse Binding de succès de la transaction `txid` : un seul
    attribut XOR-MAPPED-ADDRESS qui porte `host:port`, le port masqué par
    les 16 bits hauts de MAGIC et l'adresse par MAGIC entier. ValueError
    pour une adresse qui n'est pas IPv4 : le répondeur n'écoute qu'en
    IPv4."""
    adresse = ipaddress.ip_address(host)
    if adresse.version != 4:
        raise ValueError(f"IPv4 only: {host}")
    valeur = struct.pack(
        "!BBHI",
        0,
        FAMILY_IPV4,
        port ^ (MAGIC >> 16),
        int(adresse) ^ MAGIC,
    )
    attribut = struct.pack("!HH", XOR_MAPPED_ADDRESS, len(valeur)) + valeur
    return _ENTETE.pack(BINDING_SUCCESS, len(attribut), MAGIC, txid) + attribut


def _request(txid):
    return _ENTETE.pack(BINDING_REQUEST, 0, MAGIC, txid)


def probe(host, port, timeout=1.0):
    """Vrai quand `host:port` répond en UDP à une requête Binding par un
    succès de la même transaction, dans les `timeout` secondes. Le socket
    connecté reçoit l'ICMP « port injoignable » comme une erreur : un port
    fermé rend faux sans attendre."""
    txid = os.urandom(12)
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as prise:
            prise.settimeout(timeout)
            prise.connect((host, port))
            prise.send(_request(txid))
            reponse = prise.recv(_TAILLE_MAX)
    except OSError:
        return False
    if len(reponse) < _ENTETE.size:
        return False
    genre, _longueur, cookie, recu = _ENTETE.unpack_from(reponse)
    return genre == BINDING_SUCCESS and cookie == MAGIC and recu == txid


def _bind(host, port):
    """Le socket UDP IPv4 lié à `host:port` ; OSError quand le port est
    pris ou que l'adresse n'est pas sur l'hôte."""
    prise = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        prise.bind((host, port))
    except BaseException:
        prise.close()
        raise
    return prise


def _answer(prise, stop):
    """La boucle de serve sur le socket lié `prise`."""
    if stop is not None:
        prise.settimeout(_POLL)
    while stop is None or not stop.is_set():
        try:
            data, source = prise.recvfrom(_TAILLE_MAX)
        except OSError:
            # l'échéance de _POLL, ou une erreur d'un datagramme
            continue
        txid = parse_binding_request(data)
        if txid is None:
            continue
        try:
            prise.sendto(binding_success(txid, source[0], source[1]), source)
        except (OSError, ValueError):
            continue


def serve(host, port, stop=None):
    """Répond aux requêtes Binding reçues sur `host:port` en UDP jusqu'à
    ce que `stop` (un threading.Event, regardé toutes les _POLL secondes)
    soit posé, ou sans fin sans lui.

    Chaque requête valide reçoit binding_success vers sa source ; tout
    autre datagramme, et toute erreur d'envoi, sont ignorés. Une erreur de
    bind remonte (OSError)."""
    with _bind(host, port) as prise:
        _answer(prise, stop)


def main(argv=None):
    """Point d'entrée : `--host` (obligatoire) et `--port` (3478 par
    défaut). Annonce l'écoute une fois le port lié, puis sert jusqu'à son
    arrêt par un signal. Rend 1 quand le bind échoue, après l'avoir dit
    sur stderr."""
    parser = argparse.ArgumentParser(description="Bench STUN Binding responder")
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, default=3478)
    options = parser.parse_args(argv)
    try:
        prise = _bind(options.host, options.port)
    except OSError as e:
        print(f"STUN: udp {options.host}:{options.port}: {e}", file=sys.stderr)
        return 1
    with prise:
        print(f"STUN listening on udp {options.host}:{options.port}", flush=True)
        _answer(prise, None)
    return 0


if __name__ == "__main__":
    sys.exit(main())
