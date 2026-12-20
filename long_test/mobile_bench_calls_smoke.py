#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Deux clients web d'Odoo 18 s'appellent-ils sur le banc ?

Deux pairs web du banc (mobile_bench_callpeer), `a` en `bench_peer` et `b`
en `bench_emu`, chacun dans son Chromium sans écran, jouent un appel
complet contre l'Odoo du banc qui tourne, sans téléphone ni adb :

1. `a` appelle dans « Bench chat » (un groupe : rejoindre l'appel fait
   sonner les autres membres) ; `b` sonne dans les 10 s ;
2. `b` décroche ; dans les 15 s, les deux connexions sont établies et
   reçoivent de l'audio ;
3. pendant 20 s, chaque côté reçoit au moins 800 paquets audio (50 par
   seconde, 80 %) et son énergie audio croît ;
4. `a` coupe son micro puis raccroche ; sa session quitte l'état de `b`
   dans les 10 s ; `b` raccroche ;
5. dans la conversation directe `bench_peer`–`bench_emu`, `a` appelle,
   `b` sonne ; `a` reçoit l'ajout de `b` aux membres invités, `/mail/data`
   de `b` porte l'invitation, les invités et la session de `a` ; `b`
   refuse ; `a` reçoit le retrait de `b` des invités et reste seul dans
   l'appel, puis raccroche.

Avec `--capture <dossier>`, les échanges capturés deviennent les dix-sept
fichiers de référence (FIXTURES) du protocole d'appel, le SDP raccourci
par shorten_sdp, chaque adresse IP remplacée par une adresse de
documentation (192.0.2.0/24, 2001:db8::/32), et chaque jeton, uuid
d'invitation, csrf ou mot de passe remplacé par « <redacted> ».

Il vit dans `long_test/` : il lui faut l'Odoo du banc démarré, sur une
base qui porte `bench_emu` et les conversations d'appel, et un Chromium.
L'écran du banc, ouvert par TODO › Exécution › Mobile › « Banc d'essai
mobile (TUI) » ou par `ECRAN_DU_BANC` depuis la racine d'ERPLibre, démarre
cet Odoo par la touche s de son onglet 1 Serveur, et la touche c du
même onglet crée les mots de passe des utilisateurs du banc dans
bench.env.
`--root` nomme le checkout qui porte `odoo18.0/` et le banc ; le code
exécuté reste celui du checkout qui porte ce script. Il ne lit la base
que par des SELECT, et n'écrit que sous `cache/mobile_bench/` de la
racine et dans le dossier de `--capture`.

```
.venv.erplibre/bin/python long_test/mobile_bench_calls_smoke.py \\
  --root <checkout> --capture cache/mobile_bench/call_fixtures
```

