#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le banc d'essai mobile local : la façade que l'interface pilote.

Bench compose mobile_bench (le cœur pur) et mobile_bench_server (bases et
processus) en actions d'un mot : créer, remettre à zéro, supprimer,
démarrer, arrêter, changer de schéma, réémettre le certificat, récupérer
le module, suivre un changement d'adresse LAN. Avec mobile_adb et
mobile_bench_phone, il pilote aussi les appareils : connexion du
téléphone par Wi-Fi et sa reconnexion, APK du banc, autorité, prérequis
des notifications, émulateurs et scénarios. L'interface Textual
(mobile_bench_tui) n'appelle que Bench, que ses tests remplacent par un
faux.

Les commandes adb d'une action passent au journal sous « adb », la
compilation sous « build », run.py sous « run.py ». Chaque run.py laisse en
plus son propre journal, `cache/mobile_bench/runs/` (voir
mobile_bench_phone.RunLog), que `last_run_log` nomme. Les sondes que
l'interface relance à chaque tick (appareils, WebView, AVD, présence de
bench_setup) n'y figurent pas. Une action d'appareil qui échoue lève
BenchError sans toucher `last_error`, qui ne décrit que les serveurs.

Chaque commande qu'une action lance passe par le `run` ou le `popen`
injecté, enveloppé : sa ligne de commande exacte part d'abord au journal,
`log(source, ligne)`, sous la source « bench », chaque valeur de
`bench.env` remplacée par `***`. Les sondes de status() (psql, git,
openssl, ip, santé http) n'y figurent pas : elles tournent à chaque tick
de l'interface et noieraient le journal. poll_logs() verse au même
journal les lignes nouvelles des journaux d'Odoo, de ntfy et des deux
mandataires, chacune sous sa source.

La compilation de l'APK et les run.py se lancent dans leur propre
session. L'appelant qui veut pouvoir les arrêter les entoure d'un bloc
cancellable(jeton) : cancel(jeton) arrête alors le groupe de processus de
celui qui tourne dans ce bloc, et rien hors de lui.

