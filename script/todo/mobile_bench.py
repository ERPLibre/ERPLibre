#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le banc d'essai mobile local : le cœur pur.

Le banc fait tourner sur ce poste un Odoo 18 jetable (base `mobile_bench`,
copiée du gabarit `mobile_bench_tpl`), un ntfy et deux mandataires http et
https que le téléphone atteint par le Wi-Fi. Ce module décide les noms, les
ports, les chemins, les URL et le contenu des fichiers ; il lit et écrit
`state.json` et les fichiers d'environnement du banc, et rien d'autre. Les
processus, PostgreSQL et adb vivent dans mobile_bench_server et
mobile_bench_phone.

Tout ce qui est secret vit sous `private/mobile_bench/` (0700, ignoré par
git), le reste sous `cache/mobile_bench/`. Le fichier de l'utilisateur,
`private/mobile/uiautomator.env`, n'est jamais écrit : write_env refuse
tout chemin hors de `private/mobile_bench/`.

Les messages de BenchError s'affichent tels quels.
"""

import contextlib
import dataclasses
import hashlib
import ipaddress
import json
import os
import secrets
import tempfile
from pathlib import Path

from script.reverse_proxy import local_cert
from script.todo import mobile_uia, ntfy_mobile

DB = "mobile_bench"
TEMPLATE = "mobile_bench_tpl"

#: Odoo écoute la boucle locale ; les deux mandataires et ntfy, l'adresse
#: LAN. Hors des ports usuels, pour ne croiser aucune instance de dev.
PORTS = {
    "odoo": 18069,
    "http": 18080,
    "https": 18443,
    "ntfy_http": 18090,
    "ntfy_https": 18453,
}
SCHEMES = ("http", "https")
DEFAULT_SCHEME = "https"

MODULES = ("mail", "project", "crm", "erplibre_mobile_chat")
CHAT_MODULE = "erplibre_mobile_chat"

#: La source du module : le dépôt d'addons du checkout, lu à la référence
#: distante. Le banc l'exporte par `git archive` et ne touche ni à sa
#: branche ni à son arbre de travail.
ADDONS_REPO = Path("odoo18.0/addons/ERPLibre_erplibre_addons")
REMOTE = "ERPLibre"
BRANCH = "18.0_mobile_chat"
REF = f"{REMOTE}/{BRANCH}"

USERS = ("bench_phone", "bench_peer")
CHANNEL = "Bench chat"
PROJECT = "Bench project"
CA_NAME = "ERPLibre mobile bench test CA"

#: Sous cette version majeure de WebView, l'application affiche son message
#: de mise à jour : aucun scénario ne s'y lance. C'est le MIN_CHROME de
#: l'écran de démarrage de l'app (mobile/erplibre_home_mobile/src/
#: index.html), le Chrome de la cible de son bundle.
WEBVIEW_MIN_MAJOR = 111

BENCH_SETUP = "bench_setup"
SCENARIOS = ("migration_history", "create_and_sync", "sync_stars", "chat_push")

ODOO_VERSION = "18.0"

#: Préfixes de noms d'interface des tunnels : la source de la route vers
#: Internet y passe quand un VPN est monté, et le téléphone ne la joint pas.
_TUNNELS = ("tun", "tap", "wg", "ppp", "tailscale", "zt", "ipsec", "vti")


class BenchError(Exception):
    """Refus ou échec du banc ; le message s'affiche tel quel."""


@dataclasses.dataclass
class ModuleSource:
    """Le commit du module de chat lu à la référence : son sha complet, son
    sujet et la `version` de son manifeste ("" quand elle est illisible)."""

    sha: str
    subject: str
    version: str


@dataclasses.dataclass(frozen=True)
class Paths:
    """Les chemins du banc sous une racine de checkout."""

    root: Path
    private: Path
    cache: Path
    env: Path
    state: Path
    uia_env: Path
    odoo_conf: Path
    tls_ca: Path
    tls_server: Path
    ntfy_dir: Path
    ntfy_yml: Path
    ntfy_auth: Path
    data: Path
    log: Path
    run: Path
    addons_extra: Path
    ntfy_cache: Path
    ca_bundle: Path