Code de sortie : 0 quand tout passe, 1 sur un échec, 2 sur un refus.
"""

import argparse
import ipaddress
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.todo import mobile_bench as mb  # noqa: E402
from script.todo import mobile_bench_callpeer as cp  # noqa: E402
from script.todo import mobile_bench_server as srv  # noqa: E402

#: L'écran du banc lancé seul, depuis la racine d'ERPLibre : la commande
#: que lance l'entrée « Mobile test bench (TUI) » du menu Mobile de TODO.
ECRAN_DU_BANC = ".venv.erplibre/bin/python script/todo/mobile_bench_tui.py"
#: Les deux lignes, en retrait, qui suivent un refus qui nomme une touche
#: de l'écran du banc : l'entrée de TODO qui ouvre l'écran, puis la
#: commande qui l'ouvre seul.
OUVRIR_LE_BANC = (
    "\n  bench screen: TODO › Execute › Mobile › Mobile test bench (TUI)"
    f"\n  or, from the ERPLibre root: {ECRAN_DU_BANC}"
)

FIXTURES = (
    "join_call_first.json",
    "join_call_second.json",
    "notify_call_members.json",
    "peer_notification_offer.json",
    "peer_notification_answer.json",
    "peer_notification_ice.json",
    "record_insert_rtc_add.json",
    "record_insert_rtc_delete.json",
    "record_insert_inviting.json",
    "record_insert_inviting_cleared.json",
    "update_and_broadcast.json",
    "datachannel_info.json",
    "datachannel_broadcast.json",
    "ping.json",
    "record_insert_invited_add.json",
    "record_insert_invited_delete.json",
    "mail_data_ringing.json",
)

#: Paquets audio par seconde d'Opus à 20 ms, et la part exigée.
PAQUETS_PAR_SECONDE = 50
PART_EXIGEE = 0.8
ECHANTILLON = 20

#: Le ping d'un appel part toutes les 30 s : un appel capturé dure au
#: moins ceci, pour en tenir un.
DUREE_POUR_UN_PING = 32

_SDP_GARDEE = re.compile(
    r"^(v=|m=|a=mid:|a=sctp-port|a=(sendrecv|recvonly|sendonly|inactive)$)"
)
_IPV4 = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])")
_IPV6 = re.compile(r"(?<![\w:])([0-9a-fA-F]{0,4}(?::[0-9a-fA-F]{0,4}){2,7})(?![\w:])")

#: Clés dont la valeur, quand c'est une chaîne, ouvre un accès : jeton
#: d'avatar, uuid d'invitation d'un canal, csrf, session HTTP, mot de
#: passe. Un id de session d'appel est un entier et reste.
_SECRETE = re.compile(
    r"(token|csrf|password|passwd|secret|uuid|session_id)$", re.IGNORECASE
)
RETIRE = "<redacted>"


class Echec(Exception):
    """Une condition de l'essai n'est pas tenue."""


def dire(texte):
    print(texte, flush=True)


def shorten_sdp(text):
    """Le SDP `text` réduit à ses lignes `v=`, `m=`, `a=mid:`,
    `a=sctp-port` et de sens (`a=sendrecv`, `recvonly`, `sendonly`,
    `inactive`), dans l'ordre, avec la fin de ligne du texte (CRLF ou
    LF) et sa fin de ligne finale s'il en a une."""
    fin = "\r\n" if "\r\n" in text else "\n"
    lignes = text.split(fin)
    gardees = [ligne for ligne in lignes if ligne and _SDP_GARDEE.match(ligne)]
    return fin.join(gardees) + (fin if lignes and lignes[-1] == "" else "")


class Masque:
    """Remplace chaque adresse IP par une adresse de documentation, la
    même pour la même adresse : 127.0.0.1 et 0.0.0.0 restent, une IPv4 devient
    192.0.2.<n>, une IPv6 2001:db8::<n>."""

    def __init__(self):
        self._v4 = {}
        self._v6 = {}

    def _ipv4(self, trouve):
        texte = trouve.group(1)
        try:
            adresse = ipaddress.IPv4Address(texte)
        except ValueError:
            return texte
        if texte in ("127.0.0.1", "0.0.0.0") or adresse in ipaddress.ip_network(
            "192.0.2.0/24"
        ):
            return texte
        if texte not in self._v4:
            self._v4[texte] = f"192.0.2.{100 + len(self._v4)}"
        return self._v4[texte]

    def _ipv6(self, trouve):
        texte = trouve.group(1)
        try:
            adresse = ipaddress.IPv6Address(texte)
        except ValueError:
            return texte
        if adresse in ipaddress.ip_network("2001:db8::/32") or adresse.is_unspecified:
            return texte
        if texte not in self._v6:
            self._v6[texte] = f"2001:db8::{100 + len(self._v6):x}"
        return self._v6[texte]

    def texte(self, valeur):
        return _IPV6.sub(self._ipv6, _IPV4.sub(self._ipv4, valeur))


def nettoyer(valeur, masque):
    """Une copie de `valeur` (JSON) pour un fichier de référence : chaque
    SDP raccourci (shorten_sdp), chaque adresse IP masquée (Masque), et le
    même traitement à l'intérieur des chaînes qui portent du JSON, réécrites
    comme JSON.stringify (sans espaces). L'horodatage `t` de la capture
    part ; la chaîne d'une clé secrète (_SECRETE) devient RETIRE."""
    if isinstance(valeur, dict):
        return {
            k: RETIRE
            if isinstance(v, str) and _SECRETE.search(k)
            else nettoyer(v, masque)
            for k, v in valeur.items()
            if k != "t"
        }
    if isinstance(valeur, list):
        return [nettoyer(v, masque) for v in valeur]
    if isinstance(valeur, str):
        if valeur.startswith("v=0"):
            return masque.texte(shorten_sdp(valeur))
        if valeur[:1] in "{[":
            try:
                dedans = json.loads(valeur)
            except ValueError:
                return masque.texte(valeur)
            return json.dumps(
                nettoyer(dedans, masque), separators=(",", ":"), ensure_ascii=False
            )
        return masque.texte(valeur)
    return valeur


