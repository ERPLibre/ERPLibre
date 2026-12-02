#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Rapport HTML de migration d'un site web : la première version et la
dernière, page par page.

Le lecteur est le responsable du site, pas l'intégrateur : il veut savoir
quelles pages ont changé, lesquelles manquent, et quoi corriger. Le rapport
montre donc chaque page dans les deux versions, en captures pleine page —
en-tête et pied compris — sur bureau et sur mobile, avec ce qui change
dans le texte, le référencement, les liens et les formulaires.

Comment
-------
Chaque base est servie par l'Odoo de SA version, démarré directement depuis
son venv et ses sources : la version active du checkout n'a pas besoin
d'être l'une des deux. Les pages viennent du sitemap — recalculé, le cache
effacé —, des pages du site et des URL du menu. Firefox sans écran les
capture ; le statut HTTP et la redirection finale viennent d'une requête à
part, Selenium ne les donnant pas.

Une page est :

- ajoutée    : présente dans la cible seulement ;
- supprimée  : présente dans la source, absente ou en erreur 404 dans la
               cible, sans page cible qui lui ressemble ;
- déplacée   : la source redirige vers une autre URL dans la cible, ou une
               page cible nouvelle porte le même texte ;
- en erreur  : la cible répond 500 ou plus ;
- modifiée   : texte, titre, description, titres h1, formulaires, liens ou
               images cassés diffèrent ;
- inchangée  : rien de cela.

Sortie : <dossier>/index.html, les captures dans <dossier>/images/, et les
données dans <dossier>/report.json, que relit --apply-redirects.