def paths(root):
    """Les chemins du banc sous `root` ; rien n'est créé."""
    root = Path(root)
    private = root / "private" / "mobile_bench"
    cache = root / "cache" / "mobile_bench"
    ntfy_dir = private / "ntfy"
    return Paths(
        root=root,
        private=private,
        cache=cache,
        env=private / "bench.env",
        state=private / "state.json",
        uia_env=private / "uiautomator.env",
        odoo_conf=private / "odoo.conf",
        tls_ca=private / "tls" / "ca",
        tls_server=private / "tls" / "server",
        ntfy_dir=ntfy_dir,
        ntfy_yml=ntfy_dir / "server.yml",
        ntfy_auth=ntfy_dir / "user.db",
        data=cache / "data",
        log=cache / "log",
        run=cache / "run",
        addons_extra=cache / "addons_extra",
        ntfy_cache=cache / "ntfy",
        ca_bundle=cache / "ca-bundle.pem",
    )


def assert_bench_db(name):
    """`name` s'il est l'une des deux bases du banc, ValueError sinon.

    Toute suppression ou remise à zéro de base passe par ici : la
    comparaison est exacte, sans casse ni espace tolérés."""
    if name not in (DB, TEMPLATE):
        raise ValueError(f"not a bench database: {name!r}")
    return name


def odoo_venv_python(root):
    """Le python du venv Odoo 18 du checkout.

    Le venv se trouve par le motif `.venv.odoo18.0_*`, dont le nom porte
    aussi la version de Python. BenchError quand `.odoo-version` n'est pas
    18.0, quand `odoo18.0/odoo/odoo-bin` manque, quand le motif trouve zéro
    ou plusieurs dossiers, ou quand l'unique venv n'a pas de `bin/python`."""
    root = Path(root)
    try:
        version = (root / ".odoo-version").read_text(encoding="utf-8").strip()
    except OSError:
        version = None
    if version != ODOO_VERSION:
        raise BenchError(
            f"the bench needs Odoo {ODOO_VERSION}; .odoo-version says {version!r}"
        )
    if not (root / f"odoo{ODOO_VERSION}" / "odoo" / "odoo-bin").is_file():
        raise BenchError(f"odoo{ODOO_VERSION}/odoo/odoo-bin is missing")
    venvs = sorted(v for v in root.glob(f".venv.odoo{ODOO_VERSION}_*") if v.is_dir())
    if len(venvs) != 1:
        noms = ", ".join(v.name for v in venvs) or "none"
        raise BenchError(
            f"expected exactly one .venv.odoo{ODOO_VERSION}_* venv, found: {noms}"
        )
    python = venvs[0] / "bin" / "python"
    if not python.exists():
        raise BenchError(f"{venvs[0].name}/bin/python is missing")
    return python


def urls(lan_ip, ports):
    """Les URL que le téléphone emploie, par clé `http`, `https`,
    `ntfy_http`, `ntfy_https`."""
    return {
        "http": f"http://{lan_ip}:{ports['http']}",
        "https": f"https://{lan_ip}:{ports['https']}",
        "ntfy_http": f"http://{lan_ip}:{ports['ntfy_http']}",
        "ntfy_https": f"https://{lan_ip}:{ports['ntfy_https']}",
    }


def addons_path(root):
    """L'addons_path du banc. Le module exporté passe EN TÊTE : Odoo prend
    le premier module d'un nom donné, et l'export l'emporte ainsi sur la
    copie du dépôt d'addons, qui suit la branche du checkout."""
    root = Path(root)
    return [
        paths(root).addons_extra,
        root / "odoo18.0" / "odoo" / "addons",
        root / "odoo18.0" / "odoo" / "odoo" / "addons",
        root / ADDONS_REPO,
    ]