# ─── Lecture des captures ─────────────────────────────────────────────────


def _ids(valeur, commandes=("ADD",)):
    """Les ids que porte `valeur`, un champ relationnel du Store : un id,
    un dict qui a `id`, une liste, ou des commandes `[["ADD", [...]]]` dont
    seules celles de `commandes` comptent."""
    if isinstance(valeur, bool) or valeur is None:
        return set()
    if isinstance(valeur, int):
        return {valeur}
    if isinstance(valeur, dict):
        return {valeur["id"]} if isinstance(valeur.get("id"), int) else set()
    if isinstance(valeur, list):
        if len(valeur) == 2 and isinstance(valeur[0], str):
            return _ids(valeur[1], commandes) if valeur[0] in commandes else set()
        ids = set()
        for element in valeur:
            ids |= _ids(element, commandes)
        return ids
    return set()


def rpcs(journal, route):
    return [e for e in journal if e.get("kind") == "rpc" and route in e.get("url", "")]


def bus(journal, genre):
    return [e for e in journal if e.get("kind") == "bus" and e.get("type") == genre]


def canaux_inseres(entree, channel_id=None):
    """Les fiches `discuss.channel` d'une entrée `mail.record/insert`, de
    `channel_id` seulement quand il est donné."""
    fiches = (entree.get("payload") or {}).get("discuss.channel") or []
    return [
        f
        for f in fiches
        if isinstance(f, dict) and (channel_id is None or f.get("id") == channel_id)
    ]


def insertion(journal, critere, channel_id=None):
    """La première entrée `mail.record/insert` de `journal` dont une fiche
    de canal (de `channel_id`) satisfait `critere(fiche)`, ou None."""
    for entree in bus(journal, "mail.record/insert"):
        if any(critere(f) for f in canaux_inseres(entree, channel_id)):
            return entree
    return None


def _commande(valeur, nom, ident):
    """Vrai quand le champ `valeur` porte la commande `nom` sur `ident`."""
    return ident in _ids(valeur, (nom,))


def _evenements(entree):
    evenements = []
    for contenu in (entree.get("payload") or {}).get("notifications") or []:
        try:
            evenements.append(json.loads(contenu).get("event"))
        except (TypeError, ValueError, AttributeError):
            evenements.append(None)
    return evenements


def notification_pair(journal, evenement):
    """La notification de bus `peer_notification` de `journal` qui porte
    `evenement` (offer, answer, ice-candidate) : la première qui ne porte
    que lui, sinon la première qui le porte parmi d'autres (le lot de 100
    ms en mêle). None quand aucune ne le porte."""
    entrees = bus(journal, "discuss.channel.rtc.session/peer_notification")
    for entree in entrees:
        evenements = _evenements(entree)
        if evenements and set(evenements) == {evenement}:
            return entree
    for entree in entrees:
        if evenement in _evenements(entree):
            return entree
    return None


def canal_de_donnees(journal, evenement):
    for entree in journal:
        if entree.get("kind") in ("dc_send", "dc_message"):
            donnees = entree.get("data")
            if isinstance(donnees, dict) and donnees.get("event") == evenement:
                return entree
    return None


# ─── L'essai ──────────────────────────────────────────────────────────────