Les actions lèvent mobile_bench.BenchError, dont le message s'affiche tel
quel. status() ne lève jamais : un échec y devient un problème. Un
`state.json` ou un `bench.env` illisible se lit par défaut dans status(),
et toute action qui devrait le réécrire refuse en le nommant : le fichier
reste tel quel, pour que l'utilisateur le voie.
"""

import contextlib
import dataclasses
import ipaddress
import os
import re
import shlex
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

from script.todo import mobile_adb
from script.todo import mobile_bench as mb
from script.todo import mobile_bench_phone as ph
from script.todo import mobile_bench_server as srv
from script.todo import mobile_bench_stun as stun

#: Les sources du journal, dans l'ordre du filtre de l'interface.
LOG_SOURCES = (
    "bench",
    "odoo",
    "ntfy",
    "proxy_http",
    "proxy_https",
    "adb",
    "build",
    "run.py",
)

#: Les fichiers que poll_logs suit sous `cache/mobile_bench/log/`, et la
#: source de chacun.
LOG_FILES = (
    ("odoo", "odoo.log"),
    ("odoo", "odoo.out"),
    ("ntfy", "ntfy.out"),
    ("proxy_http", "proxy_http.out"),
    ("proxy_https", "proxy_https.out"),
)

#: Ce que poll_logs lit au plus d'un fichier à chaque appel ; le reste
#: attend l'appel suivant.
LOG_CHUNK = 256 * 1024

#: Une adresse de la plage réservée à la documentation : jamais locale,
#: elle fait répondre à `ip route get` la source de la route par défaut.
ROUTE_PROBE = "192.0.2.1"

#: La durée, en secondes, pendant laquelle status() garde une lecture git
#: (référence du module, commit d'Odoo) ; une action qui les change vide
#: ce cache.
CACHE_SECONDS = 60.0

CA_STATES = ("unknown", "confirmed", "not installed")

#: Les services du banc, par leur nom de pidfile, dans l'ordre où
#: BenchStatus.degraded les nomme.
SERVICES = (
    "odoo",
    srv.PROXIES["http"],
    srv.PROXIES["https"],
    "ntfy",
    "stun",
    "callpeer",
)

#: Une valeur de `bench.env` plus courte n'est pas masquée dans le
#: journal : elle se confondrait avec des mots ordinaires.
_MASQUE_MIN = 8

#: Le temps, en secondes, que cancel laisse au groupe après SIGTERM avant
#: SIGKILL.
CANCEL_GRACE = 5.0

#: Le message d'une compilation ou d'un run annulé avant son lancement.
CANCELLED = "cancelled before it started"

#: Les ports que l'appareil joint, dans l'ordre où reachability les rend ;
#: celui d'Odoo n'écoute que la boucle locale.
LAN_PORTS = ("http", "https", "ntfy_http", "ntfy_https")

#: Le scénario qui lit les notifications poussées : il exige ntfy en marche
#: et le lien de configuration.
CHAT_PUSH = "chat_push"

#: Les scénarios qui collent ou lisent le lien ntfy : sans jeton d'accès,
#: ils ne partent pas.
_SCENARIOS_NTFY = (CHAT_PUSH, mb.BENCH_SETUP)

#: Les marques d'un certificat refusé dans la sortie de run.py : celles
#: de ssl de Python, de Chromium (la WebView) et d'OkHttp.
_RE_TLS = re.compile(
    r"CERTIFICATE_VERIFY_FAILED|certificate verify failed"
    r"|SSLCertVerificationError|ERR_CERT_|ERR_SSL_|SSLHandshakeException"
    r"|Trust anchor for certification path not found",
    re.I,
)


def tls_failure(lines):
    """Vrai quand une ligne de `lines` dit un certificat refusé : le
    téléphone ou le client JSON-RPC ne fait pas confiance à l'autorité du
    banc."""
    return any(_RE_TLS.search(ligne) for ligne in lines)


def _silence(_source, _ligne):
    pass


def _module_de(valeur):
    """Le ModuleSource que `state.json` retient, ou None."""
    if not isinstance(valeur, dict):
        return None
    try:
        return mb.ModuleSource(
            sha=str(valeur["sha"]),
            subject=str(valeur.get("subject", "")),
            version=str(valeur.get("version", "")),
        )
    except KeyError:
        return None


def _ip_du_telephone(etat):
    """L'IPv4 de l'adresse adb retenue dans `etat`, ou None (pas
    d'adresse, ou un nom d'hôte)."""
    memoire = etat.get("adb")
    adresse = mobile_adb.remembered_address(
        memoire if isinstance(memoire, dict) else {}
    )
    if not adresse:
        return None
    hote = adresse.rsplit(":", 1)[0]
    try:
        return str(ipaddress.IPv4Address(hote))
    except ValueError:
        return None


class Bench:
    """Le banc sous la racine de checkout `root`.

    `run` et `popen` ont la signature de subprocess.run et
    subprocess.Popen ; `log(source, ligne)` reçoit le journal, et
    l'interface le remplace une fois montée. `busy` vaut « building
    template » ou « starting » pendant l'action qui l'annonce, que status()
    rapporte comme état du serveur. `phone_state` est le dernier statut de
    connexion du téléphone ; `last_error`, le message du dernier échec
    d'action, effacé par la réussite suivante ; `last_run_log`, le journal
    du dernier run.py lancé, None quand le dernier run a été refusé avant
    son lancement. `kill` a la signature
    d'os.killpg : cancel l'adresse au groupe du processus en cours."""

    def __init__(
        self,
        root,
        run=subprocess.run,
        popen=subprocess.Popen,
        log=None,
        kill=os.killpg,
    ):
        self.root = Path(root)
        self.p = mb.paths(self.root)
        self._run_brut = run
        self._popen_brut = popen
        self._kill = kill
        self.log = log or _silence
        self.busy = None
        self.phone_state = ""
        self.last_error = None
        self.last_run_log = None
        # (identité de bench.env, valeurs à masquer), voir _a_masquer.
        self._secrets_lus = None
        self._cache = {}
        self._positions = {}
        # Le jeton du bloc cancellable ouvert, le processus que cancel y
        # arrête et l'annulation demandée ; le verrou les lit et les écrit
        # ensemble, l'interface appelant cancel depuis un autre fil que
        # l'action.
        self._verrou = threading.Lock()
        self._jeton = None
        self._processus = None
        self._annulation = False
        # Vrai quand cancel a signalé un processus du bloc ouvert.
        self._arret = False

    # ─── Journal ─────────────────────────────────────────────────────────

    def _a_masquer(self):
        """Les valeurs de `bench.env` que _masquer remplace, les plus
        longues d'abord. Le fichier ne se relit que quand son identité
        change (appareil, inode, date de modification, taille) : chaque
        ligne d'un run ou d'une action coûte un stat, et un secret que
        l'action écrit (le jeton ntfy) se masque dès la ligne suivante.
        Fichier absent : aucune valeur."""
        try:
            s = self.p.env.stat()
            cle = (s.st_dev, s.st_ino, s.st_mtime_ns, s.st_size)
        except OSError:
            cle = None
        garde = self._secrets_lus
        if garde is not None and garde[0] == cle:
            return garde[1]
        valeurs = {}
        if cle is not None:
            valeurs, _probleme = mb.load_env(self.p.env)
        secrets = sorted(
            (v for v in valeurs.values() if len(v) >= _MASQUE_MIN),
            key=len,
            reverse=True,
        )
        # Un seul tuple : un autre fil lit la paire entière ou l'ancienne.
        self._secrets_lus = (cle, secrets)
        return secrets

    def _masquer(self, texte):
        for valeur in self._a_masquer():
            texte = texte.replace(valeur, "***")
        return texte

    def _journal(self, source, ligne, masquee=False):
        """Pose `ligne` au journal sous `source`, valeurs secrètes
        masquées, sauf quand `masquee` dit qu'elle l'est déjà. Un journal
        qui lève (interface fermée) n'arrête pas l'action en cours."""
        with contextlib.suppress(Exception):
            self.log(source, str(ligne) if masquee else self._masquer(str(ligne)))

    def _enveloppe(self, source, brut):
        """`brut` (un `run` ou un `popen`) dont chaque ligne de commande
        part d'abord au journal sous `source`."""

        def lancer(argv, **kw):
            self._journal(source, "$ " + shlex.join(str(a) for a in argv))
            return brut(argv, **kw)

        return lancer

    def _run(self, argv, **kw):
        return self._enveloppe("bench", self._run_brut)(argv, **kw)

    def _popen(self, argv, **kw):
        return self._enveloppe("bench", self._popen_brut)(argv, **kw)

    def _run_adb(self, argv, **kw):
        return self._enveloppe("adb", self._run_brut)(argv, **kw)

    def poll_logs(self):
        """Verse au journal les lignes complètes écrites depuis l'appel
        précédent dans chacun de LOG_FILES, sous sa source.

        Au premier regard sur un fichier, seules ses srv.LOG_TAIL dernières
        lignes passent. Un fichier raccourci (rotation, troncature) se
        relit depuis son début ; une ligne sans fin attend l'appel
        suivant."""
        for source, nom in LOG_FILES:
            fichier = self.p.log / nom
            try:
                taille = fichier.stat().st_size
            except OSError:
                self._positions.pop(fichier, None)
                continue
            debut = self._positions.get(fichier)
            premier = debut is None
            if premier:
                debut = max(0, taille - LOG_CHUNK)
            elif taille < debut:
                debut = 0
            if taille == debut:
                self._positions[fichier] = debut
                continue
            try:
                with open(fichier, "rb") as f:
                    f.seek(debut)
                    brut = f.read(min(LOG_CHUNK, taille - debut))
            except OSError:
                continue
            fin = brut.rfind(b"\n") + 1
            self._positions[fichier] = debut + fin
            lignes = brut[:fin].decode("utf-8", "replace").splitlines()
            if premier:
                if debut > 0 and lignes:
                    lignes = lignes[1:]
                lignes = lignes[-srv.LOG_TAIL :]
            for ligne in lignes:
                self._journal(source, ligne)

    # ─── Annulation ──────────────────────────────────────────────────────

    def _avant_lancement(self):
        """BenchError CANCELLED quand cancel a précédé le lancement."""
        with self._verrou:
            if self._annulation:
                raise mb.BenchError(CANCELLED)

    def _annulable(self, processus):
        """Retient `processus`, lancé dans sa propre session, comme celui
        qu'arrête cancel, et le rend. Une annulation arrivée entre
        _avant_lancement et le lancement l'arrête aussitôt."""
        with self._verrou:
            self._processus = processus
            annule = self._annulation
            if annule:
                self._arret = True
        if annule:
            ph.stop_group(processus, self._kill, CANCEL_GRACE)
        return processus

    @contextlib.contextmanager
    def cancellable(self, token):
        """Le bloc où cancel(token) arrête build_install, run ou
        run_bench_setup, et ce que l'appelant fait autour d'eux. `token` est
        un objet quelconque, comparé par identité, propre à une action.

        Processus et annulation s'oublient à l'ouverture et à la fermeture
        du bloc : une annulation ne vaut que pour lui, et cancel(token)
        arrivé après sa fermeture ne touche jamais l'action suivante."""
        with self._verrou:
            self._jeton = token
            self._processus = None
            self._annulation = False
            self._arret = False
        try:
            yield
        finally:
            with self._verrou:
                self._jeton = None
                self._processus = None
                self._annulation = False
                self._arret = False

    @contextlib.contextmanager
    def _action_annulable(self):
        """Le temps d'une compilation ou d'un run.py : il rejoint le bloc
        cancellable ouvert, ou en ouvre un sous un jeton que personne ne
        tient, que rien n'annule donc."""
        with self._verrou:
            ouvert = self._jeton is not None
        if ouvert:
            yield
            return
        with self.cancellable(object()):
            yield

    def cancel(self, token):
        """Arrête la compilation de build_install ou le run.py de run et
        run_bench_setup du bloc cancellable(token) : SIGTERM au groupe de
        son processus, puis SIGKILL s'il vit encore CANCEL_GRACE secondes
        plus tard. Demandée pendant leur préparation, l'annulation empêche
        le lancement (BenchError CANCELLED) ou arrête le processus dès qu'il
        part ; elle tombe à la fermeture du bloc. Rend vrai quand un
        processus du bloc a reçu le signal, de cet appel ou d'un précédent ;
        faux pour un autre jeton que celui du bloc ouvert, avant le
        lancement ou après la sortie du processus : l'appelant qui veut
        l'arrêter rappelle cancel tant que son action dure."""
        with self._verrou:
            if token is None or token is not self._jeton:
                return False
            self._annulation = True
            if self._arret:
                return True
            processus = self._processus
            if processus is None or processus.poll() is not None:
                return False
            self._arret = True
        self._journal("bench", f"cancel: SIGTERM to process group {processus.pid}")
        ph.stop_group(processus, self._kill, CANCEL_GRACE)
        return True

    # ─── Lectures ────────────────────────────────────────────────────────

    def newest_run_log(self):
        """Le journal de run le plus récent de `cache/mobile_bench/runs/`
        (voir mobile_bench_phone.newest_run_log), None sans journal : il
        survit à l'interface, là où `last_run_log` ne nomme que le run
        lancé par ce Bench."""
        return ph.newest_run_log(self.p.runs)

    def _memo(self, cle, fonction):
        """La valeur de `fonction()` gardée CACHE_SECONDS sous `cle`."""
        maintenant = time.monotonic()
        garde = self._cache.get(cle)
        if garde is not None and maintenant - garde[0] < CACHE_SECONDS:
            return garde[1]
        valeur = fonction()
        self._cache[cle] = (maintenant, valeur)
        return valeur

    def _repo(self, etat):
        return self.root / (etat.get("module_repo") or mb.ADDONS_REPO)

    def _ref(self, etat):
        return etat.get("module_ref") or mb.REF

    def _lan_ip(self, etat):
        """L'adresse LAN de ce poste maintenant (voir
        mobile_bench.choose_lan_ip), ou None. Les deux commandes `ip` ne
        passent pas au journal."""
        options = {"capture_output": True, "text": True, "check": False}
        try:
            adresses = self._run_brut(["ip", "-4", "-o", "addr", "show"], **options)
            route = self._run_brut(["ip", "-4", "route", "get", ROUTE_PROBE], **options)
        except OSError:
            return None
        interfaces = mb.parse_ip_addr(adresses.stdout or "")
        source = (
            mb.parse_route_src(route.stdout or "") if route.returncode == 0 else None
        )
        return mb.choose_lan_ip(interfaces, _ip_du_telephone(etat), source)

    def _state(self):
        """`state.json` à réécrire ; BenchError qui le nomme quand il est
        illisible, sans y toucher."""
        etat, probleme = mb.load_state(self.p.state)
        if probleme:
            raise mb.BenchError(
                f"{probleme}; fix or remove it: the bench does not overwrite it"
            )
        return etat

    def _save(self, etat):
        mb.save_state(self.p, etat)

    def _secrets(self):
        """(valeurs de `bench.env`, neufs) : les mots de passe absents sont
        tirés et ajoutés au fichier, et `neufs` le dit. BenchError qui le
        nomme, sans le réécrire, quand il est illisible."""
        valeurs, probleme = mb.load_env(self.p.env)
        if probleme:
            raise mb.BenchError(
                f"{probleme}; fix or remove it: the bench does not overwrite it"
            )
        manquants = {k: v for k, v in mb.new_secrets().items() if not valeurs.get(k)}
        if manquants:
            mb.write_env(self.p, self.p.env, manquants)
            valeurs.update(manquants)
        return valeurs, bool(manquants)

    def _vivants(self, etat, sain=True):
        """{service: vrai s'il tourne} pour SERVICES. Avec `sain`, un
        service compte quand son pidfile désigne un processus du banc ET
        qu'il répond ; sans, le processus seul suffit, ce qui reconnaît un
        mandataire resté sur une ancienne adresse."""
        ports = etat["ports"]
        lan = etat.get("lan_ip")
        u = mb.urls(lan, ports) if lan else {}

        def toujours():
            return True

        def odoo():
            return srv.health_odoo(f"http://127.0.0.1:{ports['odoo']}")

        def mandataire(scheme):
            return lambda: bool(lan) and srv.tcp_open(lan, ports[scheme])

        def ntfy():
            return bool(u) and srv.health_ntfy(u["ntfy_http"])

        def stun_():
            return bool(lan) and stun.probe(lan, ports["stun"])

        def callpeer():
            url = srv.callpeer_url(self.p)
            return url is not None and srv.health_callpeer(url)

        sondes = {
            "odoo": (srv.odoo_marker(self.p), odoo),
            "ntfy": (srv.ntfy_marker(self.p), ntfy),
            "stun": (srv.stun_marker(self.p), stun_),
            "callpeer": (srv.callpeer_marker(self.p), callpeer),
        }
        for scheme, nom in srv.PROXIES.items():
            sondes[nom] = (srv.proxy_marker(self.p, scheme, ports), mandataire(scheme))
        res = {}
        for nom in SERVICES:
            marqueur, sante = sondes[nom]
            pid = srv.adopt(nom, self.p, marqueur, sante if sain else toujours)
            res[nom] = pid is not None
        return res

    def status(self):
        """Le BenchStatus du banc, sans rien écrire hors des pidfiles
        morts ou étrangers qu'adopt retire. Ne lève jamais."""
        s = mb.BenchStatus()
        try:
            self._remplir(s)
        except Exception as e:  # noqa: BLE001 - l'interface ne tombe jamais
            s.server = "error"
            s.problems.append(f"status: {type(e).__name__}: {e}")
        if self.last_error:
            s.problems.append(self.last_error.splitlines()[0])
        return s

    def _remplir(self, s):
        etat, probleme = mb.load_state(self.p.state)
        if probleme:
            s.problems.append(probleme)
        _valeurs, probleme = mb.load_env(self.p.env)
        if probleme:
            s.problems.append(probleme)
        s.scheme = (
            etat.get("scheme")
            if etat.get("scheme") in mb.SCHEMES
            else mb.DEFAULT_SCHEME
        )
        s.ports = dict(etat["ports"])
        s.ca = etat.get("ca") if etat.get("ca") in CA_STATES else "unknown"
        memoire = etat.get("adb") if isinstance(etat.get("adb"), dict) else {}
        s.phone = memoire.get("model") or mobile_adb.remembered_address(memoire) or ""
        s.phone_state = self.phone_state or ("remembered" if s.phone else "")
        s.module = _module_de(etat.get("module"))
        s.lan_ip = self._lan_ip(etat)
        servie = etat.get("lan_ip")
        s.lan_changed = bool(servie and s.lan_ip and servie != s.lan_ip)
        ip = servie or s.lan_ip
        s.urls = mb.urls(ip, s.ports) if ip else {}
        crt = mb.server_cert(self.p)[0]
        with contextlib.suppress(OSError):
            instant = crt.stat().st_mtime
            s.cert_expiry = self._memo(
                ("cert", instant), lambda: srv.cert_expiry(crt, run=self._run_brut)
            )

        repo, ref = self._repo(etat), self._ref(etat)
        try:
            source = self._memo(
                ("ref", str(repo), ref),
                lambda: srv.module_source(repo, ref, run=self._run_brut),
            )
        except mb.BenchError as e:
            source = None
            s.problems.append(str(e))
        else:
            if source is None:
                s.problems.append(
                    f"{mb.CHAT_MODULE} not found at {ref} in {repo}; fetch it with: m"
                    f" (git -C {repo} fetch {mb.REMOTE} {mb.BRANCH})"
                )
        if source and s.module and source.sha != s.module.sha:
            s.module_newer = True

        try:
            sha = source.sha if source else (s.module.sha if s.module else "")
            cle = ""
            if sha:
                odoo = self._memo(
                    "odoo_sha", lambda: srv.odoo_sha(self.p, run=self._run_brut)
                )
                cle = mb.template_key(sha, odoo, srv.POST_INSTALL)
            s.template = srv.template_state(self.p, cle, run=self._run_brut)
            copie = srv.copy_state(run=self._run_brut)
        except mb.BenchError as e:
            s.server = "error"
            s.problems.append(str(e))
            return
        if copie == "partial":
            s.problems.append(f"{mb.DB} is a partial copy: c or r rebuilds it")

        vivants = self._vivants(etat)
        arretes = [nom for nom in SERVICES if not vivants[nom]]
        if self.busy:
            s.server = self.busy
        elif len(arretes) == len(SERVICES):
            if self.last_error:
                s.server = "error"
            else:
                s.server = "stopped" if copie == "ok" else "no db"
        elif arretes:
            s.server = "degraded"
            s.degraded = arretes
        else:
            s.server = "running"

    # ─── Actions ─────────────────────────────────────────────────────────

    def _suivie(self, fonction, *args, **kw):
        """Lance `fonction` ; son échec reste dans `last_error`, sa
        réussite l'efface."""
        try:
            resultat = fonction(*args, **kw)
        except mb.BenchError as e:
            self.last_error = str(e)
            raise
        self.last_error = None
        return resultat

    def _ensure_template(self, python, etat, secrets, force=False):
        """Écrit la conf d'Odoo, exporte le module et retient sa source
        dans `state.json`, puis reconstruit le gabarit s'il manque, s'il
        est périmé, ou quand `force` le demande (mots de passe neufs)."""
        srv.write_odoo_conf(self.p, secrets, etat["ports"])
        source = srv.export_module(
            self.p, self._repo(etat), self._ref(etat), run=self._run
        )
        etat["module"] = dataclasses.asdict(source)
        self._save(etat)
        self._cache.clear()
        cle = mb.template_key(
            source.sha, srv.odoo_sha(self.p, run=self._run), srv.POST_INSTALL
        )
        if not force and srv.template_state(self.p, cle, run=self._run) == "ok":
            self._journal("bench", f"{mb.TEMPLATE}: up to date ({cle})")
            return
        ip = etat.get("lan_ip") or self._lan_ip(etat)
        if ip:
            base = mb.urls(ip, etat["ports"])[etat["scheme"]]
        else:
            base = f"http://127.0.0.1:{etat['ports']['odoo']}"
        # Sans adresse LAN, la rangée STUN vise la boucle locale ; le
        # démarrage, qui exige une adresse LAN, la réécrit (set_stun).
        uri = mb.stun_uri(ip or "127.0.0.1", etat["ports"])
        self.busy = "building template"
        try:
            srv.build_template(
                self.p,
                python,
                secrets,
                base,
                cle,
                run=self._run,
                log=lambda ligne: self._journal("bench", ligne),
                stun_uri=uri,
            )
        finally:
            self.busy = None

    def create(self):
        """Construit le gabarit s'il manque ou est périmé, puis en copie
        `mobile_bench`. Une base existante et complète reste telle quelle
        (reset la remplace) ; une copie partielle est supprimée avant la
        copie."""
        self._suivie(self._create)

    def _create(self):
        python = mb.odoo_venv_python(self.root)
        etat = self._state()
        secrets, neufs = self._secrets()
        self._ensure_template(python, etat, secrets, force=neufs)
        copie = srv.copy_state(run=self._run)
        if copie == "ok":
            self._journal("bench", f"{mb.DB} already exists: r resets it")
            return
        if copie == "partial":
            srv.drop(self.p, mb.DB, run=self._run)
        srv.copy_template(self.p, run=self._run)
        self._journal("bench", f"{mb.DB}: copied from {mb.TEMPLATE}")

    def reset(self):
        """Remet `mobile_bench` à l'état du gabarit. Le gabarit se met à
        jour d'abord : un échec de sa construction laisse la base telle
        quelle. Puis Odoo s'arrête, la base part et se recopie ; un Odoo
        qui tournait redémarre."""
        self._suivie(self._reset)

    def _reset(self):
        python = mb.odoo_venv_python(self.root)
        etat = self._state()
        secrets, neufs = self._secrets()
        self._ensure_template(python, etat, secrets, force=neufs)
        tournait = self._vivants(etat, sain=False)["odoo"]
        self._journal("bench", "stopping Odoo")
        srv.stop_odoo(self.p)
        srv.drop(self.p, mb.DB, run=self._run)
        srv.copy_template(self.p, run=self._run)
        self._journal("bench", f"{mb.DB}: copied from {mb.TEMPLATE}")
        if tournait:
            self._start_odoo(python, secrets, etat)

    def drop(self, all_=False):
        """Arrête Odoo et supprime `mobile_bench` et son filestore ; avec
        `all_`, le gabarit aussi."""
        self._suivie(self._drop, all_)

    def _drop(self, all_):
        self._journal("bench", "stopping Odoo")
        srv.stop_odoo(self.p)
        srv.drop(self.p, mb.DB, run=self._run)
        if all_:
            srv.drop(self.p, mb.TEMPLATE, run=self._run)

    def _start_odoo(self, python, secrets, etat):
        """Pose `web.base.url` et la rangée STUN puis démarre Odoo (ou
        adopte celui qui tourne). Dans cet ordre, ni le cron ni la première
        requête ne mettent en cache l'URL d'avant. L'appelant a vérifié que
        la base est complète."""
        ip = etat.get("lan_ip")
        if ip:
            srv.set_base_url(mb.urls(ip, etat["ports"])[etat["scheme"]], run=self._run)
            srv.set_stun(mb.stun_uri(ip, etat["ports"]), run=self._run)
        srv.start_odoo(
            self.p, python, secrets, etat["ports"], run=self._run, popen=self._popen
        )

    def _start_ntfy(self, etat, lan, secrets):
        """Démarre ntfy et crée l'accès du téléphone. Un échec se journalise
        et reste dans `last_error` sans arrêter le reste : le banc tourne
        alors dégradé, sans notifications poussées."""
        try:
            srv.start_ntfy(self.p, lan, etat["ports"], self._popen, run=self._run)
            srv.ensure_access(self.p, secrets, run=self._run)
        except mb.BenchError as e:
            self._journal("bench", f"ntfy: {e}")
            return str(e)
        return None

    def _start_stun(self, etat, lan):
        """Démarre le STUN sur `lan`. Un échec se journalise et rend son
        message sans arrêter le reste : le banc tourne alors dégradé, et
        les appels n'ont que leurs candidats d'hôte."""
        try:
            srv.start_stun(self.p, lan, etat["ports"], self._popen, run=self._run)
        except mb.BenchError as e:
            self._journal("bench", f"stun: {e}")
            return str(e)
        return None

    def _start_callpeer(self, secrets):
        """Démarre le pair web d'appel. Un échec se journalise et rend son
        message sans arrêter le reste : le banc tourne alors dégradé, sans
        pair web pour les scénarios d'appel."""
        try:
            srv.start_callpeer(self.p, secrets, self._popen)
        except mb.BenchError as e:
            self._journal("bench", f"web peer: {e}")
            return str(e)
        return None

    @staticmethod
    def _degrade(ntfy, stun_, callpeer=None):
        """BenchError qui nomme ntfy, STUN et le pair web restés arrêtés,
        None quand tous tournent."""
        erreurs = []
        if ntfy:
            erreurs.append(f"ntfy is not running: {ntfy}")
        if stun_:
            erreurs.append(f"STUN is not running: {stun_}")
        if callpeer:
            erreurs.append(f"the web peer is not running: {callpeer}")
        return mb.BenchError("\n".join(erreurs)) if erreurs else None

    def start_all(self):
        """Démarre Odoo, les deux mandataires, ntfy, STUN et le pair web,
        ou adopte ceux qui tournent.

        Refuse avant tout lancement : sans adresse LAN (« no LAN
        address »), sans base `mobile_bench` complète, ou quand le venv
        d'Odoo 18 manque. Le certificat serveur s'émet quand il manque ou
        que l'adresse LAN a changé ; `web.base.url` suit le schéma actif.
        Un ntfy, un STUN ou un pair web qui ne démarre pas laisse le banc
        dégradé."""
        self._suivie(self._start_all)

    def _start_all(self):
        etat = self._state()
        lan = self._lan_ip(etat)
        if lan is None:
            raise mb.BenchError(
                "no LAN address: join this computer to the phone's network;"
                " nothing was started"
            )
        python = mb.odoo_venv_python(self.root)
        secrets, _neufs = self._secrets()
        if srv.copy_state(run=self._run) != "ok":
            raise mb.BenchError(f"no complete {mb.DB} database: c creates it")
        self.busy = "starting"
        try:
            crt, key = mb.server_cert(self.p)
            if etat.get("lan_ip") != lan or not (crt.is_file() and key.is_file()):
                self._issue(lan)
            etat["lan_ip"] = lan
            self._save(etat)
            self._start_odoo(python, secrets, etat)
            srv.start_proxies(self.p, lan, etat["ports"], self._popen, run=self._run)
            erreur = self._start_ntfy(etat, lan, secrets)
            erreur_stun = self._start_stun(etat, lan)
            erreur_pair = self._start_callpeer(secrets)
        finally:
            self.busy = None
        degrade = self._degrade(erreur, erreur_stun, erreur_pair)
        if degrade:
            raise degrade

    def _issue(self, lan):
        hote = socket.gethostname()
        self._journal(
            "bench",
            f"issuing the server certificate for {', '.join(mb.cert_names(lan, hote))}",
        )
        srv.issue_cert(self.p, lan, hote)
        self._cache.clear()

    def stop_all(self):
        """Arrête le pair web, STUN, ntfy, les deux mandataires puis Odoo (voir
        mobile_bench_server.stop : seuls les processus du banc reçoivent
        un signal)."""
        self._suivie(self._stop_all)

    def _stop_all(self):
        etat, _probleme = mb.load_state(self.p.state)
        self._journal(
            "bench", "stopping the web peer, STUN, ntfy, the proxies and Odoo"
        )
        srv.stop_callpeer(self.p)
        srv.stop_stun(self.p)
        srv.stop_ntfy(self.p)
        srv.stop_proxies(self.p, etat["ports"])
        srv.stop_odoo(self.p)

    def set_scheme(self, scheme):
        """Retient `scheme` (http ou https) comme schéma par défaut et y
        pose `web.base.url`, avec la rangée STUN, quand la base existe et
        que l'adresse LAN est connue. BenchError pour un autre schéma."""
        self._suivie(self._set_scheme, scheme)

    def _set_scheme(self, scheme):
        if scheme not in mb.SCHEMES:
            raise mb.BenchError(f"unknown scheme: {scheme!r}")
        etat = self._state()
        etat["scheme"] = scheme
        self._save(etat)
        ip = etat.get("lan_ip")
        if ip and srv.copy_state(run=self._run_brut) == "ok":
            srv.set_base_url(mb.urls(ip, etat["ports"])[scheme], run=self._run)
            srv.set_stun(mb.stun_uri(ip, etat["ports"]), run=self._run)

    def _relancer_lan(self, etat, lan):
        """Réémet le certificat pour `lan` (même autorité), retient `lan`,
        relance les mandataires, ntfy et STUN qui tournaient, et repose
        `web.base.url` et la rangée STUN. Un service arrêté le reste."""
        avant = self._vivants(etat, sain=False)
        self._issue(lan)
        etat["lan_ip"] = lan
        self._save(etat)
        ports = etat["ports"]
        if avant[srv.PROXIES["http"]] or avant[srv.PROXIES["https"]]:
            srv.stop_proxies(self.p, ports)
            srv.start_proxies(self.p, lan, ports, self._popen, run=self._run)
        erreur = None
        if avant["ntfy"]:
            srv.stop_ntfy(self.p)
            secrets, _neufs = self._secrets()
            erreur = self._start_ntfy(etat, lan, secrets)
        erreur_stun = None
        if avant["stun"]:
            srv.stop_stun(self.p)
            erreur_stun = self._start_stun(etat, lan)
        if srv.copy_state(run=self._run_brut) == "ok":
            srv.set_base_url(mb.urls(lan, ports)[etat["scheme"]], run=self._run)
            srv.set_stun(mb.stun_uri(lan, ports), run=self._run)
        degrade = self._degrade(erreur, erreur_stun)
        if degrade:
            raise degrade

    def reissue_cert(self):
        """Réémet le certificat serveur sous la même autorité, pour
        l'adresse LAN de maintenant, et relance les services LAN qui
        tournaient pour qu'ils le servent."""
        self._suivie(self._reissue_cert)

    def _reissue_cert(self):
        etat = self._state()
        lan = self._lan_ip(etat)
        if lan is None:
            raise mb.BenchError("no LAN address: the certificate was not issued")
        self._relancer_lan(etat, lan)

    def follow_lan_change(self):
        """Suit un changement d'adresse LAN : certificat réémis sous la
        même autorité (le téléphone la garde), mandataires, ntfy et STUN
        relancés sur la nouvelle adresse, `web.base.url` et la rangée STUN
        repris.
        `uiautomator.env` se réécrit avant chaque run, avec l'adresse
        retenue ici."""
        self._suivie(self._follow_lan_change)

    def _follow_lan_change(self):
        etat = self._state()
        lan = self._lan_ip(etat)
        if lan is None:
            raise mb.BenchError("no LAN address: nothing to follow")
        if lan == etat.get("lan_ip"):
            self._journal("bench", f"LAN address unchanged: {lan}")
            return
        self._relancer_lan(etat, lan)

    def fetch_module(self):
        """(ok, sortie) de `git fetch` de la branche du module (voir
        mobile_bench_server.fetch_module) ; la sortie passe au journal.
        La dernière source exportée reste en usage jusqu'au prochain
        create ou reset."""
        etat, _probleme = mb.load_state(self.p.state)
        ok, sortie = srv.fetch_module(self._repo(etat), run=self._run)
        for ligne in sortie.splitlines():
            self._journal("bench", ligne)
        self._cache.clear()
        return ok, sortie

    def users(self):
        """{identifiant: mot de passe} des utilisateurs du banc (USERS),
        lus dans `bench.env` ("" pour un mot de passe pas encore tiré).
        BenchError qui nomme le fichier quand il est illisible."""
        valeurs, probleme = mb.load_env(self.p.env)
        if probleme:
            raise mb.BenchError(probleme)
        return {login: valeurs.get(mb.USER_PASSWORDS[login], "") for login in mb.USERS}

    # ─── Appareils ───────────────────────────────────────────────────────

    def _adb(self):
        """L'exécutable adb (voir mobile_adb.adb_path), « adb » à défaut :
        mobile_adb.lancer rend alors le code 127, qui dit qu'il manque."""
        return mobile_adb.adb_path() or "adb"

    def _memoire_adb(self, etat):
        memoire = etat.get("adb")
        return memoire if isinstance(memoire, dict) else {}

    def _retenir(self, hote_port, appareil):
        """Retient `hote_port` dans `state.json["adb"]` (voir
        mobile_adb.remember) et rallume la reconnexion automatique."""
        etat = self._state()
        etat["adb"] = mobile_adb.remember(self._memoire_adb(etat), hote_port, appareil)
        etat["auto_reconnect"] = True
        self._save(etat)
        self.phone_state = "ok"

    def devices(self):
        """Les appareils que voit adb (voir mobile_adb.devices) ; la
        sonde ne passe pas au journal."""
        return mobile_adb.devices(self._adb(), run=self._run_brut)

    def phone_settings(self):
        """Ce que `state.json` retient du téléphone : `address` (ou None),
        `model`, `auto_reconnect`, `variant` (« bench », « plain » ou None)
        et `tests_checkout`, le checkout des scénarios. Lecture seule ; un
        fichier illisible se lit par défaut."""
        etat, _probleme = mb.load_state(self.p.state)
        memoire = self._memoire_adb(etat)
        return {
            "address": mobile_adb.remembered_address(memoire),
            "model": memoire.get("model", ""),
            "auto_reconnect": bool(etat.get("auto_reconnect", True)),
            "variant": etat.get("variant"),
            "tests_checkout": str(ph.tests_checkout(self.root, etat)),
        }

    def wifi_auto(self, serial=None):
        """Passe le téléphone branché en USB (`serial`, ou le seul prêt)
        à adb par Wi-Fi : son adresse Wi-Fi, `tcpip 5555`, puis connexion,
        retenue dans `state.json`. Rend « hôte:port ». BenchError sans
        téléphone USB prêt, avec plusieurs sans `serial`, ou quand une
        étape échoue."""
        adb = self._adb()
        usb = [a for a in self.devices() if a.transport == "usb" and a.pret]
        if serial:
            usb = [a for a in usb if a.serial == serial]
        if not usb:
            raise mb.BenchError(
                "no phone ready over USB: plug it in and allow USB debugging,"
                " or pair it with p"
            )
        if len(usb) > 1:
            raise mb.BenchError("several phones over USB: keep only one plugged in")
        appareil = usb[0]
        ip = mobile_adb.wifi_ip(appareil.serial, adb=adb, run=self._run_adb)
        if not ip:
            raise mb.BenchError(
                "the phone has no Wi-Fi address: join it to the network of"
                " this computer"
            )
        ok, message = mobile_adb.enable_tcpip(
            appareil.serial, adb=adb, run=self._run_adb
        )
        if not ok:
            raise mb.BenchError(f"adb tcpip failed: {message}")
        mobile_adb.wait_ready(appareil.serial, adb=adb, run=self._run_brut)
        hote_port = f"{ip}:{mobile_adb.PORT_TCPIP}"
        ok, message = mobile_adb.connect_retry(hote_port, adb=adb, run=self._run_adb)
        if not ok:
            raise mb.BenchError(
                f"adb connect failed: {message}; a guest network often"
                " isolates its clients"
            )
        self._retenir(hote_port, appareil)
        return hote_port

    def pair(self, hote_port, code):
        """Appaire le téléphone par le débogage sans fil (Android 11+) :
        `adb pair` sur `hote_port` (vide : la seule adresse d'appairage
        annoncée par mDNS) avec `code`, puis connexion au port que le même
        hôte annonce, retenue. Rend « hôte:port ». BenchError sinon."""
        adb = self._adb()
        code = (code or "").strip()
        hote_port = (hote_port or "").strip()
        if not code:
            raise mb.BenchError("no pairing code")
        if not hote_port:
            annonces = mobile_adb.find_pairing_services(adb=adb, run=self._run_adb)
            if len(annonces) != 1:
                raise mb.BenchError(
                    "no single pairing address announced over mDNS: type the"
                    " IP:port shown above the pairing code"
                )
            hote_port = annonces[0]
        elif not mobile_adb.valid_host_port(hote_port):
            raise mb.BenchError(f"expected IP:port, got {hote_port!r}")
        ok, message = mobile_adb.pair(hote_port, code, adb=adb, run=self._run_adb)
        if not ok:
            raise mb.BenchError(f"adb pair failed: {message}")
        hote = hote_port.rsplit(":", 1)[0]
        cible = mobile_adb.find_connect_port(hote, adb=adb, run=self._run_adb)
        if not cible:
            raise mb.BenchError(
                "paired, but the phone announces no connection port over mDNS:"
                " keep Wireless debugging open and press p again"
            )
        ok, message = mobile_adb.connect(cible, adb=adb, run=self._run_adb)
        if not ok:
            raise mb.BenchError(f"adb connect failed: {message}")
        appareil = next((a for a in self.devices() if a.serial == cible), None)
        self._retenir(cible, appareil)
        return cible

    def disconnect(self):
        """Déconnecte l'adresse retenue (toutes les adresses Wi-Fi quand
        aucune ne l'est) et éteint la reconnexion automatique, que w ou p
        rallument : sans cela, le pas suivant reconnecterait le téléphone.
        Rend le message d'adb ; BenchError sur un échec."""
        etat = self._state()
        adresse = mobile_adb.remembered_address(self._memoire_adb(etat))
        etat["auto_reconnect"] = False
        self._save(etat)
        self.phone_state = "disconnected"
        ok, message = mobile_adb.disconnect(adresse, adb=self._adb(), run=self._run_adb)
        if not ok:
            raise mb.BenchError(message or "adb disconnect failed")
        return message

    def reconnect_tick(self):
        """Un pas de mobile_adb.reconnect_step sur l'adresse retenue ; rend
        son statut, retenu dans `phone_state`, et "" sans rien lancer
        quand la reconnexion automatique est éteinte, qu'aucune adresse
        n'est retenue ou que `state.json` est illisible.

        Un nouveau souvenir (adresse changée) s'écrit dans
        `state.json["adb"]`. Le pas tourne à chaque tick : ses commandes
        ne passent au journal, après coup, que quand il n'a pas trouvé le
        téléphone prêt du premier coup."""
        etat, probleme = mb.load_state(self.p.state)
        if probleme or not etat.get("auto_reconnect", True):
            return ""
        memoire = self._memoire_adb(etat)
        if not mobile_adb.remembered_address(memoire):
            return ""
        commandes = []

        def run(argv, **kw):
            commandes.append(argv)
            return self._run_brut(argv, **kw)

        statut, nouvelle, message = mobile_adb.reconnect_step(
            memoire, adb=self._adb(), run=run
        )
        if statut != "ok":
            for argv in commandes:
                self._journal("adb", "$ " + shlex.join(str(a) for a in argv))
            self._journal("adb", f"reconnect: {statut}: {message}")
        if nouvelle != memoire:
            etat["adb"] = nouvelle
            self._save(etat)
        self.phone_state = statut
        return statut

    def build_install(self, serial, bench=True):
        """Compile l'APK (`compile_and_run.sh`, `--bench` avec `bench`) et
        l'installe sur `serial` par `install -r` ; rend l'issue de
        mobile_bench_phone.install_outcome. La sortie passe au journal
        ligne à ligne sous « build », marqueurs d'étape compris (voir
        mobile_bench_phone.build_step) ; cancel arrête le script.

        « ok » retient la variante dans `state.json` ; une autre signature
        (« incompatible_signature ») la laisse telle quelle et journalise
        REFUSAL : rien n'est désinstallé."""
        with self._action_annulable():
            return self._build_install(serial, bench)

    def _build_install(self, serial, bench):
        argv = ph.build_argv(self.root, bench)
        etat = self._state()
        env = ph.build_env(serial, os.environ)
        self._journal(
            "build",
            f"$ CAP_TARGET={shlex.quote(serial)} ALL_ABIS=1 {shlex.join(argv)}",
        )
        self._avant_lancement()
        try:
            processus = self._popen_brut(
                argv,
                cwd=str(self.root),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
                start_new_session=True,
            )
        except OSError as e:
            raise mb.BenchError(f"cannot start {ph.SCRIPT}: {e}") from e
        self._annulable(processus)
        lignes = []
        for ligne in processus.stdout:
            ligne = ligne.rstrip("\n")
            lignes.append(ligne)
            self._journal("build", ligne)
        issue = ph.install_outcome(processus.wait(), "\n".join(lignes))
        if issue == "ok":
            etat["variant"] = "bench" if bench else "plain"
            self._save(etat)
        elif issue == "incompatible_signature":
            self._journal("build", ph.REFUSAL)
        return issue

    def bench_setup_available(self):
        """Vrai quand `run.py --list` du checkout des tests nomme
        `bench_setup` ; la réponse se garde CACHE_SECONDS."""
        etat, _probleme = mb.load_state(self.p.state)
        checkout = ph.tests_checkout(self.root, etat)
        return self._memo(
            ("bench_setup", str(checkout)),
            lambda: ph.scenario_available(
                checkout, mb.BENCH_SETUP, sys.executable, run=self._run_brut
            ),
        )

    def push_prerequisites(self, serial):
        """Les commandes adb complètes qu'apply_prerequisites lancera sur
        `serial`, pour les montrer avant : la permission POST_NOTIFICATIONS
        (API 33+) et la liste blanche de Doze."""
        sdk = ph.sdk_int(serial, adb=self._adb(), run=self._run_brut)
        paquet = mobile_adb.app_package(self.root)
        return [
            [self._adb(), "-s", serial] + args
            for args in ph.push_prerequisites(sdk, paquet)
        ]

    def apply_prerequisites(self, serial):
        """Lance les commandes de push_prerequisites sur `serial` ; rend
        [(commande, succès, sortie)]. BenchError qui nomme celles qui ont
        échoué, une fois toutes lancées."""
        sdk = ph.sdk_int(serial, adb=self._adb(), run=self._run_brut)
        resultats = ph.apply_prerequisites(
            serial,
            sdk,
            mobile_adb.app_package(self.root),
            adb=self._adb(),
            run=self._run_adb,
        )
        echecs = [
            f"{shlex.join(args)}: {sortie}" for args, ok, sortie in resultats if not ok
        ]
        if echecs:
            raise mb.BenchError("\n".join(echecs))
        return resultats

    def install_ca(self, serial):
        """Dépose le certificat de l'autorité du banc sur `serial` (voir
        mobile_bench_phone.push_ca : la clé ne part jamais), ouvre ses
        Paramètres › Sécurité et rend les étapes de ca_steps, en clés de
        todo_i18n. BenchError quand le dépôt échoue ; des Paramètres qui
        ne s'ouvrent pas se journalisent seulement."""
        adb = self._adb()
        ok, message = ph.push_ca(
            serial, self.p.tls_ca / "ca.crt", adb=adb, run=self._run_adb
        )
        if not ok:
            raise mb.BenchError(message or "adb push failed")
        ok, message = ph.open_security_settings(serial, adb=adb, run=self._run_adb)
        if not ok:
            self._journal("adb", f"security settings: {message}")
        return ph.ca_steps(ph.sdk_int(serial, adb=adb, run=self._run_brut))

    def webview(self, serial):
        """(version, problème) de la WebView de `serial` (voir
        mobile_bench_phone.webview_problem). Une version lue se garde
        CACHE_SECONDS ; une version introuvable se redemande au prochain
        appel, un émulateur qui démarre ne répondant pas encore."""
        cle = ("webview", serial)
        garde = self._cache.get(cle)
        if garde is not None and time.monotonic() - garde[0] < CACHE_SECONDS:
            version = garde[1]
        else:
            version = ph.webview_version(serial, adb=self._adb(), run=self._run_brut)
            if version:
                self._cache[cle] = (time.monotonic(), version)
        return version, ph.webview_problem(ph.webview_major(version))

    def reachability(self, serial):
        """{port: joignable} vu de `serial`, pour chaque port de LAN_PORTS :
        vrai, faux, ou None quand l'appareil ne sait pas le dire (voir
        mobile_bench_phone.can_reach). BenchError sans adresse LAN."""
        etat, _probleme = mb.load_state(self.p.state)
        lan = etat.get("lan_ip") or self._lan_ip(etat)
        if not lan:
            raise mb.BenchError("no LAN address: nothing to reach")
        ports = etat["ports"]
        return {
            ports[cle]: ph.can_reach(
                serial, lan, ports[cle], adb=self._adb(), run=self._run_adb
            )
            for cle in LAN_PORTS
        }

    def kvm_problem(self):
        """None quand /dev/kvm s'ouvre ; sinon la clé qui dit pourquoi
        aucun émulateur ne démarre."""
        return ph.kvm_problem()

    def avds(self):
        """[(avd, état, serial)] des AVD `ERPLibre_*` : « stopped » (serial
        None), « booting » ou « ready » (voir
        mobile_bench_phone.emulator_states). [] sans émulateur installé ;
        la liste des AVD se garde CACHE_SECONDS."""
        emulateur = ph.emulator_path()
        if emulateur is None:
            return []
        noms = self._memo(
            ("avds", str(emulateur)),
            lambda: ph.list_avds(emulateur, run=self._run_brut),
        )
        etats = ph.emulator_states(noms, adb=self._adb(), run=self._run_brut)
        return [(nom, *etats[nom]) for nom in noms]

    def start_avd(self, name):
        """Lance l'émulateur de l'AVD `name` sans attendre son démarrage ;
        sa sortie va à `cache/mobile_bench/log/emulator_<name>.out`.
        BenchError sans KVM, sans émulateur installé, ou pour un AVD hors
        du préfixe du banc."""
        probleme = ph.kvm_problem()
        if probleme:
            raise mb.BenchError(probleme)
        emulateur = ph.emulator_path()
        if emulateur is None:
            raise mb.BenchError(
                "no Android emulator under $ANDROID_SDK_ROOT, $ANDROID_HOME"
                " or ~/Android/Sdk"
            )
        try:
            ph.start_emulator(
                emulateur,
                name,
                popen=self._enveloppe("adb", self._popen_brut),
                log=self.p.log / f"emulator_{name}.out",
            )
        except ValueError as e:
            raise mb.BenchError(str(e)) from e

    def stop_emulator(self, serial):
        """Arrête l'émulateur `serial` par `adb emu kill`. BenchError pour
        un numéro de série qui n'est pas celui d'un émulateur, ou quand
        adb échoue."""
        try:
            ok, message = ph.stop_emulator(serial, adb=self._adb(), run=self._run_adb)
        except ValueError as e:
            raise mb.BenchError(str(e)) from e
        if not ok:
            raise mb.BenchError(message or "adb emu kill failed")

    def setup_link(self):
        """Le lien `erplibre-ntfy:setup` du banc au schéma actif, ou None
        tant que l'adresse LAN des serveurs, le jeton ou le préfixe ntfy
        manquent (start_all les crée)."""
        etat, _probleme = mb.load_state(self.p.state)
        valeurs, probleme = mb.load_env(self.p.env)
        lan = etat.get("lan_ip")
        jeton = valeurs.get("BENCH_NTFY_TOKEN")
        prefixe = valeurs.get("BENCH_NTFY_PREFIX")
        if probleme or not (lan and jeton and prefixe):
            return None
        return mb.setup_link(
            etat["scheme"], mb.urls(lan, etat["ports"]), jeton, prefixe
        )

    def run(self, scenarios, serial):
        """Lance les `scenarios` sur `serial` contre le banc ; rend le
        RunOutcome de mobile_bench_phone.run_scenarios. Chaque ligne de
        run.py passe au journal sous « run.py ».

        `uiautomator.env` du banc se réécrit d'abord pour `serial`, à
        l'adresse où les serveurs tournent et au schéma actif. BenchError,
        avant tout lancement : sans scénario, avant le premier démarrage
        du banc, sans mots de passe dans `bench.env`, sur une cible dont la
        WebView est trop ancienne ou inconnue, et pour chat_push ou
        bench_setup sans lien ntfy. cancel arrête run.py."""
        return self._scenarios(scenarios, serial, [])

    def _scenarios(self, scenarios, serial, lignes):
        """Lance les `scenarios` (voir run) ; le RunLog du run, ouvert à
        son lancement, se clôt sur son issue, sur l'erreur qui l'a
        interrompu et sur l'arrêt par cancel."""
        self.last_run_log = None
        journal = ph.RunLog(self.p, scenarios, mask=self._masquer)
        with self._action_annulable():
            try:
                issue = self._lancer_scenarios(scenarios, serial, lignes, journal)
            except BaseException as e:
                journal.finish(error=str(e) or type(e).__name__, cancelled=self._arret)
                raise
            journal.finish(issue, cancelled=self._arret)
            return issue

    def _lancer_scenarios(self, scenarios, serial, lignes, journal):
        scenarios = list(scenarios)
        if not scenarios:
            raise mb.BenchError("no scenario selected")
        etat = self._state()
        lan = etat.get("lan_ip")
        if not lan:
            raise mb.BenchError("the bench has not been started yet: s starts it")
        valeurs, probleme = mb.load_env(self.p.env)
        if probleme:
            raise mb.BenchError(probleme)
        if not all(valeurs.get(v) for v in mb.USER_PASSWORDS.values()):
            raise mb.BenchError("bench.env has no user passwords yet: c creates them")
        _version, probleme = self.webview(serial)
        if probleme:
            raise mb.BenchError(probleme)
        u = mb.urls(lan, etat["ports"])
        lien = self.setup_link()
        if lien is None:
            manquants = [s for s in scenarios if s in _SCENARIOS_NTFY]
            if manquants:
                raise mb.BenchError(
                    f"no ntfy access yet for {', '.join(manquants)}: start the"
                    " servers with s"
                )
            # Les autres scénarios ne lisent pas le lien ; il ne sert qu'à
            # tenir la clé que check_uia_env exige, sur l'adresse du banc.
            lien = mb.setup_link(etat["scheme"], u, "", "")
        mb.write_uia_env(
            self.p,
            mb.uia_env(
                scheme=etat["scheme"],
                u=u,
                serial=serial,
                secrets=valeurs,
                ntfy_link=lien,
                callpeer_url=srv.callpeer_url(self.p),
            ),
            lan,
            etat["ports"],
        )

        def ligne_lue(ligne):
            lignes.append(ligne)
            # Masquée une fois, la ligne va au journal du run puis à
            # celui de l'interface.
            self._journal("run.py", journal.line(ligne), masquee=True)

        lancer = self._enveloppe("run.py", self._popen_brut)

        def popen(argv, **kw):
            journal.start(argv)
            self.last_run_log = journal.path
            return self._annulable(lancer(argv, **kw))

        self._avant_lancement()
        return ph.run_scenarios(
            self.p,
            ph.tests_checkout(self.root, etat),
            scenarios,
            serial,
            sys.executable,
            popen=popen,
            on_line=ligne_lue,
        )

    def run_bench_setup(self, serial):
        """Lance `bench_setup` sur `serial` (voir run) et rend son
        RunOutcome. Au schéma https, l'issue renseigne l'autorité dans
        `state.json` : une ligne de certificat refusé (tls_failure) la dit
        « not installed », une réussite « confirmed »."""
        lignes = []
        issue = self._scenarios([mb.BENCH_SETUP], serial, lignes)
        etat = self._state()
        if etat["scheme"] == "https":
            if tls_failure(lignes):
                etat["ca"] = "not installed"
                self._save(etat)
            elif issue.meaning == "ok":
                etat["ca"] = "confirmed"
                self._save(etat)
        return issue