def render_odoo_conf(p, *, addons, admin_passwd, db_user, smtp_port, ports):
    """Le texte de `odoo.conf` du banc.

    Odoo n'écoute que 127.0.0.1 ; avec `workers = 0`, le bus passe par le
    port web, d'où l'absence de `gevent_port`. `dbfilter` et `list_db`
    restreignent l'instance à la base du banc. Le SMTP vise un port local
    où rien n'écoute : aucun courriel ne sort. `db_host = False` passe par
    le socket Unix de PostgreSQL.

    ValueError quand une valeur porte une fin de ligne : elle ajouterait
    une option au fichier."""
    options = [
        ("addons_path", ",".join(str(a) for a in addons)),
        ("admin_passwd", admin_passwd),
        ("db_host", "False"),
        ("db_port", "False"),
        ("db_user", db_user),
        ("dbfilter", f"^{DB}$"),
        ("list_db", "False"),
        ("http_interface", "127.0.0.1"),
        ("http_port", str(ports["odoo"])),
        ("workers", "0"),
        ("max_cron_threads", "1"),
        ("proxy_mode", "True"),
        ("data_dir", str(p.data)),
        ("logfile", str(p.log / "odoo.log")),
        ("log_level", "info"),
        ("smtp_server", "127.0.0.1"),
        ("smtp_port", str(smtp_port)),
    ]
    for cle, valeur in options:
        if "\n" in valeur or "\r" in valeur:
            raise ValueError(cle)
    return "[options]\n" + "".join(f"{c} = {v}\n" for c, v in options)


def new_secrets(rng=secrets):
    """Les mots de passe du banc, tirés de `rng` (le module secrets par
    défaut) : 32 caractères base64url chacun."""
    return {
        "BENCH_ADMIN_PASSWD": rng.token_urlsafe(24),
        "BENCH_PHONE_PASSWORD": rng.token_urlsafe(24),
        "BENCH_PEER_PASSWORD": rng.token_urlsafe(24),
    }


def default_state():
    """L'état d'un banc neuf ; un dict frais à chaque appel."""
    return {
        "scheme": DEFAULT_SCHEME,
        "ports": dict(PORTS),
        "lan_ip": None,
        "adb": {},
        "variant": None,
        "module": None,
        "tests_checkout": None,
        "auto_reconnect": True,
    }


def load_state(path):
    """(état, problème) lu de `path`.

    Fichier absent : (default_state(), None). Fichier illisible, JSON
    invalide ou autre chose qu'un objet : (default_state(), « <chemin> :
    <raison> »), et le fichier reste tel quel pour que l'utilisateur le
    voie. Un objet valide est complété par les valeurs par défaut, `ports`
    clé par clé."""
    path = Path(path)
    try:
        texte = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return default_state(), None
    except (OSError, UnicodeDecodeError) as e:
        return default_state(), f"{path}: {e}"
    try:
        lu = json.loads(texte)
    except ValueError as e:
        return default_state(), f"{path}: {e}"
    if not isinstance(lu, dict):
        return default_state(), f"{path}: not a JSON object"
    state = default_state()
    state.update(lu)
    ports = lu.get("ports")
    state["ports"] = {**PORTS, **(ports if isinstance(ports, dict) else {})}
    return state, None


def ensure_private(p):
    """Crée `p.private` et le remet en 0700 ; crée `p.cache`."""
    p.private.mkdir(parents=True, exist_ok=True)
    os.chmod(p.private, 0o700)
    p.cache.mkdir(parents=True, exist_ok=True)