class Essai:
    """Les deux pairs et ce qu'ils ont capturé, accumulé à chaque lecture."""

    def __init__(self, peers, sleep=time.sleep, clock=time.monotonic):
        self.peers = peers
        self.journaux = {"a": [], "b": []}
        self.mail_data = None
        self._sleep = sleep
        self._clock = clock

    def run(self, pair, commande, **args):
        try:
            return self.peers.run(pair, commande, args)
        except (cp.PageError, cp.CdpError) as e:
            raise Echec(f"{pair} {commande}: {e}") from e

    def relever(self, pair):
        """Le journal de `pair`, après y avoir versé ses nouvelles entrées."""
        self.journaux[pair].extend(self.run(pair, "capture", action="dump")["entries"])
        return self.journaux[pair]

    def pause(self, secondes):
        self._sleep(secondes)

    def attendre(self, quoi, condition, delai, pas=0.5):
        limite = self._clock() + delai
        while True:
            valeur = condition()
            if valeur:
                return valeur
            if self._clock() > limite:
                raise Echec(f"{quoi}: not within {delai:g} s")
            self._sleep(pas)

    def audio(self, pair):
        """(paquets reçus, énergie reçue, au moins une connexion établie) :
        les deux sommes portent sur les connexions établies de `pair`."""
        connexions = self.run(pair, "stats")["connections"]
        etablies = [
            c
            for c in connexions
            if c.get("iceConnectionState") in ("connected", "completed")
        ]
        return (
            sum(c.get("packetsReceived", 0) for c in etablies),
            sum(c.get("totalAudioEnergy", 0) for c in etablies),
            bool(etablies),
        )


def identifiants(run):
    """(id de « Bench chat », id de la conversation directe
    bench_peer–bench_emu, id du membre bench_emu de celle-ci), lus par
    SELECT. Echec quand la base ne les a pas : elle date d'avant les
    conversations d'appel."""
    groupe = srv.psql(
        "SELECT id FROM discuss_channel WHERE channel_type = 'group'"
        " AND name = :'nom' ORDER BY id LIMIT 1",
        db=mb.DB,
        run=run,
        variables={"nom": mb.CHANNEL},
    )
    directe = srv.psql(
        "SELECT m.channel_id FROM discuss_channel_member m"
        " JOIN discuss_channel c ON c.id = m.channel_id AND c.channel_type = 'chat'"
        " JOIN res_users u ON u.partner_id = m.partner_id"
        " GROUP BY m.channel_id"
        " HAVING array_agg(u.login::text ORDER BY u.login)"
        " = string_to_array(:'paire', ',')"
        " ORDER BY m.channel_id LIMIT 1",
        db=mb.DB,
        run=run,
        variables={"paire": "bench_emu,bench_peer"},
    )
    if not groupe or not directe:
        raise mb.BenchError(
            f"{mb.DB} has no {mb.CHANNEL!r} group or bench_peer–bench_emu chat;"
            " it predates the call users: reset the database (tab 1 Server,"
            " key r; it is copied again from the template, and what was"
            " written in it since is lost), then run this again" + OUVRIR_LE_BANC
        )
    membre = srv.psql(
        "SELECT m.id FROM discuss_channel_member m"
        " JOIN res_users u ON u.partner_id = m.partner_id"
        " WHERE m.channel_id = :'canal' AND u.login = 'bench_emu'",
        db=mb.DB,
        run=run,
        variables={"canal": directe},
    )
    return int(groupe), int(directe), int(membre)


