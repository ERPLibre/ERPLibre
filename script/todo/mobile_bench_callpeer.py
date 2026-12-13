#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le pair web d'appel du banc d'essai mobile : le vrai client web d'Odoo 18
dans un Chromium sans écran, piloté par un petit serveur de contrôle.

Chaque pair nommé (`a`, `b`…) a son Chromium et son profil, donc ses
propres cookies : deux pairs se connectent sous deux utilisateurs du banc
et s'appellent comme deux navigateurs. Le micro est une tonalité de 440 Hz
lue en boucle depuis un WAV (`--use-file-for-fake-audio-capture`), la
permission est accordée d'office, et les noms mDNS des candidats ICE sont
coupés : un téléphone qui ne résout pas `.local` joint quand même les
candidats d'hôte du pair.

Les commandes (COMMANDS) deviennent une expression évaluée dans la page
par le protocole DevTools (Runtime.evaluate) ; js_for les écrit, chaque
valeur encodée en JSON, et refuse une valeur hors de sa forme avant toute
page. INIT_SCRIPT, posé avant les scripts de chaque document, enveloppe
RTCPeerConnection pour les statistiques et enregistre, une fois la capture
armée, les échanges d'appel : RPC, canal de données et bus.

Le pilote DevTools est Selenium quand `chromedriver` est dans le PATH,
attaché au Chromium déjà lancé (Selenium Manager ne part jamais), sinon une
connexion websocket-client directe à la page.

Le serveur de contrôle n'écoute que 127.0.0.1 et exige `Authorization:
Bearer <jeton>` sur chaque commande : `POST /peer/<nom>/<commande>` avec
les arguments en JSON. Les mots de passe des utilisateurs et le jeton
arrivent par l'environnement (`BENCH_*_PASSWORD`, `BENCH_CALLPEER_TOKEN`),
jamais par la ligne de commande :

```
python -m script.todo.mobile_bench_callpeer --base http://127.0.0.1:18069 \\
  --db mobile_bench --port-file cache/mobile_bench/callpeer/port