def save_state(p, state):
    """Écrit `state` dans `p.state`, en 0600 sous un dossier en 0700.

    L'écriture passe par un fichier temporaire du même dossier, créé en
    0600 par mkstemp, qui remplace l'ancien par os.replace : une
    interruption laisse l'ancien fichier entier."""
    ensure_private(p)
    fd, temporaire = tempfile.mkstemp(
        dir=p.private, prefix=f".{p.state.name}.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2, sort_keys=True)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporaire, p.state)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(temporaire)
        raise
    os.chmod(p.state, 0o600)


def _sous_private(p, path):
    prive = p.private.resolve()
    return prive in Path(path).resolve().parents


def write_env(p, path, values):
    """Pose `values` dans le fichier `CLÉ=VALEUR` `path`, en 0600, par
    mobile_uia.write_file (atomique, autres lignes gardées).

    BenchError, sans rien créer : `path` n'est pas sous `p.private` une
    fois les liens et les `..` résolus. BenchError qui nomme le fichier,
    sans le réécrire : il porte une ligne sans `=`, ou une valeur porte une
    fin de ligne."""
    if not _sous_private(p, path):
        raise BenchError(f"refusing to write outside {p.private}: {path}")
    ensure_private(p)
    try:
        mobile_uia.write_file(p.root, path, values)
    except ValueError as e:
        raise BenchError(f"{path}: not rewritten ({e})") from e
    os.chmod(path, 0o600)


def load_env(path):
    """(valeurs, problème) du fichier `CLÉ=VALEUR` `path`.

    Fichier absent : ({}, None). Lignes sans `=` : les valeurs lisibles et
    un problème qui nomme le fichier et les lignes. Fichier illisible :
    ({}, problème). Le fichier n'est jamais modifié."""
    path = Path(path)
    try:
        valeurs = mobile_uia.read_file(path)
        mauvaises = mobile_uia.lines_without_equals(path)
    except (OSError, UnicodeDecodeError) as e:
        return {}, f"{path}: {e}"
    if mauvaises:
        lignes = ", ".join(str(n) for n in mauvaises)
        return valeurs, f"{path}: lines without '=': {lignes}"
    return valeurs, None


def parse_ip_addr(text):
    """[(interface, IPv4Interface)] tirés de `ip -4 -o addr show`, sans la
    boucle locale ni les lignes illisibles. La forme point à point
    « inet A peer B/32 » donne A en /32."""
    res = []
    for ligne in text.splitlines():
        mots = ligne.split()
        if len(mots) < 4 or mots[2] != "inet":
            continue
        try:
            adresse = ipaddress.IPv4Interface(mots[3])
        except ValueError:
            continue
        if adresse.ip.is_loopback or adresse.ip.is_unspecified:
            continue
        res.append((mots[1].rstrip(":"), adresse))
    return res


def parse_route_src(text):
    """L'adresse qui suit `src` dans `ip -4 route get <adresse>`, None
    sans `src` valide."""
    mots = text.split()
    for i, mot in enumerate(mots[:-1]):
        if mot == "src":
            try:
                return str(ipaddress.IPv4Address(mots[i + 1]))
            except ValueError:
                return None
    return None


def _tunnel(nom, adresse):
    return adresse.network.prefixlen == 32 or nom.startswith(_TUNNELS)


def choose_lan_ip(interfaces, phone_ip, route_src):
    """L'adresse LAN sur laquelle le banc écoute, ou None.

    D'abord l'interface dont le sous-réseau contient `phone_ip` : le
    téléphone la joint. Sinon `route_src`, s'il est porté par une interface
    qui n'est pas un tunnel (nom de tunnel, ou /32 sans voisin possible).
    Jamais la boucle locale ni 0.0.0.0, que parse_ip_addr écarte déjà."""
    if phone_ip:
        try:
            telephone = ipaddress.IPv4Address(phone_ip)
        except ValueError:
            telephone = None
        if telephone is not None:
            for _nom, adresse in interfaces:
                if telephone in adresse.network and telephone != adresse.ip:
                    return str(adresse.ip)
    if route_src:
        for nom, adresse in interfaces:
            if str(adresse.ip) == route_src and not _tunnel(nom, adresse):
                return route_src
    return None


def lan_listen_ip(lan_ip):
    """`lan_ip` en texte quand c'est une adresse IPv4 qu'un serveur du banc
    peut écouter face au LAN ; ValueError pour None, une chaîne qui n'est
    pas une IPv4, la boucle locale ou 0.0.0.0. Le banc n'a pas de repli :
    sans adresse LAN, rien n'écoute."""
    if not lan_ip:
        raise ValueError("no LAN address")
    try:
        adresse = ipaddress.IPv4Address(lan_ip)
    except ValueError as e:
        raise ValueError(f"no LAN address: {e}") from e
    if adresse.is_loopback or adresse.is_unspecified:
        raise ValueError(f"no LAN address: {lan_ip} is not on the LAN")
    return str(adresse)


def server_cert(p):
    """(certificat, clé) du serveur du banc, tels que local_cert.issue les
    range dans `p.tls_server`."""
    fichiers = local_cert.paths(p.tls_server)
    return Path(fichiers["server_crt"]), Path(fichiers["server_key"])


def proxy_argv(p, scheme, lan_ip, ports, python):
    """La commande du mandataire `scheme` (`http` ou `https`) du banc.

    Il écoute `lan_ip` sur `ports[scheme]` et relaie vers l'Odoo de la
    boucle locale ; avec `workers = 0`, le bus passe par le port web, que
    reçoivent donc --web-port et --websocket-port. En https, il présente le
    certificat serveur du banc. ValueError pour un autre `scheme` et pour
    une adresse que lan_listen_ip refuse."""
    if scheme not in SCHEMES:
        raise ValueError(f"unknown scheme: {scheme!r}")
    ip = lan_listen_ip(lan_ip)
    odoo = str(ports["odoo"])
    argv = [
        str(python),
        str(p.root / "script" / "reverse_proxy" / "main.py"),
        "--listen", ip,
        "--port", str(ports[scheme]),
        "--odoo-host", "127.0.0.1",
        "--web-port", odoo,
        "--websocket-port", odoo,
        "--quiet",
    ]  # fmt: skip
    if scheme == "https":
        crt, key = server_cert(p)
        argv += ["--tls-cert", str(crt), "--tls-key", str(key)]
    return argv


def _yml_quoted(cle, valeur):
    """`cle: "valeur"` ; ValueError quand la valeur porte un guillemet, une
    barre oblique inverse ou une fin de ligne, qui changeraient la lecture
    de la ligne en YAML."""
    valeur = str(valeur)
    if any(c in valeur for c in '"\\\n\r'):
        raise ValueError(f"{cle}: unusable value {valeur!r}")
    return f'{cle}: "{valeur}"\n'


def render_ntfy_yml(p, lan_ip, ports):
    """Le texte de `server.yml` du ntfy du banc.

    ntfy écoute `lan_ip` seulement, en http sur `ports["ntfy_http"]` et en
    https sur `ports["ntfy_https"]` avec le certificat serveur du banc ;
    `base-url` est l'URL https. Tout accès anonyme est refusé par défaut :
    les droits viennent du fichier d'accès du banc (voir
    mobile_bench_server.ensure_access). L'adresse LAN est exemptée des
    limites de requêtes, car Odoo, sur ce poste, publie toutes les
    notifications depuis elle. ValueError pour une adresse que
    lan_listen_ip refuse et pour un chemin inutilisable entre guillemets."""
    ip = lan_listen_ip(lan_ip)
    crt, key = server_cert(p)
    lignes = [
        ("listen-http", f"{ip}:{ports['ntfy_http']}"),
        ("listen-https", f"{ip}:{ports['ntfy_https']}"),
        ("cert-file", crt),
        ("key-file", key),
        ("base-url", f"https://{ip}:{ports['ntfy_https']}"),
        ("auth-file", p.ntfy_auth),
        ("auth-default-access", "deny-all"),
        ("cache-file", p.ntfy_cache / "cache.db"),
        (ntfy_mobile.EXEMPT_HOSTS_KEY, ip),
    ]
    return "".join(_yml_quoted(cle, valeur) for cle, valeur in lignes)


def setup_link(scheme, u, token, prefix):
    """Le lien `erplibre-ntfy:setup` du banc pour `scheme`.

    Le téléphone s'abonne à l'URL ntfy de `scheme` dans `u` (voir urls) ;
    `odoo=` porte toujours l'URL http de ntfy, celle que l'Odoo du poste
    joint sans vérifier de certificat. L'application enregistre chez Odoo
    un point de terminaison bâti sur `odoo=` quand il est présent.
    ValueError pour un autre schéma."""
    if scheme not in SCHEMES:
        raise ValueError(f"unknown scheme: {scheme!r}")
    return ntfy_mobile.build_link(
        u["ntfy_https"] if scheme == "https" else u["ntfy_http"],
        token,
        prefix,
        ntfy_mobile.DEFAULT_CACHE_SECONDS,
        odoo_url=u["ntfy_http"],
    )


def cert_names(lan_ip, hostname):
    """Les noms du certificat serveur, dans l'ordre, sans doublon."""
    noms = [lan_ip, hostname, f"{hostname}.local", "localhost", "127.0.0.1"]
    return list(dict.fromkeys(noms))


def template_key(module_sha, odoo_sha, post_install):
    """`mobile_bench:<16 hex>`, empreinte du sha du module, du commit
    d'Odoo et du script de post-installation. Les trois parties sont
    séparées par NUL : déplacer un caractère d'une partie à l'autre change
    la clé. Une clé différente marque le gabarit périmé."""
    brut = "\0".join((module_sha, odoo_sha, post_install)).encode("utf-8")
    return "mobile_bench:" + hashlib.sha256(brut).hexdigest()[:16]