def tours(essai, groupe, directe, membre_b, capture):
    """Les cinq tours de l'essai ; Echec au premier qui ne tient pas."""
    run = essai.run
    dire("round 1: a calls in the group, b rings")
    run("a", "login", user="bench_peer")
    run("b", "login", user="bench_emu")
    run("a", "capture", action="start")
    run("b", "capture", action="start")
    run("a", "open", channel_id=groupe)
    debut_appel = time.monotonic()
    run("a", "call", channel_id=groupe, kind="voice")
    essai.attendre("b rings", lambda: groupe in run("b", "state")["ringing"], 10)

    dire("round 2: b answers, both connect and receive audio")
    run("b", "accept")

    def connectes():
        mesures = [essai.audio(p) for p in ("a", "b")]
        return all(etablie and paquets > 0 for paquets, _e, etablie in mesures)

    essai.attendre("both connected with inbound audio", connectes, 15)

    dire(f"round 3: {ECHANTILLON} s of audio both ways")
    avant = {p: essai.audio(p) for p in ("a", "b")}
    essai.pause(ECHANTILLON)
    apres = {p: essai.audio(p) for p in ("a", "b")}
    minimum = PAQUETS_PAR_SECONDE * ECHANTILLON * PART_EXIGEE
    for p in ("a", "b"):
        paquets = apres[p][0] - avant[p][0]
        energie = apres[p][1] - avant[p][1]
        dire(f"  {p}: +{paquets} packets, +{energie:.4f} energy")
        if paquets < minimum or energie <= 0:
            raise Echec(
                f"{p} inbound audio: {paquets} packets (>= {minimum:g} wanted),"
                f" energy +{energie:.4f} (> 0 wanted)"
            )

    dire("round 4: a mutes and hangs up, b sees the session go")
    if capture:
        reste = DUREE_POUR_UN_PING - (time.monotonic() - debut_appel)
        if reste > 0:
            essai.pause(reste)
    run("a", "mute")
    session_a = run("a", "state")["selfSessionId"]
    essai.attendre(
        "a's update_and_broadcast",
        lambda: rpcs(essai.relever("a"), "/mail/rtc/session/update_and_broadcast"),
        5,
    )
    run("a", "hangup")
    essai.attendre(
        "a's session gone from b",
        lambda: session_a not in run("b", "state")["sessionIds"],
        10,
    )
    run("b", "hangup")

    dire("round 5: a calls in the direct chat, b rings then declines")
    run("a", "open", channel_id=directe)
    run("a", "call", channel_id=directe, kind="voice")
    session_a = run("a", "state")["selfSessionId"]
    essai.attendre(
        "b rings in the direct chat",
        lambda: directe in run("b", "state")["ringing"],
        10,
    )
    essai.attendre(
        "a sees b invited",
        lambda: insertion(
            essai.relever("a"),
            lambda f: _commande(f.get("invitedMembers"), "ADD", membre_b),
            directe,
        ),
        10,
    )
    reponse = run("b", "mail_data")["result"]
    essai.mail_data = reponse
    fiches = [
        f
        for f in (reponse or {}).get("discuss.channel") or []
        if isinstance(f, dict) and f.get("id") == directe
    ]
    if not fiches:
        raise Echec("b's /mail/data has no direct chat")
    fiche = fiches[0]
    for champ in ("rtcInvitingSession", "invitedMembers", "rtcSessions"):
        if not fiche.get(champ):
            raise Echec(f"b's /mail/data: the direct chat has no {champ}")
    if session_a not in _ids(fiche["rtcSessions"]):
        raise Echec(f"b's /mail/data: session {session_a} not in rtcSessions")
    run("b", "decline")
    essai.attendre(
        "a sees b's invitation withdrawn",
        lambda: insertion(
            essai.relever("a"),
            lambda f: _commande(f.get("invitedMembers"), "DELETE", membre_b),
            directe,
        ),
        10,
    )
    seules = run("a", "state")["sessionIds"]
    if seules != [session_a]:
        raise Echec(f"a's sessions after the decline: {seules} != [{session_a}]")
    run("a", "hangup")
    essai.relever("a")
    essai.relever("b")


def choisir(essai, groupe, directe, membre_b):
    """{fichier: entrée} des dix-sept fichiers de référence ; Echec qui
    nomme ceux que la capture ne tient pas."""
    ja, jb = essai.journaux["a"], essai.journaux["b"]
    tous = ja + jb

    def premier(liste):
        return liste[0] if liste else None

    choix = {
        "join_call_first.json": premier(rpcs(ja, "/mail/rtc/channel/join_call")),
        "join_call_second.json": premier(rpcs(jb, "/mail/rtc/channel/join_call")),
        "notify_call_members.json": premier(
            rpcs(ja, "/mail/rtc/session/notify_call_members")
        ),
        "peer_notification_offer.json": notification_pair(tous, "offer"),
        "peer_notification_answer.json": notification_pair(tous, "answer"),
        "peer_notification_ice.json": notification_pair(tous, "ice-candidate"),
        "record_insert_rtc_add.json": insertion(
            jb, lambda f: _ids(f.get("rtcSessions")), groupe
        ),
        "record_insert_rtc_delete.json": insertion(
            jb, lambda f: _ids(f.get("rtcSessions"), ("DELETE",)), groupe
        ),
        "record_insert_inviting.json": insertion(
            jb, lambda f: bool(f.get("rtcInvitingSession")), groupe
        ),
        "record_insert_inviting_cleared.json": insertion(
            jb,
            lambda f: "rtcInvitingSession" in f and not f["rtcInvitingSession"],
            groupe,
        ),
        "update_and_broadcast.json": premier(
            rpcs(ja, "/mail/rtc/session/update_and_broadcast")
        ),
        "datachannel_info.json": canal_de_donnees(ja, "info"),
        "datachannel_broadcast.json": canal_de_donnees(ja, "broadcast"),
        "ping.json": premier(rpcs(ja, "/discuss/channel/ping"))
        or premier(rpcs(jb, "/discuss/channel/ping")),
        "record_insert_invited_add.json": insertion(
            ja,
            lambda f: _commande(f.get("invitedMembers"), "ADD", membre_b),
            directe,
        ),
        "record_insert_invited_delete.json": insertion(
            ja,
            lambda f: _commande(f.get("invitedMembers"), "DELETE", membre_b),
            directe,
        ),
        "mail_data_ringing.json": essai.mail_data,
    }
    manquants = [nom for nom in FIXTURES if not choix.get(nom)]
    if manquants:
        raise Echec(f"capture holds no {', '.join(manquants)}")
    return choix