```
"""

import argparse
import hmac
import http.server
import json
import math
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import wave
from pathlib import Path

from script.todo import mobile_bench as mb

COMMANDS = (
    "login",
    "open",
    "call",
    "accept",
    "decline",
    "hangup",
    "mute",
    "state",
    "stats",
    "capture",
    "mail_data",
)
KINDS = ("voice", "video")
CAPTURE_ACTIONS = ("start", "dump")

#: Les paramètres de `/mail/data` que l'application envoie elle-même.
MAIL_DATA_PARAMS = {"init_messaging": {}, "channels_as_member": True}

#: Les types de notification du bus que la capture enregistre.
BUS_TYPES = (
    "discuss.channel.rtc.session/peer_notification",
    "discuss.channel.rtc.session/update_and_broadcast",
    "discuss.channel.rtc.session/ended",
    "discuss.channel.rtc.session/sfu_hot_swap",
    "mail.record/insert",
)

#: Le nom d'un pair : il sert de nom de dossier de profil.
_NOM_PAIR = re.compile(r"[a-z][a-z0-9_]{0,15}")
_CHEMIN = re.compile(r"/peer/([^/]+)/([^/]+)")

#: La taille au-delà de laquelle un corps de commande est refusé.
_CORPS_MAX = 64 * 1024

#: Les secondes qu'une commande DevTools peut attendre sa réponse : une
#: commande d'appel attend le micro, le RPC et la négociation.
CDP_TIMEOUT = 60.0


class PageError(Exception):
    """La page a levé pendant une commande ; le message est son texte."""


def chromium_argv(binary, profile, wav):
    """La commande d'un Chromium sans écran sur le profil `profile`, son
    micro lisant `wav`. Le port DevTools 0 laisse Chromium en choisir un,
    qu'il écrit dans `<profile>/DevToolsActivePort` (voir devtools_port)."""
    return [
        str(binary),
        "--headless=new",
        "--remote-debugging-port=0",
        f"--user-data-dir={profile}",
        "--use-fake-ui-for-media-stream",
        "--use-fake-device-for-media-stream",
        f"--use-file-for-fake-audio-capture={wav}",
        "--disable-features=WebRtcHideLocalIpsWithMdns",
        "--no-first-run",
        "--no-default-browser-check",
        "about:blank",
    ]


def write_tone_wav(path, hz=440, seconds=5, rate=48000):
    """Écrit dans `path` une sinusoïde de `hz` Hz, mono, 16 bits, à `rate`
    Hz pendant `seconds` secondes, d'amplitude 0,3 de la pleine échelle.
    Un nombre entier de périodes par seconde fait boucler le fichier sans
    claquement."""
    amplitude = 0.3 * 32767
    trames = seconds * rate
    echantillons = (
        round(amplitude * math.sin(2 * math.pi * hz * i / rate)) for i in range(trames)
    )
    donnees = struct.pack(f"<{trames}h", *echantillons)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        w.writeframes(donnees)


def devtools_port(profile):
    """Le port DevTools que Chromium a écrit en première ligne de
    `<profile>/DevToolsActivePort`, ou None : fichier absent, vide ou
    illisible."""
    try:
        premiere = (Path(profile) / "DevToolsActivePort").read_text(encoding="utf-8")
        port = int(premiere.splitlines()[0])
    except (OSError, ValueError, IndexError):
        return None
    return port if 0 < port < 65536 else None


def authorized(header, token):
    """Vrai quand `header` vaut exactement `Bearer <token>`, comparé en
    temps constant. Un jeton vide n'autorise rien."""
    if not token or not header:
        return False
    return hmac.compare_digest(header.encode(), f"Bearer {token}".encode())


# ─── Expressions de la page ──────────────────────────────────────────────

#: Ce qui précède le corps de chaque commande du client web.
_ENV = (
    "const env = odoo.__WOWL_DEBUG__.root.env;"
    ' const store = env.services["mail.store"];'
    " const rtc = store.rtc;"
)

#: Vrai quand le client web est monté et que le store de mail est prêt.
READY_JS = (
    "Boolean(window.odoo && odoo.__WOWL_DEBUG__ && odoo.__WOWL_DEBUG__.root"
    ' && odoo.__WOWL_DEBUG__.root.env.services["mail.store"]'
    ' && odoo.__WOWL_DEBUG__.root.env.services["mail.store"].rtc)'
)

#: Les poses d'un JSON-RPC depuis la page ; `%s` reçoit l'URL et les
#: paramètres, déjà encodés en JSON.
_JSONRPC = (
    "const reponse = await fetch(%s, {method: 'POST',"
    " headers: {'Content-Type': 'application/json'},"
    " body: JSON.stringify({jsonrpc: '2.0', method: 'call', params: %s})});"
    " const corps = await reponse.json();"
    " if (corps.error) { throw new Error((corps.error.data"
    " && corps.error.data.message) || corps.error.message); }"
)


def _async(corps, env=True):
    return f"(async () => {{ {_ENV if env else ''} {corps} }})()"


def _channel_id(args):
    valeur = args.get("channel_id")
    if type(valeur) is not int or valeur <= 0:
        raise ValueError(f"channel_id must be a positive integer: {valeur!r}")
    return valeur


def _thread(channel_id):
    """Le corps qui pose `thread`, le fil `discuss.channel` `channel_id`,
    chargé au besoin."""
    cle = json.dumps({"model": "discuss.channel", "id": channel_id})
    return (
        f"const thread = await store.Thread.getOrFetch({cle});"
        f" if (!thread) {{ throw new Error('no channel ' + {json.dumps(channel_id)}); }}"
    )


def _texte(args, cle):
    valeur = args.get(cle)
    if not isinstance(valeur, str):
        raise ValueError(f"{cle} must be a string")
    return valeur


def js_for(command, args):
    """L'expression JavaScript de `command` avec `args` (un dict), à
    évaluer dans la page du pair avec awaitPromise ; elle rend un objet
    JSON. Chaque valeur d'`args` y entre par json.dumps.

    ValueError : commande inconnue, `args` qui n'est pas un dict,
    `channel_id` qui n'est pas un entier positif, `kind` autre que voice
    ou video, `user` hors de mobile_bench.USERS, `password` ou `db` qui
    n'est pas une chaîne, `action` de capture autre que start ou dump.

    `login` se joue sur `/web/login`, sans client web ; `open` attend le
    fil dans le store, la navigation étant faite par CallPeers ; `capture`
    arme la capture (start) ou rend ses entrées en les vidant (dump)."""
    if command not in COMMANDS:
        raise ValueError(f"unknown command: {command!r}")
    if not isinstance(args, dict):
        raise ValueError("arguments must be a JSON object")
    if command == "login":
        if args.get("user") not in mb.USERS:
            raise ValueError(f"unknown bench user: {args.get('user')!r}")
        params = json.dumps(
            {
                "db": _texte(args, "db"),
                "login": args["user"],
                "password": _texte(args, "password"),
            }
        )
        return _async(
            _JSONRPC % (json.dumps("/web/session/authenticate"), params)
            + " return {uid: corps.result.uid};",
            env=False,
        )
    if command == "open":
        return _async(_thread(_channel_id(args)) + " return {channelId: thread.id};")
    if command == "call":
        channel_id = _channel_id(args)
        if args.get("kind") not in KINDS:
            raise ValueError(f"kind must be voice or video: {args.get('kind')!r}")
        camera = json.dumps(args["kind"] == "video")
        return _async(
            _thread(channel_id)
            + f" await rtc.toggleCall(thread, {{camera: {camera}}});"
            " return {channelId: rtc.state.channel ? rtc.state.channel.id : null,"
            " selfSessionId: rtc.selfSession ? rtc.selfSession.id : null};"
        )
    if command in ("accept", "decline"):
        appel = (
            "rtc.toggleCall(thread)" if command == "accept" else "rtc.leaveCall(thread)"
        )
        return _async(
            "const thread = store.ringingThreads[0];"
            " if (!thread) { throw new Error('no ringing call'); }"
            f" await {appel};"
            " return {channelId: thread.id};"
        )
    if command == "hangup":
        return _async(
            "if (!rtc.state.channel) { return {left: null}; }"
            " const id = rtc.state.channel.id;"
            " await rtc.leaveCall();"
            " return {left: id};"
        )
    if command == "mute":
        return _async(
            "if (!rtc.selfSession) { throw new Error('not in a call'); }"
            " await rtc.toggleMicrophone();"
            " return {isMute: Boolean(rtc.selfSession && rtc.selfSession.isMute)};"
        )
    if command == "state":
        return _async(
            "const canal = rtc.state.channel;"
            " return {channelId: canal ? canal.id : null,"
            " selfSessionId: rtc.selfSession ? rtc.selfSession.id : null,"
            " sessionIds: canal ? canal.rtcSessions.map((s) => s.id) : [],"
            " ringing: store.ringingThreads.map((t) => t.id)};"
        )
    if command == "stats":
        return _async("return {connections: await window.__benchStats()};", env=False)
    if command == "capture":
        action = args.get("action")
        if action not in CAPTURE_ACTIONS:
            raise ValueError(f"action must be start or dump: {action!r}")
        if action == "start":
            return _async(
                "sessionStorage.setItem('__benchCaptureOn', '1');"
                " window.__benchCapture.length = 0;"
                " return {capturing: true};",
                env=False,
            )
        return _async("return {entries: window.__benchCapture.splice(0)};", env=False)
    # mail_data
    return _async(
        _JSONRPC % (json.dumps("/mail/data"), json.dumps(MAIL_DATA_PARAMS))
        + " return {result: corps.result};",
        env=False,
    )


#: Le script posé avant ceux de chaque document (Page.addScriptToEvaluateOnNewDocument).
#:
#: - `window.__benchPeers` tient chaque RTCPeerConnection créée, et
#:   `window.__benchStats()` rend, par connexion encore ouverte, son `id`
#:   (un entier propre à la page, jamais réutilisé), son état ICE et les
#:   compteurs audio entrants et sortants additionnés ;
#: - tant que `sessionStorage.__benchCaptureOn` vaut « 1 » (posé par
#:   `capture start`, il survit aux navigations de l'onglet),
#:   `window.__benchCapture` reçoit les RPC de `/mail/rtc/`, `/mail/data`
#:   et `/discuss/channel/ping` (requête et réponse, par XMLHttpRequest ou
#:   fetch), chaque message envoyé ou reçu sur un canal de données, et les
#:   notifications BUS_TYPES du bus. Le bus se lit sur le port du worker
#:   qui tient le websocket, par un écouteur posé à la construction du
#:   worker, donc avant celui du client web : la charge utile est copiée
#:   telle que le serveur l'a envoyée, avant que le store ne la
#:   transforme en enregistrements, qui ne se sérialisent plus.
INIT_SCRIPT = """
(() => {
  if (window.__benchInit) { return; }
  window.__benchInit = true;
  window.__benchPeers = [];
  window.__benchCapture = [];
  let dernierId = 0;
  const BUS_TYPES = %s;
  const actif = () => {
    try { return sessionStorage.getItem("__benchCaptureOn") === "1"; }
    catch (e) { return false; }
  };
  const noter = (kind, data) => {
    if (!actif()) { return; }
    let copie;
    try { copie = JSON.parse(JSON.stringify(data)); }
    catch (e) { copie = {unserializable: String(e)}; }
    window.__benchCapture.push(Object.assign({t: Date.now(), kind: kind}, copie));
  };
  const lire = (texte) => {
    if (typeof texte !== "string") { return texte === undefined ? null : texte; }
    try { return JSON.parse(texte); } catch (e) { return texte; }
  };
  const suivie = (url) => /\\/mail\\/rtc\\/|\\/mail\\/data|\\/discuss\\/channel\\/ping/.test(String(url || ""));

  const Natif = window.RTCPeerConnection;
  if (Natif) {
    const Enveloppe = function (...args) {
      const pc = new Natif(...args);
      pc.__benchId = ++dernierId;
      window.__benchPeers.push(pc);
      const creer = pc.createDataChannel.bind(pc);
      pc.createDataChannel = (...a) => {
        const canal = creer(...a);
        const envoyer = canal.send.bind(canal);
        canal.send = (data) => {
          noter("dc_send", {label: canal.label, data: lire(data)});
          return envoyer(data);
        };
        canal.addEventListener("message", (ev) => {
          noter("dc_message", {label: canal.label, data: lire(ev.data)});
        });
        return canal;
      };
      return pc;
    };
    Enveloppe.prototype = Natif.prototype;
    Object.setPrototypeOf(Enveloppe, Natif);
    window.RTCPeerConnection = Enveloppe;
  }

  window.__benchStats = async () => {
    const sortie = [];
    window.__benchPeers = window.__benchPeers.filter((pc) => pc.signalingState !== "closed");
    for (const pc of window.__benchPeers) {
      const ligne = {id: pc.__benchId, iceConnectionState: pc.iceConnectionState,
        connectionState: pc.connectionState, packetsReceived: 0,
        totalAudioEnergy: 0, audioLevel: 0, packetsLost: 0, packetsSent: 0};
      const rapport = await pc.getStats();
      rapport.forEach((s) => {
        const genre = s.kind || s.mediaType;
        if (genre !== "audio") { return; }
        if (s.type === "inbound-rtp") {
          ligne.packetsReceived += s.packetsReceived || 0;
          ligne.totalAudioEnergy += s.totalAudioEnergy || 0;
          ligne.audioLevel = Math.max(ligne.audioLevel, s.audioLevel || 0);
          ligne.packetsLost += s.packetsLost || 0;
        } else if (s.type === "outbound-rtp") {
          ligne.packetsSent += s.packetsSent || 0;
        }
      });
      sortie.push(ligne);
    }
    return sortie;
  };

  const ouvrir = XMLHttpRequest.prototype.open;
  const expedier = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function (method, url, ...reste) {
    this.__benchUrl = String(url);
    return ouvrir.call(this, method, url, ...reste);
  };
  XMLHttpRequest.prototype.send = function (body) {
    if (suivie(this.__benchUrl)) {
      const url = this.__benchUrl;
      const request = lire(body);
      this.addEventListener("load", () => {
        let response = null;
        try { response = lire(this.response); } catch (e) { response = null; }
        noter("rpc", {url: url, request: request, response: response});
      });
    }
    return expedier.call(this, body);
  };

  const chercher = window.fetch.bind(window);
  window.fetch = async (input, init) => {
    const url = typeof input === "string" ? input : (input && input.url) || "";
    const reponse = await chercher(input, init);
    if (suivie(url) && actif()) {
      const request = init ? lire(init.body) : null;
      reponse.clone().text().then((texte) => {
        noter("rpc", {url: url, request: request, response: lire(texte)});
      }).catch(() => {});
    }
    return reponse;
  };

  const ecouterBus = (cible) => {
    cible.addEventListener("message", (ev) => {
      const d = ev.data;
      if (!d || d.type !== "notification" || !Array.isArray(d.data)) { return; }
      for (const n of d.data) {
        const m = n && n.message;
        if (m && BUS_TYPES.includes(m.type)) {
          noter("bus", {type: m.type, payload: m.payload});
        }
      }
    });
  };
  for (const nom of ["SharedWorker", "Worker"]) {
    const NatifW = window[nom];
    if (!NatifW) { continue; }
    const EnveloppeW = function (...args) {
      const w = new NatifW(...args);
      ecouterBus(nom === "SharedWorker" ? w.port : w);
      return w;
    };
    EnveloppeW.prototype = NatifW.prototype;
    Object.setPrototypeOf(EnveloppeW, NatifW);
    window[nom] = EnveloppeW;
  }
})();
""" % json.dumps(BUS_TYPES)


# ─── Pilotes DevTools ─────────────────────────────────────────────────────


def choose_driver(which=shutil.which):
    """« selenium » quand `chromedriver` est dans le PATH, « cdp » sinon."""
    return "selenium" if which("chromedriver") else "cdp"


class CdpError(Exception):
    """Le protocole DevTools a répondu par une erreur, ou ne répond plus."""


class CdpDriver:
    """Le protocole DevTools par websocket-client, sur la page du Chromium
    qui écoute `port`. L'en-tête Origin n'est pas envoyé : Chromium
    refuse sinon la connexion d'une origine qu'il n'a pas autorisée."""

    def __init__(self, port, timeout=CDP_TIMEOUT, opener=None):
        import websocket

        ouvreur = (
            opener or urllib.request.build_opener(urllib.request.ProxyHandler({})).open
        )
        with ouvreur(f"http://127.0.0.1:{port}/json/list", timeout=10) as reponse:
            cibles = json.load(reponse)
        pages = [c for c in cibles if c.get("type") == "page"]
        if not pages:
            raise CdpError(f"no page target on DevTools port {port}")
        self._ws = websocket.create_connection(
            pages[0]["webSocketDebuggerUrl"], timeout=timeout, suppress_origin=True
        )
        self._id = 0
        self._verrou = threading.Lock()

    def cdp(self, method, params):
        """Le `result` de la commande `method` ; CdpError sur une erreur du
        protocole ou une connexion perdue. Les événements reçus en
        attendant sont ignorés."""
        with self._verrou:
            self._id += 1
            numero = self._id
            try:
                self._ws.send(
                    json.dumps({"id": numero, "method": method, "params": params})
                )
                while True:
                    message = json.loads(self._ws.recv())
                    if message.get("id") == numero:
                        break
            except Exception as e:  # noqa: BLE001 - websocket-client lève large
                raise CdpError(f"{method}: {type(e).__name__}: {e}") from e
        if "error" in message:
            raise CdpError(f"{method}: {message['error'].get('message')}")
        return message.get("result", {})

    def close(self):
        try:
            self._ws.close()
        except Exception:  # noqa: BLE001 - fermeture au mieux
            pass


class SeleniumDriver:
    """Le protocole DevTools par Selenium, attaché au Chromium qui écoute
    `port` (debuggerAddress). Le chromedriver est celui de `chromedriver`
    passé au Service : Selenium Manager ne part jamais."""

    def __init__(self, port, chromedriver):
        from selenium import webdriver
        from selenium.webdriver.chrome.service import Service

        options = webdriver.ChromeOptions()
        options.debugger_address = f"127.0.0.1:{port}"
        self._driver = webdriver.Chrome(
            service=Service(executable_path=chromedriver), options=options
        )
        self._verrou = threading.Lock()

    def cdp(self, method, params):
        from selenium.common.exceptions import WebDriverException

        with self._verrou:
            try:
                return self._driver.execute_cdp_cmd(method, params)
            except WebDriverException as e:
                raise CdpError(f"{method}: {e.msg}") from e

    def close(self):
        try:
            self._driver.quit()
        except Exception:  # noqa: BLE001 - fermeture au mieux
            pass


def make_driver(port, which=shutil.which):
    """Le pilote que choose_driver désigne, sur le Chromium de `port`."""
    if choose_driver(which) == "selenium":
        return SeleniumDriver(port, which("chromedriver"))
    return CdpDriver(port)


class Chromium:
    """Un Chromium sans écran sur un profil neuf `profile`, le micro lisant
    `wav`. Il reste dans le groupe de processus de l'appelant : arrêter le
    pair par son groupe l'arrête aussi."""

    def __init__(self, binary, profile, wav, popen=subprocess.Popen, wait=30.0):
        shutil.rmtree(profile, ignore_errors=True)
        Path(profile).mkdir(parents=True)
        self._processus = popen(
            chromium_argv(binary, profile, wav),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        limite = time.monotonic() + wait
        self.port = None
        while self.port is None:
            if self._processus.poll() is not None:
                raise CdpError(f"chromium exited ({self._processus.returncode})")
            if time.monotonic() > limite:
                self.close()
                raise CdpError(f"chromium wrote no DevTools port within {wait:g} s")
            time.sleep(0.1)
            self.port = devtools_port(profile)

    def close(self):
        if self._processus.poll() is None:
            self._processus.terminate()
            try:
                self._processus.wait(5)
            except subprocess.TimeoutExpired:
                self._processus.kill()
                self._processus.wait(5)


class ChromiumFactory:
    """Le `browser_factory` par défaut : un Chromium par pair sous
    `workdir/profile-<nom>`, tous sur la tonalité `workdir/tone.wav`,
    écrite à la première demande."""

    def __init__(self, workdir, binary):
        self.workdir = Path(workdir)
        self.binary = binary

    def __call__(self, name):
        self.workdir.mkdir(parents=True, exist_ok=True)
        wav = self.workdir / "tone.wav"
        if not wav.is_file():
            write_tone_wav(wav)
        return Chromium(self.binary, self.workdir / f"profile-{name}", wav)


# ─── Les pairs ────────────────────────────────────────────────────────────


class _Pair:
    def __init__(self, browser, driver):
        self.browser = browser
        self.driver = driver
        self.capture = False
        self.captured = []
        self.verrou = threading.Lock()


def _texte_erreur(details):
    exception = details.get("exception") or {}
    return str(exception.get("description") or details.get("text") or details)


class CallPeers:
    """Les pairs web, un Chromium chacun, lancés à leur première commande.

    `users` donne le mot de passe de chaque login ; `driver_factory(port)`
    rend un pilote (`cdp`, `close`) et `browser_factory(nom)` un navigateur
    (`port`, `close`). Les commandes d'un même pair passent une à une."""

    def __init__(
        self,
        base_url,
        users,
        db,
        driver_factory,
        browser_factory,
        *,
        sleep=time.sleep,
        clock=time.monotonic,
    ):
        self.base_url = base_url.rstrip("/")
        self.users = dict(users)
        self.db = db
        self._driver_factory = driver_factory
        self._browser_factory = browser_factory
        self._sleep = sleep
        self._clock = clock
        self._pairs = {}
        self._verrou = threading.Lock()

    def _pair(self, name):
        if not isinstance(name, str) or not _NOM_PAIR.fullmatch(name):
            raise ValueError(f"invalid peer name: {name!r}")
        with self._verrou:
            pair = self._pairs.get(name)
            if pair is None:
                browser = self._browser_factory(name)
                try:
                    driver = self._driver_factory(browser.port)
                    driver.cdp("Page.enable", {})
                    driver.cdp(
                        "Page.addScriptToEvaluateOnNewDocument", {"source": INIT_SCRIPT}
                    )
                except BaseException:
                    browser.close()
                    raise
                pair = self._pairs[name] = _Pair(browser, driver)
        return pair

    def _evaluate(self, pair, expression):
        reponse = pair.driver.cdp(
            "Runtime.evaluate",
            {"expression": expression, "awaitPromise": True, "returnByValue": True},
        )
        if "exceptionDetails" in reponse:
            raise PageError(_texte_erreur(reponse["exceptionDetails"]))
        return reponse.get("result", {}).get("value")

    def _wait(self, pair, expression, timeout, what):
        """Attend que `expression` soit vraie dans la page, sondée toutes
        les 0,2 s ; une page en cours de chargement compte pour fausse.
        PageError après `timeout` secondes."""
        limite = self._clock() + timeout
        while True:
            try:
                if self._evaluate(pair, expression):
                    return
            except (PageError, CdpError):
                pass
            if self._clock() > limite:
                raise PageError(f"{what}: not ready within {timeout:g} s")
            self._sleep(0.2)

    def _navigate(self, pair, path, ready=READY_JS):
        """Charge `base_url + path` et attend le nouveau document (et
        `ready`). Les entrées de capture de l'ancien document passent
        d'abord du côté Python, pour que dump les rende toutes."""
        if pair.capture:
            entrees = self._evaluate(
                pair, "window.__benchCapture ? window.__benchCapture.splice(0) : []"
            )
            pair.captured.extend(entrees or [])
        self._evaluate(pair, "window.__benchAncien = true")
        pair.driver.cdp("Page.navigate", {"url": self.base_url + path})
        self._wait(
            pair,
            "!window.__benchAncien && document.readyState === 'complete'",
            30,
            path,
        )
        if ready:
            self._wait(pair, ready, 60, path)

    def run(self, peer, command, args):
        """Joue `command` avec `args` sur le pair `peer` et rend un dict.

        ValueError avant toute page pour une commande ou des arguments
        refusés (voir js_for) et pour un login sans mot de passe connu ;
        PageError quand la page lève ; CdpError quand le navigateur ne
        répond plus."""
        args = dict(args or {})
        if command not in COMMANDS:
            raise ValueError(f"unknown command: {command!r}")
        if command == "login":
            user = args.get("user")
            if user not in mb.USERS or not self.users.get(user):
                raise ValueError(f"no password for bench user {user!r}")
            expression = js_for(
                "login", {"user": user, "password": self.users[user], "db": self.db}
            )
        else:
            expression = js_for(command, args)
        pair = self._pair(peer)
        with pair.verrou:
            if command == "login":
                self._navigate(pair, "/web/login", ready=None)
                valeur = self._evaluate(pair, expression)
                self._navigate(pair, "/odoo/discuss")
                return {"user": args["user"], **(valeur or {})}
            if command == "open":
                self._navigate(
                    pair,
                    f"/odoo/discuss?active_id=discuss.channel_{args['channel_id']}",
                )
                return self._evaluate(pair, expression)
            if command == "capture":
                valeur = self._evaluate(pair, expression)
                if args["action"] == "start":
                    pair.capture = True
                    pair.captured = []
                    return valeur
                entrees = pair.captured + (valeur or {}).get("entries", [])
                pair.captured = []
                return {"entries": entrees}
            return self._evaluate(pair, expression)

    def close_all(self):
        """Ferme chaque pilote et chaque navigateur."""
        with self._verrou:
            pairs = list(self._pairs.values())
            self._pairs.clear()
        for pair in pairs:
            pair.driver.close()
            pair.browser.close()


# ─── Le serveur de contrôle ──────────────────────────────────────────────


def _handler(peers, token, log):
    class Handler(http.server.BaseHTTPRequestHandler):
        server_version = "mobile-bench-callpeer"

        def log_message(self, fmt, *args):
            # la méthode, le chemin et le statut seuls : ni en-têtes ni
            # corps, donc ni jeton ni mot de passe
            if log is not None:
                statut = args[1] if len(args) > 1 else ""
                log(f"{self.command} {self.path.split('?')[0]} {statut}")

        def _repondre(self, statut, corps):
            donnees = json.dumps(corps).encode()
            self.send_response(statut)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(donnees)))
            self.end_headers()
            self.wfile.write(donnees)

        def do_GET(self):
            if self.path == "/health":
                self._repondre(200, {"ok": True})
            else:
                self._repondre(404, {"error": "not found"})

        def do_POST(self):
            if not authorized(self.headers.get("Authorization"), token):
                self._repondre(401, {"error": "unauthorized"})
                return
            trouve = _CHEMIN.fullmatch(self.path)
            if not trouve or trouve.group(2) not in COMMANDS:
                self._repondre(404, {"error": "not found"})
                return
            nom, commande = trouve.groups()
            try:
                longueur = int(self.headers.get("Content-Length") or 0)
                if not 0 <= longueur <= _CORPS_MAX:
                    raise ValueError("body too large")
                brut = self.rfile.read(longueur) if longueur else b""
                args = json.loads(brut) if brut.strip() else {}
                if not isinstance(args, dict):
                    raise ValueError("arguments must be a JSON object")
                if not _NOM_PAIR.fullmatch(nom):
                    raise ValueError(f"invalid peer name: {nom!r}")
                resultat = peers.run(nom, commande, args)
            except ValueError as e:
                self._repondre(400, {"error": str(e)})
                return
            except Exception as e:  # noqa: BLE001 - la page ou le navigateur
                self._repondre(502, {"error": str(e)})
                return
            self._repondre(200, resultat)

    return Handler


def serve(
    peers,
    token,
    host="127.0.0.1",
    port=0,
    port_file=None,
    server_ready=None,
    log=None,
):
    """Sert le contrôle des pairs sur `host:port` jusqu'à l'arrêt du
    serveur (shutdown) ou une exception.

    `GET /health` rend 200 sans jeton. `POST /peer/<nom>/<commande>` exige
    le jeton (401 sinon) et une commande de COMMANDS (404 sinon) ; il rend
    200 et le dict de `peers.run`, 400 pour des arguments refusés
    (ValueError), 502 avec le texte de l'erreur de la page ou du
    navigateur. Le port réellement lié s'écrit dans `port_file`, puis
    `server_ready(serveur)` est appelé. `log(ligne)`, quand il est donné,
    reçoit la méthode, le chemin et le statut de chaque requête. ValueError
    pour une adresse d'écoute qui n'est pas 127.0.0.1."""
    if host != "127.0.0.1":
        raise ValueError(f"the web peer listens on 127.0.0.1 only, not {host!r}")
    serveur = http.server.ThreadingHTTPServer((host, port), _handler(peers, token, log))
    serveur.daemon_threads = True
    try:
        if port_file is not None:
            fichier = Path(port_file)
            fichier.parent.mkdir(parents=True, exist_ok=True)
            fd, temporaire = tempfile.mkstemp(
                dir=fichier.parent, prefix=f".{fichier.name}."
            )
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(f"{serveur.server_address[1]}\n")
            os.replace(temporaire, fichier)
        if server_ready is not None:
            server_ready(serveur)
        serveur.serve_forever(poll_interval=0.2)
    finally:
        serveur.server_close()


def users_from_env(environ=os.environ):
    """{login: mot de passe} des utilisateurs du banc dont la variable de
    mot de passe est posée dans `environ`."""
    return {
        login: environ[variable]
        for login, variable in mb.USER_PASSWORDS.items()
        if environ.get(variable)
    }


def main(argv=None):
    """Point d'entrée : sert le contrôle des pairs jusqu'à SIGTERM ou
    SIGINT, puis ferme les navigateurs. Rend 2, sans rien lancer, quand
    BENCH_CALLPEER_TOKEN manque ou que chromium est introuvable."""
    parser = argparse.ArgumentParser(description="Bench headless Odoo web peer")
    parser.add_argument("--base", required=True)
    parser.add_argument("--db", default=mb.DB)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--port-file", type=Path)
    parser.add_argument(
        "--workdir", type=Path, default=Path("cache/mobile_bench/callpeer")
    )
    parser.add_argument("--chromium", default=shutil.which("chromium"))
    options = parser.parse_args(argv)
    jeton = os.environ.get("BENCH_CALLPEER_TOKEN", "")
    if not jeton:
        print("callpeer: BENCH_CALLPEER_TOKEN is not set", file=sys.stderr)
        return 2
    if not options.chromium:
        print("callpeer: chromium is not in PATH", file=sys.stderr)
        return 2
    pairs = CallPeers(
        options.base,
        users_from_env(),
        options.db,
        make_driver,
        ChromiumFactory(options.workdir, options.chromium),
    )

    def arreter(_signum, _frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, arreter)
    try:
        serve(
            pairs,
            jeton,
            port=options.port,
            port_file=options.port_file,
            server_ready=lambda s: print(
                f"callpeer listening on 127.0.0.1:{s.server_address[1]}", flush=True
            ),
            log=lambda ligne: print(f"callpeer: {ligne}", flush=True),
        )
    except KeyboardInterrupt:
        pass
    finally:
        pairs.close_all()
    return 0


if __name__ == "__main__":
    sys.exit(main())