Écritures : le sitemap en cache des deux bases est effacé, et Odoo, en
servant les pages, peut régénérer ses fichiers d'assets. --apply-redirects
crée des redirections 301 dans la base cible ; rien d'autre n'est écrit.
"""

import argparse
import configparser
import datetime
import difflib
import glob
import html
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.parse

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import smoke_internal_ui as internal  # noqa: E402
import smoke_public_url as smoke  # noqa: E402

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


PORT_SOURCE = 8171
PORT_TARGET = 8172
DESKTOP = (1366, 900)
# Firefox ne descend pas sous 500 pixels de large ; c'est déjà la
# disposition téléphone de Bootstrap, qui commence sous 576.
MOBILE = (500, 900)
# JPEG ne dépasse pas 65 535 pixels de haut ; une page plus longue est
# coupée là, et le rapport le dit.
MAX_HEIGHT = 65000
# Sous ce rapport de ressemblance, deux textes ne sont pas « la même page
# à une autre adresse ».
MOVED_RATIO = 0.6
# Au-dessus, la différence de texte est du bruit : un espace, une date.
SAME_RATIO = 0.995
# Écart visuel entre deux captures bureau, réduites à VISUAL_WIDTH pixels
# de large : part moyenne des pixels qui diffèrent, et écart de hauteur.
# Deux captures d'une même page rendue deux fois restent sous 0,01 ; un
# thème qui perd ses couleurs dépasse 0,2.
VISUAL_WIDTH = 96
VISUAL_PIXELS = 0.05
VISUAL_HEIGHT = 0.15
# Des contenus de démonstration d'Odoo : leur présence dans la cible, et
# pas dans la source, dit qu'un gabarit par défaut a pris la place d'une
# personnalisation (un en-tête, un pied de page).
PLACEHOLDERS = (
    "+1 555-555-5556",
    "+1 (650) 555-0111",
    "555-555-5556",
    "info@yourcompany.com",
    "info@yourcompany.example.com",
    "hello@mycompany.com",
    "YourCompany",
    "Your Company",
    "Lorem ipsum",
    "Fake Buena Vista Avenue",
    "My Company",
    "Ma société",
)
MAX_DIFF_LINES = 40
MAX_LINKS_CHECKED = 400

STATE_ORDER = (
    "error",
    "removed",
    "moved",
    "modified",
    "added",
    "unchanged",
)
STATE_LABEL = {
    "error": "Page in error",
    "removed": "Page removed",
    "moved": "Page moved",
    "modified": "Page modified",
    "added": "Page added",
    "unchanged": "Page unchanged",
}
# Ce qu'un responsable de site doit revoir : tout, sauf l'inchangé.
STATE_TO_REVIEW = {"error", "removed", "moved", "modified", "added"}

# Ce que le navigateur sait de la page, en un appel. Le texte est celui de
# la zone de contenu (#wrap chez Odoo) : l'en-tête et le pied, communs à
# toutes les pages, noieraient chaque différence.
# Sous ce rapport de contraste WCAG entre un texte et son fond, le texte est
# presque invisible : blanc sur crème, gris clair sur blanc. Le seuil
# d'accessibilité est 4,5 ; celui-ci ne retient que l'illisible, que la
# capture réduite ne montre pas toujours.
CONTRAST_MIN = 1.5
MAX_CONTRAST = 30

JS_EXTRACT = """
const CONTRAST_MIN = %(contrast_min)s;
function rgba(c) {
  const m = (c || '').match(/rgba?\\(([^)]+)\\)/);
  if (!m) return null;
  const p = m[1].split(',').map(x => parseFloat(x));
  return [p[0], p[1], p[2], p.length > 3 ? p[3] : 1];
}
function lum(c) {
  const f = v => { v /= 255;
    return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
  return 0.2126 * f(c[0]) + 0.7152 * f(c[1]) + 0.0722 * f(c[2]);
}
function fondDe(el) {
  // Les fonds des ancêtres jusqu'au premier opaque, composés du haut vers
  // le bas sur du blanc. Un fond en image ne se mesure pas : null.
  const pile = [];
  for (let e = el; e; e = e.parentElement) {
    const s = getComputedStyle(e);
    if (s.backgroundImage && s.backgroundImage !== 'none') return null;
    const b = rgba(s.backgroundColor);
    if (b && b[3] > 0) { pile.push(b); if (b[3] >= 1) break; }
  }
  let c = [255, 255, 255];
  for (let i = pile.length - 1; i >= 0; i--) {
    const b = pile[i];
    c = [0, 1, 2].map(k => b[k] * b[3] + c[k] * (1 - b[3]));
  }
  return c;
}
function illisibles() {
  const lst = [], vus = new Set();
  for (const el of document.body.querySelectorAll('*')) {
    if (lst.length >= %(max_contrast)s) break;
    const direct = Array.from(el.childNodes)
        .filter(n => n.nodeType === 3).map(n => n.textContent).join(' ')
        .replace(/\\s+/g, ' ').trim();
    if (direct.length < 2) continue;
    const r = el.getBoundingClientRect();
    if (r.width <= 2 || r.height <= 2) continue;
    const s = getComputedStyle(el);
    if (s.visibility === 'hidden' || parseFloat(s.opacity) === 0) continue;
    const fg = rgba(s.color), bg = fondDe(el);
    if (!fg || !bg) continue;
    const vu = [0, 1, 2].map(k => fg[k] * fg[3] + bg[k] * (1 - fg[3]));
    const l1 = lum(vu), l2 = lum(bg);
    const ratio = (Math.max(l1, l2) + 0.05) / (Math.min(l1, l2) + 0.05);
    const texte = direct.slice(0, 80);
    if (ratio < CONTRAST_MIN && !vus.has(texte)) {
      vus.add(texte);
      lst.push({text: texte, ratio: Math.round(ratio * 100) / 100,
                color: s.color,
                background: 'rgb(' + bg.map(Math.round).join(', ') + ')'});
    }
  }
  return lst;
}
const main = document.querySelector('#wrap')
    || document.querySelector('main') || document.body;
const meta = document.querySelector('meta[name="description"]');
return {
  title: document.title || '',
  description: meta ? (meta.getAttribute('content') || '') : '',
  h1: Array.from(document.querySelectorAll('h1'))
      .map(e => e.innerText.trim()).filter(Boolean),
  text: main ? main.innerText : '',
  links: Array.from(document.querySelectorAll('a[href]'))
      .map(a => a.getAttribute('href')),
  broken_images: Array.from(document.images)
      .filter(i => i.complete && i.naturalWidth === 0
              && (i.currentSrc || i.src)
              && !(i.currentSrc || i.src).startsWith('data:'))
      .map(i => i.currentSrc || i.src),
  forms: Array.from((main || document).querySelectorAll('form'))
      .map(f => ({
        action: f.getAttribute('action') || '',
        fields: Array.from(f.querySelectorAll('input, select, textarea'))
            .filter(e => e.type !== 'hidden' && e.type !== 'submit')
            .map(e => e.name || e.type || e.tagName.toLowerCase()),
      })),
  height: document.documentElement.scrollHeight,
  full_text: document.body ? document.body.innerText : '',
  illegible: illisibles(),
};
""" % {"contrast_min": CONTRAST_MIN, "max_contrast": MAX_CONTRAST}


# --------------------------------------------------------------------------
# Les deux serveurs
# --------------------------------------------------------------------------


def database_version(database):
    """« 12.0 », lu du module base de la base. None si illisible."""
    rows = smoke.run_psql(
        database,
        "SELECT latest_version FROM ir_module_module WHERE name = 'base'",
    )
    if not rows or not rows[0] or not rows[0][0]:
        return None
    morceaux = rows[0][0].split(".")
    if len(morceaux) < 2:
        return None
    return f"{morceaux[0]}.{morceaux[1]}"


def read_settings(config_path):
    """Les réglages de connexion et le data_dir de la configuration."""
    parser = configparser.ConfigParser()
    try:
        parser.read(config_path)
    except configparser.Error:
        return {}
    if "options" not in parser:
        return {}
    options = parser["options"]
    settings = {}
    for key in ("db_host", "db_port", "db_user", "db_password", "data_dir"):
        value = (options.get(key) or "").strip()
        if value and value not in ("False", "None"):
            settings[key] = value
    return settings


def odoo_layout(version, racine="."):
    """(python, exécutable, [chemins d'addons]) de l'Odoo <version>.

    Les chemins d'addons sont ceux du checkout de cette version : chaque
    dépôt d'addons qui porte au moins un module, puis le cœur. OpenUpgrade
    n'en fait pas partie, il porte sa propre copie d'Odoo.
    """
    tronc = os.path.join(racine, f"odoo{version}")
    lst_venv = sorted(
        glob.glob(os.path.join(racine, f".venv.odoo{version}_*"))
    )
    if not lst_venv:
        raise RuntimeError(f"{t('No virtual environment for Odoo')} {version}")
    python = os.path.join(lst_venv[-1], "bin", "python")
    executable = None
    for nom in ("odoo-bin", "openerp-server"):
        chemin = os.path.join(tronc, "odoo", nom)
        if os.path.isfile(chemin):
            executable = chemin
            break
    if executable is None:
        raise RuntimeError(f"{t('No Odoo executable in')} {tronc}/odoo")
    lst_path = []
    for depot in sorted(glob.glob(os.path.join(tronc, "addons", "*"))):
        if os.path.basename(depot) == "OCA_OpenUpgrade":
            continue
        if has_module(depot):
            lst_path.append(os.path.abspath(depot))
    for coeur in (
        os.path.join(tronc, "odoo", "addons"),
        os.path.join(tronc, "odoo", "odoo", "addons"),
        os.path.join(tronc, "odoo", "openerp", "addons"),
    ):
        if os.path.isdir(coeur) and has_module(coeur):
            lst_path.append(os.path.abspath(coeur))
    return python, executable, lst_path


def has_module(directory):
    """Vrai si un sous-dossier porte un manifeste d'Odoo."""
    for nom in ("__manifest__.py", "__openerp__.py"):
        if glob.glob(os.path.join(directory, "*", nom)):
            return True
    return False


def server_argv(version, database, port, settings, racine="."):
    """La ligne de commande qui sert <database> avec l'Odoo <version>."""
    python, executable, lst_path = odoo_layout(version, racine)
    majeure = int(version.split(".")[0])
    argv = [
        python,
        executable,
        "-d",
        database,
        "--db-filter=^%s$" % re.escape(database),
        # Avant la 11, le port HTTP s'appelait encore xmlrpc.
        "--http-port" if majeure >= 11 else "--xmlrpc-port",
        str(port),
        "--addons-path",
        ",".join(lst_path),
        "--max-cron-threads=0",
        "--log-level=warn",
    ]
    for option, cle in (
        ("--db_host", "db_host"),
        ("--db_port", "db_port"),
        ("--db_user", "db_user"),
        ("--db_password", "db_password"),
        ("--data-dir", "data_dir"),
    ):
        if settings.get(cle):
            argv += [option, settings[cle]]
    return argv


def start_odoo(version, database, port, settings, log_path):
    """Démarrer l'Odoo <version> sur <database>, journal dans un fichier."""
    if smoke.port_is_taken(port):
        raise RuntimeError(
            f"{t('Something already listens on port')} {port} :"
            f" {t('it would be tested instead of this database.')}"
        )
    handle = open(log_path, "w", encoding="utf-8")
    server = subprocess.Popen(
        server_argv(version, database, port, settings),
        stdout=handle,
        stderr=subprocess.STDOUT,
        text=True,
        start_new_session=True,
    )
    server.erplibre_log = handle
    return server


# --------------------------------------------------------------------------
# Les pages
# --------------------------------------------------------------------------


def normalize_path(url):
    """Le chemin d'une URL, sans hôte ni barre finale. « / » reste « / »."""
    parsed = urllib.parse.urlparse(url)
    path = parsed.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")
    if parsed.query:
        path += "?" + parsed.query
    return path


def strip_lang(path):
    """Le chemin sans préfixe de langue : /fr/contactus → /contactus.

    Un site multilingue peut rediriger vers sa langue par défaut d'une
    version à l'autre ; ce n'est pas un déplacement de la page.
    """
    match = re.match(r"^/[a-z]{2}(?:_[A-Z]{2})?(/.*)?$", path)
    if match:
        return match.group(1) or "/"
    return path


def is_site_path(path):
    """Une page du site, pas le back-office ni un fichier."""
    if not path.startswith("/") or path.startswith("//"):
        return False
    for prefixe in ("/web", "/website", "/my", "/odoo", "/longpolling"):
        if path == prefixe or path.startswith((prefixe + "/", prefixe + "?")):
            return False
    return not re.search(r"\.(xml|txt|png|jpe?g|gif|svg|pdf|css|js)$", path)


def database_paths(database):
    """Les URL que la base connaît : ses pages publiées et son menu."""
    lst = []
    for sql in (
        "SELECT url FROM website_page WHERE url IS NOT NULL",
        # La racine d'un menu (parent vide) porte une URL technique.
        "SELECT url FROM website_menu WHERE url LIKE '/%'"
        " AND parent_id IS NOT NULL",
    ):
        for row in smoke.run_psql(database, sql):
            if row and row[0]:
                lst.append(normalize_path(row[0]))
    return lst


def collect_paths(database, base_url, extra=()):
    """Sitemap recalculé, pages, menu, puis `extra` : chaque chemin une fois.

    `extra` porte les pages de la source : interrogées dans la cible, une
    page supprimée y répond 404, et le rapport le montre au lieu de la
    dire seulement absente de la liste.
    """
    lst_url, _status = smoke.sitemap_urls(base_url)
    vus, lst = set(), []
    for path in (
        [normalize_path(u) for u in lst_url]
        + database_paths(database)
        + list(extra)
    ):
        if is_site_path(path) and path not in vus:
            vus.add(path)
            lst.append(path)
    return lst


def slug(path):
    """Un nom de fichier sûr pour les captures d'un chemin."""
    propre = re.sub(r"[^A-Za-z0-9]+", "_", path).strip("_") or "home"
    return propre[:80]


def new_driver():
    """Firefox sans écran : il sait capturer la page ENTIÈRE."""
    from selenium import webdriver

    options = webdriver.FirefoxOptions()
    options.add_argument("--headless")
    driver = webdriver.Firefox(options=options)
    driver.set_page_load_timeout(90)
    return driver


def scroll_through(driver):
    """Faire défiler toute la page, puis revenir en haut.

    Les images paresseuses et les animations au défilement ne se montrent
    qu'une fois atteintes : sans ce passage, la capture pleine page porte
    des blancs là où la page, lue par un visiteur, a du contenu.
    """
    hauteur = driver.execute_script(
        "return document.documentElement.scrollHeight"
    )
    for y in range(0, int(hauteur or 0), 700):
        driver.execute_script("window.scrollTo(0, arguments[0]);", y)
        time.sleep(0.08)
    driver.execute_script("window.scrollTo(0, 0);")
    time.sleep(0.6)


def save_screenshot(png, path):
    """PNG en JPEG, coupé à MAX_HEIGHT. Rend (largeur, hauteur, coupé)."""
    from PIL import Image

    image = Image.open(io.BytesIO(png)).convert("RGB")
    coupe = image.height > MAX_HEIGHT
    if coupe:
        image = image.crop((0, 0, image.width, MAX_HEIGHT))
    image.save(path, "JPEG", quality=80, optimize=True)
    return image.width, image.height, coupe


def capture(driver, base_url, path, out_dir, side, mobile=True):
    """Tout ce qui se sait d'une page, captures comprises."""
    url = base_url + path
    status, _body, final = smoke.fetch(url)
    page = {
        "path": path,
        "status": status,
        "final": normalize_path(final) if final else path,
        "shots": {},
    }
    if not status or status >= 400:
        return page
    tailles = [("desktop", DESKTOP)] + ([("mobile", MOBILE)] if mobile else [])
    for nom, (largeur, hauteur) in tailles:
        try:
            driver.set_window_size(largeur, hauteur)
            driver.get(url)
            scroll_through(driver)
            if nom == "desktop":
                page.update(driver.execute_script(JS_EXTRACT))
            fichier = os.path.join("images", side, f"{slug(path)}_{nom}.jpg")
            largeur_img, hauteur_img, coupe = save_screenshot(
                driver.get_full_page_screenshot_as_png(),
                os.path.join(out_dir, fichier),
            )
            page["shots"][nom] = {
                "file": fichier,
                "width": largeur_img,
                "height": hauteur_img,
                "cut": coupe,
            }
        except Exception as exc:
            page.setdefault("capture_errors", []).append(f"{nom}: {exc}")
    return page


def app_url(version, menu_id, action_id):
    """L'adresse qui ouvre une action dans le client web de <version>.

    Jusqu'à la 17, le client web lit l'action dans le fragment ; depuis
    la 18, dans le chemin.
    """
    if int(version.split(".")[0]) >= 18:
        return f"/odoo/action-{action_id}"
    return f"/web#action={action_id}&menu_id={menu_id}"


JS_BACKOFFICE_ERROR = """
const d = document.querySelector('.o_error_dialog, .o_dialog_error,'
    + ' .modal.o_technical_modal .o_error_detail, .o_notification.bg-danger');
return d ? d.innerText.slice(0, 300) : '';
"""


def crawl_backoffice(driver, base_url, database, version, out_dir, side, log):
    """La première page de chaque application, vue par l'utilisateur test.

    La liste vient du même calcul que le test du back-office : les menus
    racines que l'utilisateur voit, et pour chacun le premier menu qui
    porte une action. Une base qui n'a pas d'utilisateur test — elle n'a
    pas été neutralisée — n'a pas de section, et le rapport le dit.
    """
    session = internal.Session(base_url)
    ok, raison = session.log_in(
        database, internal.DEFAULT_LOGIN, internal.DEFAULT_PASSWORD
    )
    if not ok:
        log(f"   ⏭ {t('Back office skipped')} : {raison}")
        return []
    lst_menu, erreur = internal.menu_rows(session)
    if erreur:
        log(f"   ⏭ {t('Back office skipped')} : {erreur.get('message')}")
        return []
    # Le cookie de la session HTTP déjà ouverte, plutôt que le formulaire :
    # selon la version, le champ de connexion n'est pas atteignable au
    # clavier quand la page vient de se charger.
    cookie = next((c for c in session.jar if c.name == "session_id"), None)
    if cookie is None:
        log(f"   ⏭ {t('Back office skipped')} : session_id")
        return []
    driver.set_window_size(*DESKTOP)
    driver.get(base_url + "/web/login")
    driver.delete_all_cookies()
    driver.add_cookie(
        {"name": "session_id", "value": cookie.value, "path": "/"}
    )
    lst_app = []
    for racine, premier in internal.apps(lst_menu):
        if premier is None:
            continue
        _modele, action_id = internal.split_action(premier.get("action"))
        if not action_id:
            continue
        nom = racine.get("name") or str(racine.get("id"))
        log(f"   [{t('app')}] {nom}")
        url = base_url + app_url(version, racine["id"], action_id)
        app = {"name": nom, "menu": premier.get("name") or "", "error": ""}
        try:
            driver.get(url)
            time.sleep(4)
            app["error"] = driver.execute_script(JS_BACKOFFICE_ERROR) or ""
            fichier = os.path.join("images", side, f"app_{slug(nom)}.jpg")
            largeur, hauteur, _coupe = save_screenshot(
                driver.get_screenshot_as_png(), os.path.join(out_dir, fichier)
            )
            app["shot"] = {
                "file": fichier,
                "width": largeur,
                "height": hauteur,
            }
        except Exception as exc:
            app["error"] = str(exc)[:300]
        lst_app.append(app)
    return lst_app


def compare_apps(old, new):
    """[(nom, avant, après)] par nom d'application, l'ordre de la cible."""
    vieux = {a["name"]: a for a in old or []}
    neufs = {a["name"]: a for a in new or []}
    lst = [(nom, vieux.get(nom), app) for nom, app in neufs.items()]
    lst += [(nom, app, None) for nom, app in vieux.items() if nom not in neufs]
    return lst


def check_links(base_url, lst_page):
    """Le statut de chaque lien INTERNE, une requête par lien distinct."""
    statut = {}
    for page in lst_page:
        for href in page.get("links") or []:
            path = internal_path(href)
            if path and path not in statut and len(statut) < MAX_LINKS_CHECKED:
                code, _body, _final = smoke.fetch(base_url + path, timeout=20)
                statut[path] = code
    for page in lst_page:
        cassés = []
        for href in page.get("links") or []:
            path = internal_path(href)
            code = statut.get(path)
            if path and code is not None and (not code or code >= 400):
                if path not in cassés:
                    cassés.append(path)
        page["broken_links"] = cassés
    return statut


def internal_path(href):
    """Le chemin d'un lien interne à vérifier, ou None."""
    if not href:
        return None
    href = href.strip()
    if href.startswith(("#", "mailto:", "tel:", "javascript:", "data:")):
        return None
    parsed = urllib.parse.urlparse(href)
    if (
        parsed.scheme
        and parsed.netloc
        and parsed.hostname
        not in (
            "127.0.0.1",
            "localhost",
        )
    ):
        return None
    path = normalize_path(href) if (parsed.path or parsed.query) else None
    if not path or not path.startswith("/") or path.startswith("/web"):
        return None
    return path


def crawl(
    side,
    version,
    database,
    port,
    settings,
    out_dir,
    mobile,
    log,
    extra=(),
    backoffice=True,
    only=None,
):
    """Servir <database>, en capturer les pages, l'arrêter. Rend le côté.

    `only` remplace la collecte : les paliers intermédiaires ne capturent
    que les pages que la première ou la dernière version connaissent.
    """
    os.makedirs(os.path.join(out_dir, "images", side), exist_ok=True)
    if not smoke.forget_cached_sitemap(database):
        log(f"⚠ {t('The cached sitemap could not be cleared:')} {database}")
    log_path = os.path.join(
        tempfile.gettempdir(), f"erplibre_report_{database}_{port}.log"
    )
    base_url = f"http://127.0.0.1:{port}"
    log(f"⧖ {t('Starting Odoo')} {version} : '{database}'…")
    server = start_odoo(version, database, port, settings, log_path)
    driver = None
    try:
        if not smoke.wait_ready(base_url, timeout=240):
            raise RuntimeError(
                f"{t('The server never answered on')} {base_url}"
                f" ({t('log')} : {log_path})"
            )
        if only is not None:
            lst_path = list(only)
        else:
            lst_path = collect_paths(database, base_url, extra)
        log(f"   {len(lst_path)} {t('page(s) to capture')}")
        driver = new_driver()
        lst_page = []
        for index, path in enumerate(lst_path, start=1):
            log(f"   [{index}/{len(lst_path)}] {path}")
            lst_page.append(
                capture(driver, base_url, path, out_dir, side, mobile=mobile)
            )
        check_links(base_url, lst_page)
        apps = []
        if backoffice:
            apps = crawl_backoffice(
                driver, base_url, database, version, out_dir, side, log
            )
        return {
            "version": version,
            "database": database,
            "pages": lst_page,
            "apps": apps,
            "menus": read_menus(database),
            "modules": installed_modules(database),
        }
    finally:
        if driver is not None:
            try:
                driver.quit()
            except Exception:
                pass
        smoke.stop_server(server)


# --------------------------------------------------------------------------
# Les paliers intermédiaires
# --------------------------------------------------------------------------

PORT_HOP = 8174
# D'une version à la suivante, le rendu bouge toujours un peu : polices,
# marges, Bootstrap. Les seuils entre paliers sont plus hauts que ceux de
# la comparaison d'ensemble, pour que « premier changement » désigne un
# changement qu'un responsable de site remarquerait.
HOP_VISUAL_PIXELS = 0.10
HOP_VISUAL_HEIGHT = 0.25


def intermediate_databases(source_db, target_db, racine="."):
    """[(version, base)] des paliers entre la source et la cible.

    Une migration par TODO garde chaque palier sous le nom
    <base>_upgrade_<N> ; ceux qui manquent sont simplement absents.
    """
    debut = database_version(source_db)
    fin = database_version(target_db)
    if not debut or not fin:
        return []
    base = re.sub(r"_upgrade_\d+$", "", target_db)
    lst = []
    for majeure in range(int(debut.split(".")[0]) + 1, int(fin.split(".")[0])):
        nom = f"{base}_upgrade_{majeure}"
        version = database_version(nom)
        if version:
            lst.append((version, nom))
    return lst


def hop_changes(avant, apres, out_dir):
    """Ce qui change d'une version à la suivante pour une même page."""
    if not avant or not apres:
        return []
    if is_ok(avant) and not is_ok(apres):
        return [f"HTTP {apres.get('status') or 0}"]
    if not is_ok(avant) and is_ok(apres):
        return [t("back online")]
    if not is_ok(avant):
        return []
    lst = []
    ratio, _r, _a = text_diff(avant.get("text"), apres.get("text"))
    if ratio < SAME_RATIO:
        lst.append(f"{t('Text')} {round(100 * ratio)} %")
    a = (avant.get("shots") or {}).get("desktop")
    b = (apres.get("shots") or {}).get("desktop")
    if a and b:
        try:
            pixels, hauteur = visual_change(
                os.path.join(out_dir, a["file"]),
                os.path.join(out_dir, b["file"]),
            )
        except Exception:
            pixels = hauteur = 0
        if pixels > HOP_VISUAL_PIXELS or hauteur > HOP_VISUAL_HEIGHT:
            lst.append(f"{t('Appearance')} {round(100 * pixels)} %")
    return lst


def add_timeline(entries, source, hops, target, out_dir):
    """La suite des versions d'une page, et le palier où elle a changé.

    Chaque palier est comparé au précédent : le premier qui diffère est
    celui où chercher la cause, plutôt que dans toute la migration.
    """
    pages_de = [(source["version"], {p["path"]: p for p in source["pages"]})]
    pages_de += [
        (h["version"], {p["path"]: p for p in h["pages"]}) for h in hops
    ]
    pages_de.append(
        (target["version"], {p["path"]: p for p in target["pages"]})
    )
    for item in entries:
        path = item["path"]
        serie, precedente = [], None
        for version, pages in pages_de:
            page = pages.get(path)
            changes = hop_changes(precedente, page, out_dir) if page else []
            shot = ((page or {}).get("shots") or {}).get("desktop")
            serie.append(
                {
                    "version": version,
                    "status": (page or {}).get("status"),
                    "file": shot["file"] if shot else None,
                    "changes": changes,
                }
            )
            if page:
                precedente = page
        item["timeline"] = serie
        premier = next((s for s in serie[1:] if s["changes"]), None)
        item["changed_at"] = premier["version"] if premier else None


# --------------------------------------------------------------------------
# La comparaison
# --------------------------------------------------------------------------


def text_lines(text):
    """Les lignes non vides d'un texte, espaces réduits."""
    return [
        re.sub(r"\s+", " ", ligne).strip()
        for ligne in (text or "").splitlines()
        if ligne.strip()
    ]


def text_diff(old, new):
    """(ressemblance, lignes retirées, lignes ajoutées)."""
    a, b = text_lines(old), text_lines(new)
    matcher = difflib.SequenceMatcher(None, a, b, autojunk=False)
    retirees, ajoutees = [], []
    for code, i1, i2, j1, j2 in matcher.get_opcodes():
        if code in ("replace", "delete"):
            retirees.extend(a[i1:i2])
        if code in ("replace", "insert"):
            ajoutees.extend(b[j1:j2])
    if not a and not b:
        return 1.0, [], []
    return matcher.ratio(), retirees, ajoutees


def is_ok(page):
    return bool(page) and bool(page.get("status")) and page["status"] < 400


def form_signature(page):
    """Les formulaires d'une page, comparables d'une version à l'autre."""
    return sorted(
        f"{f.get('action', '')}: {', '.join(sorted(f.get('fields') or []))}"
        for f in page.get("forms") or []
    )


def compare_pages(source_pages, target_pages):
    """Une entrée par page, classée. Voir le docstring du module."""
    src = {p["path"]: p for p in source_pages}
    tgt = {p["path"]: p for p in target_pages}
    entries = []
    pris = set()

    for path, old in src.items():
        if not is_ok(old):
            # Déjà cassée avant la migration : la cible le dira, ou non.
            new = tgt.get(path)
            if is_ok(new):
                entries.append(entry("added", None, new, note="was_broken"))
                pris.add(path)
            continue
        new = tgt.get(path)
        if new is not None:
            pris.add(path)
        final = new.get("final") if new else None
        if is_ok(new) and final and strip_lang(final) != path:
            moved_to = tgt.get(new["final"]) or new
            pris.add(new["final"])
            entries.append(entry("moved", old, moved_to, via="redirect"))
            continue
        if is_ok(new):
            entries.append(compare_two(old, new))
            continue
        if new is not None and new.get("status", 0) >= 500:
            entries.append(entry("error", old, new))
            continue
        entries.append(entry("removed", old, new))

    # Une page supprimée dont le texte vit ailleurs est une page DÉPLACÉE.
    nouvelles = [p for path, p in tgt.items() if path not in pris and is_ok(p)]
    for item in entries:
        if item["state"] != "removed":
            continue
        meilleure, ratio = None, 0.0
        for candidate in nouvelles:
            r, _a, _b = text_diff(
                item["old"].get("text"), candidate.get("text")
            )
            if r > ratio:
                meilleure, ratio = candidate, r
        if meilleure is not None and ratio >= MOVED_RATIO:
            item.update(entry("moved", item["old"], meilleure, via="content"))
            item["similarity"] = round(ratio, 3)
            nouvelles.remove(meilleure)
            pris.add(meilleure["path"])

    for path, new in tgt.items():
        if path in pris or path in src and is_ok(src[path]):
            continue
        if is_ok(new):
            entries.append(entry("added", None, new))
        elif new.get("status", 0) >= 500:
            entries.append(entry("error", None, new))

    entries.sort(
        key=lambda e: (STATE_ORDER.index(e["state"]), e["path"] or "")
    )
    return entries


def entry(state, old, new, **extra):
    item = {
        "state": state,
        "path": (old or new or {}).get("path"),
        "new_path": (new or {}).get("path"),
        "old": old,
        "new": new,
    }
    item.update(extra)
    if old and new and is_ok(old) and is_ok(new):
        item.update(details(old, new))
    elif new and is_ok(new):
        item["broken_links_new"] = list(new.get("broken_links") or [])
        item["broken_images_new"] = list(new.get("broken_images") or [])
    return item


def details(old, new):
    """Ce qui diffère entre deux versions d'une même page."""
    ratio, retirees, ajoutees = text_diff(old.get("text"), new.get("text"))
    seo = []
    for champ in ("title", "description"):
        if (old.get(champ) or "").strip() != (new.get(champ) or "").strip():
            seo.append((champ, old.get(champ) or "", new.get(champ) or ""))
    if old.get("h1") != new.get("h1"):
        seo.append(
            (
                "h1",
                " | ".join(old.get("h1") or []),
                " | ".join(new.get("h1") or []),
            )
        )
    avant_liens = set(old.get("broken_links") or [])
    avant_images = set(old.get("broken_images") or [])
    factices = [
        f for f in placeholders(new) if f not in set(placeholders(old))
    ]
    deja_illisibles = {c.get("text") for c in old.get("illegible") or []}
    return {
        "contrast_new": [
            c
            for c in new.get("illegible") or []
            if c.get("text") not in deja_illisibles
        ],
        "placeholders_new": factices,
        "similarity": round(ratio, 3),
        "removed_lines": retirees[:MAX_DIFF_LINES],
        "added_lines": ajoutees[:MAX_DIFF_LINES],
        "more_lines": max(
            0, len(retirees) + len(ajoutees) - 2 * MAX_DIFF_LINES
        ),
        "seo": seo,
        "forms_old": form_signature(old),
        "forms_new": form_signature(new),
        "broken_links_new": [
            p for p in new.get("broken_links") or [] if p not in avant_liens
        ],
        "broken_images_new": [
            p
            for p in new.get("broken_images") or []
            if urllib.parse.urlparse(p).path
            not in {urllib.parse.urlparse(x).path for x in avant_images}
        ],
    }


def compare_two(old, new):
    item = entry("unchanged", old, new)
    if is_changed(item):
        item["state"] = "modified"
    return item


def placeholders(page):
    """Les contenus de démonstration d'Odoo visibles dans la page."""
    texte = (page or {}).get("full_text") or ""
    trouves = [f for f in PLACEHOLDERS if f in texte]
    # « 555-555-5556 » est déjà dit par « +1 555-555-5556 ».
    return [f for f in trouves if not any(f != g and f in g for g in trouves)]


def visual_change(file_a, file_b):
    """(part des pixels qui diffèrent, écart de hauteur), de 0 à 1."""
    from PIL import Image, ImageChops, ImageStat

    def reduite(chemin):
        image = Image.open(chemin).convert("L")
        hauteur = max(1, round(image.height * VISUAL_WIDTH / image.width))
        return image.resize((VISUAL_WIDTH, hauteur))

    a, b = reduite(file_a), reduite(file_b)
    hauteur = min(a.height, b.height)
    ecart = ImageChops.difference(
        a.crop((0, 0, VISUAL_WIDTH, hauteur)),
        b.crop((0, 0, VISUAL_WIDTH, hauteur)),
    )
    pixels = ImageStat.Stat(ecart).mean[0] / 255
    return (
        round(pixels, 3),
        round(abs(a.height - b.height) / max(a.height, b.height), 3),
    )


def add_visual(entries, out_dir):
    """Mesurer l'écart visuel de chaque page présente des deux côtés.

    Le texte ne voit pas un thème qui perd ses couleurs, ni un texte blanc
    sur fond blanc : une page au texte identique peut être illisible. Une
    page inchangée dont l'apparence s'écarte devient modifiée.
    """
    for item in entries:
        avant = ((item.get("old") or {}).get("shots") or {}).get("desktop")
        apres = ((item.get("new") or {}).get("shots") or {}).get("desktop")
        if not (avant and apres):
            continue
        try:
            pixels, hauteur = visual_change(
                os.path.join(out_dir, avant["file"]),
                os.path.join(out_dir, apres["file"]),
            )
        except Exception:
            continue
        item["visual"] = {"pixels": pixels, "height": hauteur}
        if item["state"] == "unchanged" and is_changed(item):
            item["state"] = "modified"


def visually_changed(item):
    visuel = item.get("visual") or {}
    return (
        visuel.get("pixels", 0) > VISUAL_PIXELS
        or visuel.get("height", 0) > VISUAL_HEIGHT
    )


def is_changed(item):
    return bool(
        item["similarity"] < SAME_RATIO
        or visually_changed(item)
        or item.get("placeholders_new")
        or item.get("contrast_new")
        or item["seo"]
        or item["forms_old"] != item["forms_new"]
        or item["broken_links_new"]
        or item["broken_images_new"]
    )


def split_sitewide(entries):
    """Sortir des pages ce qu'elles ont toutes de cassé.

    Un lien cassé, un contenu de démonstration ou un texte illisible de
    l'en-tête ou du pied de page l'est sur CHAQUE page : le répéter partout
    noierait ce qui est propre à une page, et le corriger se fait une fois.
    Est commun ce qui revient sur la moitié des pages au moins, et sur
    trois au moins. Une page qui ne changeait que par lui redevient
    inchangée. Un texte illisible se compte par son texte.
    """
    pages = [e for e in entries if is_ok(e.get("new"))]
    seuil = max(3, (len(pages) + 1) // 2)

    def cle_de(valeur):
        return valeur.get("text") if isinstance(valeur, dict) else valeur

    commun = {}
    for cle in (
        "broken_links_new",
        "broken_images_new",
        "placeholders_new",
        "contrast_new",
    ):
        compte, exemple = {}, {}
        for item in pages:
            for k in {cle_de(v) for v in item.get(cle) or []}:
                compte[k] = compte.get(k, 0) + 1
            for valeur in item.get(cle) or []:
                exemple.setdefault(cle_de(valeur), valeur)
        communs = {k for k, n in compte.items() if n >= seuil}
        commun[cle] = sorted(
            (exemple[k] for k in communs), key=lambda v: str(cle_de(v))
        )
        for item in pages:
            if item.get(cle):
                item[cle] = [v for v in item[cle] if cle_de(v) not in communs]
    for item in pages:
        if item["state"] == "modified" and not is_changed(item):
            item["state"] = "unchanged"
    return {
        "links": commun["broken_links_new"],
        "images": commun["broken_images_new"],
        "placeholders": commun["placeholders_new"],
        "contrast": commun["contrast_new"],
    }


# --------------------------------------------------------------------------
# Menus, modules, copies de site
# --------------------------------------------------------------------------


def menu_name(raw, lang="fr_CA"):
    """Le nom d'un menu : texte jusqu'à la 15, JSON traduit depuis la 16."""
    raw = raw or ""
    if raw.startswith("{"):
        try:
            noms = json.loads(raw)
        except ValueError:
            return raw
        for langue in (lang, "fr_CA", "fr_FR", "en_US"):
            if noms.get(langue):
                return noms[langue]
        return next(iter(noms.values()), "")
    return raw


def site_lang(database):
    """La langue par défaut du premier site, « fr_CA » à défaut."""
    rows = smoke.run_psql(
        database,
        "SELECT l.code FROM website w JOIN res_lang l"
        " ON l.id = w.default_lang_id ORDER BY w.id LIMIT 1",
    )
    return rows[0][0] if rows and rows[0] and rows[0][0] else "fr_CA"


def read_menus(database):
    """[« Parent › Enfant », url] des menus, dans la langue du site.

    Jusqu'à la 15, le nom traduit vit dans ir_translation et la colonne
    porte l'anglais ; depuis la 16, la colonne porte toutes les langues.
    Lire la colonne seule ferait de « Home » et « Accueil » deux menus.
    Les menus génériques (sans site) ne s'affichent pas quand un site a
    les siens : ils ne sont gardés que s'il n'y en a pas d'autres.
    """
    lang = site_lang(database)
    colonnes = (
        "SELECT m.id, COALESCE(m.parent_id, 0), {nom},"
        " COALESCE(m.url, ''), COALESCE(m.website_id, 0)"
        " FROM website_menu m {jointure} ORDER BY m.sequence, m.id"
    )
    rows = smoke.run_psql(
        database,
        colonnes.format(
            nom="COALESCE(NULLIF(tr.value, ''), m.name::text)",
            jointure=(
                "LEFT JOIN ir_translation tr ON tr.name = 'website.menu,name'"
                f" AND tr.res_id = m.id AND tr.lang = {sql_literal(lang)}"
            ),
        ),
    )
    if not rows:
        rows = smoke.run_psql(
            database, colonnes.format(nom="m.name::text", jointure="")
        )
    par_id = {}
    for row in rows:
        if len(row) < 5:
            continue
        par_id[row[0]] = {
            "parent": row[1],
            "name": menu_name(row[2], lang),
            "url": row[3],
            "website": row[4],
        }
    lst = []
    for menu in par_id.values():
        if menu["parent"] == "0":
            continue  # la racine d'un site n'est pas un menu visible
        chemin, courant, garde = [], menu, 0
        while courant and courant["parent"] != "0" and garde < 10:
            chemin.insert(0, courant["name"])
            courant = par_id.get(courant["parent"])
            garde += 1
        lst.append(
            {
                "label": " › ".join(chemin),
                "url": menu["url"],
                "website": menu["website"],
            }
        )
    propres = [m for m in lst if m["website"] != "0"]
    return propres or lst


def compare_menus(old, new):
    """(retirés, ajoutés, URL changée) — par libellé et site."""

    def cle(menu):
        return (menu["website"] != "0", menu["label"])

    vieux = {cle(m): m for m in old}
    neufs = {cle(m): m for m in new}
    retires = [vieux[k] for k in vieux if k not in neufs]
    ajoutes = [neufs[k] for k in neufs if k not in vieux]
    changes = [
        (vieux[k], neufs[k])
        for k in vieux
        if k in neufs and vieux[k]["url"] != neufs[k]["url"]
    ]
    return retires, ajoutes, changes


def installed_modules(database):
    return sorted(
        row[0]
        for row in smoke.run_psql(
            database,
            "SELECT name FROM ir_module_module WHERE state = 'installed'",
        )
        if row
    )


def successors(source_version, target_version, racine="."):
    """{ancien module: successeur} d'après les apriori d'OpenUpgrade."""
    debut = int(source_version.split(".")[0])
    fin = int(target_version.split(".")[0])
    suite = {}
    for majeure in range(debut + 1, fin + 1):
        motif = os.path.join(
            racine, f"odoo{majeure}.0", "OCA_OpenUpgrade", "**", "apriori.py"
        )
        for chemin in sorted(glob.glob(motif, recursive=True)):
            donnees = {}
            try:
                with open(chemin, encoding="utf-8") as fichier:
                    exec(fichier.read(), donnees)  # noqa: S102
            except Exception:
                continue
            for cle in ("renamed_modules", "merged_modules"):
                for ancien, nouveau in (donnees.get(cle) or {}).items():
                    suite.setdefault(ancien, nouveau)
            break
    # Suivre la chaîne : a → b en 13, b → c en 15 donne a → c.
    resolu = {}
    for ancien in suite:
        courant, garde = suite[ancien], 0
        while courant in suite and garde < 20:
            courant = suite[courant]
            garde += 1
        resolu[ancien] = courant
    return resolu


def compare_modules(old, new, dct_successor):
    """(perdus sans successeur, remplacés {ancien: nouveau}, nouveaux)."""
    neufs = set(new)
    perdus, remplaces = [], {}
    for module in old:
        if module in neufs:
            continue
        suite = dct_successor.get(module)
        if suite and suite in neufs:
            remplaces[module] = suite
        else:
            perdus.append(module)
    ajoutes = sorted(neufs - set(old) - set(remplaces.values()))
    return perdus, remplaces, ajoutes


def cow_history(target_database, racine="."):
    """Ce que chaque palier a fait aux copies de site, d'après les
    instantanés pris avant et après lui."""
    base = re.sub(r"_upgrade_\d+$", "", target_database)
    lst = []
    motif = os.path.join(
        racine,
        "private",
        "odoo",
        "migration",
        f"{base}_upgrade_*",
        "cow_snapshots",
        "before_*.json",
    )
    for avant in glob.glob(motif):
        version = os.path.basename(avant)[len("before_") : -len(".json")]
        apres = os.path.join(os.path.dirname(avant), f"after_{version}.json")
        if not version.isdigit() or not os.path.isfile(apres):
            continue
        try:
            with open(avant, encoding="utf-8") as f:
                vues_avant = {v["id"]: v for v in json.load(f)["views"]}
            with open(apres, encoding="utf-8") as f:
                vues_apres = {v["id"]: v for v in json.load(f)["views"]}
        except (OSError, ValueError, KeyError):
            continue
        lst.append(
            {
                "version": int(version),
                "removed": sorted(
                    vues_avant[i].get("key") or str(i)
                    for i in set(vues_avant) - set(vues_apres)
                ),
                "added": sorted(
                    vues_apres[i].get("key") or str(i)
                    for i in set(vues_apres) - set(vues_avant)
                ),
                "changed": sorted(
                    vues_apres[i].get("key") or str(i)
                    for i in set(vues_avant) & set(vues_apres)
                    if vues_avant[i].get("arch_md5")
                    != vues_apres[i].get("arch_md5")
                ),
            }
        )
    return sorted(lst, key=lambda h: h["version"])


def put_aside_views(database):
    """Les copies que la migration a mises de côté ou détachées."""
    rows = smoke.run_psql(
        database,
        "SELECT id, key, active FROM ir_ui_view WHERE website_id IS NOT NULL"
        " AND (key LIKE 'zz_cow_archive.%' OR key ~ '_page[0-9]+$')"
        " ORDER BY id",
    )
    return [
        {"id": r[0], "key": r[1], "active": r[2] == "t"}
        for r in rows
        if len(r) >= 3
    ]


# --------------------------------------------------------------------------
# La palette et l'en-tête
# --------------------------------------------------------------------------

# Odoo 12 et 13 nommaient les couleurs du thème alpha à epsilon ; la 14
# les numérote, et OpenUpgrade convertit les classes (bg-alpha devient
# bg-o-color-1) sans reporter les couleurs : la palette par défaut d'Odoo
# s'applique alors aux mêmes blocs. o-color-4 n'est pas reportée : depuis
# la 14 elle est le fond de TOUTES les pages, ce que delta n'était pas.
THEME_COLORS = {
    "alpha": "o-color-1",
    "beta": "o-color-2",
    "gamma": "o-color-3",
    "epsilon": "o-color-5",
}
# Combinaison de couleurs (o_cc1 à o_cc5) dont le fond est chaque couleur,
# celle qu'Odoo 14 et suivants appliquent à l'en-tête et au pied de page.
BACKGROUND_PRESET = {
    "o-color-4": 1,
    "o-color-3": 2,
    "o-color-2": 3,
    "o-color-1": 4,
    "o-color-5": 5,
}
RE_SCSS_COLOR = re.compile(r"'([\w-]+)'\s*:\s*(#[0-9A-Fa-f]{3,8}|\d+)")
PALETTE_URL = "/website/static/src/scss/options/colors/user_color_palette.scss"


def attachment_text(database, row, settings):
    """Le contenu d'une pièce jointe, en base ou dans le filestore."""
    if row.get("db_datas"):
        import base64

        try:
            return base64.b64decode(row["db_datas"]).decode("utf-8", "replace")
        except Exception:
            return ""
    racine = settings.get("data_dir") or os.path.expanduser(
        "~/.local/share/Odoo"
    )
    chemin = os.path.join(
        racine, "filestore", database, row["store_fname"] or ""
    )
    try:
        with open(chemin, encoding="utf-8", errors="replace") as fichier:
            return fichier.read()
    except OSError:
        return ""


def read_palette(database, settings, custom_only=False):
    """{nom: valeur} des personnalisations de couleurs du site.

    Les fichiers SCSS personnalisés de la palette, pas leur CSS compilé :
    `user_theme_color_palette` (alpha à epsilon jusqu'à la 13) et
    `user_color_palette` (menu, pied de page, puis o-color-N).
    """
    palette = {}
    # `custom_only` : la palette que la version 14 et suivantes lisent
    # vraiment ; les fichiers d'avant y restent, sans plus servir.
    condition = "url LIKE '/_custom/%/user_color_palette.scss'"
    if not custom_only:
        condition += (
            " OR url ~ '/(user_theme_color_palette|user_color_palette)"
            "[.]custom[.].*scss$'"
        )
    for row in psql_rows(
        database,
        "SELECT url, store_fname, encode(db_datas, 'base64') AS db_datas"
        f" FROM ir_attachment WHERE {condition} ORDER BY id",
    ):
        for nom, valeur in RE_SCSS_COLOR.findall(
            attachment_text(database, row, settings)
        ):
            palette[nom] = valeur
    return palette


def theme_plan(source_palette):
    """{clé: valeur} à écrire dans la palette de la cible."""
    plan = {}
    for ancien, nouveau in THEME_COLORS.items():
        if source_palette.get(ancien, "").startswith("#"):
            plan[nouveau] = source_palette[ancien]
    for zone in ("menu", "footer"):
        couleur = source_palette.get(zone, "")
        if not couleur.startswith("#"):
            continue
        for nom, valeur in plan.items():
            if valeur.lower() == couleur.lower() and nom in BACKGROUND_PRESET:
                plan[zone] = str(BACKGROUND_PRESET[nom])
                break
    return plan


THEME_SCRIPT = """
import json

data = json.loads(%(data)r)
site = env["website"].search([], limit=1)
# web_editor.assets jusqu'à la 18, website.assets depuis la 19.
modele = "website.assets" if "website.assets" in env else "web_editor.assets"
Assets = env[modele].with_context(website_id=site.id)
resultat = {"palette": False, "views": [], "stale": []}
# Une palette écrite par une version antérieure garde le format d'URL de
# cette version (`.custom.<bundle>.scss` jusqu'à la 16, `/_custom/` depuis
# la 17) : sa règle « replace » survit à la montée et, à côté de celle que
# l'éditeur crée, en fait chercher la cible dans le mauvais bundle — toutes
# les pages répondent 500. Toute règle sur la palette qui n'a pas l'URL et
# le bundle que cette version écrirait part, avec son fichier, et
# l'éditeur la recrée.
if (
    data["plan"]
    and "ir.asset" in env
    and hasattr(Assets, "_make_custom_asset_url")
):
    IrAsset = env["ir.asset"].sudo().with_context(active_test=False)
    regles = IrAsset.search([("target", "=", data["url"])])
    actives = regles.filtered("active")
    actives.write({"active": False})
    attendu = IrAsset._get_related_bundle(data["url"], "web.assets_frontend")
    actives.write({"active": True})
    url_custom = Assets._make_custom_asset_url(
        data["url"], "web.assets_frontend"
    )
    perimees = regles.filtered(
        lambda r: r.path != url_custom or r.bundle != attendu
    )
    if perimees:
        resultat["stale"] = perimees.mapped("path")
        env["ir.attachment"].sudo().search(
            [("url", "in", perimees.mapped("path"))]
        ).unlink()
        perimees.unlink()
if data["plan"]:
    Assets.make_scss_customization(data["url"], data["plan"])
    resultat["palette"] = True
Vue = env["ir.ui.view"].with_context(active_test=False, website_id=site.id)
headers = Vue.search([("key", "like", "website.header_%%")])
for vue in headers if data["placeholders"] else []:
    texte = str(vue.arch_db or "")
    if vue.active and any(f in texte for f in data["placeholders"]):
        vue.write({"active": False})
        resultat["views"].append(vue.key)
env.cr.commit()
print("ERPLIBRE_THEME " + json.dumps(resultat))
"""


def apply_theme(database, version, plan, settings, headers=False):
    """Écrire <plan> dans la palette de <database>, par l'Odoo <version>.

    `headers` éteint aussi, pour le site, les options d'en-tête qui
    n'affichent qu'un contenu de démonstration. Rend {"palette": bool,
    "views": [clés]}, ou None si le shell échoue — son erreur affichée.
    """
    script = THEME_SCRIPT % {
        "data": json.dumps(
            {
                "plan": plan,
                "url": PALETTE_URL,
                "placeholders": list(PLACEHOLDERS) if headers else [],
            }
        )
    }
    done = subprocess.run(
        shell_argv(version, database, settings),
        input=script,
        capture_output=True,
        text=True,
    )
    for ligne in done.stdout.splitlines():
        if ligne.startswith("ERPLIBRE_THEME "):
            return json.loads(ligne[len("ERPLIBRE_THEME ") :])
    print(f"❌ {(done.stderr or done.stdout).strip()[-800:]}")
    return None


def restore_theme(report_path, apply=False, config_path=None):
    """Reporter dans la cible la palette de la source, et retirer de son
    en-tête les options qui n'affichent qu'un contenu de démonstration."""
    with open(report_path, encoding="utf-8") as fichier:
        rapport = json.load(fichier)
    settings = read_settings(config_path or "./config.conf")
    source = rapport["source"]["database"]
    cible = rapport["target"]
    plan = theme_plan(read_palette(source, settings))
    for cle, valeur in plan.items():
        print(f"   {cle}: {valeur}")
    if not apply:
        print(
            f"ℹ {t('Dry-run. Add --apply to write the palette and clean the')}"
            f" {t('header of')} '{cible['database']}'."
        )
        return 1
    resultat = apply_theme(
        cible["database"], cible["version"], plan, settings, headers=True
    )
    if resultat is None:
        return 2
    if resultat["palette"]:
        print(f"✅ -> {t('Palette written to')} '{cible['database']}'.")
    for cle in resultat["views"]:
        print(f"✅ -> {t('Header option turned off for the site:')} {cle}")
    return 0


# --------------------------------------------------------------------------
# La restauration des pages supprimées
# --------------------------------------------------------------------------


def psql_rows(database, sql):
    """Les lignes d'une requête, en dictionnaires, par JSON.

    `smoke.run_psql` coupe la sortie par lignes : un champ qui contient un
    retour à la ligne — le contenu d'une vue — y arrive en morceaux. Le
    JSON les échappe. Lecture seule. [] si la base ne répond pas.
    """
    env = os.environ.copy()
    env["PGOPTIONS"] = "-c default_transaction_read_only=on"
    env["PSQLRC"] = ""
    done = subprocess.run(
        [
            "psql",
            "-X",
            "-w",
            "-d",
            database,
            "-tA",
            "-c",
            f"SELECT COALESCE(json_agg(q), '[]'::json) FROM ({sql}) q",
        ],
        capture_output=True,
        text=True,
        env=env,
    )
    if done.returncode:
        return []
    try:
        return json.loads(done.stdout or "[]")
    except ValueError:
        return []


def source_page(database, path, lang):
    """La page de la source à <path>, avec le contenu de sa vue.

    La copie propre au site passe avant la vue générique : c'est elle
    que le site servait. Le texte traduit vit dans la vue jusqu'à la 15
    (avec ses termes dans ir_translation), dans un JSON depuis la 16.
    Rend None quand aucune page n'est enregistrée à cette adresse — une
    route de module, que la vue ne suffit pas à refaire.
    """
    rows = psql_rows(
        database,
        "SELECT v.id, COALESCE(v.name, '') AS name,"
        " COALESCE(p.website_id, 0) AS website_id,"
        " COALESCE(p.website_indexed, true) AS indexed,"
        " v.arch_db::text AS arch"
        " FROM website_page p JOIN ir_ui_view v ON v.id = p.view_id"
        f" WHERE p.url = {sql_literal(path)}"
        " ORDER BY p.website_id IS NULL, p.id LIMIT 1",
    )
    if not rows:
        return None
    view_id = rows[0]["id"]
    nom, website_id = rows[0]["name"], rows[0]["website_id"]
    indexee, arch = rows[0]["indexed"], rows[0]["arch"] or ""
    if arch.startswith("{"):
        try:
            par_langue = json.loads(arch)
        except ValueError:
            par_langue = {}
        arch = par_langue.get(lang) or par_langue.get("en_US") or ""
    else:
        for terme in psql_rows(
            database,
            "SELECT src, value FROM ir_translation"
            " WHERE name = 'ir.ui.view,arch_db' AND res_id = "
            f"{int(view_id)} AND lang = {sql_literal(lang)}"
            " AND COALESCE(value, '') <> ''",
        ):
            arch = arch.replace(terme["src"], terme["value"])
    if not arch.strip():
        return None
    return {
        "url": path,
        "name": nom or path,
        "website_id": int(website_id or 0),
        "indexed": bool(indexee),
        "arch": arch,
        "lang": lang,
    }


RESTORE_SCRIPT = """
import json
import re

data = json.loads(%(data)r)
resultat = []
for page in data:
    sites = env["website"].search([("id", "=", page["website_id"])])
    site = sites or env["website"].search([], limit=1)
    deja = env["website.page"].search(
        [("url", "=", page["url"]), ("website_id", "in", [site.id, False])],
        limit=1,
    )
    if deja:
        resultat.append([page["url"], "exists", ""])
        continue
    cle = "website.restored_" + re.sub(r"[^a-z0-9]+", "_", page["url"].lower()).strip("_")
    arch = re.sub(r't-name="[^"]*"', 't-name="%%s"' %% cle, page["arch"], count=1)
    try:
        with env.cr.savepoint():
            vue = env["ir.ui.view"].with_context(lang=page["lang"]).create({
                "name": page["name"],
                "type": "qweb",
                "key": cle,
                "arch": arch,
                "website_id": site.id,
            })
            env["website.page"].create({
                "url": page["url"],
                "view_id": vue.id,
                "website_id": site.id,
                "is_published": True,
                "website_indexed": page["indexed"],
            })
        resultat.append([page["url"], "created", cle])
    except Exception as exc:
        resultat.append([page["url"], "error", str(exc)[:300]])
env.cr.commit()
print("ERPLIBRE_RESTORE " + json.dumps(resultat))
"""


def shell_argv(version, database, settings, racine="."):
    """Le shell Odoo <version> sur <database>, sans serveur HTTP."""
    python, executable, lst_path = odoo_layout(version, racine)
    argv = [
        python,
        executable,
        "shell",
        "-d",
        database,
        "--addons-path",
        ",".join(lst_path),
        "--no-http",
        "--log-level=warn",
    ]
    for option, cle in (
        ("--db_host", "db_host"),
        ("--db_port", "db_port"),
        ("--db_user", "db_user"),
        ("--db_password", "db_password"),
        ("--data-dir", "data_dir"),
    ):
        if settings.get(cle):
            argv += [option, settings[cle]]
    return argv


def restore_pages(report_path, lst_path=None, apply=False, config_path=None):
    """Recréer dans la cible les pages que la migration a supprimées.

    Le contenu vient de la vue de la source, recopié tel quel : son
    balisage date de la version de départ et se relit dans l'éditeur du
    site. Une page déjà présente à la même adresse n'est pas touchée.
    Sans `apply`, la liste seulement.
    """
    with open(report_path, encoding="utf-8") as fichier:
        rapport = json.load(fichier)
    source = rapport["source"]["database"]
    cible = rapport["target"]
    lang = site_lang(source)
    supprimees = [
        e["path"] for e in rapport["entries"] if e["state"] == "removed"
    ]
    if lst_path:
        supprimees = [p for p in supprimees if p in lst_path]
    lst_page, lst_sans = [], []
    for path in supprimees:
        page = source_page(source, path, lang)
        (lst_page if page else lst_sans).append(page or path)
    for path in lst_sans:
        print(
            f"   ⏭ {path} : {t('no page record in the source, a module route')}"
        )
    if not lst_page:
        print(f"✅ -> {t('No removed page to restore.')}")
        return 0
    for page in lst_page:
        print(f"   ↺ {page['url']} ({len(page['arch'])} {t('chars')})")
    if not apply:
        print(
            f"ℹ {t('Dry-run. Add --apply to recreate them in')} '{cible['database']}'."
        )
        return 1
    settings = read_settings(config_path or "./config.conf")
    script = RESTORE_SCRIPT % {"data": json.dumps(lst_page)}
    done = subprocess.run(
        shell_argv(cible["version"], cible["database"], settings),
        input=script,
        capture_output=True,
        text=True,
    )
    resultat = None
    for ligne in done.stdout.splitlines():
        if ligne.startswith("ERPLIBRE_RESTORE "):
            resultat = json.loads(ligne[len("ERPLIBRE_RESTORE ") :])
    if resultat is None:
        print(f"❌ {(done.stderr or done.stdout).strip()[-800:]}")
        return 2
    code = 0
    for url, etat, detail in resultat:
        if etat == "created":
            print(f"   ✅ {url} — {t('recreated')} ({detail})")
        elif etat == "exists":
            print(
                f"   ℹ {url} — {t('a page already answers there, untouched')}"
            )
        else:
            code = 2
            print(f"   ❌ {url} — {detail}")
    return code


# --------------------------------------------------------------------------
# Les redirections
# --------------------------------------------------------------------------


def mark_restorable(entries, source_database, report_path):
    """Poser sur chaque page supprimée la commande qui la recrée.

    Seule une page enregistrée dans la source se restaure : une route de
    module (/livechat) n'a pas de vue à recopier. Rend leur nombre.
    """
    lang = site_lang(source_database)
    script = "./script/odoo/migration/report_migration.py"
    nombre = 0
    for item in entries:
        if item["state"] != "removed":
            continue
        if source_page(source_database, item["path"], lang) is None:
            continue
        item["restore_command"] = (
            f"{script} --restore-pages {report_path}"
            f" --path {item['path']} --apply"
        )
        nombre += 1
    return nombre


def proposed_redirects(entries):
    """[(depuis, vers, état)] : les déplacées vont à leur nouvelle adresse,
    les supprimées à l'accueil, à confirmer."""
    lst = []
    for item in entries:
        if item["state"] == "moved" and item.get("via") == "content":
            lst.append((item["path"], item["new_path"], "moved"))
        elif item["state"] == "removed":
            lst.append((item["path"], "/", "removed"))
    return lst


def sql_literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def apply_redirects(report_path, include_removed=False):
    """Créer dans la base cible les redirections 301 proposées."""
    with open(report_path, encoding="utf-8") as fichier:
        rapport = json.load(fichier)
    database = rapport["target"]["database"]
    lst = [
        r
        for r in rapport.get("redirects", [])
        if r[2] == "moved" or include_removed
    ]
    if not lst:
        print(f"✅ -> {t('No redirect to create.')}")
        return 0
    valeurs = ", ".join(
        f"({sql_literal(depuis + ' → ' + vers)}, {sql_literal(depuis)},"
        f" {sql_literal(vers)}, '301', true, 10, now(), now())"
        for depuis, vers, _etat in lst
    )
    sql = (
        "INSERT INTO website_rewrite (name, url_from, url_to, redirect_type,"
        " active, sequence, create_date, write_date)"
        f" SELECT * FROM (VALUES {valeurs}) AS v(name, url_from, url_to,"
        " redirect_type, active, sequence, create_date, write_date)"
        " WHERE NOT EXISTS (SELECT 1 FROM website_rewrite w"
        " WHERE w.url_from = v.url_from AND w.active)"
    )
    done = subprocess.run(
        ["psql", "-X", "-w", "-q", "-d", database, "-c", sql],
        capture_output=True,
        text=True,
    )
    if done.returncode:
        print(f"❌ {done.stderr.strip()}")
        return 2
    for depuis, vers, _etat in lst:
        print(f"   301 {depuis} → {vers}")
    print(f"✅ -> {len(lst)} {t('redirect(s) created in')} '{database}'.")
    return 0


# --------------------------------------------------------------------------
# Le HTML
# --------------------------------------------------------------------------


def esc(value):
    return html.escape(str(value if value is not None else ""), quote=True)


CSS = """
:root{--bg:#f6f7f9;--card:#fff;--ink:#1d2330;--muted:#5d6676;--line:#dfe3ea;
--accent:#2f5bd3;--ok:#1f8a4c;--warn:#b26a00;--bad:#c0392b;--add:#e7f6ec;
--del:#fdecea;--chip:#eef1f6;--shadow:0 1px 3px rgba(20,30,50,.08)}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){
--bg:#14171d;--card:#1c2028;--ink:#e6e9ef;--muted:#9aa3b2;--line:#2c323d;
--accent:#7ea0ff;--ok:#4cc27e;--warn:#e0a03a;--bad:#ff7b6b;--add:#16301f;
--del:#3a1c1a;--chip:#262b35;--shadow:none}}
*{box-sizing:border-box}[hidden]{display:none!important}
:root{color-scheme:light dark}:root[data-theme="light"]{color-scheme:light}
a{color:var(--accent)}a:visited{color:var(--accent)}
body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
header.top{background:var(--card);border-bottom:1px solid var(--line);
padding:20px 16px}
.wrap{max-width:1280px;margin:0 auto;padding:0 16px}
h1{font-size:1.5rem;margin:0 0 4px}h2{font-size:1.2rem;margin:32px 0 12px}
.sub{color:var(--muted)}
nav.toc{position:sticky;top:0;z-index:5;background:var(--bg);
border-bottom:1px solid var(--line);padding:8px 0;overflow-x:auto;
white-space:nowrap}
nav.toc a{color:var(--accent);text-decoration:none;margin-right:16px}
.tiles{display:grid;grid-template-columns:repeat(auto-fill,minmax(150px,1fr));
gap:12px}
.tile{background:var(--card);border:1px solid var(--line);border-radius:10px;
padding:12px;box-shadow:var(--shadow)}
.tile b{display:block;font-size:1.6rem}
.badge{display:inline-block;border-radius:999px;padding:1px 10px;
font-size:.8rem;font-weight:600;background:var(--chip)}
.s-error,.s-removed{color:var(--bad)}.s-moved,.s-modified{color:var(--warn)}
.s-added,.s-unchanged{color:var(--ok)}
.filters button{border:1px solid var(--line);background:var(--card);
color:var(--ink);border-radius:999px;padding:4px 12px;margin:0 6px 6px 0;
cursor:pointer}
.filters button[aria-pressed="true"]{background:var(--accent);color:#fff;
border-color:var(--accent)}
.page{background:var(--card);border:1px solid var(--line);border-radius:12px;
margin:16px 0;padding:16px;box-shadow:var(--shadow)}
.page h3{margin:0 0 6px;font-size:1.05rem;word-break:break-all}
.page.done{opacity:.6}
.shots{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin-top:12px}
.shots figure{margin:0;border:1px solid var(--line);border-radius:8px;
overflow:hidden;background:var(--bg)}
.shots figcaption{font-size:.8rem;color:var(--muted);padding:4px 8px;
border-bottom:1px solid var(--line)}
.shots .frame{max-height:720px;overflow:auto}
.shots img{display:block;width:100%;height:auto}
.mobile .shots img{max-width:390px;margin:0 auto}
.absent{padding:40px 12px;text-align:center;color:var(--bad)}
.tabs button{border:0;background:none;color:var(--accent);cursor:pointer;
padding:2px 8px;font:inherit}
.tabs button[aria-pressed="true"]{font-weight:700;text-decoration:underline}
details{margin-top:10px}summary{cursor:pointer;color:var(--accent)}
.diff{font:13px/1.45 ui-monospace,Menlo,Consolas,monospace;
white-space:pre-wrap;word-break:break-word;margin:6px 0}
.diff .del{background:var(--del);display:block}
.diff .add{background:var(--add);display:block}
table{border-collapse:collapse;width:100%;background:var(--card)}
th,td{border:1px solid var(--line);padding:6px 8px;text-align:left;
vertical-align:top;word-break:break-word}
th{background:var(--chip)}
code{background:var(--chip);padding:1px 4px;border-radius:4px}
.check{float:right;font-size:.9rem}
.todo li{margin:3px 0}
.timeline{display:flex;gap:8px;overflow-x:auto;padding:6px 0}
.timeline .hop{margin:0;flex:0 0 150px;border:1px solid var(--line);
border-radius:6px;overflow:hidden;background:var(--bg)}
.timeline .hop.changed{border-color:var(--warn);border-width:2px}
.timeline figcaption{font-size:.75rem;padding:2px 6px}
.timeline img{display:block;width:150px;height:200px;object-fit:cover;
object-position:top}
.timeline .absent{padding:60px 4px;font-size:.8rem}
@media (max-width:760px){.shots{grid-template-columns:1fr}
.check{float:none;display:block;margin:6px 0}}
"""

JS = """
(function(){
var KEY = document.body.getAttribute('data-report');
function load(){try{return JSON.parse(localStorage.getItem(KEY)||'{}')}
catch(e){return {}}}
function save(s){try{localStorage.setItem(KEY, JSON.stringify(s))}catch(e){}}
var state = load();
function refresh(){
  var boxes = document.querySelectorAll('input.review');
  var done = 0;
  boxes.forEach(function(b){
    b.checked = !!state[b.dataset.page];
    b.closest('.page').classList.toggle('done', b.checked);
    if (b.checked) done++;
    var li = document.querySelector('li[data-page="'+b.dataset.page+'"]');
    if (li) li.style.textDecoration = b.checked ? 'line-through' : '';
  });
  var p = document.getElementById('progress');
  if (p) p.textContent = done + ' / ' + boxes.length;
}
document.addEventListener('change', function(e){
  if (e.target.classList.contains('review')) {
    state[e.target.dataset.page] = e.target.checked; save(state); refresh();
  }
});
document.addEventListener('click', function(e){
  var f = e.target.closest('.filters button');
  if (f) {
    document.querySelectorAll('.filters button').forEach(function(b){
      b.setAttribute('aria-pressed', b === f ? 'true' : 'false');});
    var want = f.dataset.state;
    document.querySelectorAll('.page').forEach(function(p){
      p.hidden = want !== 'all' && p.dataset.state !== want;});
  }
  var t = e.target.closest('.tabs button');
  if (t) {
    var card = t.closest('.page');
    card.querySelectorAll('.tabs button').forEach(function(b){
      b.setAttribute('aria-pressed', b === t ? 'true' : 'false');});
    card.querySelectorAll('.shots[data-size]').forEach(function(s){
      s.hidden = s.dataset.size !== t.dataset.size;});
    card.classList.toggle('mobile', t.dataset.size === 'mobile');
  }
});
refresh();
})();
"""


def shot_html(page, size, version_label):
    legende = esc(version_label)
    if not page:
        return (
            f"<figure><figcaption>{legende}</figcaption>"
            f"<div class='absent'>{esc(t('Page absent from this version'))}"
            "</div></figure>"
        )
    if not is_ok(page):
        return (
            f"<figure><figcaption>{legende}</figcaption>"
            f"<div class='absent'>{esc(t('HTTP error'))}"
            f" {esc(page.get('status') or t('no answer'))}</div></figure>"
        )
    shot = (page.get("shots") or {}).get(size)
    if not shot:
        return (
            f"<figure><figcaption>{legende}</figcaption>"
            f"<div class='absent'>{esc(t('No screenshot'))}</div></figure>"
        )
    coupe = f" — {esc(t('cut at'))} {MAX_HEIGHT} px" if shot.get("cut") else ""
    return (
        f"<figure><figcaption>{legende} — {esc(page['path'])}{coupe}"
        f"</figcaption><div class='frame'><a href='{esc(shot['file'])}'"
        f" target='_blank' rel='noopener'><img loading='lazy'"
        f" src='{esc(shot['file'])}' alt='{esc(page['path'])}'"
        f" width='{shot['width']}' height='{shot['height']}'></a></div>"
        "</figure>"
    )


def timeline_html(item):
    """La frise des versions d'une page, quand il y a plus de deux versions."""
    serie = item.get("timeline") or []
    if len(serie) < 3:
        return ""
    cases = []
    for etape in serie:
        if etape["file"]:
            image = (
                f"<a href='{esc(etape['file'])}' target='_blank'"
                f" rel='noopener'><img loading='lazy'"
                f" src='{esc(etape['file'])}' alt=''></a>"
            )
        else:
            image = (
                f"<div class='absent'>"
                f"{esc(etape['status'] or t('absent'))}</div>"
            )
        marque = (
            f"<span class='badge s-modified'>{esc(', '.join(etape['changes']))}"
            "</span>"
            if etape["changes"]
            else ""
        )
        classe = " class='hop changed'" if etape["changes"] else " class='hop'"
        cases.append(
            f"<figure{classe}><figcaption>{esc(etape['version'])}"
            f" {marque}</figcaption>{image}</figure>"
        )
    titre = t("Version by version")
    if item.get("changed_at"):
        titre += f" — {t('first change at')} {item['changed_at']}"
    return (
        f"<details><summary>{esc(titre)}</summary>"
        f"<div class='timeline'>{''.join(cases)}</div></details>"
    )


def page_card(item, index, label_old, label_new, mobile):
    state = item["state"]
    titre = esc(item["path"])
    if item.get("new_path") and item["new_path"] != item["path"]:
        titre += f" → {esc(item['new_path'])}"
    cle = esc(item["path"] or item.get("new_path") or index)
    parties = [
        f"<article class='page' id='p{index}' data-state='{state}'>",
    ]
    if state in STATE_TO_REVIEW:
        parties.append(
            f"<label class='check'><input type='checkbox' class='review'"
            f" data-page='{cle}'> {esc(t('Reviewed'))}</label>"
        )
    parties.append(
        f"<h3><span class='badge s-{state}'>{esc(t(STATE_LABEL[state]))}"
        f"</span> {titre}</h3>"
    )
    parties.append(f"<div class='sub'>{esc(state_hint(item))}</div>")
    if mobile:
        parties.append(
            "<div class='tabs'><button data-size='desktop'"
            f" aria-pressed='true'>{esc(t('Desktop'))}</button>"
            f"<button data-size='mobile' aria-pressed='false'>"
            f"{esc(t('Mobile'))} ({MOBILE[0]} px)</button></div>"
        )
    for size in ("desktop", "mobile") if mobile else ("desktop",):
        cache = " hidden" if size == "mobile" else ""
        parties.append(
            f"<div class='shots' data-size='{size}'{cache}>"
            + shot_html(item.get("old"), size, label_old)
            + shot_html(item.get("new"), size, label_new)
            + "</div>"
        )
    parties.append(timeline_html(item))
    parties.append(details_html(item))
    parties.append("</article>")
    return "\n".join(parties)


def state_hint(item):
    state = item["state"]
    if state == "moved":
        if item.get("via") == "redirect":
            return t("The old address redirects to the new one.")
        return (
            f"{t('Same content at a new address')}"
            f" ({round(100 * item.get('similarity', 0))} %)."
            f" {t('A 301 redirect from the old address is proposed below.')}"
        )
    if state == "removed":
        statut = (item.get("new") or {}).get("status")
        return (
            f"{t('The page no longer exists in the new version')}"
            + (f" (HTTP {statut})" if statut else "")
            + f". {t('Recreate it, or redirect its address.')}"
        )
    if state == "error":
        return t("The new version answers with a server error: to fix first.")
    if state == "added":
        if item.get("note") == "was_broken":
            return t("Broken before the migration, it answers now.")
        return t(
            "New in this version: check its content and its place in the menu."
        )
    if state == "modified":
        texte = (
            f"{t('Text similarity')} :"
            f" {round(100 * item.get('similarity', 1))} %."
        )
        visuel = item.get("visual")
        if visuel and visually_changed(item):
            texte += (
                f" {t('Appearance changed')} :"
                f" {round(100 * visuel['pixels'])} %"
                f" {t('of the image differs, height')}"
                f" {round(100 * visuel['height'])} %."
            )
        return texte
    return t("No difference detected in text, SEO, forms or links.")


def details_html(item):
    blocs = []
    if item.get("contrast_new"):
        lignes = "".join(
            f"<tr><td>{esc(c['text'])}</td><td>{esc(c['ratio'])} : 1</td>"
            f"<td><span style='color:{esc(c['color'])};"
            f"background:{esc(c['background'])};padding:0 6px'>Aa</span>"
            f" <code>{esc(c['color'])}</code> / <code>"
            f"{esc(c['background'])}</code></td></tr>"
            for c in item["contrast_new"]
        )
        blocs.append(
            f"<details open><summary class='s-error'>"
            f"{esc(t('Nearly invisible text'))}"
            f" ({len(item['contrast_new'])})</summary>"
            f"<p class='sub'>{esc(t('Text whose colour barely differs from'))}"
            f" {esc(t('its background: the theme colours changed under it.'))}"
            f"</p><table><tr><th>{esc(t('Text'))}</th>"
            f"<th>{esc(t('contrast'))}</th><th>{esc(t('Colours'))}</th></tr>"
            f"{lignes}</table></details>"
        )
    if item.get("restore_command"):
        blocs.append(
            f"<details open><summary>{esc(t('Restore this page'))}</summary>"
            f"<p class='sub'>{esc(t('Its content still exists in the old'))}"
            f" {esc(t('version: this command recreates it at the same'))}"
            f" {esc(t('address, to be reviewed in the website editor.'))}</p>"
            f"<code>{esc(item['restore_command'])}</code></details>"
        )
    if item.get("placeholders_new"):
        blocs.append(
            f"<details open><summary class='s-error'>"
            f"{esc(t('Odoo demo content in the page'))}</summary>"
            f"<p class='sub'>{esc(t('A default template replaced a'))}"
            f" {esc(t('customization: replace these values.'))}</p><ul>"
            + "".join(
                f"<li><code>{esc(x)}</code></li>"
                for x in item["placeholders_new"]
            )
            + "</ul></details>"
        )
    seo = item.get("seo") or []
    if seo:
        lignes = "".join(
            f"<tr><td>{esc(champ)}</td><td>{esc(avant)}</td>"
            f"<td>{esc(apres)}</td></tr>"
            for champ, avant, apres in seo
        )
        blocs.append(
            f"<details open><summary>{esc(t('SEO and headings'))}</summary>"
            f"<table><tr><th></th><th>{esc(t('Before'))}</th>"
            f"<th>{esc(t('After'))}</th></tr>{lignes}</table></details>"
        )
    if item.get("removed_lines") or item.get("added_lines"):
        texte = "".join(
            f"<span class='del'>− {esc(ligne)}</span>"
            for ligne in item.get("removed_lines") or []
        ) + "".join(
            f"<span class='add'>+ {esc(ligne)}</span>"
            for ligne in item.get("added_lines") or []
        )
        plus = item.get("more_lines") or 0
        if plus:
            texte += f"<span>… {plus} {esc(t('more line(s)'))}</span>"
        blocs.append(
            f"<details><summary>{esc(t('Text changes'))}</summary>"
            f"<div class='diff'>{texte}</div></details>"
        )
    if item.get("forms_old") != item.get("forms_new") and (
        item.get("forms_old") or item.get("forms_new")
    ):
        blocs.append(
            f"<details open><summary>{esc(t('Forms'))}</summary>"
            f"<table><tr><th>{esc(t('Before'))}</th>"
            f"<th>{esc(t('After'))}</th></tr><tr><td>"
            + "<br>".join(esc(f) for f in item.get("forms_old") or [])
            + "</td><td>"
            + "<br>".join(esc(f) for f in item.get("forms_new") or [])
            + "</td></tr></table></details>"
        )
    for cle, titre in (
        ("broken_links_new", t("Broken links")),
        ("broken_images_new", t("Broken images")),
    ):
        if item.get(cle):
            blocs.append(
                f"<details open><summary class='s-error'>{esc(titre)}"
                f" ({len(item[cle])})</summary><ul>"
                + "".join(f"<li><code>{esc(x)}</code></li>" for x in item[cle])
                + "</ul></details>"
            )
    return "\n".join(blocs)


def app_shot_html(app, legende):
    if not app:
        return (
            f"<figure><figcaption>{esc(legende)}</figcaption>"
            f"<div class='absent'>{esc(t('Application absent'))}</div>"
            "</figure>"
        )
    shot = app.get("shot")
    corps = (
        f"<a href='{esc(shot['file'])}' target='_blank' rel='noopener'>"
        f"<img loading='lazy' src='{esc(shot['file'])}' alt='{esc(app['name'])}'"
        f" width='{shot['width']}' height='{shot['height']}'></a>"
        if shot
        else f"<div class='absent'>{esc(t('No screenshot'))}</div>"
    )
    return (
        f"<figure><figcaption>{esc(legende)} — {esc(app.get('menu'))}"
        f"</figcaption><div class='frame'>{corps}</div></figure>"
    )


def theme_html(report, label_old, label_new):
    """La palette de la source, ce qu'en garde la cible, et la reprise."""
    theme = report.get("theme") or {}
    plan = theme.get("plan") or {}
    if not plan:
        return ""
    avant = theme.get("source") or {}
    apres = theme.get("target") or {}

    def pastille(valeur):
        if not valeur or not str(valeur).startswith("#"):
            return esc(valeur or t("Odoo default"))
        return (
            f"<span style='display:inline-block;width:1.2em;height:1.2em;"
            f"vertical-align:middle;border:1px solid var(--line);"
            f"background:{esc(valeur)}'></span> <code>{esc(valeur)}</code>"
        )

    inverse = {v: k for k, v in THEME_COLORS.items()}
    lignes = "".join(
        f"<tr><td><code>{esc(cle)}</code></td>"
        f"<td>{pastille(avant.get(inverse.get(cle, cle)))}</td>"
        f"<td>{pastille(apres.get(cle))}</td>"
        f"<td>{pastille(valeur)}</td></tr>"
        for cle, valeur in plan.items()
    )
    return (
        f"<h3>{esc(t('Theme colours'))}</h3>"
        f"<p class='sub'>{esc(t('The migration converts the colour classes'))}"
        f" {esc(t('of the blocks, not the colours themselves: without a'))}"
        f" {esc(t('palette, the default Odoo colours fill them.'))}</p>"
        f"<table><tr><th></th><th>{esc(label_old)}</th>"
        f"<th>{esc(label_new)}</th><th>{esc(t('Proposed'))}</th></tr>"
        f"{lignes}</table><p>{esc(t('Write this palette, and turn off the'))}"
        f" {esc(t('header options showing Odoo demo content, with:'))}<br>"
        f"<code>{esc(report.get('command_theme', ''))}</code></p>"
    )


def backoffice_html(report, label_old, label_new):
    """La section du back-office : chaque application, avant et après."""
    apps = report.get("apps") or []
    out = [f"<h2 id='backoffice'>{esc(t('Back office'))}</h2>"]
    if not apps:
        out.append(
            f"<p>{esc(t('No back-office screenshot: the databases have no'))}"
            f" {esc(t('test user, or --no-backoffice was given.'))}</p>"
        )
        return "\n".join(out)
    out.append(
        f"<p class='sub'>{esc(t('The first page of each application, opened'))}"
        f" {esc(t('as the test user of the neutralized database.'))}</p>"
    )
    for nom, avant, apres in apps:
        if apres and apres.get("error"):
            etat, libelle = "error", t("Error in the new version")
        elif avant and not apres:
            etat, libelle = "removed", t("Application removed")
        elif apres and not avant:
            etat, libelle = "added", t("Application added")
        else:
            etat, libelle = "unchanged", t("Application present in both")
        out.append(
            f"<article class='page' data-state='{etat}'>"
            f"<h3><span class='badge s-{etat}'>{esc(libelle)}</span>"
            f" {esc(nom)}</h3>"
        )
        if apres and apres.get("error"):
            out.append(f"<div class='diff'>{esc(apres['error'])}</div>")
        out.append(
            "<div class='shots'>"
            + app_shot_html(avant, label_old)
            + app_shot_html(apres, label_new)
            + "</div></article>"
        )
    return "\n".join(out)


def changes_by_hop_html(report):
    """Les pages qui changent à chaque palier : où chercher une cause."""
    par_version = {}
    for item in report["entries"]:
        for etape in (item.get("timeline") or [])[1:]:
            if etape["changes"]:
                par_version.setdefault(etape["version"], []).append(
                    (item["path"], etape["changes"])
                )
    if not report.get("hops"):
        return ""
    out = [
        f"<h3>{esc(t('Changes at each version'))}</h3>"
        f"<p class='sub'>{esc(t('Each version compared with the one before:'))}"
        f" {esc(t('the first one where a page differs is where to look.'))}"
        f"</p><table><tr><th>{esc(t('Version'))}</th>"
        f"<th>{esc(t('Pages'))}</th></tr>"
    ]
    for version in report["hops"] + [report["target"]["version"]]:
        lst = par_version.get(version) or []
        out.append(
            f"<tr><td>{esc(version)}</td><td>"
            + (
                "<br>".join(
                    f"<code>{esc(p)}</code> — {esc(', '.join(c))}"
                    for p, c in lst
                )
                or esc(t("no change"))
            )
            + "</td></tr>"
        )
    out.append("</table>")
    return "".join(out)


def render(report):
    """Le HTML complet du rapport, d'un seul tenant."""
    src, tgt = report["source"], report["target"]
    label_old = f"Odoo {src['version']}"
    label_new = f"Odoo {tgt['version']}"
    entries = report["entries"]
    mobile = report.get("mobile", True)
    compte = {s: 0 for s in STATE_ORDER}
    for item in entries:
        compte[item["state"]] += 1
    commun = report.get("sitewide") or {}
    liens = sum(len(e.get("broken_links_new") or []) for e in entries) + len(
        commun.get("links") or []
    )
    images = sum(len(e.get("broken_images_new") or []) for e in entries) + len(
        commun.get("images") or []
    )
    retires, ajoutes, changes = report["menus"]

    out = [
        "<!doctype html><html lang='fr'><head><meta charset='utf-8'>",
        "<meta name='viewport' content='width=device-width,initial-scale=1'>",
        f"<title>{esc(t('Website migration report'))}</title>",
        f"<style>{CSS}</style></head>",
        f"<body data-report='report_migration:{esc(tgt['database'])}'>",
        "<header class='top'><div class='wrap'>",
        f"<h1>{esc(t('Website migration report'))}</h1>",
        f"<div class='sub'>{esc(label_old)} → {esc(label_new)} ·"
        f" {esc(t('generated on'))} {esc(report['generated'])}</div>",
        "</div></header>",
        "<nav class='toc'><div class='wrap'>"
        f"<a href='#summary'>{esc(t('Summary'))}</a>"
        f"<a href='#todo'>{esc(t('To review'))}</a>"
        f"<a href='#pages'>{esc(t('Pages'))}</a>"
        f"<a href='#menus'>{esc(t('Menus'))}</a>"
        f"<a href='#backoffice'>{esc(t('Back office'))}</a>"
        f"<a href='#redirects'>{esc(t('Redirects'))}</a>"
        f"<a href='#migration'>{esc(t('Migration details'))}</a>"
        "</div></nav>",
        "<main class='wrap'>",
        f"<h2 id='summary'>{esc(t('Summary'))}</h2><div class='tiles'>",
    ]
    for state in STATE_ORDER:
        out.append(
            f"<div class='tile'><span class='s-{state}'>"
            f"{esc(t(STATE_LABEL[state]))}</span><b>{compte[state]}</b></div>"
        )
    for libelle, valeur in (
        (t("New broken links"), liens),
        (t("New broken images"), images),
        (t("Menu changes"), len(retires) + len(ajoutes) + len(changes)),
    ):
        out.append(
            f"<div class='tile'><span>{esc(libelle)}</span>"
            f"<b>{valeur}</b></div>"
        )
    out.append(
        f"<div class='tile'><span>{esc(t('Reviewed'))}</span>"
        "<b id='progress'>0</b></div></div>"
    )
    out.append(
        f"<p class='sub'>{esc(t('Screenshots cover the whole page, header'))}"
        f" {esc(t('and footer included. Click one to open it full size.'))}"
        f" {esc(t('Ticking « Reviewed » is remembered by this browser only.'))}"
        "</p>"
    )

    if any(
        commun.get(k) for k in ("links", "images", "placeholders", "contrast")
    ):
        out.append(
            f"<h3 class='s-error'>{esc(t('To fix on every page'))}</h3>"
            f"<p class='sub'>{esc(t('Found in the header, the footer or the'))}"
            f" {esc(t('menu: fixed once, they disappear from every page.'))}"
            "</p><ul>"
            + "".join(
                f"<li>{esc(t('Link'))} <code>{esc(x)}</code></li>"
                for x in commun.get("links") or []
            )
            + "".join(
                f"<li>{esc(t('Image'))} <code>{esc(x)}</code></li>"
                for x in commun.get("images") or []
            )
            + "".join(
                f"<li>{esc(t('Odoo demo content in the page'))}"
                f" <code>{esc(x)}</code></li>"
                for x in commun.get("placeholders") or []
            )
            + "".join(
                f"<li>{esc(t('Nearly invisible text'))} « {esc(c['text'])} »"
                f" — {esc(t('contrast'))} {esc(c['ratio'])} : 1</li>"
                for c in commun.get("contrast") or []
            )
            + "</ul>"
        )

    out.append(theme_html(report, label_old, label_new))

    # À revoir
    out.append(f"<h2 id='todo'>{esc(t('To review'))}</h2><ol class='todo'>")
    for index, item in enumerate(entries):
        if item["state"] not in STATE_TO_REVIEW:
            continue
        cle = esc(item["path"] or item.get("new_path") or index)
        cible = (
            f" → {esc(item['new_path'])}"
            if item.get("new_path") and item["new_path"] != item["path"]
            else ""
        )
        out.append(
            f"<li data-page='{cle}'><span class='badge s-{item['state']}'>"
            f"{esc(t(STATE_LABEL[item['state']]))}</span>"
            f" <a href='#p{index}'>{esc(item['path'])}{cible}</a></li>"
        )
    out.append("</ol>")

    # Pages
    out.append(
        f"<h2 id='pages'>{esc(t('Pages'))}</h2><div class='filters'>"
        f"<button data-state='all' aria-pressed='true'>{esc(t('All'))}"
        f" ({len(entries)})</button>"
    )
    for state in STATE_ORDER:
        if compte[state]:
            out.append(
                f"<button data-state='{state}' aria-pressed='false'>"
                f"{esc(t(STATE_LABEL[state]))} ({compte[state]})</button>"
            )
    out.append("</div>")
    for index, item in enumerate(entries):
        out.append(page_card(item, index, label_old, label_new, mobile))

    out.append(backoffice_html(report, label_old, label_new))

    # Menus
    out.append(f"<h2 id='menus'>{esc(t('Menus'))}</h2>")
    if not (retires or ajoutes or changes):
        out.append(f"<p>{esc(t('The website menus did not change.'))}</p>")
    else:
        out.append(
            f"<table><tr><th>{esc(t('Change'))}</th><th>{esc(t('Menu'))}</th>"
            f"<th>{esc(label_old)}</th><th>{esc(label_new)}</th></tr>"
        )
        for menu in retires:
            out.append(
                f"<tr><td class='s-removed'>{esc(t('Menu removed'))}</td>"
                f"<td>{esc(menu['label'])}</td><td>{esc(menu['url'])}</td>"
                "<td></td></tr>"
            )
        for menu in ajoutes:
            out.append(
                f"<tr><td class='s-added'>{esc(t('Menu added'))}</td>"
                f"<td>{esc(menu['label'])}</td><td></td>"
                f"<td>{esc(menu['url'])}</td></tr>"
            )
        for avant, apres in changes:
            out.append(
                f"<tr><td class='s-moved'>{esc(t('Address changed'))}</td>"
                f"<td>{esc(avant['label'])}</td><td>{esc(avant['url'])}</td>"
                f"<td>{esc(apres['url'])}</td></tr>"
            )
        out.append("</table>")

    # Redirections
    out.append(f"<h2 id='redirects'>{esc(t('Redirects'))}</h2>")
    redirects = report.get("redirects") or []
    if not redirects:
        out.append(f"<p>{esc(t('No redirect to propose.'))}</p>")
    else:
        out.append(
            f"<p>{esc(t('A visitor or a search engine that follows an old'))}"
            f" {esc(t('address lands on a 404. A 301 redirect sends them to'))}"
            f" {esc(t('the new page and keeps the search ranking.'))}</p>"
            f"<table><tr><th>{esc(t('From'))}</th><th>{esc(t('To'))}</th>"
            f"<th>{esc(t('Why'))}</th></tr>"
        )
        for depuis, vers, etat in redirects:
            raison = (
                t("moved page")
                if etat == "moved"
                else t("removed page: target to confirm")
            )
            out.append(
                f"<tr><td><code>{esc(depuis)}</code></td>"
                f"<td><code>{esc(vers)}</code></td><td>{esc(raison)}</td></tr>"
            )
        out.append(
            f"</table><p>{esc(t('Create the moved pages redirects with:'))}"
            f"<br><code>{esc(report['command_redirects'])}</code><br>"
            f"{esc(t('Add --include-removed to also send the removed pages'))}"
            f" {esc(t('to the home page.'))}</p>"
        )

    # Migration
    perdus, remplaces, nouveaux = report["modules"]
    out.append(f"<h2 id='migration'>{esc(t('Migration details'))}</h2>")
    out.append(
        "<table>"
        f"<tr><th>{esc(t('Before migration'))}</th><td>{esc(label_old)} —"
        f" <code>{esc(src['database'])}</code></td></tr>"
        f"<tr><th>{esc(t('After migration'))}</th><td>{esc(label_new)} —"
        f" <code>{esc(tgt['database'])}</code></td></tr>"
        f"<tr><th>{esc(t('Pages compared'))}</th><td>{len(entries)}</td></tr>"
        "</table>"
    )
    out.append(changes_by_hop_html(report))
    out.append(
        f"<h3>{esc(t('Modules without successor'))} ({len(perdus)})</h3>"
        f"<p class='sub'>{esc(t('Installed before, absent after, and not'))}"
        f" {esc(t('renamed or merged by OpenUpgrade: their features are gone.'))}"
        "</p><p>"
        + ", ".join(f"<code>{esc(m)}</code>" for m in perdus)
        + "</p>"
    )
    if remplaces:
        out.append(
            f"<h3>{esc(t('Modules replaced'))} ({len(remplaces)})</h3><p>"
            + ", ".join(
                f"<code>{esc(a)}</code> → <code>{esc(b)}</code>"
                for a, b in sorted(remplaces.items())
            )
            + "</p>"
        )
    out.append(
        f"<h3>{esc(t('New modules'))} ({len(nouveaux)})</h3><p>"
        + ", ".join(f"<code>{esc(m)}</code>" for m in nouveaux)
        + "</p>"
    )
    historique = report.get("cow_history") or []
    if historique:
        out.append(
            f"<h3>{esc(t('Website customizations at each version'))}</h3>"
            f"<p class='sub'>{esc(t('Copies of module views edited for this'))}"
            f" {esc(t('website: the ones each version removed, created or'))}"
            f" {esc(t('rewrote.'))}</p><table><tr><th>{esc(t('Version'))}</th>"
            f"<th>{esc(t('Copies removed'))}</th>"
            f"<th>{esc(t('Copies created'))}</th>"
            f"<th>{esc(t('Copies rewritten'))}</th></tr>"
        )
        for palier in historique:
            out.append(
                f"<tr><td>{palier['version']}</td>"
                + "".join(
                    "<td>" + "<br>".join(esc(k) for k in palier[c]) + "</td>"
                    for c in ("removed", "added", "changed")
                )
                + "</tr>"
            )
        out.append("</table>")
    mises = report.get("put_aside") or []
    if mises:
        out.append(
            f"<h3>{esc(t('Customizations put aside by the migration'))}</h3>"
            f"<p class='sub'>{esc(t('Archived copies are inactive, their'))}"
            f" {esc(t('content kept; detached pages stay online.'))}</p><ul>"
            + "".join(
                f"<li><code>{esc(v['key'])}</code> — "
                + esc(t("online") if v["active"] else t("archived"))
                + "</li>"
                for v in mises
            )
            + "</ul>"
        )
    out.append(
        f"<p class='sub'>{esc(t('Regenerate this report with:'))}"
        f" <code>{esc(report['command'])}</code></p>"
    )
    out.append(f"</main><script>{JS}</script></body></html>")
    return "\n".join(out)


# --------------------------------------------------------------------------
# Le tout
# --------------------------------------------------------------------------


def default_output(source_database, racine="."):
    return os.path.join(
        racine,
        "private",
        "odoo",
        "migration",
        source_database,
        "report_migration",
    )


def build(config, log=print):
    settings = read_settings(config.config)
    versions = {}
    for side, database in (
        ("source", config.source),
        ("target", config.target),
    ):
        version = database_version(database)
        if not version:
            raise RuntimeError(
                f"{t('Cannot read the Odoo version of')} '{database}'"
            )
        versions[side] = version
    out_dir = config.output or default_output(config.source)
    os.makedirs(out_dir, exist_ok=True)
    mobile = not config.no_mobile
    source = crawl(
        "source",
        versions["source"],
        config.source,
        smoke.free_port(PORT_SOURCE),
        settings,
        out_dir,
        mobile,
        log,
        backoffice=not config.no_backoffice,
    )
    target = crawl(
        "target",
        versions["target"],
        config.target,
        smoke.free_port(PORT_TARGET),
        settings,
        out_dir,
        mobile,
        log,
        extra=[p["path"] for p in source["pages"] if is_ok(p)],
        backoffice=not config.no_backoffice,
    )
    entries = compare_pages(source["pages"], target["pages"])
    add_visual(entries, out_dir)
    hops = []
    if not config.no_hops:
        paths = sorted({e["path"] for e in entries if e.get("path")})
        for version, database in intermediate_databases(
            config.source, config.target
        ):
            try:
                hops.append(
                    crawl(
                        f"hop_{version.split('.')[0]}",
                        version,
                        database,
                        smoke.free_port(PORT_HOP),
                        settings,
                        out_dir,
                        False,
                        log,
                        backoffice=False,
                        only=paths,
                    )
                )
            except RuntimeError as exc:
                log(f"⚠ {database} : {exc}")
    add_timeline(entries, source, hops, target, out_dir)
    sitewide = split_sitewide(entries)
    report_path = os.path.join(out_dir, "report.json")
    script = "./script/odoo/migration/report_migration.py"
    report = {
        "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "mobile": mobile,
        "source": {k: source[k] for k in ("version", "database")},
        "target": {k: target[k] for k in ("version", "database")},
        "entries": entries,
        "hops": [h["version"] for h in hops],
        "sitewide": sitewide,
        "menus": compare_menus(source["menus"], target["menus"]),
        "apps": compare_apps(source.get("apps"), target.get("apps")),
        "modules": compare_modules(
            source["modules"],
            target["modules"],
            successors(versions["source"], versions["target"]),
        ),
        "cow_history": cow_history(config.target),
        "put_aside": put_aside_views(config.target),
        "redirects": proposed_redirects(entries),
        "restorable": mark_restorable(entries, config.source, report_path),
        "theme": {
            "source": read_palette(config.source, settings),
            "target": read_palette(config.target, settings, custom_only=True),
            "plan": theme_plan(read_palette(config.source, settings)),
        },
        "command_theme": f"{script} --restore-theme {report_path} --apply",
        "command": f"{script} -s {config.source} -t {config.target}",
        "command_redirects": f"{script} --apply-redirects {report_path}",
    }
    with open(report_path, "w", encoding="utf-8") as fichier:
        json.dump(report, fichier, ensure_ascii=False, indent=1)
    index = os.path.join(out_dir, "index.html")
    with open(index, "w", encoding="utf-8") as fichier:
        fichier.write(render(report))
    return index, report


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Compare a website between the first and the last version of a"
            " migration: full-page screenshots, text, SEO, links, menus."
            " Writes report_migration/index.html."
        )
    )
    parser.add_argument("-s", "--source", help="database before migration")
    parser.add_argument("-t", "--target", help="database after migration")
    parser.add_argument("-c", "--config", default="./config.conf")
    parser.add_argument(
        "-o", "--output", help="report directory (default under private/)"
    )
    parser.add_argument(
        "--no-mobile", action="store_true", help="desktop screenshots only"
    )
    parser.add_argument(
        "--no-hops",
        action="store_true",
        help="skip the intermediate versions (no « changed at » per page)",
    )
    parser.add_argument(
        "--no-backoffice",
        action="store_true",
        help="skip the back-office screenshots made as the test user",
    )
    parser.add_argument(
        "--apply-redirects",
        metavar="REPORT_JSON",
        help="create the proposed 301 redirects in the target database",
    )
    parser.add_argument(
        "--include-removed",
        action="store_true",
        help="with --apply-redirects, also redirect removed pages to /",
    )
    parser.add_argument(
        "--restore-pages",
        metavar="REPORT_JSON",
        help="recreate in the target the removed pages, from the source"
        " content (dry-run unless --apply)",
    )
    parser.add_argument(
        "--path",
        action="append",
        help="with --restore-pages, only this address (repeatable)",
    )
    parser.add_argument(
        "--apply",
        action="store_true",
        help="with --restore-pages or --restore-theme, write",
    )
    parser.add_argument(
        "--restore-theme",
        metavar="REPORT_JSON",
        help="write the source colour palette into the target and turn off"
        " its header options showing demo content (dry-run unless --apply)",
    )
    config = parser.parse_args(argv)
    if config.restore_theme:
        return restore_theme(config.restore_theme, config.apply, config.config)
    if config.restore_pages:
        return restore_pages(
            config.restore_pages, config.path, config.apply, config.config
        )
    if config.apply_redirects:
        return apply_redirects(config.apply_redirects, config.include_removed)
    if not (config.source and config.target):
        parser.error("--source and --target are required")
    try:
        index, report = build(config)
    except RuntimeError as exc:
        print(f"❌ {exc}")
        return 2
    a_revoir = sum(
        1 for e in report["entries"] if e["state"] in STATE_TO_REVIEW
    )
    print(
        f"✅ -> {t('Migration report written:')} {index}"
        f" ({len(report['entries'])} {t('page(s)')}, {a_revoir}"
        f" {t('to review')})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