def ecrire(dossier, choix):
    """Écrit chaque fichier de référence, nettoyé (voir nettoyer), avec un
    seul masque d'adresses pour tous : une adresse garde le même
    remplaçant d'un fichier à l'autre."""
    dossier.mkdir(parents=True, exist_ok=True)
    masque = Masque()
    for nom in FIXTURES:
        texte = json.dumps(nettoyer(choix[nom], masque), indent=2, ensure_ascii=False)
        (dossier / nom).write_text(texte + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--root",
        type=Path,
        default=RACINE,
        help="ERPLibre checkout that holds odoo18.0/ and the bench",
    )
    parser.add_argument(
        "--capture", type=Path, help="write the seventeen fixtures to this directory"
    )
    parser.add_argument("--chromium", default=shutil.which("chromium"))
    args = parser.parse_args(argv)
    p = mb.paths(args.root.resolve())
    capture = args.capture
    if capture is not None and not capture.is_absolute():
        capture = p.root / capture
    try:
        etat, probleme = mb.load_state(p.state)
        base = f"http://127.0.0.1:{etat['ports']['odoo']}"
        if not srv.health_odoo(base):
            raise mb.BenchError(
                f"the bench Odoo does not answer on {base}: start the bench"
                " (tab 1 Server, key s), then run this again" + OUVRIR_LE_BANC
            )
        secrets, probleme = mb.load_env(p.env)
        if probleme:
            raise mb.BenchError(probleme)
        utilisateurs = cp.users_from_env(secrets)
        manquants = {"bench_peer", "bench_emu"} - set(utilisateurs)
        if manquants:
            raise mb.BenchError(
                f"bench.env has no password for {', '.join(sorted(manquants))}:"
                " create them (tab 1 Server, key c), then run this again"
                + OUVRIR_LE_BANC
            )
        if not args.chromium:
            raise mb.BenchError("chromium is not in PATH")
        groupe, directe, membre_b = identifiants(subprocess.run)
    except mb.BenchError as e:
        dire(f"refused: {e}")
        return 2

    dire(f"group {groupe}, direct chat {directe}, b's member {membre_b}")
    peers = cp.CallPeers(
        base,
        utilisateurs,
        mb.DB,
        cp.make_driver,
        cp.ChromiumFactory(p.cache / "callpeer_smoke", args.chromium),
    )
    essai = Essai(peers)
    code = 0
    try:
        tours(essai, groupe, directe, membre_b, capture is not None)
        if capture is not None:
            ecrire(capture, choisir(essai, groupe, directe, membre_b))
            dire(f"{len(FIXTURES)} fixtures written to {capture}")
    except (Echec, ValueError, OSError) as e:
        dire(f"FAILED: {e}")
        code = 1
    finally:
        for pair in ("a", "b"):
            try:
                peers.run(pair, "hangup", {})
            except Exception:  # noqa: BLE001 - nettoyage au mieux
                pass
        peers.close_all()
    dire("ok" if code == 0 else "failed")
    return code


if __name__ == "__main__":
    sys.exit(main())
