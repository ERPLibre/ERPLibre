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

Chaque page est capturée dans chaque langue des sites, et comparée à la
même page de la même langue. Le back-office est parcouru par l'utilisateur
test : chaque application capturée, chaque menu ouvert par RPC.

--snapshot-source photographie la source seule, avant que la migration ne
lui retire son thème et ses modules ; le rapport final relit cette
photographie au lieu de parcourir une source déjà modifiée. Le rapport lit
aussi la progression et le journal des réponses de la migration : modules
réinstallés, décisions, questions répondues.

Sortie : <dossier>/index.html, les captures dans <dossier>/images/, et les
données dans <dossier>/report.json, que relit --apply-redirects.

Écritures : le sitemap en cache des deux bases est effacé, et Odoo, en
servant les pages, peut régénérer ses fichiers d'assets. Une base
neutralisée sans utilisateur test le reçoit (`ensure_test_user`).
--apply-redirects crée des redirections 301 dans la base cible ; rien
d'autre n'est écrit.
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

import outbound_report  # noqa: E402
import smoke_internal_ui as internal  # noqa: E402
import smoke_public_url as smoke  # noqa: E402
import view_error_log  # noqa: E402
from obsolete_model_refs import KIND_LABEL, REASON_LABEL  # noqa: E402
from unique_constraint_duplicates import STRATEGY_LABEL  # noqa: E402

from script import lib_processus  # noqa: E402
from script.odoo.outbound_guard import netns  # noqa: E402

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
# Au-dessus, une page déplacée que l'ancienne adresse atteint par une
# redirection qui répond n'est plus à revoir. Le ratio compare les lignes du
# texte de la zone de contenu (2 × lignes communes / lignes des deux
# côtés) : 0,9 tolère une ligne remplacée sur dix — un libellé, une date —
# et refuse une ligne perdue sur une page de cinq. En dessous, le contenu a
# changé en même temps que l'adresse.
REDIRECT_SAME_RATIO = 0.9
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
# La photographie de la source prise avant que la migration n'y touche
# (thème désinstallé, modules retirés) : rangée dans le dossier du
# rapport, relue par `build` à la place d'un nouveau parcours.
SNAPSHOT_FILE = "source_snapshot.json"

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
# Ce qu'un responsable de site doit revoir : tout, sauf l'inchangé. Une
# page déplacée par une redirection au contenu presque identique en sort
# (voir `to_review`), sans changer d'état.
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


def module_installed(database, module):
    """Vrai si `module` est installé dans la base, lu par psql.

    « to upgrade » et « to remove » comptent : leurs modèles sont encore
    dans le registre. None quand la lecture échoue : une base injoignable
    ne passe pas pour une base sans le module. Un nom qui n'est pas un nom
    de module lève ValueError.
    """
    if not re.fullmatch(r"\w+", module or ""):
        raise ValueError(module)
    rows = smoke.run_psql(
        database,
        "SELECT count(*) FROM ir_module_module WHERE name = '%s'"
        " AND state IN ('installed', 'to upgrade', 'to remove')" % module,
    )
    if not rows:
        return None
    return rows[0][0] != "0"


def shell_failure(output, limit=800):
    """La cause d'un échec du shell Odoo, en lignes entières.

    Une trace Python se lit par sa fin : la ligne d'exception qui suit les
    cadres du dernier « Traceback » en dit la cause, les cadres n'en
    disent que le chemin. Rend cette exception, avec ses lignes de suite
    tant qu'elles tiennent dans `limit` caractères. Sans trace, rend les
    dernières lignes entières qui y tiennent. Une ligne seule plus longue
    que `limit` est coupée à sa fin, jamais à son début.
    """
    lignes = [x.rstrip() for x in (output or "").splitlines() if x.strip()]
    if not lignes:
        return ""
    debut = None
    for index, ligne in enumerate(lignes):
        if ligne.startswith("Traceback (most recent call last):"):
            debut = index
    if debut is not None:
        suite = debut + 1
        while suite < len(lignes) and lignes[suite].startswith((" ", "\t")):
            suite += 1
        if suite < len(lignes):
            lignes = lignes[suite:]
        else:
            debut = None
    if debut is None:
        lignes = lignes[::-1]
    gardees = [lignes[0][:limit]]
    taille = len(gardees[0])
    for ligne in lignes[1:]:
        taille += len(ligne) + 1
        if taille > limit:
            break
        gardees.append(ligne)
    if debut is None:
        gardees.reverse()
    return "\n".join(gardees)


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
    # Pendant une migration, sans réseau sortant ; un outil déjà dans
    # l'espace (le rapport lui-même) lance son serveur tel quel.
    return netns.wrap_argv(argv)


def start_odoo(version, database, port, settings, log_path):
    """Démarrer l'Odoo <version> sur <database>, journal dans un fichier."""
    if smoke.port_is_taken(port):
        raise RuntimeError(
            f"{t('Something already listens on port')} {port} :"
            f" {t('it would be tested instead of this database.')}"
        )
    handle = open(log_path, "w", encoding="utf-8")
    # Un groupe de processus, comme smoke_public_url.start_server :
    # smoke.stop_server l'arrête en entier, odoo-bin compris.
    server = lib_processus.lancer(
        server_argv(version, database, port, settings),
        stdout=handle,
        stderr=subprocess.STDOUT,
        text=True,
        grace=smoke.GRACE,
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


def accept_languages(lang):
    """La préférence `intl.accept_languages` qui demande <lang> : « fr-ca, fr ».

    `lang` est un code Odoo (« fr_CA ») ; la langue seule suit en repli,
    comme un navigateur réglé sur cette langue. "" sans langue.
    """
    if not lang:
        return ""
    tiret = lang.replace("_", "-").lower()
    seule = tiret.split("-")[0]
    return tiret if seule == tiret else f"{tiret}, {seule}"


def _version_key(nom):
    return [int(p) if p.isdigit() else 0 for p in re.split(r"[.]", nom)]


def local_firefox(cache=None):
    """(firefox, geckodriver) les plus récents du cache de Selenium
    Manager, ou du PATH ; None pour ce qui manque."""
    import shutil

    cache = cache or os.path.expanduser(os.path.join("~", ".cache", "selenium"))

    def plus_recent(sous, nom):
        racine = os.path.join(cache, sous, "linux64")
        try:
            versions = sorted(os.listdir(racine), key=_version_key, reverse=True)
        except OSError:
            versions = []
        for version in versions:
            chemin = os.path.join(racine, version, nom)
            if os.path.isfile(chemin) and os.access(chemin, os.X_OK):
                return chemin
        return shutil.which(nom)

    return plus_recent("firefox", "firefox"), plus_recent(
        "geckodriver", "geckodriver"
    )


def new_driver(lang=None):
    """Firefox sans écran : il sait capturer la page ENTIÈRE.

    `lang` (code Odoo) règle la langue que le navigateur demande : sans
    elle, Firefox demande l'anglais, et un site dont l'anglais n'est pas
    la langue par défaut redirige vers sa version anglaise.
    """
    from selenium import webdriver
    from selenium.webdriver.firefox.service import Service

    options = webdriver.FirefoxOptions()
    options.add_argument("--headless")
    if lang:
        options.set_preference("intl.accept_languages", accept_languages(lang))
    navigateur, pilote = local_firefox()
    if os.environ.get(netns.INSIDE_ENV) and navigateur and pilote:
        # Sans réseau, Selenium Manager ne sait pas résoudre Firefox ni son
        # pilote, même en cache : on les lui donne.
        options.binary_location = navigateur
        driver = webdriver.Firefox(
            options=options, service=Service(executable_path=pilote)
        )
    else:
        driver = webdriver.Firefox(options=options)
    driver.set_page_load_timeout(90)
    return driver


def set_lang_cookie(driver, base_url, lang):
    """Poser le cookie `frontend_lang` du site, que la langue soit servie.

    Odoo suit ce cookie avant l'en-tête du navigateur : une URL sans
    préfixe redirige vers la version de cette langue. Un cookie ne se pose
    que sur une page du domaine, d'où le passage par /robots.txt, qui ne
    rend aucun gabarit.
    """
    if not lang:
        return
    try:
        driver.get(base_url + "/robots.txt")
        driver.add_cookie(
            {"name": "frontend_lang", "value": lang, "path": "/"}
        )
    except Exception:
        pass


def website_languages(database):
    """[code] des langues des sites, la langue par défaut du premier d'abord.

    Chaque code n'apparaît qu'une fois, même porté par plusieurs sites. []
    quand la base ne se lit pas ou n'a pas de site.
    """
    rows = smoke.run_psql(
        database,
        "SELECT l.code FROM website w"
        " JOIN website_lang_rel r ON r.website_id = w.id"
        " JOIN res_lang l ON l.id = r.lang_id"
        " ORDER BY w.id, (l.id = w.default_lang_id) DESC, l.code",
    )
    lst = []
    for row in rows:
        if row and row[0] and row[0] not in lst:
            lst.append(row[0])
    return lst


def page_key(page):
    """(langue, chemin) : une page se compare à la même page de sa langue."""
    return ((page or {}).get("lang"), (page or {}).get("path"))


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


def capture(driver, base_url, path, out_dir, side, mobile=True, lang=None):
    """Tout ce qui se sait d'une page, captures comprises.

    `lang` (code Odoo) : la page est demandée dans cette langue, par les
    en-têtes de `smoke.fetch` ; le navigateur, lui, l'a reçue de
    `new_driver` et de `set_lang_cookie`. Le nom des captures la porte.
    """
    url = base_url + path
    status, _body, final = smoke._fetch(url, lang=lang)
    page = {
        "path": path,
        "status": status,
        "final": normalize_path(final) if final else path,
        "shots": {},
    }
    if lang:
        page["lang"] = lang
    suffixe = f"_{lang}" if lang else ""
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
            fichier = os.path.join(
                "images", side, f"{slug(path)}{suffixe}_{nom}.jpg"
            )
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


# Le shell Odoo crée l'utilisateur test d'une base neutralisée qui n'en a
# pas, avec les groupes de l'administrateur : `user_test`, qui le crée à la
# neutralisation, peut ne pas l'avoir laissé. `groups_id` devient
# `group_ids` en 19. `no_reset_password` : aucune invitation par courriel.
TEST_USER_SCRIPT = """
login = %(login)r
Users = env["res.users"].with_context(active_test=False, no_reset_password=True)
champ = "group_ids" if "group_ids" in Users._fields else "groups_id"
admin = env.ref("base.user_admin", raise_if_not_found=False) or Users.browse(2)
groupes = admin[champ] | env.ref("base.group_system")
user = Users.search([("login", "=", login)], limit=1)
if user:
    # Un compte archivé porte déjà ce login : c'est celui de quelqu'un, il
    # n'est ni réactivé, ni regroupé, ni doté du mot de passe connu.
    print("ERPLIBRE_TEST_USER_TAKEN " + str(user.id))
else:
    user = Users.create({"name": login, "login": login})
    user.write({"password": %(password)r, champ: [(6, 0, groupes.ids)]})
    env.cr.commit()
    print("ERPLIBRE_TEST_USER " + str(user.id))
"""


def is_neutralized(database):
    """Vrai pour une base neutralisée : la seule où l'utilisateur test,
    au mot de passe connu, a le droit d'exister."""
    return "_neutralize" in (database or "")


def ensure_test_user(version, database, settings, log, racine="."):
    """Créer l'utilisateur test d'une base neutralisée qui ne l'a pas.

    Rend True quand l'utilisateur est là, avant ou après. Un compte
    archivé qui porte déjà le login n'est pas repris : il appartient à
    quelqu'un. Ne crée rien sur une base non neutralisée — un compte au mot de passe connu sur une
    copie de production serait une porte ouverte —, ni avant Odoo 9, qui
    n'a pas de commande `shell`, ni quand la base ne se lit pas.
    """
    etat = internal.user_state(database, run_psql=smoke.run_psql)
    if etat == "present":
        return True
    if etat != "absent" or not is_neutralized(database):
        return False
    if int(version.split(".")[0]) < 9:
        return False
    script = TEST_USER_SCRIPT % {
        "login": internal.DEFAULT_LOGIN,
        "password": internal.DEFAULT_PASSWORD,
    }
    try:
        done = subprocess.run(
            shell_argv(version, database, settings, racine),
            input=script,
            capture_output=True,
            text=True,
            timeout=600,
        )
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        log(f"   ⚠ {t('The test user could not be created:')} {exc}")
        return False
    if "ERPLIBRE_TEST_USER_TAKEN " in done.stdout:
        log(
            f"   ⚠ {t('An archived user already holds the test login:')}"
            f" '{database}', {t('left as is.')}"
        )
        return False
    if "ERPLIBRE_TEST_USER " not in done.stdout:
        log(
            f"   ⚠ {t('The test user could not be created:')}"
            f" {(done.stderr or done.stdout).strip()[-300:]}"
        )
        return False
    log(f"   ✅ {t('Test user created in')} '{database}'")
    return True


def error_text(error):
    """Le message d'une erreur RPC, d'une ligne : dict, texte ou rien."""
    if not error:
        return ""
    if isinstance(error, dict):
        nom = error.get("name") or ""
        message = error.get("message") or ""
        return f"{nom} {message}".strip()[:300]
    return str(error)[:300]


def check_backoffice_menus(session):
    """Chaque menu qui porte une action, ouvert par RPC, et /my.

    Rend {"visited": n, "failures": [{app, menu, stage, error}]} : la
    même vérification que le test du back-office, sur TOUS les menus et
    non la seule première page de chaque application que capture le
    navigateur.
    """
    try:
        lst_result, lst_failure = internal.crawl(session, every_menu=True)
    except Exception as exc:
        return {
            "visited": 0,
            "failures": [
                {"app": "", "menu": "", "stage": "menus", "error": str(exc)}
            ],
        }
    return {
        "visited": len(lst_result),
        "failures": [
            {
                "app": item.get("app") or "",
                "menu": item.get("menu") or "",
                "stage": item.get("stage") or "",
                "error": error_text(item.get("error")),
            }
            for item in lst_failure
        ],
    }


def compare_backoffice_checks(old, new):
    """Les échecs de la cible, chacun dit présent ou non dans la source.

    Un menu qui échouait déjà avant la migration n'est pas un dégât de la
    migration : le rapport le garde, marqué « déjà en échec ».
    """
    vieux = {
        (f.get("app"), f.get("menu"))
        for f in (old or {}).get("failures") or []
    }
    lst = []
    for echec in (new or {}).get("failures") or []:
        lst.append(
            dict(echec, before=(echec.get("app"), echec.get("menu")) in vieux)
        )
    return {
        "visited_old": (old or {}).get("visited", 0),
        "visited_new": (new or {}).get("visited", 0),
        "failures": lst,
    }


def crawl_backoffice(
    driver, base_url, database, version, out_dir, side, log, checks=None
):
    """La première page de chaque application, vue par l'utilisateur test.

    La liste vient du même calcul que le test du back-office : les menus
    racines que l'utilisateur voit, et pour chacun le premier menu qui
    porte une action. Une base qui n'a pas d'utilisateur test — elle n'a
    pas été neutralisée — n'a pas de section, et le rapport le dit.

    `checks`, un dict, reçoit en plus le résultat de
    `check_backoffice_menus` : chaque menu ouvert par RPC.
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
    if checks is not None:
        log(f"   {t('Opening every back-office menu')}…")
        checks.update(check_backoffice_menus(session))
    # Le cookie de la session HTTP déjà ouverte, plutôt que le formulaire :
    # selon la version, le champ de connexion n'est pas atteignable au
    # clavier quand la page vient de se charger.
    cookie = next((c for c in session.jar if c.name == "session_id"), None)
    if cookie is None:
        log(f"   ⏭ {t('Back office skipped')} : session_id")
        return []
    driver.set_window_size(*DESKTOP)
    hand_session(driver, base_url, cookie.value)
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
            if on_login_page(driver):
                # Le cookie de la session a été écrasé : on le repose et
                # l'on réessaie une fois, puis on le DIT plutôt que de
                # garder la page de connexion pour une capture.
                hand_session(driver, base_url, cookie.value)
                driver.get(url)
                time.sleep(4)
            app["error"] = (
                t("Not logged in: the browser shows the login page")
                if on_login_page(driver)
                else driver.execute_script(JS_BACKOFFICE_ERROR) or ""
            )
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


def hand_session(driver, base_url, sid):
    """Donner au navigateur la session ouverte par RPC.

    Un cookie ne se pose que sur une page du domaine. Pas une page à
    JavaScript : /web/login est une page du site, dont une requête encore
    en vol, partie avec la session publique du navigateur, rapporte son
    propre `session_id` après la pose et l'écrase — le back-office
    s'ouvre alors sur la page de connexion, une fois sur deux. /robots.txt
    ne rend aucun gabarit et ne lance aucune requête.
    """
    driver.get(base_url + "/robots.txt")
    driver.delete_all_cookies()
    driver.add_cookie({"name": "session_id", "value": sid, "path": "/"})


def on_login_page(driver):
    """Vrai quand le navigateur a été renvoyé à la page de connexion."""
    return "/web/login" in (driver.current_url or "")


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
    languages=None,
):
    """Servir <database>, en capturer les pages, l'arrêter. Rend le côté.

    `only` remplace la collecte : les paliers intermédiaires ne capturent
    que les pages que la première ou la dernière version connaissent.

    Chaque page est capturée dans chaque langue des sites
    (`website_languages`), la langue par défaut d'abord ; `languages`
    restreint cette liste. Un navigateur par langue : la langue demandée
    se règle à son lancement. Le back-office, lui, est parcouru une fois,
    après la création de l'utilisateur test s'il manque
    (`ensure_test_user`).
    """
    os.makedirs(os.path.join(out_dir, "images", side), exist_ok=True)
    if not smoke.forget_cached_sitemap(database):
        log(f"⚠ {t('The cached sitemap could not be cleared:')} {database}")
    if backoffice:
        ensure_test_user(version, database, settings, log)
    lst_lang = website_languages(database)
    if languages:
        lst_lang = [lang for lang in lst_lang if lang in languages]
    # Une base sans site, ou illisible : une passe, sans langue demandée.
    lst_passe = lst_lang or [None]
    log_path = os.path.join(
        tempfile.gettempdir(), f"erplibre_report_{database}_{port}.log"
    )
    base_url = f"http://127.0.0.1:{port}"
    log(f"⧖ {t('Starting Odoo')} {version} : '{database}'…")
    server = start_odoo(version, database, port, settings, log_path)
    driver = None
    try:
        if not smoke.wait_ready(
            base_url, timeout=240, server=server, log_path=log_path
        ):
            raise RuntimeError(smoke.not_ready_message(base_url, log_path))
        if only is not None:
            lst_path = list(only)
        else:
            lst_path = collect_paths(database, base_url, extra)
        log(
            f"   {len(lst_path)} {t('page(s) to capture')}"
            + (f" × {', '.join(lst_lang)}" if lst_lang else "")
        )
        lst_page = []
        for lang in lst_passe:
            driver = new_driver(lang)
            set_lang_cookie(driver, base_url, lang)
            for index, path in enumerate(lst_path, start=1):
                log(f"   [{lang or '-'} {index}/{len(lst_path)}] {path}")
                lst_page.append(
                    capture(
                        driver,
                        base_url,
                        path,
                        out_dir,
                        side,
                        mobile=mobile,
                        lang=lang,
                    )
                )
            if lang != lst_passe[-1]:
                driver.quit()
                driver = None
        check_links(base_url, lst_page)
        apps, checks = [], {}
        if backoffice:
            if driver is None:
                driver = new_driver()
            apps = crawl_backoffice(
                driver,
                base_url,
                database,
                version,
                out_dir,
                side,
                log,
                checks=checks,
            )
        return {
            "version": version,
            "database": database,
            "languages": lst_lang,
            "pages": lst_page,
            "apps": apps,
            "backoffice_checks": checks,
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
    if not text_lines(avant.get("text")) and text_lines(apres.get("text")):
        # Un texte vide ne se compare pas : 0 % ne dirait rien de plus.
        lst.append(t("Content appears"))
    elif ratio < SAME_RATIO:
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
    pages_de = [(source["version"], {page_key(p): p for p in source["pages"]})]
    pages_de += [
        (h["version"], {page_key(p): p for p in h["pages"]}) for h in hops
    ]
    pages_de.append(
        (target["version"], {page_key(p): p for p in target["pages"]})
    )
    for item in entries:
        cle = (item.get("lang"), item["path"])
        serie, precedente = [], None
        for version, pages in pages_de:
            page = pages.get(cle)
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
            moved_to = tgt.get(strip_lang(new["final"])) or new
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
        if not text_lines(item["old"].get("text")):
            # Une page sans texte ressemble à toute autre page sans texte.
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


def compare_by_lang(source_pages, target_pages, lst_lang=()):
    """`compare_pages` langue par langue. Chaque entrée porte sa langue.

    Une page ne se compare qu'à elle-même dans la même langue : l'anglais
    d'une version contre le français de l'autre ferait de chaque page une
    page modifiée. `lst_lang` donne l'ordre des langues (la langue par
    défaut d'abord) ; une langue présente d'un seul côté se compare quand
    même — ses pages sont alors toutes supprimées, ou toutes ajoutées.
    Des pages sans langue (une base sans site) forment leur propre groupe.
    """
    ordre = list(lst_lang)
    for page in list(source_pages) + list(target_pages):
        if page.get("lang") not in ordre:
            ordre.append(page.get("lang"))
    entries = []
    for lang in ordre:
        lst = compare_pages(
            [p for p in source_pages if p.get("lang") == lang],
            [p for p in target_pages if p.get("lang") == lang],
        )
        for item in lst:
            if lang:
                item["lang"] = lang
        entries.extend(lst)
    entries.sort(
        key=lambda e: (
            STATE_ORDER.index(e["state"]),
            e["path"] or "",
            ordre.index(e.get("lang")),
        )
    )
    return entries


def primary_entries(entries, lang):
    """Les entrées de la langue <lang>, et celles qui n'en portent pas.

    Une redirection ou une page à recréer vaut pour une ADRESSE, pas pour
    chacune de ses langues : seule la langue par défaut les propose.
    """
    return [e for e in entries if not e.get("lang") or e["lang"] == lang]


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
    """Ce qui diffère entre deux versions d'une même page.

    Une source sans texte face à une cible qui en a ne se mesure pas : la
    ressemblance vaut None et `empty_source` le dit. Deux textes vides sont
    identiques (1,0) ; une cible vidée de son texte vaut 0, contenu perdu.
    """
    ratio, retirees, ajoutees = text_diff(old.get("text"), new.get("text"))
    source_vide = not text_lines(old.get("text")) and bool(
        text_lines(new.get("text"))
    )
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
    resultat = {
        "contrast_new": [
            c
            for c in new.get("illegible") or []
            if c.get("text") not in deja_illisibles
        ],
        "placeholders_new": factices,
        "similarity": None if source_vide else round(ratio, 3),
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
    if source_vide:
        resultat["empty_source"] = True
    return resultat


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
    """Vrai quand la page est à revoir. Une ressemblance inconnue (source
    sans texte) compte comme un changement : rien ne prouve le contraire."""
    return bool(
        item["similarity"] is None
        or item["similarity"] < SAME_RATIO
        or visually_changed(item)
        or item.get("placeholders_new")
        or item.get("contrast_new")
        or item["seo"]
        or item["forms_old"] != item["forms_new"]
        or item["broken_links_new"]
        or item["broken_images_new"]
    )


def reached_by_redirect(item):
    """Vrai pour une page déplacée que l'ancienne adresse atteint par une
    redirection, dont la destination répond 2xx avec un texte presque
    identique (REDIRECT_SAME_RATIO) et sans défaut nouveau : texte de
    démonstration, contraste, lien ou image cassés, formulaire changé.
    L'écart visuel n'y entre pas. Fonction de l'entrée seule : elle se
    réévalue sur un report.json déjà écrit."""
    statut = (item.get("new") or {}).get("status") or 0
    ressemblance = item.get("similarity")
    return bool(
        item["state"] == "moved"
        and item.get("via") == "redirect"
        and 200 <= statut < 300
        and ressemblance is not None
        and ressemblance >= REDIRECT_SAME_RATIO
        and not item.get("placeholders_new")
        and not item.get("contrast_new")
        and not item.get("broken_links_new")
        and not item.get("broken_images_new")
        and item.get("forms_old") == item.get("forms_new")
    )


def to_review(item):
    """Vrai quand l'entrée attend un responsable de site : son état est à
    revoir, sauf une page déplacée que `reached_by_redirect` couvre."""
    return item["state"] in STATE_TO_REVIEW and not reached_by_redirect(item)


def similarity_text(item):
    """La ressemblance du texte en phrase, ou pourquoi elle ne se mesure
    pas.

    Vide quand l'entrée n'a pas de ressemblance sans que la source soit
    vide : une destination qui ne répond pas ne se compare pas."""
    if item.get("empty_source"):
        return t("Nothing to compare: the source page has no content.")
    ressemblance = item.get("similarity")
    if ressemblance is None:
        return ""
    return f"{t('Text similarity')} : {round(100 * ressemblance)} %."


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
            # Jusqu'à OpenUpgrade 10.0, merged_modules est une liste de
            # couples (ancien, nouveau) ; dict() lit les deux formes.
            for cle in ("renamed_modules", "merged_modules"):
                for ancien, nouveau in dict(donnees.get(cle) or {}).items():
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
# Les réglages du thème (taille du logo, gabarits d'en-tête et de pied de
# page, polices) : une ligne « 'clé': valeur, » par réglage, la valeur
# recopiée telle quelle, guillemets compris.
USER_VALUES_URL = "/website/static/src/scss/options/user_values.scss"
RE_SCSS_VALUE = re.compile(r"^\s*'([\w-]+)'\s*:\s*(.+?),\s*$", re.M)
# Réglages qui déclenchent un effet de bord dans make_scss_customization
# (remise à zéro de la palette, téléchargement de polices, suppression de
# pièce jointe) : ils ne sont jamais rejoués.
VALUES_SKIPPED = (
    "color-palettes-name",
    "google-local-fonts",
    "delete-font-attachment-id",
)
# Les emplacements où ranger `primary` quand o-color-1 garde alpha, dans
# l'ordre d'essai. o-color-4 n'en est pas : c'est le fond des pages.
FREE_SLOTS = ("o-color-2", "o-color-3", "o-color-5")
# Les zones dont la couleur se règle par un préréglage (nombre o_ccN) ;
# depuis la 15, une couleur libre va dans la clé « <zone>-custom ».
ZONES = ("menu", "footer", "copyright", "header-boxed")
FIRST_CUSTOM_ZONE = 15
# Une classe de couleur alpha dans le contenu : la page dépend alors de la
# couleur alpha, qui doit rester o-color-1 (expression régulière PostgreSQL).
RE_ALPHA_CLASS = r"(bg|text|btn|btn-outline|border)-alpha([^a-z0-9_-]|$)"
# Les gabarits d'en-tête retirés en 17, et le gabarit de 17 qui prend leur
# place : le même choix que fix_website_header_demo.py fait pour la vue
# d'en-tête active, pour que le style suive la vue. Le menu plein écran
# devient le hamburger, les autres le défaut. Les gabarits qui existent
# encore en 17 gardent leur nom.
FIRST_HEADERS_17 = 17
HEADER_TEMPLATES_17 = {
    "centered_logo": "default",
    "contact": "default",
    "image": "default",
    "magazine": "default",
    "slogan": "default",
    "hamburger_full": "hamburger",
    "minimalist": "default",
}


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
    # vraiment — le format `/_custom/` de la 17, ou un fichier qu'une
    # règle ir.asset charge ; les autres fichiers y restent sans servir.
    condition = "url LIKE '/_custom/%/user_color_palette.scss'"
    if custom_only:
        if psql_rows(
            database,
            "SELECT 1 AS un WHERE to_regclass('ir_asset') IS NOT NULL",
        ):
            condition += (
                " OR (url ~ '/user_color_palette[.]custom[.].*scss$'"
                " AND url IN (SELECT path FROM ir_asset WHERE active))"
            )
    else:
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


def read_user_values(database, settings):
    """{clé: valeur brute} des réglages du thème personnalisés du site.

    Le fichier `user_values` de chaque format d'URL, du plus ancien au plus
    récent : la dernière valeur lue l'emporte. Les valeurs « null » — un
    réglage remis à son défaut — ne sont pas rendues.
    """
    valeurs = {}
    for row in psql_rows(
        database,
        "SELECT url, store_fname, encode(db_datas, 'base64') AS db_datas"
        " FROM ir_attachment WHERE url ~ '/user_values[.]custom[.].*scss$'"
        " OR url LIKE '/_custom/%/user_values.scss' ORDER BY id",
    ):
        for nom, valeur in RE_SCSS_VALUE.findall(
            attachment_text(database, row, settings)
        ):
            if valeur.strip() == "null":
                valeurs.pop(nom, None)
            else:
                valeurs[nom] = valeur.strip()
    return valeurs


def uses_alpha_classes(database):
    """Vrai si un contenu du site porte une classe de couleur alpha.

    Lit les vues écrites en base (pages, copies propres au site) et non les
    vues chargées d'un fichier de module : la bibliothèque de blocs d'Odoo
    en porte, sans qu'aucune page ne les affiche.
    """
    return bool(
        psql_rows(
            database,
            "SELECT id FROM ir_ui_view WHERE (arch_fs IS NULL OR"
            " website_id IS NOT NULL) AND arch_db::text ~"
            f" {sql_literal(RE_ALPHA_CLASS)} LIMIT 1",
        )
    )


def major(version):
    """Le numéro majeur d'une version « 15.0 », ou None."""
    try:
        return int(str(version).split(".")[0])
    except (TypeError, ValueError):
        return None


def zone_colour(plan, zone, couleur, target_version):
    """Ranger la couleur <couleur> de l'en-tête, du pied… dans <plan>.

    Une couleur égale à une couleur du plan prend le préréglage o_ccN dont
    elle est le fond ; une autre est une couleur libre, rangée dans
    « <zone>-custom » depuis la 15 — la 14 la lit dans « <zone> » même.
    """
    for nom, valeur in plan.items():
        if nom in BACKGROUND_PRESET and str(valeur).lower() == couleur.lower():
            plan[zone] = str(BACKGROUND_PRESET[nom])
            return
    cible = major(target_version)
    if cible is not None and cible < FIRST_CUSTOM_ZONE:
        plan[zone] = couleur
    else:
        plan[f"{zone}-custom"] = couleur


def theme_plan(source_palette, alpha_used=False, target_version=None):
    """{clé: valeur} à écrire dans la palette de la cible.

    Une palette numérotée (source 14 et plus) passe telle quelle : chaque
    o-color-N, et chaque zone. Une palette 12-13 nomme ses couleurs alpha
    à epsilon, plus `primary` (boutons et liens) : depuis la 14, boutons et
    liens prennent o-color-1. `primary` y va donc, sauf quand une page
    porte une classe alpha — o-color-1 garde alors alpha, que la conversion
    des classes y a envoyée, et `primary` prend un emplacement libre. Sans
    réglage de pied de page, le pied 12-13 suivait le fond des pages :
    `'footer': 1` le garde clair, là où la 14 le passerait au foncé.
    """
    couleurs = {
        cle: valeur
        for cle, valeur in source_palette.items()
        if str(valeur).startswith("#")
    }
    plan = {}
    if any(cle.startswith("o-color-") for cle in couleurs):
        for cle, valeur in source_palette.items():
            if cle.startswith("o-color-"):
                plan[cle] = valeur
        for cle, valeur in source_palette.items():
            if cle in ZONES and str(valeur).startswith("#"):
                zone_colour(plan, cle, valeur, target_version)
            elif cle in ZONES or (
                cle.endswith("-custom") and cle[: -len("-custom")] in ZONES
            ):
                plan[cle] = valeur
        return plan
    for ancien, nouveau in THEME_COLORS.items():
        if ancien in couleurs:
            plan[nouveau] = couleurs[ancien]
    if "secondary" in couleurs and "o-color-2" not in plan:
        plan["o-color-2"] = couleurs["secondary"]
    primary = couleurs.get("primary")
    if primary and primary.lower() != plan.get("o-color-1", "").lower():
        if not alpha_used or "o-color-1" not in plan:
            plan["o-color-1"] = primary
        else:
            libre = next((s for s in FREE_SLOTS if s not in plan), None)
            if libre:
                plan[libre] = primary
    for zone in ZONES:
        couleur = source_palette.get(zone, "")
        if str(couleur).startswith("#"):
            zone_colour(plan, zone, couleur, target_version)
        elif str(couleur).isdigit():
            plan[zone] = couleur
    if plan and "footer" not in plan and "footer-custom" not in plan:
        plan["footer"] = "1"
    return plan


def values_plan(user_values, target_version=None):
    """{clé: valeur} des réglages du thème à écrire dans la cible.

    Chaque réglage passe tel quel, sauf ceux de VALUES_SKIPPED. Depuis la
    17, un gabarit d'en-tête retiré prend son plus proche équivalent
    (HEADER_TEMPLATES_17) : le nom retiré ne correspond plus à aucun style.
    """
    plan = {}
    cible = major(target_version)
    for cle, valeur in user_values.items():
        if cle in VALUES_SKIPPED or valeur == "null":
            continue
        if cle == "header-template" and (
            cible is None or cible >= FIRST_HEADERS_17
        ):
            nom = valeur.strip("'\"")
            valeur = f"'{HEADER_TEMPLATES_17.get(nom, nom)}'"
        plan[cle] = valeur
    return plan


def header_template_17(nom):
    """Le gabarit d'en-tête de 17 qui remplace <nom> (sans préfixe)."""
    return HEADER_TEMPLATES_17.get(nom, nom)


def source_theme(source, settings, source_version, target_version):
    """La palette et les réglages de <source>, et ce qu'en reçoit la cible.

    Rend {"source", "values", "alpha_used", "plan", "values_plan"}. Les
    réglages ne sont repris que d'une source 14 et plus : avant, leurs
    clés ne désignent pas les mêmes gabarits.
    """
    palette = read_palette(source, settings)
    alpha = bool(palette.get("alpha")) and uses_alpha_classes(source)
    valeurs = {}
    if (major(source_version) or 0) >= 14:
        valeurs = read_user_values(source, settings)
    return {
        "source": palette,
        "values": valeurs,
        "alpha_used": alpha,
        "plan": theme_plan(palette, alpha, target_version),
        "values_plan": values_plan(valeurs, target_version),
    }


# Le paramètre où le correctif de palier 14 → 15 dépose les vues
# `web_editor.scss_*` et `js_*` de la 14, avant que la 15 ne les supprime :
# [{"path": URL de la copie, "target": URL d'origine, "website_id": id}].
VIEW_ASSETS_KEY = "erplibre.migration.view_assets"
# Les fichiers d'options du thème : des tables « 'clé': valeur » que
# l'éditeur fusionne, seules copies reprises actives d'une version à l'autre.
THEME_OPTIONS_PREFIX = "/website/static/src/scss/options/"

THEME_SCRIPT = """
import base64
import inspect
import json

data = json.loads(%(data)r)
FRONTEND = "web.assets_frontend"
resultat = {
    "palette": False,
    "values": False,
    "views": [],
    "stale": [],
    "assets": [],
    "loaded": {},
    "skipped": "",
}


def contenu(url, website_id=None):
    # Les octets de la pièce jointe servie à <url>, ou None. Chaque site
    # range sa copie à la même URL : celle du site <website_id> passe
    # avant la copie commune (website_id vide), jamais celle d'un autre.
    Piece = env["ir.attachment"].sudo()
    domaine = [("url", "=", url)]
    if "website_id" in Piece._fields:
        domaine.append(("website_id", "in", [website_id or False, False]))
    piece = Piece.search(domaine, order="website_id, id desc", limit=1)
    if not piece or not piece.datas:
        return None
    return base64.b64decode(piece.datas)


def est_carte(cible):
    # Les fichiers d'options du thème (palette, réglages) sont des tables
    # que make_scss_customization fusionne : leur copie passe d'une version
    # à l'autre. Toute autre copie est un fichier entier de l'ancienne
    # version, qui remplacerait celui de la nouvelle.
    return cible.startswith(data["maps_prefix"])


def url_perso(Assets, url):
    # L'URL où l'éditeur de cette version range sa copie de <url> :
    # `/_custom/<bundle>/…` depuis la 17, `.custom.<bundle>.scss` avant ;
    # jusqu'à la 15, les variables du site vont dans web.assets_common.
    if hasattr(Assets, "_make_custom_asset_url"):
        return Assets._make_custom_asset_url(url, FRONTEND)
    return Assets.make_custom_asset_file_url(url, "web.assets_common")


def bundle_lie(IrAsset, cible, regles, site):
    # (bundle qui déclare <cible>, <cible> déclarée ?), les règles
    # « replace » de <regles> éteintes le temps de la recherche : remplacée,
    # la cible n'est plus dans la liste. Une cible absente du bundle fait
    # échouer la construction du bundle tant qu'une règle la remplace.
    actives = regles.filtered("active")
    actives.write({"active": False})
    try:
        presente = cible.lstrip("/") in declares(site)
        return IrAsset._get_related_bundle(cible, FRONTEND), presente
    finally:
        actives.write({"active": True})


def creer_regle(IrAsset, chemin, cible, website_id, actif=True):
    # La règle que l'éditeur de la 15 crée quand il copie un fichier :
    # <chemin> remplace <cible> dans le bundle qui déclare <cible>.
    valeurs = {
        "name": "%%s: replace %%s" %% (FRONTEND, chemin.rsplit("/", 1)[-1]),
        "path": chemin,
        "target": cible,
        "directive": "replace",
        "bundle": IrAsset._get_related_bundle(cible, FRONTEND),
        "active": actif,
    }
    if "website_id" in IrAsset._fields and website_id:
        valeurs["website_id"] = website_id
    with env.cr.savepoint():
        return IrAsset.create(valeurs)


def regles_du_chemin(IrAsset, chemin, website_id):
    # Les règles « replace » de <chemin> pour ce site : deux sites
    # partagent l'URL de leur copie et ne se distinguent que par website_id.
    domaine = [("path", "=", chemin), ("directive", "=", "replace")]
    if "website_id" in IrAsset._fields:
        domaine.append(("website_id", "=", website_id or False))
    return IrAsset.search(domaine)


def reprendre_vues(IrAsset, sites):
    # Chaque vue de copie de la 14 devient une règle « replace » sur la
    # même pièce jointe : sans elle, plus rien ne charge la copie. Une
    # copie d'options du thème est chargée ; toute autre reçoit une règle
    # éteinte, à relire avant de l'activer, et rien si sa cible a quitté le
    # bundle. Le dépôt ne garde que les entrées en erreur, à reprendre au
    # passage suivant.
    Param = env["ir.config_parameter"].sudo()
    brut = Param.get_param(data["stash_key"])
    if not brut:
        return
    defaut = sites[:1]
    declares_par_site = {}
    a_reprendre = []
    for entree in json.loads(brut):
        chemin, cible = entree["path"], entree["target"]
        wid = entree.get("website_id") or False
        site = sites.filtered(lambda s: s.id == wid) or defaut
        if contenu(chemin, wid) is None:
            resultat["assets"].append([chemin, "missing"])
            continue
        if regles_du_chemin(IrAsset, chemin, wid):
            resultat["assets"].append([chemin, "exists"])
            continue
        carte = est_carte(cible)
        try:
            if not carte:
                if site.id not in declares_par_site:
                    declares_par_site[site.id] = declares(site)
                if cible.lstrip("/") not in declares_par_site[site.id]:
                    resultat["assets"].append(
                        [chemin, "not carried: %%s left the bundle" %% cible]
                    )
                    continue
            creer_regle(IrAsset, chemin, cible, wid, actif=carte)
            etat = "created" if carte else "created inactive, to review"
            resultat["assets"].append([chemin, etat])
        except Exception as exc:
            resultat["assets"].append([chemin, "error: " + str(exc)[:200]])
            a_reprendre.append(entree)
    Param.set_param(
        data["stash_key"], json.dumps(a_reprendre) if a_reprendre else False
    )


def retirer_pieces(regles):
    # Les pièces jointes de <regles>, chacune pour le site de sa règle :
    # l'URL seule désignerait aussi la copie d'un autre site.
    Piece = env["ir.attachment"].sudo()
    par_site = "website_id" in Piece._fields
    for regle in regles:
        domaine = [("url", "=", regle.path)]
        if par_site:
            wid = "website_id" in regle._fields and regle.website_id.id
            domaine.append(("website_id", "=", wid or False))
        Piece.search(domaine).unlink()


def normaliser(Assets, IrAsset, site, communes=False):
    # Une copie écrite par une version antérieure garde le format d'URL de
    # cette version : sa règle survit à la montée et, à côté de celle que
    # l'éditeur crée à la retouche suivante, fait chercher la cible dans le
    # mauvais bundle — toutes les pages répondent 500. Chaque règle active
    # qui n'a pas l'URL et le bundle de cette version part avec sa pièce
    # jointe ; son contenu passe, par save_asset, à l'URL de cette version.
    # Une règle éteinte attend une relecture et reste telle quelle. Une
    # cible qui a quitté le bundle voit ses règles éteintes, pièces gardées.
    # <communes> ajoute les règles sans site, traitées une seule fois.
    sites_ids = [site.id, False] if communes else [site.id]
    regles = IrAsset.search(
        [
            ("directive", "=", "replace"),
            ("active", "=", True),
            ("website_id", "in", sites_ids),
            "|",
            ("path", "=like", "/_custom/%%"),
            ("path", "like", ".custom."),
        ]
    )
    Site = Assets.with_context(website_id=site.id)
    groupes = {}
    for regle in regles.filtered("target"):
        groupes.setdefault(regle.target, regle.browse())
        groupes[regle.target] |= regle
    for cible, groupe in sorted(groupes.items()):
        try:
            attendu, presente = bundle_lie(IrAsset, cible, groupe, site)
        except Exception as exc:
            resultat["assets"].append([cible, "error: " + str(exc)[:200]])
            continue
        if not presente:
            groupe.write({"active": False})
            resultat["assets"].append(
                [cible, "deactivated: the target left the bundle"]
            )
            continue
        url_custom = url_perso(Site, cible)
        bonnes = groupe.filtered(
            lambda r: r.path == url_custom and r.bundle == attendu
        )
        perimees = groupe - bonnes
        if not perimees:
            continue
        reprise = None
        if not bonnes:
            for regle in perimees.sorted("id", reverse=True):
                reprise = contenu(regle.path, site.id)
                if reprise is not None:
                    break
        resultat["stale"].extend(perimees.mapped("path"))
        retirer_pieces(perimees)
        perimees.unlink()
        if reprise is not None:
            genre = "js" if cible.endswith(".js") else "scss"
            Site.save_asset(
                cible, FRONTEND, reprise.decode("utf-8", "replace"), genre
            )
            resultat["assets"].append([cible, "moved"])


def declares(site):
    # Les fichiers que le bundle du site déclare vraiment, règles
    # appliquées : la signature change en 17 (assets_params).
    IrAsset = env["ir.asset"].with_context(website_id=site.id)
    if "assets_params" in inspect.signature(IrAsset._get_asset_paths).parameters:
        chemins = IrAsset._get_asset_paths(FRONTEND, {"website_id": site.id})
    else:
        chemins = IrAsset._get_asset_paths(FRONTEND, css=True, js=True)
    return {c[0].lstrip("/") for c in chemins}


def verifier(Assets, site, ecrits):
    # Pour chaque fichier écrit : la copie que la version charge contient-
    # elle chaque réglage ? En 14 une vue la charge, depuis la 15 une règle
    # ir.asset, que le bundle du site doit déclarer.
    liste = None
    for url, plan in ecrits:
        if "ir.asset" in env:
            regles = (
                env["ir.asset"]
                .sudo()
                .search(
                    [
                        ("target", "=", url),
                        ("directive", "=", "replace"),
                        ("website_id", "in", [site.id, False]),
                    ],
                    order="website_id, id desc",
                )
            )
            chemin = regles[:1].path or ""
            if liste is None:
                liste = declares(site)
            charge = bool(chemin) and chemin.lstrip("/") in liste
        else:
            chemin = url_perso(Assets, url)
            charge = bool(Assets._get_custom_view(chemin).filtered("active"))
        texte = (contenu(chemin, site.id) or b"").decode("utf-8", "replace")
        manque = [
            cle for cle, valeur in plan.items()
            if "'%%s': %%s," %% (cle, valeur) not in texte
        ]
        resultat["loaded"][url] = {
            "path": chemin,
            "declared": charge,
            "missing": manque,
            "ok": charge and not manque,
        }


def principal():
    # La palette et les réglages de la source vont au premier site ; les
    # copies déjà en place sont reprises et déplacées pour chaque site.
    sites = env["website"].search([])
    site = sites[:1]
    # web_editor.assets jusqu'à la 18, website.assets depuis la 19.
    modele = "website.assets" if "website.assets" in env else "web_editor.assets"
    Assets = env[modele].with_context(website_id=site.id)
    IrAsset = None
    if "ir.asset" in env:
        IrAsset = env["ir.asset"].sudo().with_context(active_test=False)
        reprendre_vues(IrAsset, sites)
        if hasattr(Assets, "_make_custom_asset_url"):
            for autre in sites:
                normaliser(Assets, IrAsset, autre, communes=autre == site)
    ecrits = []
    # Les réglages d'abord : la palette passe ensuite, sur ce qu'ils posent.
    for url, plan, cle in (
        (data["values_url"], data["values"], "values"),
        (data["url"], data["plan"], "palette"),
    ):
        if not plan:
            continue
        Assets.make_scss_customization(url, plan)
        resultat[cle] = True
        ecrits.append((url, plan))
        # La 15 range sa copie à l'URL de la 14 : si la pièce jointe y est
        # déjà, elle la réécrit sans créer la règle qui la charge.
        chemin = url_perso(Assets, url)
        if (
            IrAsset is not None
            and not hasattr(Assets, "_make_custom_asset_url")
            and contenu(chemin, site.id) is not None
            and not regles_du_chemin(IrAsset, chemin, site.id)
        ):
            creer_regle(IrAsset, chemin, url, site.id)
            resultat["assets"].append([chemin, "created"])
    Vue = env["ir.ui.view"].with_context(active_test=False, website_id=site.id)
    headers = Vue.search([("key", "like", "website.header_%%")])
    for vue in headers if data["placeholders"] else []:
        texte = str(vue.arch_db or "")
        if vue.active and any(f in texte for f in data["placeholders"]):
            vue.write({"active": False})
            resultat["views"].append(vue.key)
    env.cr.commit()
    verifier(Assets, site, ecrits)


if "website" in env:
    principal()
else:
    resultat["skipped"] = "website"
print("ERPLIBRE_THEME " + json.dumps(resultat))
"""


def apply_theme(database, version, plan, settings, headers=False, values=None):
    """Écrire <plan> dans la palette de <database>, par l'Odoo <version>.

    `values` : les réglages du thème (values_plan), écrits avant la
    palette. `headers` éteint aussi, pour le site, les options d'en-tête
    qui n'affichent qu'un contenu de démonstration. Avant d'écrire, les
    copies de la 14 déposées par le correctif de palier 14 → 15 reçoivent
    leur règle ir.asset, et une copie à l'URL d'une version antérieure
    passe à celle de la version. Rend {"palette", "values": bool, "views",
    "stale", "assets", "loaded": {url: {"ok", "declared", "missing",
    "path"}}}, ou None si le shell échoue — son erreur affichée.
    """
    script = THEME_SCRIPT % {
        "data": json.dumps(
            {
                "plan": plan,
                "url": PALETTE_URL,
                "values": values or {},
                "values_url": USER_VALUES_URL,
                "stash_key": VIEW_ASSETS_KEY,
                "maps_prefix": THEME_OPTIONS_PREFIX,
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


def theme_pending(database):
    """Vrai s'il reste des copies de fichiers à raccrocher dans <database>.

    Le dépôt du correctif 14 → 15, ou une règle « replace » sur une copie
    de l'éditeur, qu'une version postérieure peut devoir déplacer.
    """
    return bool(
        psql_rows(
            database,
            "SELECT key FROM ir_config_parameter WHERE key = "
            f"{sql_literal(VIEW_ASSETS_KEY)}",
        )
    ) or bool(
        psql_rows(
            database,
            "SELECT id FROM ir_asset WHERE directive = 'replace' AND active"
            " AND (path LIKE '/_custom/%' OR path LIKE '%.custom.%') LIMIT 1",
        )
    )


def report_theme_result(database, resultat):
    """Afficher le résultat de apply_theme ; rend 0 si tout est chargé.

    « Palette écrite » n'est affiché que si le bundle du site déclare la
    copie et qu'elle porte chaque réglage ; sinon l'URL et ce qui manque.
    """
    code = 0
    for chemin, etat in resultat.get("assets", []):
        print(f"   ir.asset {etat}: {chemin}")
    for chemin in resultat.get("stale", []):
        print(f"   {t('Stale copy removed:')} {chemin}")
    for url, etat in (resultat.get("loaded") or {}).items():
        if url == PALETTE_URL:
            quoi = t("Palette written and loaded by the site bundle:")
        else:
            quoi = t("Theme settings written and loaded by the site bundle:")
        if etat.get("ok"):
            print(f"✅ -> {quoi} '{database}'.")
            continue
        code = 2
        if not etat.get("declared"):
            print(
                f"❌ -> {t('Written, but the site bundle does not load it:')}"
                f" {etat.get('path') or url}"
            )
        if etat.get("missing"):
            print(
                f"❌ -> {t('Settings missing from the loaded file:')}"
                f" {', '.join(etat['missing'])}"
            )
    return code


def restore_theme(report_path, apply=False, config_path=None):
    """Reporter dans la cible la palette de la source, et retirer de son
    en-tête les options qui n'affichent qu'un contenu de démonstration."""
    with open(report_path, encoding="utf-8") as fichier:
        rapport = json.load(fichier)
    settings = read_settings(config_path or "./config.conf")
    source = rapport["source"]
    cible = rapport["target"]
    theme = source_theme(
        source["database"], settings, source.get("version"), cible["version"]
    )
    for cle, valeur in {**theme["values_plan"], **theme["plan"]}.items():
        print(f"   {cle}: {valeur}")
    if not apply:
        print(
            f"ℹ {t('Dry-run. Add --apply to write the palette and clean the')}"
            f" {t('header of')} '{cible['database']}'."
        )
        return 1
    resultat = apply_theme(
        cible["database"],
        cible["version"],
        theme["plan"],
        settings,
        headers=True,
        values=theme["values_plan"],
    )
    if resultat is None:
        return 2
    code = report_theme_result(cible["database"], resultat)
    for cle in resultat["views"]:
        print(f"✅ -> {t('Header option turned off for the site:')} {cle}")
    return code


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
    return netns.wrap_argv(argv)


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
# La photographie de la source
# --------------------------------------------------------------------------


def database_oid(database):
    """L'oid de <database> dans PostgreSQL, ou None.

    Une base supprimée puis restaurée sous le même nom en reçoit un
    nouveau : c'est ce qui distingue une photographie de la base qu'on a
    encore de celle d'une tentative précédente.
    """
    rows = smoke.run_psql(
        database,
        "SELECT oid FROM pg_database WHERE datname = current_database()",
    )
    return rows[0][0] if rows and rows[0] and rows[0][0] else None


def snapshot_source(config, log=print):
    """Parcourir la source et ranger le résultat dans le dossier du rapport.

    Lancée avant que la migration ne retire le thème et les modules, elle
    garde la référence que `build` relit (`load_snapshot`) : un rapport
    fait après coup comparerait sinon la cible à une source déjà privée de
    son thème. Rend le chemin du fichier écrit.
    """
    settings = read_settings(config.config)
    database = config.snapshot_source
    version = database_version(database)
    if not version:
        raise RuntimeError(
            f"{t('Cannot read the Odoo version of')} '{database}'"
        )
    out_dir = config.output or default_output(database)
    os.makedirs(out_dir, exist_ok=True)
    side = crawl_source(config, database, version, settings, out_dir, log)
    chemin = os.path.join(out_dir, SNAPSHOT_FILE)
    with open(chemin, "w", encoding="utf-8") as fichier:
        json.dump(
            {
                "database": database,
                "oid": database_oid(database),
                "taken": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
                "side": side,
            },
            fichier,
            ensure_ascii=False,
            indent=1,
        )
    return chemin


def crawl_source(config, database, version, settings, out_dir, log):
    """Le parcours de la source, le même pour la photographie et pour un
    rapport qui n'en a pas."""
    return crawl(
        "source",
        version,
        database,
        smoke.free_port(PORT_SOURCE),
        settings,
        out_dir,
        not config.no_mobile,
        log,
        backoffice=not config.no_backoffice,
        languages=languages_option(config),
    )


def load_snapshot(out_dir, database):
    """(côté source, date) de la photographie de <database>, ou (None, None).

    Refusée quand elle vient d'une autre base, ou de la même base
    supprimée et recréée depuis (son oid a changé).
    """
    chemin = os.path.join(out_dir, SNAPSHOT_FILE)
    try:
        with open(chemin, encoding="utf-8") as fichier:
            data = json.load(fichier)
    except (OSError, ValueError):
        return None, None
    if data.get("database") != database or not data.get("side"):
        return None, None
    if data.get("oid") and data["oid"] != database_oid(database):
        return None, None
    return data["side"], data.get("taken")


def languages_option(config):
    """La liste de --languages, ou None : toutes les langues des sites."""
    brut = getattr(config, "languages", None) or ""
    lst = [lang.strip() for lang in brut.split(",") if lang.strip()]
    return lst or None


# --------------------------------------------------------------------------
# L'état de la migration : modules réinstallés, décisions, réponses
# --------------------------------------------------------------------------

PROGRESSION_FILE = os.path.join(
    "private", "migration", "odoo_database_migration_log.json"
)
ANSWERS_FILE = os.path.join("private", "migration", "answers.jsonl")
HEADER_DEMO_FILE = os.path.join(
    "private", "migration", "website_header_demo_{database}.json"
)
MAX_ANSWERS = 400


def read_json(path):
    """Le contenu d'un fichier JSON, ou {} s'il manque ou ne se lit pas."""
    try:
        with open(path, encoding="utf-8") as fichier:
            data = json.load(fichier)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def read_answers(path):
    """Les lignes du journal des réponses, dans l'ordre. [] sans journal.

    Une ligne illisible (écriture interrompue) est sautée, pas fatale.
    """
    lst = []
    try:
        with open(path, encoding="utf-8") as fichier:
            for ligne in fichier:
                try:
                    data = json.loads(ligne)
                except ValueError:
                    continue
                if isinstance(data, dict):
                    lst.append(data)
    except OSError:
        return []
    return lst[-MAX_ANSWERS:]


def checkouts(racine="."):
    """Le checkout courant, puis les checkouts de travail du principal."""
    lst = [os.path.abspath(racine)]
    try:
        from script.git import worktree_checkout

        for item in worktree_checkout.list_worktrees(racine):
            chemin = os.path.abspath(item["path"])
            if chemin not in lst:
                lst.append(chemin)
    except Exception:
        pass
    return lst


def migration_state(source_database, racine=".", checkout=None):
    """(progression, réponses, chemin de la progression) de la migration
    dont <source_database> est la base de départ.

    La migration a pu tourner dans un checkout de travail : chaque
    checkout est essayé, et seule une progression dont la base est
    <source_database> est retenue. À défaut, la dernière progression
    archivée de cette base, avec son journal de réponses. ({}, [], None)
    quand rien ne correspond.
    """
    lst_dossier = (
        [os.path.abspath(checkout)] if checkout else checkouts(racine)
    )
    for dossier in lst_dossier:
        chemin = os.path.join(dossier, PROGRESSION_FILE)
        progression = read_json(chemin)
        if progression.get("config_database_name") == source_database:
            return (
                progression,
                read_answers(os.path.join(dossier, ANSWERS_FILE)),
                chemin,
            )
    for dossier in lst_dossier:
        motif = os.path.join(
            dossier,
            "private",
            "odoo",
            "migration",
            source_database,
            "migration_log",
            "*.json",
        )
        lst = sorted(glob.glob(motif), key=os.path.getmtime)
        if lst:
            chemin = lst[-1]
            return (
                read_json(chemin),
                read_answers(os.path.splitext(chemin)[0] + ".answers.jsonl"),
                chemin,
            )
    return {}, [], None


def step_log_dir(source_database, progression_path):
    """Le répertoire des journaux d'étapes du checkout dont vient
    <progression_path>, celui que `migration_state` a retenu.

    Une progression courante, <checkout>/PROGRESSION_FILE, donne
    <checkout>/private/odoo/migration/<base>/step_log ; une progression
    archivée, <...>/<base>/migration_log/<fichier>.json, le step_log voisin.
    None sans progression : aucun autre checkout n'est deviné.
    """
    if not progression_path:
        return None
    chemin = os.path.abspath(progression_path)
    suffixe = os.sep + PROGRESSION_FILE
    if chemin.endswith(suffixe):
        return os.path.join(
            chemin[: -len(suffixe)],
            "private",
            "odoo",
            "migration",
            source_database,
            "step_log",
        )
    return os.path.join(os.path.dirname(os.path.dirname(chemin)), "step_log")


def reinstalled_rows(progression, target_modules=()):
    """Les modules retirés faute de code en chemin, une ligne chacun.

    Lus de `modules_reinstalled` et `module_renamed` de la progression :
    {module, removed_at, reason, reinstalled_at, status, detail, replaces,
    installed}. `installed` dit si la cible le porte au moment du rapport.
    """
    remplace = {
        nouveau: ancien
        for ancien, nouveau in (
            progression.get("module_renamed") or {}
        ).items()
    }
    installes = set(target_modules)
    lst = []
    for module, info in sorted(
        (progression.get("modules_reinstalled") or {}).items()
    ):
        info = info if isinstance(info, dict) else {}
        lst.append(
            {
                "module": module,
                "removed_at": info.get("removed_at") or "",
                "reason": info.get("reason") or "",
                "reinstalled_at": info.get("reinstalled_at") or "",
                "status": info.get("status") or "",
                "detail": info.get("detail") or "",
                "replaces": remplace.get(module, ""),
                "installed": module in installes,
            }
        )
    return lst


def list_reasons(path):
    """{module: raison} d'une liste de modules à désinstaller. {} sans elle."""
    dct = {}
    try:
        with open(path, encoding="utf-8") as fichier:
            for ligne in fichier:
                contenu, _diese, raison = ligne.partition("#")
                for jeton in contenu.replace(",", " ").split():
                    if not jeton.startswith("if_installed="):
                        dct.setdefault(jeton, raison.strip())
    except OSError:
        return {}
    return dct


def uninstall_reasons(database, majeure, racine="."):
    """{module: raison} des listes à retirer avant <majeure> → <majeure+1>.

    La liste propre à la base d'abord, puis celle du dépôt : le même ordre
    que la migration.
    """
    nom = (
        f"uninstall_module_list_odoo{majeure * 10}"
        f"_to_odoo{(majeure + 1) * 10}.txt"
    )
    dct = {}
    for chemin in (
        os.path.join(racine, "private", "odoo", "migration", database, nom),
        os.path.join(racine, "script", "odoo", "migration", nom),
    ):
        for module, raison in list_reasons(chemin).items():
            dct.setdefault(module, raison)
    return dct


def removed_reason(module, avant, apres, contexte):
    """Pourquoi <module> manque à la version <apres>, d'une phrase.

    `contexte` : {"lists": {majeure: {module: raison}}, "reinstalled":
    {module: info}, "missing": set, "successors": {module: successeur},
    "modules_after": set}. Le premier motif connu l'emporte.
    """
    majeure = int(str(avant).split(".")[0])
    raison = (contexte["lists"].get(majeure) or {}).get(module)
    if raison is not None:
        return (
            f"{t('uninstall list')}: {raison}"
            if raison
            else t("uninstall list")
        )
    info = contexte["reinstalled"].get(module)
    if isinstance(info, dict) and info.get("reason"):
        return info["reason"]
    if module in contexte["missing"]:
        return t("no code in this version")
    suite = contexte["successors"].get(module)
    if suite and suite in contexte["modules_after"]:
        return f"{t('renamed or merged into')} {suite}"
    return t("removed by the migration")


def uninstalled_per_step(chain, progression, database, racine="."):
    """Les modules qui disparaissent d'une étape à la suivante, motivés.

    `chain` : [(libellé, version, [modules], base)] dans l'ordre de la
    migration — la source photographiée, la source, chaque palier, la
    cible. Rend [{"step": libellé, "version", "module", "reason"}].
    """
    missing = set(progression.get("lst_module_missing") or []) | set(
        progression.get("state_4_lst_module_missing") or []
    )
    lst = []
    for precedente, suivante in zip(chain, chain[1:]):
        _l, v_avant, avant = precedente[:3]
        libelle, v_apres, apres = suivante[:3]
        if not avant or not apres:
            continue
        majeure = int(str(v_avant).split(".")[0])
        contexte = {
            "lists": {majeure: uninstall_reasons(database, majeure, racine)},
            "reinstalled": progression.get("modules_reinstalled") or {},
            "missing": missing,
            "successors": (
                successors(v_avant, v_apres, racine)
                if v_avant != v_apres
                else {}
            ),
            "modules_after": set(apres),
        }
        for module in sorted(set(avant) - set(apres)):
            lst.append(
                {
                    "step": libelle,
                    "version": v_apres,
                    "module": module,
                    "reason": removed_reason(
                        module, v_avant, v_apres, contexte
                    ),
                }
            )
    return lst


def code_at_target(modules, version, racine="."):
    """Ceux des <modules> dont le code existe pour l'Odoo <version>."""
    try:
        _python, _exe, lst_path = odoo_layout(version, racine)
    except RuntimeError:
        return []
    lst = []
    for module in modules:
        for dossier in lst_path:
            if any(
                os.path.isfile(os.path.join(dossier, module, nom))
                for nom in ("__manifest__.py", "__openerp__.py")
            ):
                lst.append(module)
                break
    return lst


def cow_resets(databases, racine="."):
    """Les copies de site réinitialisées, d'après leurs sauvegardes.

    `reset_stale_cow_views.py` écrit une sauvegarde par copie avant de la
    réécrire, sous private/odoo/migration/<base>/cow_reset/ : chacune dit
    la clé, l'heure, et les retouches que la réinitialisation a retirées.
    """
    lst = []
    for database in databases:
        motif = os.path.join(
            racine,
            "private",
            "odoo",
            "migration",
            database,
            "cow_reset",
            "*.json",
        )
        for chemin in sorted(glob.glob(motif)):
            data = read_json(chemin)
            lst.append(
                {
                    "database": database,
                    "key": data.get("key") or os.path.basename(chemin),
                    "saved_at": data.get("saved_at") or "",
                    "removed_edits": len(data.get("removed_edits") or []),
                    "file": os.path.abspath(chemin),
                }
            )
    return lst


def header_demo_warning(alerte):
    """Une ligne lisible pour un avertissement de fix_website_header_demo.

    L'outil écrit {site, warning, key} ; tout autre forme passe en texte.
    """
    if not isinstance(alerte, dict):
        return str(alerte)
    return (
        f"{t('Website')} {alerte.get('site', '')} : "
        f"{alerte.get('warning', '')} {alerte.get('key', '')}"
    ).strip()


def header_demo_leftover(reste):
    """Une ligne pour un contenu de démonstration encore affiché."""
    ou = reste.get("url") or reste.get("key") or reste.get("view") or ""
    return (
        f"{t('Demo content still shown')} ({t('website')}"
        f" {reste.get('site', '')}, {ou}) : "
        f"{', '.join(str(f) for f in reste.get('found') or [])}"
    )


def header_demo_actions(database, racine="."):
    """Ce que la réparation de l'en-tête a fait dans <database>, à plat.

    Lu du JSON de `fix_website_header_demo.py` : ([{database, site, action,
    key, reason}], [lignes d'avertissement et de démo restante]), ou None
    sans fichier.
    """
    chemin = os.path.join(racine, HEADER_DEMO_FILE.format(database=database))
    if not os.path.exists(chemin):
        return None
    data = read_json(chemin)
    actions = []
    for site in data.get("sites") or []:
        for action in site.get("actions") or []:
            actions.append(
                {
                    "database": database,
                    "site": site.get("name") or site.get("site") or "",
                    "action": action.get("action") or "",
                    "key": action.get("key") or "",
                    "reason": action.get("reason") or "",
                }
            )
    lignes = [header_demo_warning(w) for w in data.get("warnings") or []]
    lignes += [
        header_demo_leftover(r)
        for r in data.get("placeholders") or []
        if isinstance(r, dict)
    ]
    return actions, lignes


def header_demo_chain(lst_database, racine="."):
    """Les actions de la réparation de l'en-tête sur chaque base du chemin.

    L'outil tourne à chaque palier depuis la 17 et écrit un fichier par
    base : le travail se fait au premier palier, les suivants n'ont plus
    rien à faire. Les actions de chaque base s'additionnent ; les
    avertissements sont ceux de la dernière base qui a un fichier, l'état
    qui reste à la fin.
    """
    actions, avertissements = [], []
    for base in lst_database:
        lu = header_demo_actions(base, racine)
        if lu is None:
            continue
        actions += lu[0]
        avertissements = lu[1]
    return actions, avertissements


def failed_events(progression):
    """Les outils et commandes qui ont échoué pendant la migration."""
    return [
        {
            "at": (e.get("at") or "")[:19],
            "step": e.get("step") or "",
            "name": e.get("name") or "",
            "status": e.get("status"),
        }
        for e in progression.get("lst_event") or []
        if isinstance(e, dict) and e.get("status") not in (0, None)
    ]


def foreign_key_rows(progression):
    """Les clés étrangères réparées, une ligne par clé et par base.

    `foreign_keys_repaired` est écrit par le pilote juste après la
    restauration puis avant chaque clone de palier : {base: [clé, …]}.
    """
    lignes = []
    dct = progression.get("foreign_keys_repaired") or {}
    if not isinstance(dct, dict):
        return lignes
    for base, lst in dct.items():
        for fk in lst or []:
            if not isinstance(fk, dict):
                continue
            lignes.append(
                {
                    "database": base,
                    "table": fk.get("table") or "",
                    "column": fk.get("column") or "",
                    "target": fk.get("target") or "",
                    "ondelete": fk.get("ondelete") or "",
                    "orphans": fk.get("orphans") or 0,
                    "removed": fk.get("removed") or 0,
                    "action": fk.get("action") or "",
                    "applied": bool(fk.get("applied")),
                }
            )
    return lignes


def obsolete_model_ref_rows(progression):
    """Les règles automatiques et tâches planifiées retirées avant la mise
    à jour d'un palier, une ligne par enregistrement et par base.

    `obsolete_model_refs` est écrit par le pilote juste avant la mise à
    jour qui suit OpenUpgrade : {base: {version, rows, unhandled,
    error}}. Une table que l'outil ne sait pas vider rend une ligne
    `unhandled`, un relevé tombé une ligne `check_failed`, un relevé
    qui n'a rien trouvé une ligne `nothing_found`.
    """
    lignes = []
    dct = progression.get("obsolete_model_refs") or {}
    if not isinstance(dct, dict):
        return lignes
    for base, rec in dct.items():
        if not isinstance(rec, dict):
            continue
        version = rec.get("version") or ""
        if rec.get("error"):
            lignes.append(
                {
                    "database": base,
                    "version": version,
                    "kind": "",
                    "name": "",
                    "model": "",
                    "owner": "",
                    "reasons": [],
                    "action": "check_failed",
                    "detail": str(rec["error"]),
                }
            )
        for r in rec.get("rows") or []:
            if not isinstance(r, dict):
                continue
            lignes.append(
                {
                    "database": base,
                    "version": version,
                    "kind": KIND_LABEL.get(
                        r.get("kind"), r.get("table") or ""
                    ),
                    "name": f"#{r.get('id')} {r.get('name') or ''}".strip(),
                    "model": r.get("model") or "",
                    "owner": r.get("owner") or "",
                    "reasons": [
                        REASON_LABEL.get(m, m) for m in r.get("reasons") or []
                    ],
                    "action": r.get("action") or "",
                    "detail": r.get("error") or "",
                }
            )
        for u in rec.get("unhandled") or []:
            if not isinstance(u, dict):
                continue
            lignes.append(
                {
                    "database": base,
                    "version": version,
                    "kind": f"{u.get('table')}.{u.get('column')}",
                    "name": "",
                    "model": u.get("target") or "",
                    "owner": "",
                    "reasons": [],
                    "action": "unhandled",
                    "detail": f"{u.get('rows') or 0} row(s)",
                }
            )
        if not (rec.get("error") or rec.get("rows") or rec.get("unhandled")):
            lignes.append(
                {
                    "database": base,
                    "version": version,
                    "kind": "",
                    "name": "",
                    "model": "",
                    "owner": "",
                    "reasons": [],
                    "action": "nothing_found",
                    "detail": "",
                }
            )
    return lignes


def lang_code_repair_rows(progression):
    """Les codes de langue réparés avant OpenUpgrade, une ligne par langue
    et par base.

    `lang_code_repair` est écrit par le pilote avant chaque palier :
    {base: {version, rows, unresolved, error}}. Une langue que la cible
    retire sans correspondance rend une ligne `unresolved`, un relevé
    tombé une ligne `check_failed`, un relevé sans rien à réparer une
    ligne `nothing_found`.
    """
    lignes = []
    dct = progression.get("lang_code_repair") or {}
    if not isinstance(dct, dict):
        return lignes

    def ligne(base, version, ancien, nouveau, action, detail=()):
        return {
            "database": base,
            "version": version,
            "old": ancien,
            "new": nouveau,
            "action": action,
            # Des fragments, traduits chacun au rendu.
            "detail": list(detail),
        }

    for base, rec in dct.items():
        if not isinstance(rec, dict):
            continue
        version = rec.get("version") or ""
        if rec.get("error"):
            lignes.append(
                ligne(
                    base, version, "", "", "check_failed", [str(rec["error"])]
                )
            )
        for r in rec.get("rows") or []:
            if not isinstance(r, dict):
                continue
            detail = []
            if r.get("merge"):
                detail.append("merged into an existing language")
            if r.get("source") == "xmlid":
                detail.append("found by the xmlid of the target")
            if r.get("error"):
                detail.append(str(r["error"]))
            lignes.append(
                ligne(
                    base,
                    version,
                    r.get("old") or "",
                    r.get("new") or "",
                    r.get("action") or "",
                    detail,
                )
            )
        for u in rec.get("unresolved") or []:
            if not isinstance(u, dict):
                continue
            etat = "active" if u.get("active") else "inactive"
            lignes.append(
                ligne(
                    base,
                    version,
                    u.get("code") or "",
                    "",
                    "unresolved",
                    [etat, ", ".join(u.get("xmlids") or [])],
                )
            )
        if not (rec.get("error") or rec.get("rows") or rec.get("unresolved")):
            lignes.append(ligne(base, version, "", "", "nothing_found"))
    return lignes


def company_dependent_column_rows(progression):
    """Les colonnes écartées avant le palier vers 18, une ligne par colonne
    et par base.

    `company_dependent_columns` est écrit par le pilote : {base: {version,
    rows, stored, error}}. Une colonne d'un champ encore stocké rend une
    ligne `stored`, surlignée ; un relevé tombé une ligne `check_failed`,
    un relevé sans rien à écarter une ligne `nothing_found`.
    """
    lignes = []
    dct = progression.get("company_dependent_columns") or {}
    if not isinstance(dct, dict):
        return lignes
    for base, rec in dct.items():
        if not isinstance(rec, dict):
            continue
        version = rec.get("version") or ""

        def ligne(colonne, action, detail="", base=base, version=version):
            return {
                "database": base,
                "version": version,
                "column": colonne,
                "action": action,
                "detail": detail,
            }

        if rec.get("error"):
            lignes.append(ligne("", "check_failed", str(rec["error"])))
        for r in rec.get("rows") or []:
            if not isinstance(r, dict):
                continue
            lignes.append(
                ligne(
                    f"{r.get('table')}.{r.get('field')} → {r.get('legacy')}",
                    r.get("action") or "",
                    str(r.get("error") or r.get("type") or ""),
                )
            )
        for r in rec.get("stored") or []:
            if isinstance(r, dict):
                lignes.append(
                    ligne(
                        f"{r.get('table')}.{r.get('field')}",
                        "stored",
                        str(r.get("type") or ""),
                    )
                )
        if not (rec.get("error") or rec.get("rows") or rec.get("stored")):
            lignes.append(ligne("", "nothing_found"))
    return lignes


def python_dependency_rows(progression):
    """Les paquets Python installés dans le venv d'une version, une ligne
    par paquet, par module et par base.

    `python_dependencies` est écrit par le pilote : {base: {version, rows,
    error}}. Un relevé tombé rend une ligne `check_failed` ; une base où
    rien ne manquait n'en rend aucune.
    """
    lignes = []
    dct = progression.get("python_dependencies") or {}
    if not isinstance(dct, dict):
        return lignes
    for base, rec in dct.items():
        if not isinstance(rec, dict):
            continue
        version = rec.get("version") or ""
        if rec.get("error"):
            lignes.append(
                {
                    "database": base,
                    "version": version,
                    "module": "",
                    "package": "",
                    "action": "check_failed",
                    "detail": str(rec["error"]),
                }
            )
        for r in rec.get("rows") or []:
            if not isinstance(r, dict):
                continue
            lignes.append(
                {
                    "database": base,
                    "version": version,
                    "module": r.get("module") or "",
                    "package": r.get("pip") or r.get("name") or "",
                    "action": r.get("action") or "",
                    "detail": "",
                }
            )
    return lignes


def primary_key_rows(progression):
    """Les tables de modèle sans clé primaire, une ligne par table et par
    base.

    `primary_keys_restored` est écrit par le pilote : {base: {rows,
    error}}. Un relevé tombé rend une ligne `check_failed` ; une base
    sans table à signaler n'en rend aucune : la section ne dit que ce
    qui a manqué.
    """
    lignes = []
    dct = progression.get("primary_keys_restored") or {}
    if not isinstance(dct, dict):
        return lignes
    for base, rec in dct.items():
        if not isinstance(rec, dict):
            continue
        if rec.get("error"):
            lignes.append(
                {
                    "database": base,
                    "table": "",
                    "action": "check_failed",
                    "detail": str(rec["error"]),
                }
            )
        for r in rec.get("rows") or []:
            if not isinstance(r, dict):
                continue
            detail = str(r.get("error") or "")
            if r.get("action") == "added" and r.get("duplicates"):
                copies = r.get("copies") or 0
                detail = (
                    f"{copies} exact copy deleted, "
                    f"{r['duplicates'] - copies} renumbered"
                )
            if r.get("action") == "manual":
                detail = (
                    f"{r.get('nulls', 0)} null id, "
                    f"{r.get('duplicates', 0)} duplicate id"
                )
            lignes.append(
                {
                    "database": base,
                    "table": r.get("table") or "",
                    "action": r.get("action") or "",
                    "detail": detail,
                }
            )
    return lignes


def orphan_view_rows(progression):
    """Les vues héritées que leur module ne déclare plus, désactivées
    avant une mise à jour, une ligne par vue et par base.

    `orphan_views` est écrit par le pilote : {base: {version, rows,
    error}}. Un relevé tombé rend une ligne `check_failed`, un relevé
    sans vue orpheline une ligne `nothing_found`.
    """
    lignes = []
    dct = progression.get("orphan_views") or {}
    if not isinstance(dct, dict):
        return lignes
    for base, rec in dct.items():
        if not isinstance(rec, dict):
            continue
        version = rec.get("version") or ""

        def ligne(vue, action, detail="", base=base, version=version):
            return {
                "database": base,
                "version": version,
                "view": vue,
                "action": action,
                "detail": detail,
            }

        if rec.get("error"):
            lignes.append(ligne("", "check_failed", str(rec["error"])))
        for r in rec.get("rows") or []:
            if not isinstance(r, dict):
                continue
            lignes.append(
                ligne(
                    f"{r.get('module')}.{r.get('name')}",
                    r.get("action") or "",
                    str(r.get("error") or f"#{r.get('id')} → #{r.get('parent')}"),
                )
            )
        if not (rec.get("error") or rec.get("rows")):
            lignes.append(ligne("", "nothing_found"))
    return lignes


def unique_duplicate_rows(progression):
    """Les contraintes UNIQUE dédoublonnées avant un palier, une ligne par
    contrainte et par base.

    `unique_duplicates` est écrit par le pilote : {base: {version, rows,
    manual, error, values_file}}. Le détail donne les groupes et les
    lignes en double, `strategy` la stratégie d'une contrainte réparable.
    `groups` vient du fichier `values_file`, sous private/ : les groupes
    de la contrainte, {kept, rows}, chaque ligne avec sa table, son id et
    ses valeurs d'avant et d'après. Une contrainte qui ne se répare pas
    rend une ligne `manual`, surlignée ; un relevé tombé une ligne
    `check_failed`, un relevé sans doublon une ligne `nothing_found`.
    """
    lignes = []
    dct = progression.get("unique_duplicates") or {}
    if not isinstance(dct, dict):
        return lignes
    for base, rec in dct.items():
        if not isinstance(rec, dict):
            continue
        version = rec.get("version") or ""
        fichier = rec.get("values_file") or ""
        groupes = {
            c.get("constraint"): c.get("groups") or []
            for c in (
                (read_json(fichier).get("constraints") or []) if fichier else []
            )
            if isinstance(c, dict)
        }

        def ligne(
            contrainte, action, detail="", r=None, base=base, version=version
        ):
            r = r or {}
            return {
                "database": base,
                "version": version,
                "constraint": contrainte,
                "action": action,
                "detail": detail,
                "strategy": r.get("strategy") or ("suffix" if r.get("column") else ""),
                "groups": groupes.get(r.get("constraint"), []),
            }

        def compte(r):
            return f"{r.get('groups')} / {r.get('rows')}"

        if rec.get("error"):
            lignes.append(ligne("", "check_failed", str(rec["error"])))
        for r in rec.get("rows") or []:
            if not isinstance(r, dict):
                continue
            lignes.append(
                ligne(
                    f"{r.get('constraint')} ({', '.join(r.get('columns') or [])})",
                    r.get("action") or "",
                    str(r.get("error") or compte(r)),
                    r,
                )
            )
        for r in rec.get("manual") or []:
            if isinstance(r, dict):
                lignes.append(
                    ligne(
                        f"{r.get('constraint')}"
                        f" ({', '.join(r.get('columns') or [])})",
                        "manual",
                        compte(r),
                        dict(r, strategy="", column=""),
                    )
                )
        if not (rec.get("error") or rec.get("rows") or rec.get("manual")):
            lignes.append(ligne("", "nothing_found"))
    return lignes


def cow_block_graft_rows(progression):
    """Les blocs fautifs des copies de site, une ligne par bloc et par base.

    `cow_block_grafts` est écrit par le pilote après chaque palier :
    {base: {version, views, action, error}}. Un bloc greffable prend
    l'action du relevé (grafted, declined, failed) ; un bloc gardé, son
    statut (edited, ambiguous, no_equivalent). Un relevé tombé rend une
    ligne `check_failed`, un relevé sans rien une ligne `nothing_found`.
    """
    lignes = []
    dct = progression.get("cow_block_grafts") or {}
    if not isinstance(dct, dict):
        return lignes
    for base, rec in dct.items():
        if not isinstance(rec, dict):
            continue
        version = rec.get("version") or ""

        def ligne(vue, noms, action, detail="", base=base, version=version):
            return {
                "database": base,
                "version": version,
                "view": vue,
                "names": noms,
                "action": action,
                "detail": detail,
            }

        if rec.get("error"):
            lignes.append(ligne("", "", "check_failed", str(rec["error"])))
        for vue in rec.get("views") or []:
            if not isinstance(vue, dict):
                continue
            nom_vue = f"[{vue.get('id')}] {vue.get('key') or ''}"
            for i in vue.get("items") or []:
                if not isinstance(i, dict):
                    continue
                statut = i.get("status") or ""
                if vue.get("archive"):
                    # La copie entière est mise de côté : chacun de ses
                    # blocs suit l'action du relevé.
                    action = {"grafted": "archived", "": "archive"}.get(
                        rec.get("action") or "", rec.get("action")
                    )
                    detail = str(i.get("where") or "")
                elif statut == "graft":
                    action = rec.get("action") or "graft"
                    origine = i.get("version") or ""
                    detail = f"{origine}.0 → {version}" if origine else ""
                else:
                    action, detail = statut, str(i.get("where") or "")
                lignes.append(
                    ligne(
                        nom_vue, ", ".join(i.get("names") or []), action, detail
                    )
                )
        if not (rec.get("error") or rec.get("views")):
            lignes.append(ligne("", "", "nothing_found"))
    return lignes


def view_field_rename_rows(progression):
    """Les champs renommés dans les vues personnalisées, une ligne par
    champ, par vue et par base.

    `view_field_renames` est écrit par le pilote après la mise à jour de
    chaque palier : {base: {version, views, error, action}}. Un champ
    réécrit prend l'action de sa base (rewritten, declined, failed) ; un
    champ que l'outil n'a pas su faire correspondre prend sa raison
    (ambiguous, unknown). Un relevé tombé rend une ligne `check_failed`,
    un relevé sans vue à signaler une ligne `nothing_found`.
    """
    lignes = []
    dct = progression.get("view_field_renames") or {}
    if not isinstance(dct, dict):
        return lignes

    def ligne(
        base,
        version,
        vue="",
        champ="",
        nouveau="",
        modele="",
        ou="",
        action="",
        detail="",
    ):
        return {
            "database": base,
            "version": version,
            "view": vue,
            "field": champ,
            "new": nouveau,
            "model": modele,
            "where": ou,
            "action": action,
            "detail": detail,
        }

    for base, rec in dct.items():
        if not isinstance(rec, dict):
            continue
        version = str(rec.get("version") or "")
        if version.isdigit():
            version += ".0"
        if rec.get("error"):
            lignes.append(
                ligne(
                    base,
                    version,
                    action="check_failed",
                    detail=str(rec["error"]),
                )
            )
            continue
        vues = [v for v in rec.get("views") or [] if isinstance(v, dict)]
        for v in vues:
            nom = f"[{v.get('id')}] {v.get('key') or v.get('name') or ''}"
            for c in v.get("changes") or []:
                lignes.append(
                    ligne(
                        base,
                        version,
                        nom.strip(),
                        c.get("field") or "",
                        c.get("new") or "",
                        c.get("model") or "",
                        c.get("where") or "",
                        rec.get("action") or "declined",
                        c.get("source") or "",
                    )
                )
            for u in v.get("unmapped") or []:
                lignes.append(
                    ligne(
                        base,
                        version,
                        nom.strip(),
                        u.get("field") or "",
                        "",
                        ", ".join(u.get("models") or []),
                        u.get("where") or "",
                        u.get("reason") or "",
                        "",
                    )
                )
        if not vues:
            lignes.append(ligne(base, version, action="nothing_found"))
    return lignes


RESTORE_FILESTORE_COUNTS = (
    "expected",
    "placed",
    "nested",
    "nested_in_backup",
    "missing",
)


def _counts(dct):
    """Les comptes d'un contrôle du filestore, en entiers (0 par défaut)."""
    dct = dct if isinstance(dct, dict) else {}
    return {cle: int(dct.get(cle) or 0) for cle in RESTORE_FILESTORE_COUNTS}


def restore_filestore_row(progression):
    """Le contrôle du filestore fait à la restauration, ou None.

    `restore_filestore` est écrit par le pilote juste après la
    restauration, depuis le JSON de `db_restore.py --filestore_json` :
    les comptes, la trace du rangement proposé (`tidy`) et les comptes
    du second contrôle (`after`). None pour une progression d'avant cet
    enregistrement : rien ne dit alors si le contrôle a eu lieu.
    """
    rec = progression.get("restore_filestore")
    if not isinstance(rec, dict):
        return None
    tidy = rec.get("tidy") if isinstance(rec.get("tidy"), dict) else None
    ligne = {
        "database": rec.get("database") or "",
        "checked": bool(rec.get("checked", True)),
        "tidy": None,
        "after": _counts(rec["after"]) if rec.get("after") else None,
    }
    ligne.update(_counts(rec))
    if tidy is not None:
        ligne["tidy"] = {
            "asked": bool(tidy.get("asked")),
            "answer": str(tidy.get("answer") or ""),
            "how": tidy.get("how") or "",
            "skipped": tidy.get("skipped") or "",
            "to_move": int(tidy.get("to_move") or 0),
            "duplicates": int(tidy.get("duplicates") or 0),
            "moved": tidy.get("moved"),
            "removed": tidy.get("removed"),
            "error": str(tidy.get("error") or ""),
        }
    return ligne


# Ce que l'outil a fait d'un module, sans question : le code de l'action
# inscrite par le pilote dans `module_actions`, et son libellé.
MODULE_ACTION_LABEL = {
    "updated_at_source": "Updated at the source version, its code was ahead"
    " of the database",
    "not_loaded": "Installed module not loaded at the source version",
    "update_failed": "Update failed at the source version, the module stays"
    " at its version",
    "merge_orphan_uninstalled": "Uninstalled: merged by OpenUpgrade into a"
    " module that is not installed, nothing to carry",
    "merge_target_installed": "Installed at the source version: target of an"
    " OpenUpgrade merge",
    "merge_as_rename": "Renamed: target of an OpenUpgrade merge without"
    " migration script at this version",
    "no_code_uninstalled": "Uninstalled before the hop: no code in the next"
    " version",
    "hop_uninstall_skipped": "Kept: module data asked to uninstall it during"
    " the hop",
    "hop_install_skipped": "Not installed: module data asked to install it"
    " during the hop",
    "menu_action_cleared": "Menu action cleared: the action no longer exists,"
    " the menu stays a folder",
}


def module_action_rows(progression):
    """Les modules que l'outil a mis à jour, désinstallés ou installés de
    lui-même, lus de `module_actions` : une ligne par entrée."""
    lignes = []
    for entree in progression.get("module_actions") or []:
        if not isinstance(entree, dict):
            continue
        action = entree.get("action") or ""
        lignes.append(
            {
                "step": entree.get("step") or "",
                "module": entree.get("module") or "",
                "action": action,
                "label": MODULE_ACTION_LABEL.get(action, action),
                "detail": entree.get("detail") or "",
            }
        )
    return lignes


def decisions(
    progression,
    answers,
    chain,
    source_database,
    target_database,
    target_version,
    lost,
    racine=".",
    snapshot=False,
):
    """Les décisions de la migration, en un dict que lit `decisions_html`.

    La cible, la neutralisation, les thèmes retirés, chaque module disparu
    avec son motif, les copies de site réinitialisées et leur sauvegarde,
    ce que la réparation de l'en-tête a fait, les modules perdus qui ont
    pourtant du code à la cible, les échecs enregistrés, et les questions
    répondues dans l'ordre.

    Les thèmes retirés ne se lisent que d'une photographie (`snapshot`) :
    elle seule porte la source d'avant leur désinstallation, et `chain`
    commence alors par elle.
    """
    themes = []
    if snapshot and len(chain) > 1:
        themes = sorted(
            m
            for m in set(chain[0][2]) - set(chain[1][2])
            if m.startswith("theme_") and m != "theme_default"
        )
    bases = []
    for etape in chain:
        if etape[3] and etape[3] not in bases:
            bases.append(etape[3])
    actions, avertissements = header_demo_chain(
        bases + [b for b in [target_database] if b and b not in bases], racine
    )
    return {
        "target_version": progression.get("target_odoo_version")
        or target_version,
        "database": progression.get("config_database_name") or "",
        "migration_file": os.path.basename(
            progression.get("migration_file") or ""
        ),
        "final_backup": progression.get("final_backup") or "",
        "neutralized": is_neutralized(source_database)
        and bool(progression.get("state_1_neutralize_database", True)),
        "theme_uninstalled": bool(
            progression.get("state_1_theme_uninstalled")
        ),
        "themes_removed": themes,
        "uninstalled": uninstalled_per_step(
            chain, progression, source_database, racine
        ),
        "cow_resets": cow_resets(bases, racine),
        "header_demo": actions,
        "header_warnings": avertissements,
        "lost_with_code": code_at_target(lost, target_version, racine),
        "failed_events": failed_events(progression),
        "restore_filestore": restore_filestore_row(progression),
        "foreign_keys": foreign_key_rows(progression),
        "obsolete_model_refs": obsolete_model_ref_rows(progression),
        "view_field_renames": view_field_rename_rows(progression),
        "lang_code_repair": lang_code_repair_rows(progression),
        "company_dependent_columns": company_dependent_column_rows(
            progression
        ),
        "unique_duplicates": unique_duplicate_rows(progression),
        "orphan_views": orphan_view_rows(progression),
        "primary_keys_restored": primary_key_rows(progression),
        "python_dependencies": python_dependency_rows(progression),
        "cow_block_grafts": cow_block_graft_rows(progression),
        "module_actions": module_action_rows(progression),
        "answers": [
            {
                "time": (a.get("time") or "")[:19],
                "prompt": re.sub(r"\s+", " ", str(a.get("prompt") or ""))
                .strip()
                .rstrip(":")
                .strip(),
                "default": str(a.get("default") or ""),
                "answer": str(a.get("answer") or ""),
                "how": a.get("how") or "",
            }
            for a in answers
        ],
    }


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


def entry_key(item, index, default_lang=None):
    """La clé d'une page pour la case « Revue » : son chemin, préfixé de sa
    langue quand ce n'est pas la langue par défaut.

    La langue par défaut garde le chemin nu, la clé d'avant les langues :
    ce qu'un navigateur a déjà coché le reste.
    """
    cle = item.get("path") or item.get("new_path") or str(index)
    lang = item.get("lang")
    if lang and lang != default_lang:
        cle = f"{lang}:{cle}"
    return cle


def lang_html(item, default_lang=None):
    """L'étiquette de la langue d'une page. Vide quand le rapport n'a
    qu'une langue : `default_lang` n'est alors pas donné."""
    lang = item.get("lang")
    if not lang or (default_lang is None):
        return ""
    return f" <span class='badge lang'>{esc(lang)}</span>"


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


def page_card(item, index, label_old, label_new, mobile, default_lang=None):
    """La carte d'une page. `default_lang` n'est donné que pour un rapport
    à plusieurs langues : chaque carte porte alors l'étiquette de la
    sienne."""
    state = item["state"]
    titre = esc(item["path"])
    if item.get("new_path") and item["new_path"] != item["path"]:
        titre += f" → {esc(item['new_path'])}"
    titre += lang_html(item, default_lang)
    cle = esc(entry_key(item, index, default_lang))
    lang = esc(item.get("lang") or "")
    parties = [
        f"<article class='page' id='p{index}' data-state='{state}'"
        f" data-lang='{lang}'>",
    ]
    if to_review(item):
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
        if reached_by_redirect(item):
            return (
                f"{t('The old address redirects to a near-identical page')}"
                f" ({round(100 * item['similarity'])} %)."
            )
        if item.get("via") == "redirect":
            return " ".join(
                x
                for x in (
                    t("The old address redirects to the new one."),
                    similarity_text(item),
                )
                if x
            )
        return (
            f"{t('Same content at a new address')}"
            f" ({round(100 * (item.get('similarity') or 0))} %)."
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
        texte = similarity_text(item)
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


def plan_origin(avant, cle, valeur):
    """(nom, valeur) de la source dont vient l'entrée <cle> du plan.

    La clé elle-même, son ancien nom (alpha…), sinon la couleur de même
    valeur — `primary` rangée dans o-color-1, une zone en « -custom ».
    """
    if cle in avant:
        return cle, avant[cle]
    ancien = {v: k for k, v in THEME_COLORS.items()}.get(cle)
    if ancien in avant and str(avant[ancien]).lower() == str(valeur).lower():
        return ancien, avant[ancien]
    if cle.endswith("-custom") and cle[: -len("-custom")] in avant:
        return cle[: -len("-custom")], avant[cle[: -len("-custom")]]
    for nom, couleur in avant.items():
        if str(couleur).lower() == str(valeur).lower():
            return nom, couleur
    return "", None


def theme_html(report, label_old, label_new):
    """La palette de la source, ce qu'en garde la cible, et la reprise.

    La section paraît dès que la source a une palette ou des réglages du
    thème, même quand rien n'est à reprendre : une couleur de la source
    sans place dans le plan y est listée comme non reprise.
    """
    theme = report.get("theme") or {}
    plan = theme.get("plan") or {}
    avant = theme.get("source") or {}
    reglages = theme.get("values") or {}
    if not (plan or avant or reglages):
        return ""
    apres = theme.get("target") or {}

    def pastille(valeur):
        if not valeur or not str(valeur).startswith("#"):
            return esc(valeur or t("Odoo default"))
        return (
            f"<span style='display:inline-block;width:1.2em;height:1.2em;"
            f"vertical-align:middle;border:1px solid var(--line);"
            f"background:{esc(valeur)}'></span> <code>{esc(valeur)}</code>"
        )

    lignes, repris = [], set()
    for cle, valeur in plan.items():
        nom, origine = plan_origin(avant, cle, valeur)
        repris.add(nom)
        etiquette = (
            f" <small>({esc(nom)})</small>" if nom and nom != cle else ""
        )
        lignes.append(
            f"<tr><td><code>{esc(cle)}</code>{etiquette}</td>"
            f"<td>{pastille(origine)}</td>"
            f"<td>{pastille(apres.get(cle))}</td>"
            f"<td>{pastille(valeur)}</td></tr>"
        )
    for nom, valeur in avant.items():
        if nom not in repris and nom not in plan and valeur != "null":
            lignes.append(
                f"<tr><td><code>{esc(nom)}</code></td><td>{pastille(valeur)}"
                f"</td><td></td><td>{esc(t('Not carried'))}</td></tr>"
            )
    if theme.get("alpha_used"):
        lignes.append(
            f"<tr><td colspan='4'>{esc(t('Pages use the alpha colour classes:'))}"
            f" {esc(t('o-color-1 keeps alpha, primary takes a free slot.'))}"
            "</td></tr>"
        )
    sortie = [
        f"<h3>{esc(t('Theme colours'))}</h3>"
        f"<p class='sub'>{esc(t('The migration converts the colour classes'))}"
        f" {esc(t('of the blocks, not the colours themselves: without a'))}"
        f" {esc(t('palette, the default Odoo colours fill them.'))}</p>"
        f"<table><tr><th></th><th>{esc(label_old)}</th>"
        f"<th>{esc(label_new)}</th><th>{esc(t('Proposed'))}</th></tr>"
        f"{''.join(lignes)}</table>"
    ]
    proposes = theme.get("values_plan") or {}
    if reglages:
        cible = theme.get("target_values") or {}
        sortie.append(
            f"<h3>{esc(t('Theme settings'))}</h3>"
            f"<table><tr><th></th><th>{esc(label_old)}</th>"
            f"<th>{esc(label_new)}</th><th>{esc(t('Proposed'))}</th></tr>"
            + "".join(
                f"<tr><td><code>{esc(cle)}</code></td>"
                f"<td><code>{esc(valeur)}</code></td>"
                f"<td><code>{esc(cible.get(cle, ''))}</code></td>"
                f"<td><code>{esc(proposes.get(cle, t('Not carried')))}</code>"
                "</td></tr>"
                for cle, valeur in reglages.items()
            )
            + "</table>"
        )
    sortie.append(
        f"<p>{esc(t('Write this palette, and turn off the'))}"
        f" {esc(t('header options showing Odoo demo content, with:'))}<br>"
        f"<code>{esc(report.get('command_theme', ''))}</code></p>"
    )
    return "".join(sortie)


def backoffice_checks_html(checks):
    """Les menus du back-office qui ont échoué dans la cible, ouverts par
    RPC ; chacun dit s'il échouait déjà avant la migration."""
    checks = checks or {}
    if not checks.get("visited_new"):
        return ""
    echecs = checks.get("failures") or []
    out = [
        f"<h3>{esc(t('Every menu opened'))}</h3>"
        f"<p class='sub'>{esc(checks['visited_new'])}"
        f" {esc(t('menu(s) and portal page(s) opened in the new version,'))}"
        f" {esc(checks.get('visited_old') or 0)}"
        f" {esc(t('in the old one.'))}</p>"
    ]
    if not echecs:
        out.append(f"<p>{esc(t('No error in the back-office menus.'))}</p>")
        return "".join(out)
    out.append(
        f"<table><tr><th>{esc(t('Application'))}</th>"
        f"<th>{esc(t('Menu'))}</th><th>{esc(t('Stage'))}</th>"
        f"<th>{esc(t('Error'))}</th></tr>"
    )
    for echec in echecs:
        avant = (
            f" <span class='badge'>{esc(t('already failing before'))}</span>"
            if echec.get("before")
            else ""
        )
        out.append(
            f"<tr><td>{esc(echec.get('app'))}</td>"
            f"<td>{esc(echec.get('menu'))}{avant}</td>"
            f"<td>{esc(echec.get('stage'))}</td>"
            f"<td class='s-error'>{esc(echec.get('error'))}</td></tr>"
        )
    out.append("</table>")
    return "".join(out)


def backoffice_html(report, label_old, label_new):
    """La section du back-office : chaque application, avant et après."""
    apps = report.get("apps") or []
    out = [f"<h2 id='backoffice'>{esc(t('Back office'))}</h2>"]
    out.append(backoffice_checks_html(report.get("backoffice_checks")))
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


REINSTALL_STATUS = {
    "ok": ("added", "reinstalled"),
    "failed": ("error", "reinstall failed"),
    "no_code_at_target": ("removed", "no code at the target"),
    "pending": ("modified", "not reinstalled yet"),
}


def reinstalled_html(report):
    """La section des modules retirés faute de code à un palier et
    réinstallés à la cible : un tableau, une ligne par module."""
    lst = report.get("reinstalled") or []
    out = [f"<h2 id='reinstalled'>{esc(t('Modules reinstalled'))}</h2>"]
    if not lst:
        out.append(
            f"<p>{esc(t('No module was removed for lack of code on the way.'))}"
            "</p>"
        )
        return "\n".join(out)
    out.append(
        f"<p class='sub'>{esc(t('Removed at an intermediate version that'))}"
        f" {esc(t('had no code for them, then reinstalled at the target'))}"
        f" {esc(t('with the settings they had.'))}</p>"
        f"<table><tr><th>{esc(t('Module'))}</th>"
        f"<th>{esc(t('Removed at'))}</th><th>{esc(t('Reason'))}</th>"
        f"<th>{esc(t('Reinstalled at'))}</th><th>{esc(t('Status'))}</th>"
        f"<th>{esc(t('Installed in the target'))}</th></tr>"
    )
    for ligne in lst:
        classe, libelle = REINSTALL_STATUS.get(
            ligne.get("status"), ("modified", ligne.get("status") or "?")
        )
        module = f"<code>{esc(ligne['module'])}</code>"
        if ligne.get("replaces"):
            module += (
                f"<br><span class='sub'>{esc(t('replaces'))}"
                f" <code>{esc(ligne['replaces'])}</code></span>"
            )
        detail = (
            f"<br><span class='sub'>{esc(ligne['detail'])}</span>"
            if ligne.get("detail")
            else ""
        )
        out.append(
            f"<tr><td>{module}</td><td>{esc(ligne.get('removed_at'))}</td>"
            f"<td>{esc(ligne.get('reason'))}</td>"
            f"<td>{esc(ligne.get('reinstalled_at'))}</td>"
            f"<td class='s-{classe}'>{esc(t(libelle))}{detail}</td>"
            f"<td>{esc(t('yes') if ligne.get('installed') else t('no'))}"
            "</td></tr>"
        )
    out.append("</table>")
    return "\n".join(out)


ANSWER_HOW = {
    "typed": "typed",
    "enter": "Enter (default)",
    "auto": "automatic (default)",
}


# Ce que `repair_missing_foreign_keys.py` a fait de chaque clé.
FOREIGN_KEY_ACTION = {
    "create": "key created, no orphan",
    "delete": "orphan rows deleted",
    "set_null": "orphan references emptied",
    "report": "left as is, to decide",
    "mismatch": "references another table",
    "failed": "repair failed",
    "declined": "repair declined",
    "check_failed": "check failed, keys not verified",
}


OBSOLETE_REFS_INTRO = (
    "The update deletes the models the version no longer declares; an"
    " automated or scheduled action on one of them blocks it. Those, and"
    " those of a module without code, are removed with their server action."
)

# Ce qu'est devenue une ligne de `obsolete_model_refs`.
OBSOLETE_REF_ACTION = {
    "removed": "Removed with its server action",
    "declined": "Kept: declined",
    "failed": "Removal failed",
    "unhandled": "Holds a removed model, not handled by the tool",
    "check_failed": "Check failed",
    "nothing_found": "Checked: nothing to remove",
}


LANG_REPAIR_INTRO = (
    "A language code is referenced by ir_translation without cascade,"
    " copied into partner and template columns, and keys the translated"
    " values from 16: a version that renames or removes it stops the update"
    " or leaves those copies dangling. Before OpenUpgrade, the code is"
    " carried everywhere, or the old language merged into the existing one."
)

# Ce qu'est devenue une ligne de `lang_code_repair`.
LANG_REPAIR_ACTION = {
    "renamed": "Renamed",
    "merged": "Merged",
    "absent": "Already repaired",
    "declined": "Kept: declined",
    "failed": "Repair failed, nothing changed",
    "unresolved": "Removed by the version, no replacement known",
    "check_failed": "Check failed",
    "nothing_found": "Checked: nothing to repair",
}


COMPANY_DEPENDENT_INTRO = (
    "Up to 17, a company-dependent field keeps its values in ir_property and"
    " has no column; one that became company-dependent keeps the column of"
    " its stored days. From 18 it has a jsonb column, and an integer column"
    " does not convert. Before OpenUpgrade, that column is renamed aside,"
    " never deleted, so the module script fills the new one."
)

PYTHON_DEPENDENCIES_INTRO = (
    "A module declares the Python packages it needs; when the venv of the"
    " target version lacks one, the update stops on importing the module."
    " Before OpenUpgrade, the missing ones are installed with pip into that"
    " venv. The venv is shared and its poetry.lock does not list them yet:"
    " declare them in the pyproject of the version so the next install has"
    " them."
)

# Ce qu'est devenue une ligne de `python_dependencies`.
PYTHON_DEPENDENCIES_ACTION = {
    "installed": "Installed with pip, to declare in the pyproject",
    "declined": "Kept missing: declined",
    "failed": "pip failed: the update will stop on it",
    "check_failed": "Check failed",
}

PRIMARY_KEYS_INTRO = (
    "Odoo creates every model table with a primary key on id. A table that"
    " lost it still works in its version, but no foreign key to it can be"
    " created, and the next hop that adds one fails. When no id is null,"
    " the key is added back as Odoo names it; a repeated id first loses its"
    " exact copies, and every other row sharing it takes a new id from the"
    " table sequence, the first row keeping its id."
)

# Ce qu'est devenue une ligne de `primary_keys_restored`.
PRIMARY_KEYS_ACTION = {
    "added": "Primary key added",
    "declined": "Kept: declined",
    "failed": "Failed, nothing changed",
    "manual": "Kept: null id, to fix by hand",
    "check_failed": "Check failed",
}

ORPHAN_VIEWS_INTRO = (
    "At the end of a module update, Odoo removes the views its code no"
    " longer declares, but validates them first with their reloaded parent:"
    " an anchor or a field gone from the parent stops the whole update."
    " Before each module update, these inherited views are"
    " deactivated, never deleted; Odoo then removes them itself."
)

# Ce qu'est devenue une ligne de `orphan_views`.
ORPHAN_VIEWS_ACTION = {
    "deactivated": "Deactivated",
    "declined": "Kept: declined",
    "failed": "Failed, nothing changed",
    "check_failed": "Check failed",
    "nothing_found": "Checked: no orphan view",
}

UNIQUE_DUPLICATES_INTRO = (
    "A unique constraint the version adds meets the rows that share a"
    " value: copies of a record, repeated entries. Odoo then goes on"
    " without the constraint, or stops when the column also changes type."
    " Before OpenUpgrade, the row with the smallest id of each group keeps"
    " its value. On the next ones, a single text column gets a [2], [3]"
    " suffix as Odoo names its own copies, a short code the tool knows gets"
    " the next free code, and a link Odoo allows on one record only is"
    " removed. The count is groups / rows; each group lists its ids and"
    " values, before and after."
)

# Ce qu'est devenue une ligne de `unique_duplicates`.
UNIQUE_DUPLICATES_ACTION = {
    "renamed": "Repaired",
    "declined": "Kept: declined",
    "failed": "Failed, nothing changed",
    "manual": "Kept: no repair rule for this shape; the constraint stays missing",
    "check_failed": "Check failed",
    "nothing_found": "Checked: no duplicate",
}

# Ce qu'est devenue une ligne de `company_dependent_columns`.
COMPANY_DEPENDENT_ACTION = {
    "renamed": "Set aside",
    "declined": "Kept: declined",
    "failed": "Failed, nothing changed",
    "stored": "Kept: still stored, left to the module script",
    "check_failed": "Check failed",
    "nothing_found": "Checked: nothing to set aside",
}


COW_GRAFT_INTRO = (
    "A website copy keeps the arch of the version it was edited in: when"
    " the module view stops calling a method that the version removes, the"
    " copy still calls it and every page that uses it fails at render time."
    " The faulty block is replaced by its equivalent from the module view"
    " of the target, only when the copy still holds it exactly as the"
    " module shipped it; the rest of the copy is kept. A copy with a block"
    " that cannot be grafted is archived whole: the site shows the module"
    " view, and neutralize_cow_views.py --restore puts the copy back."
)

# Ce qu'est devenue une ligne de `cow_block_grafts`.
COW_GRAFT_ACTION = {
    "grafted": "Grafted from the module view",
    "archived": "Copy archived: the site shows the module view",
    "archive": "Copy to archive, not applied",
    "declined": "Kept: declined",
    "failed": "Graft failed",
    "graft": "Graftable, not applied",
    "edited": "Kept: the block was edited, to redo by hand",
    "ambiguous": "Kept: no unambiguous equivalent in the module view",
    "no_equivalent": "Kept: the module view dropped the block",
    "check_failed": "Check failed",
    "nothing_found": "Checked: nothing to graft",
}


VIEW_RENAMES_INTRO = (
    "A website copy, an edited view or a view without an updatable xmlid"
    " is reloaded by no module: an expression that reads a field the"
    " version renamed fails at render time. The new name comes from the"
    " OpenUpgrade scripts of the version, from the tool's table and, at"
    " 13, from the target models that carry image.mixin; the target"
    " registry confirms each one."
)

# Ce qu'est devenue une ligne de `view_field_renames`.
VIEW_RENAME_ACTION = {
    "rewritten": "Rewritten",
    "declined": "Kept: declined",
    "failed": "Rewrite failed",
    "ambiguous": "Not rewritten: several models, cannot choose",
    "unknown": "No model of the version has this field",
    "check_failed": "Check failed",
    "nothing_found": "Checked: nothing to rewrite",
}


# D'où vient un renommage : le `source` de view_field_renames.py.
VIEW_RENAME_SOURCE = {
    "openupgrade": "OpenUpgrade scripts",
    "curated": "tool table",
    "registry": "target registry (image.mixin)",
    "openupgrade_legacy": "OpenUpgrade copy of a set-aside column",
    "openupgrade_analysis": "OpenUpgrade analysis (DEL/NEW pair)",
    "registry_suffix": "target registry (date → datetime)",
}


def view_field_rename_row_html(r):
    """Une ligne du tableau des vues ; ce qui reste à faire est surligné.

    Le détail d'une ligne réécrite nomme ses sources, séparées par des
    virgules, traduites une à une ; celui d'un relevé tombé est l'erreur.
    """
    action = t(VIEW_RENAME_ACTION.get(r["action"], r["action"]))
    classe = (
        ""
        if r["action"] in ("rewritten", "nothing_found")
        else " class='s-modified'"
    )
    texte = r["detail"]
    if texte and r["action"] != "check_failed":
        texte = ", ".join(
            t(VIEW_RENAME_SOURCE.get(s.strip(), s.strip()))
            for s in texte.split(",")
        )
    detail = f" — {texte}" if texte else ""
    nouveau = f" → {r['new']}" if r["new"] else ""
    return (
        f"<tr{classe}><td><code>{esc(r['database'])}</code></td>"
        f"<td>{esc(r['version'])}</td>"
        f"<td>{esc(r['view'])}</td>"
        f"<td><code>{esc(r['field'])}{esc(nouveau)}</code></td>"
        f"<td><code>{esc(r['model'])}</code></td>"
        f"<td><code>{esc(r['where'])}</code></td>"
        f"<td>{esc(action)}{esc(detail)}</td></tr>"
    )


def lang_code_repair_row_html(r):
    """Une ligne du tableau des langues ; ce qui n'est pas réparé est
    surligné."""
    action = t(LANG_REPAIR_ACTION.get(r["action"], r["action"]))
    fait = r["action"] in ("renamed", "merged", "absent", "nothing_found")
    classe = "" if fait else " class='s-modified'"
    code = r["old"] + (f" → {r['new']}" if r["new"] else "")
    detail = " ; ".join(t(x) for x in r["detail"] if x)
    detail = f" — {detail}" if detail else ""
    return (
        f"<tr{classe}><td><code>{esc(r['database'])}</code></td>"
        f"<td>{esc(r['version'])}</td>"
        f"<td><code>{esc(code)}</code></td>"
        f"<td>{esc(action)}{esc(detail)}</td></tr>"
    )


def company_dependent_column_row_html(r):
    """Une ligne du tableau des colonnes ; ce qui n'est pas écarté est
    surligné."""
    action = t(COMPANY_DEPENDENT_ACTION.get(r["action"], r["action"]))
    fait = r["action"] in ("renamed", "nothing_found")
    classe = "" if fait else " class='s-modified'"
    detail = f" — {r['detail']}" if r["detail"] else ""
    return (
        f"<tr{classe}><td><code>{esc(r['database'])}</code></td>"
        f"<td>{esc(r['version'])}</td>"
        f"<td><code>{esc(r['column'])}</code></td>"
        f"<td>{esc(action)}{esc(detail)}</td></tr>"
    )


def python_dependency_row_html(r):
    """Une ligne du tableau des paquets ; tout est surligné : même
    installé, le paquet reste à déclarer dans le pyproject."""
    action = t(PYTHON_DEPENDENCIES_ACTION.get(r["action"], r["action"]))
    detail = f" — {r['detail']}" if r["detail"] else ""
    return (
        f"<tr class='s-modified'><td><code>{esc(r['database'])}</code></td>"
        f"<td>{esc(r['version'])}</td>"
        f"<td><code>{esc(r['module'])}</code></td>"
        f"<td><code>{esc(r['package'])}</code></td>"
        f"<td>{esc(action)}{esc(detail)}</td></tr>"
    )


def primary_key_row_html(r):
    """Une ligne du tableau des clés primaires ; ce qui n'est pas ajouté
    est surligné."""
    action = t(PRIMARY_KEYS_ACTION.get(r["action"], r["action"]))
    classe = "" if r["action"] == "added" else " class='s-modified'"
    detail = f" — {r['detail']}" if r["detail"] else ""
    return (
        f"<tr{classe}><td><code>{esc(r['database'])}</code></td>"
        f"<td><code>{esc(r['table'])}</code></td>"
        f"<td>{esc(action)}{esc(detail)}</td></tr>"
    )


def orphan_view_row_html(r):
    """Une ligne du tableau des vues orphelines ; ce qui n'est pas
    désactivé est surligné."""
    action = t(ORPHAN_VIEWS_ACTION.get(r["action"], r["action"]))
    fait = r["action"] in ("deactivated", "nothing_found")
    classe = "" if fait else " class='s-modified'"
    detail = f" — {r['detail']}" if r["detail"] else ""
    return (
        f"<tr{classe}><td><code>{esc(r['database'])}</code></td>"
        f"<td>{esc(r['version'])}</td>"
        f"<td><code>{esc(r['view'])}</code></td>"
        f"<td>{esc(action)}{esc(detail)}</td></tr>"
    )


def _json_value(valeur):
    """Une valeur d'une ligne de groupe telle que JSON l'écrit : null
    pour NULL, les chaînes entre guillemets."""
    return json.dumps(valeur, ensure_ascii=False)


def unique_duplicate_group_html(groupe):
    """Un groupe de doublons : chaque ligne avec sa table, son id, ses
    valeurs d'avant, puis celles d'après quand elle a changé ; la ligne
    qui garde sa valeur est marquée."""
    items = []
    for r in groupe.get("rows") or []:
        avant = ", ".join(
            f"{k}={_json_value(v)}" for k, v in (r.get("old") or {}).items()
        )
        texte = f"{r.get('table')} #{r.get('id')} : {avant}"
        if r.get("new") is not None:
            apres = ", ".join(
                f"{k}={_json_value(v)}" for k, v in r["new"].items()
            )
            texte += f" → {apres}"
        elif r.get("id") == groupe.get("kept"):
            texte += f" ({t('kept')})"
        items.append(f"<li><code>{esc(texte)}</code></li>")
    return f"<ul>{''.join(items)}</ul>"


def unique_duplicate_row_html(r):
    """Une ligne du tableau des contraintes ; ce qui n'est pas réparé est
    surligné. La stratégie suit l'action, et les groupes, avec leurs ids
    et leurs valeurs, se déplient sous elle."""
    action = t(UNIQUE_DUPLICATES_ACTION.get(r["action"], r["action"]))
    fait = r["action"] in ("renamed", "nothing_found")
    classe = "" if fait else " class='s-modified'"
    detail = f" — {r['detail']}" if r["detail"] else ""
    strategie = STRATEGY_LABEL.get(r.get("strategy") or "")
    if strategie:
        detail += f" — {t(strategie)}"
    groupes = r.get("groups") or []
    deplie = (
        f"<details><summary>{esc(t('Duplicate groups and their values'))}"
        f" ({len(groupes)})</summary>"
        + "".join(unique_duplicate_group_html(g) for g in groupes)
        + "</details>"
        if groupes
        else ""
    )
    return (
        f"<tr{classe}><td><code>{esc(r['database'])}</code></td>"
        f"<td>{esc(r['version'])}</td>"
        f"<td><code>{esc(r['constraint'])}</code></td>"
        f"<td>{esc(action)}{esc(detail)}{deplie}</td></tr>"
    )


def cow_block_graft_row_html(r):
    """Une ligne du tableau des greffes ; ce qui n'est pas greffé est
    surligné."""
    action = t(COW_GRAFT_ACTION.get(r["action"], r["action"]))
    fait = r["action"] in ("grafted", "nothing_found")
    classe = "" if fait else " class='s-modified'"
    detail = f" — {r['detail']}" if r["detail"] else ""
    return (
        f"<tr{classe}><td><code>{esc(r['database'])}</code></td>"
        f"<td>{esc(r['version'])}</td>"
        f"<td>{esc(r['view'])}</td>"
        f"<td><code>{esc(r['names'])}</code></td>"
        f"<td>{esc(action)}{esc(detail)}</td></tr>"
    )


def obsolete_model_ref_row_html(r):
    """Une ligne du tableau des automatisations ; ce qui n'a pas été
    retiré est surligné."""
    action = t(OBSOLETE_REF_ACTION.get(r["action"], r["action"]))
    retenue = r["action"] not in ("removed", "nothing_found")
    classe = " class='s-modified'" if retenue else ""
    detail = f" — {r['detail']}" if r["detail"] else ""
    return (
        f"<tr{classe}><td><code>{esc(r['database'])}</code></td>"
        f"<td>{esc(r['version'])}</td>"
        f"<td>{esc(t(r['kind']))} {esc(r['name'])}</td>"
        f"<td><code>{esc(r['model'])}</code></td>"
        f"<td><code>{esc(r['owner'])}</code></td>"
        f"<td>{esc(', '.join(t(m) for m in r['reasons']))}</td>"
        f"<td>{esc(action)}{esc(detail)}</td></tr>"
    )


def foreign_key_row_html(cle):
    """Une ligne du tableau des clés ; non créée, elle est surlignée."""
    action = t(FOREIGN_KEY_ACTION.get(cle["action"], cle["action"]))
    classe = "" if cle["applied"] else " class='s-modified'"
    # Un contrôle tombé n'a pas de colonne : toute la base est en cause.
    colonne = (
        f"{esc(cle['table'])}.{esc(cle['column'])}" if cle["table"] else "—"
    )
    return (
        f"<tr{classe}><td><code>{esc(cle['database'])}</code></td>"
        f"<td><code>{colonne}</code></td>"
        f"<td><code>{esc(cle['target'])}</code></td>"
        f"<td>{esc(cle['ondelete'])}</td><td>{esc(cle['orphans'])}</td>"
        f"<td>{esc(action)}{' ✅' if cle['applied'] else ''}</td></tr>"
    )


# Pourquoi le rangement du filestore n'a pas été demandé (`tidy.skipped`).
TIDY_SKIPPED = {
    "no_terminal": "Not asked: no terminal and no auto mode",
    "no_answer": "Not asked: the input closed before an answer",
}


def restore_filestore_html(rec):
    """Le contrôle du filestore à la restauration : une ligne quand tout
    est en place, le détail et la suite donnée quand des fichiers manquent
    ou sont nichés. "" sans enregistrement."""
    if not rec:
        return ""
    titre = f"<h3>{esc(t('Filestore at restore'))}</h3>"
    base = f" <code>{esc(rec['database'])}</code>" if rec["database"] else ""
    if not rec["checked"]:
        return (
            f"{titre}<p class='s-modified'>{esc(t('Not checked:'))}{base}"
            f" — {esc(t('the restore left no filestore check.'))}</p>"
        )
    if not rec["expected"]:
        return (
            f"{titre}<p>{esc(t('The backup holds no attachment file.'))}"
            f"{base}</p>"
        )
    fin = rec["after"] or rec
    if not rec["nested"] and not rec["missing"]:
        return (
            f"{titre}<p>✅ {esc(t('Filestore OK:'))} {rec['placed']}"
            f"/{rec['expected']} {esc(t('file(s) in place'))}{base}</p>"
        )
    lignes = [
        (
            t("In place at restore"),
            f"{rec['placed']}/{rec['expected']}",
        ),
        (t("In a nested filestore Odoo never reads"), rec["nested"]),
        (t("Never landed"), rec["missing"]),
    ]
    if rec["nested_in_backup"]:
        lignes.insert(
            2,
            (
                t("Already nested inside the backup itself"),
                rec["nested_in_backup"],
            ),
        )
    tidy = rec["tidy"]
    if tidy:
        if tidy["asked"]:
            how = tidy["how"]
            comment = t(ANSWER_HOW[how]) if how in ANSWER_HOW else how
            reponse = tidy["answer"] or "y"
            lignes.append(
                (
                    t("Tidy now?"),
                    f"{reponse} ({comment})" if comment else reponse,
                )
            )
        elif tidy["skipped"]:
            lignes.append(
                (
                    t("Tidy now?"),
                    t(TIDY_SKIPPED.get(tidy["skipped"], tidy["skipped"])),
                )
            )
        elif not tidy["error"]:
            lignes.append(
                (
                    t("Tidy now?"),
                    t(
                        "Nothing to tidy: each nested file differs from"
                        " the one in place"
                    ),
                )
            )
        if tidy["moved"] is not None:
            lignes.append(
                (
                    t("Tidied"),
                    f"{tidy['moved']} {t('moved up')}, {tidy['removed']}"
                    f" {t('duplicate(s) removed')}",
                )
            )
        if tidy["error"]:
            lignes.append((t("Tidying failed:"), tidy["error"]))
    if rec["after"]:
        lignes.append(
            (
                t("In place after tidying"),
                f"{fin['placed']}/{fin['expected']}",
            )
        )
        lignes.append(
            (t("Still nested after tidying"), fin["nested"]),
        )
    classe = "" if not fin["nested"] and not fin["missing"] else "s-modified"
    return (
        f"<h3 class='{classe}'>{esc(t('Filestore at restore'))}</h3>"
        f"<p class='sub'>{esc(t('Attachment files of the backup checked'))}"
        f" {esc(t('on disk after the restore'))}{base}</p><table>"
        + "".join(
            f"<tr><th>{esc(cle)}</th><td>{esc(valeur)}</td></tr>"
            for cle, valeur in lignes
        )
        + "</table>"
    )


def outbound_section(progression, database):
    """Le relevé de sûreté des envois de la base migrée (outbound_report),
    contre la référence prise après la restauration ; le journal du verrou
    est lu depuis le début de cette tentative."""
    import datetime

    depuis = 0.0
    try:
        depuis = datetime.datetime.fromisoformat(
            str(progression.get("date_create"))
        ).timestamp()
    except (TypeError, ValueError):
        pass
    return outbound_report.final(
        database,
        progression.get("outbound_baseline") or {},
        os.path.join("private", "migration", "outbound_guard.jsonl"),
        depuis,
    )


OUTBOUND_INTRO = (
    "During the migration, every Odoo process runs with outbound mail, mail"
    " fetching, backups and scheduled actions blocked, and without outbound"
    " network when the host allows it. What follows is what the migrated"
    " database would do at go-live: queued mail, overdue scheduled actions,"
    " active mail servers and backups. Nothing here is changed by the tool:"
    " decide at cut-over."
)

OUTBOUND_VERDICT = {
    "ok": "Nothing was sent during the migration",
    "warn": "To check: the guard or the network cut is not proven",
    "fail": "Mail was sent, or a send was attempted, during the migration",
}


def outbound_html(report):
    """La section de sûreté des envois ; un échec ou un doute est surligné."""
    d = report.get("outbound") or {}
    if not d:
        return ""
    verdict = d.get("verdict") or "warn"
    classe = "" if verdict == "ok" else " class='s-modified'"
    journal = d.get("journal") or {}
    base = d.get("baseline") or {}

    def etats(dct):
        return ", ".join(f"{k} {v}" for k, v in sorted((dct or {}).items())) or "0"

    def serveurs(cle):
        avant, apres = base.get(cle), d.get(cle)
        texte = "-" if apres in (None, -1) else str(apres)
        if avant not in (None, -1) and avant != apres:
            texte += f" ({t('was')} {avant})"
        return texte

    reseau = {
        "armed": t("cut"),
        "unavailable": f"{t('NOT cut')} — {journal.get('reason') or ''}",
    }.get(journal.get("netns"), t("unknown"))
    lignes = [
        (t("Mail created during the migration"), etats(d.get("created"))),
        (t("Mail inherited from the backup"), etats(d.get("inherited"))),
        (
            t("Outgoing mail, sent at go-live"),
            etats(d.get("outgoing_models")),
        ),
        (
            t("Overdue scheduled actions, run at go-live"),
            f"{len(d.get('overdue_crons') or [])} : "
            + ", ".join(d.get("overdue_crons") or []),
        ),
        (t("Active mail servers"), serveurs("mail_servers")),
        (t("Active mail fetching servers"), serveurs("fetchmail_servers")),
        (t("Backup destinations"), serveurs("backups")),
        (t("Odoo processes armed by the guard"), str(journal.get("armed", 0))),
        (t("Blocked by the guard"), etats(journal.get("events"))),
        (t("Outbound network"), reseau),
    ]
    if d.get("error"):
        lignes.append((t("Check failed"), d["error"]))
    return (
        f"<h2 id='outbound'>{esc(t('Outbound safety'))}</h2>"
        f"<p class='sub'>{esc(t(OUTBOUND_INTRO))}</p>"
        f"<p{classe}><strong>{esc(t(OUTBOUND_VERDICT[verdict]))}</strong></p>"
        "<table>"
        + "".join(
            f"<tr><th>{esc(k)}</th><td>{esc(v)}</td></tr>" for k, v in lignes
        )
        + "</table>"
    )


def decisions_html(report):
    """La section des décisions : ce que la migration a choisi ou fait, et
    chaque question posée avec sa réponse, dans l'ordre."""
    d = report.get("decisions") or {}
    out = [
        f"<h2 id='decisions'>{esc(t('Decisions and answered questions'))}</h2>"
    ]
    oui, non = t("yes"), t("no")
    lignes = [
        (t("Target version"), d.get("target_version")),
        (t("Migrated database"), d.get("database")),
        (t("Backup restored"), d.get("migration_file")),
        (t("Final backup"), d.get("final_backup")),
        (t("Neutralized"), oui if d.get("neutralized") else non),
        (
            t("Themes uninstalled before migrating"),
            ", ".join(d.get("themes_removed") or [])
            or (oui if d.get("theme_uninstalled") else non),
        ),
        (
            t("Source photographed before the migration changed it"),
            (report.get("source") or {}).get("snapshot") or non,
        ),
    ]
    out.append(
        "<table>"
        + "".join(
            f"<tr><th>{esc(cle)}</th><td>{esc(valeur)}</td></tr>"
            for cle, valeur in lignes
            if valeur
        )
        + "</table>"
    )
    retires = d.get("uninstalled") or []
    if retires:
        out.append(
            f"<h3>{esc(t('Modules gone at each step'))} ({len(retires)})</h3>"
            f"<table><tr><th>{esc(t('Version'))}</th>"
            f"<th>{esc(t('Module'))}</th><th>{esc(t('Reason'))}</th></tr>"
            + "".join(
                f"<tr><td>{esc(r['step'])}</td>"
                f"<td><code>{esc(r['module'])}</code></td>"
                f"<td>{esc(r['reason'])}</td></tr>"
                for r in retires
            )
            + "</table>"
        )
    avec_code = d.get("lost_with_code") or []
    if avec_code:
        out.append(
            f"<h3 class='s-modified'>{esc(t('Lost modules that have code at'))}"
            f" {esc(t('the target'))} ({len(avec_code)})</h3>"
            f"<p class='sub'>{esc(t('Installed before, absent after, yet'))}"
            f" {esc(t('installable in the new version: to reinstall if'))}"
            f" {esc(t('their features are still needed.'))}</p><p>"
            + ", ".join(f"<code>{esc(m)}</code>" for m in avec_code)
            + "</p>"
        )
    resets = d.get("cow_resets") or []
    if resets:
        out.append(
            f"<h3>{esc(t('Website copies reset'))} ({len(resets)})</h3>"
            f"<table><tr><th>{esc(t('Database'))}</th><th>{esc(t('Copy'))}</th>"
            f"<th>{esc(t('Edits removed'))}</th><th>{esc(t('Backup'))}</th>"
            "</tr>"
            + "".join(
                f"<tr><td><code>{esc(r['database'])}</code></td>"
                f"<td><code>{esc(r['key'])}</code></td>"
                f"<td>{esc(r['removed_edits'])}</td>"
                f"<td><code>{esc(r['file'])}</code></td></tr>"
                for r in resets
            )
            + "</table>"
        )
    entete = d.get("header_demo") or []
    if entete or d.get("header_warnings"):
        out.append(
            f"<h3>{esc(t('Website header and demo content'))}</h3><ul>"
            + "".join(
                f"<li><code>{esc(a.get('database', ''))}</code>"
                f" {esc(a['site'])} — {esc(a['action'])}"
                f" <code>{esc(a['key'])}</code> {esc(a['reason'])}</li>"
                for a in entete
            )
            + "".join(
                f"<li class='s-modified'>{esc(w)}</li>"
                for w in d.get("header_warnings") or []
            )
            + "</ul>"
        )
    filestore = restore_filestore_html(d.get("restore_filestore"))
    if filestore:
        out.append(filestore)
    cles = d.get("foreign_keys") or []
    if cles:
        out.append(
            f"<h3>{esc(t('Foreign keys repaired'))} ({len(cles)})</h3>"
            f"<p class='sub'>{esc(t('Declared by Odoo, missing in'))}"
            f" {esc(t('PostgreSQL: orphan rows handled per the declared'))}"
            f" {esc(t('ondelete, then the key created.'))}</p>"
            f"<table><tr><th>{esc(t('Database'))}</th>"
            f"<th>{esc(t('Column'))}</th><th>{esc(t('Target'))}</th>"
            f"<th>{esc(t('On delete'))}</th>"
            f"<th>{esc(t('Orphan rows'))}</th><th>{esc(t('Action'))}</th>"
            "</tr>"
            + "".join(foreign_key_row_html(c) for c in cles)
            + "</table>"
        )
    refs = d.get("obsolete_model_refs") or []
    if refs:
        # Un relevé vide est une ligne du tableau, pas une automatisation.
        compte = sum(1 for r in refs if r["action"] != "nothing_found")
        out.append(
            f"<h3>{esc(t('Automations removed before the update'))}"
            f" ({compte})</h3>"
            f"<p class='sub'>{esc(t(OBSOLETE_REFS_INTRO))}</p>"
            f"<table><tr><th>{esc(t('Database'))}</th>"
            f"<th>{esc(t('Version'))}</th><th>{esc(t('Record'))}</th>"
            f"<th>{esc(t('Model'))}</th><th>{esc(t('Module'))}</th>"
            f"<th>{esc(t('Reason'))}</th><th>{esc(t('Action'))}</th></tr>"
            + "".join(obsolete_model_ref_row_html(r) for r in refs)
            + "</table>"
        )
    langues = d.get("lang_code_repair") or []
    if langues:
        compte = sum(1 for r in langues if r["action"] != "nothing_found")
        out.append(
            f"<h3>{esc(t('Language codes repaired before OpenUpgrade'))}"
            f" ({compte})</h3>"
            f"<p class='sub'>{esc(t(LANG_REPAIR_INTRO))}</p>"
            f"<table><tr><th>{esc(t('Database'))}</th>"
            f"<th>{esc(t('Version'))}</th><th>{esc(t('Language'))}</th>"
            f"<th>{esc(t('Action'))}</th></tr>"
            + "".join(lang_code_repair_row_html(r) for r in langues)
            + "</table>"
        )
    colonnes = d.get("company_dependent_columns") or []
    if colonnes:
        compte = sum(1 for r in colonnes if r["action"] != "nothing_found")
        out.append(
            f"<h3>{esc(t('Company-dependent columns set aside'))}"
            f" ({compte})</h3>"
            f"<p class='sub'>{esc(t(COMPANY_DEPENDENT_INTRO))}</p>"
            f"<table><tr><th>{esc(t('Database'))}</th>"
            f"<th>{esc(t('Version'))}</th><th>{esc(t('Column'))}</th>"
            f"<th>{esc(t('Action'))}</th></tr>"
            + "".join(company_dependent_column_row_html(r) for r in colonnes)
            + "</table>"
        )
    paquets = d.get("python_dependencies") or []
    if paquets:
        out.append(
            f"<h3>{esc(t('Python packages installed in the target venv'))}"
            f" ({len(paquets)})</h3>"
            f"<p class='sub'>{esc(t(PYTHON_DEPENDENCIES_INTRO))}</p>"
            f"<table><tr><th>{esc(t('Database'))}</th>"
            f"<th>{esc(t('Version'))}</th><th>{esc(t('Module'))}</th>"
            f"<th>{esc(t('Package'))}</th>"
            f"<th>{esc(t('Action'))}</th></tr>"
            + "".join(python_dependency_row_html(r) for r in paquets)
            + "</table>"
        )
    cles = d.get("primary_keys_restored") or []
    if cles:
        out.append(
            f"<h3>{esc(t('Primary keys restored'))} ({len(cles)})</h3>"
            f"<p class='sub'>{esc(t(PRIMARY_KEYS_INTRO))}</p>"
            f"<table><tr><th>{esc(t('Database'))}</th>"
            f"<th>{esc(t('Table'))}</th>"
            f"<th>{esc(t('Action'))}</th></tr>"
            + "".join(primary_key_row_html(r) for r in cles)
            + "</table>"
        )
    orphelines = d.get("orphan_views") or []
    if orphelines:
        compte = sum(1 for r in orphelines if r["action"] != "nothing_found")
        out.append(
            f"<h3>{esc(t('Views no longer declared, deactivated'))}"
            f" ({compte})</h3>"
            f"<p class='sub'>{esc(t(ORPHAN_VIEWS_INTRO))}</p>"
            f"<table><tr><th>{esc(t('Database'))}</th>"
            f"<th>{esc(t('Version'))}</th><th>{esc(t('View'))}</th>"
            f"<th>{esc(t('Action'))}</th></tr>"
            + "".join(orphan_view_row_html(r) for r in orphelines)
            + "</table>"
        )
    uniques = d.get("unique_duplicates") or []
    if uniques:
        compte = sum(1 for r in uniques if r["action"] != "nothing_found")
        out.append(
            f"<h3>{esc(t('Duplicates repaired under a unique constraint'))}"
            f" ({compte})</h3>"
            f"<p class='sub'>{esc(t(UNIQUE_DUPLICATES_INTRO))}</p>"
            f"<table><tr><th>{esc(t('Database'))}</th>"
            f"<th>{esc(t('Version'))}</th><th>{esc(t('Constraint'))}</th>"
            f"<th>{esc(t('Action'))}</th></tr>"
            + "".join(unique_duplicate_row_html(r) for r in uniques)
            + "</table>"
        )
    greffes = d.get("cow_block_grafts") or []
    if greffes:
        compte = sum(1 for r in greffes if r["action"] != "nothing_found")
        out.append(
            f"<h3>{esc(t('Blocks grafted into website copies'))}"
            f" ({compte})</h3>"
            f"<p class='sub'>{esc(t(COW_GRAFT_INTRO))}</p>"
            f"<table><tr><th>{esc(t('Database'))}</th>"
            f"<th>{esc(t('Version'))}</th><th>{esc(t('View'))}</th>"
            f"<th>{esc(t('Method'))}</th><th>{esc(t('Action'))}</th></tr>"
            + "".join(cow_block_graft_row_html(r) for r in greffes)
            + "</table>"
        )
    renommes = d.get("view_field_renames") or []
    if renommes:
        compte = sum(1 for r in renommes if r["action"] != "nothing_found")
        out.append(
            f"<h3>{esc(t('Renamed fields in customized views'))}"
            f" ({compte})</h3>"
            f"<p class='sub'>{esc(t(VIEW_RENAMES_INTRO))}</p>"
            f"<table><tr><th>{esc(t('Database'))}</th>"
            f"<th>{esc(t('Version'))}</th><th>{esc(t('View'))}</th>"
            f"<th>{esc(t('Field'))}</th><th>{esc(t('Model'))}</th>"
            f"<th>{esc(t('Where'))}</th><th>{esc(t('Action'))}</th></tr>"
            + "".join(view_field_rename_row_html(r) for r in renommes)
            + "</table>"
        )
    actions = d.get("module_actions") or []
    if actions:
        out.append(
            f"<h3>{esc(t('Modules handled by the migration tool'))}"
            f" ({len(actions)})</h3>"
            f"<table><tr><th>{esc(t('Version'))}</th>"
            f"<th>{esc(t('Module'))}</th><th>{esc(t('Action'))}</th>"
            f"<th>{esc(t('Detail'))}</th></tr>"
            + "".join(
                f"<tr{' class=s-error' if a['action'] == 'not_loaded' else ''}>"
                f"<td>{esc(a['step'])}</td>"
                f"<td><code>{esc(a['module'])}</code></td>"
                f"<td>{esc(t(a['label']))}</td>"
                f"<td>{esc(a['detail'])}</td></tr>"
                for a in actions
            )
            + "</table>"
        )
    echecs = d.get("failed_events") or []
    if echecs:
        out.append(
            f"<h3 class='s-error'>{esc(t('Failures recorded'))}"
            f" ({len(echecs)})</h3>"
            f"<table><tr><th>{esc(t('When'))}</th><th>{esc(t('Step'))}</th>"
            f"<th>{esc(t('Tool or command'))}</th><th>{esc(t('Status'))}</th>"
            "</tr>"
            + "".join(
                f"<tr><td>{esc(e['at'])}</td><td>{esc(e['step'])}</td>"
                f"<td><code>{esc(e['name'])}</code></td>"
                f"<td>{esc(e['status'])}</td></tr>"
                for e in echecs
            )
            + "</table>"
        )
    reponses = d.get("answers") or []
    out.append(f"<h3>{esc(t('Answered questions'))} ({len(reponses)})</h3>")
    if not reponses:
        out.append(f"<p>{esc(t('No answer journal for this migration.'))}</p>")
        return "\n".join(out)
    out.append(
        f"<table><tr><th>{esc(t('When'))}</th>"
        f"<th>{esc(t('Question asked'))}</th>"
        f"<th>{esc(t('Answer'))}</th><th>{esc(t('How'))}</th></tr>"
    )
    for r in reponses:
        reponse = r["answer"] or r["default"]
        out.append(
            f"<tr><td>{esc(r['time'])}</td><td>{esc(r['prompt'])}</td>"
            f"<td><code>{esc(reponse)}</code></td>"
            f"<td>{esc(t(ANSWER_HOW.get(r['how'], 'typed')))}</td></tr>"
        )
    out.append("</table>")
    return "\n".join(out)


def languages_html(report):
    """Les langues comparées et, à plusieurs, les comptes par langue."""
    lst_lang = report.get("languages") or []
    if not lst_lang:
        return ""
    out = [
        f"<p class='sub'>{esc(t('Languages compared:'))}"
        f" {esc(', '.join(lst_lang))}</p>"
    ]
    if len(lst_lang) < 2:
        return "".join(out)
    out.append(
        f"<table><tr><th>{esc(t('Language'))}</th>"
        + "".join(
            f"<th>{esc(t(STATE_LABEL[state]))}</th>" for state in STATE_ORDER
        )
        + "</tr>"
    )
    for lang in lst_lang:
        compte = {state: 0 for state in STATE_ORDER}
        for item in report["entries"]:
            if item.get("lang") == lang:
                compte[item["state"]] += 1
        out.append(
            f"<tr><td>{esc(lang)}</td>"
            + "".join(
                f"<td class='s-{state}'>{compte[state]}</td>"
                for state in STATE_ORDER
            )
            + "</tr>"
        )
    out.append("</table>")
    return "".join(out)


def changes_by_hop_html(report):
    """Les pages qui changent à chaque palier : où chercher une cause."""
    par_version = {}
    for item in report["entries"]:
        for etape in (item.get("timeline") or [])[1:]:
            if etape["changes"]:
                chemin = item["path"]
                if item.get("lang") and len(report.get("languages") or []) > 1:
                    chemin = f"{chemin} ({item['lang']})"
                par_version.setdefault(etape["version"], []).append(
                    (chemin, etape["changes"])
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


def view_error_kind_label(kind):
    """Le libellé traduit d'un type de problème de vue."""
    return {
        "not_located": t("Not found in the parent view"),
        "field_missing": t("Missing field"),
        "attrs_states": t("attrs and states no longer used"),
        "invalid_action": t("Invalid action"),
        "private_action": t("Private method on a button"),
        "group_missing": t("Missing group"),
        "deprecated_active_id": t("Deprecated active_id"),
    }.get(kind) or t("Other")


def view_errors_by_hop_html(report):
    """Les problèmes de vues journalisés par OpenUpgrade, palier par
    palier : un tableau des comptes, puis le détail de chaque palier.

    Lit report["view_errors"] ({version: résumé} de
    view_error_log.scan_step_logs), absent d'un rapport plus ancien. Une
    version sans résumé n'a pas de journal lu ; une version que la
    migration ne journalise pas le dit au lieu d'afficher 0.
    """
    donnees = report.get("view_errors") or {}
    out = [
        f"<h3 id='view-errors'>{esc(t('View problems at each version'))}</h3>"
        f"<p class='sub'>{esc(t('Logged by Odoo during each migration hop'))}"
        f" {esc(t('without stopping it: views to check after the migration.'))}"
        "</p>"
    ]
    if not donnees:
        out.append(f"<p>{esc(t('No migration step log found.'))}</p>")
        return "".join(out)
    versions = list(report.get("hops") or [])
    cible = (report.get("target") or {}).get("version")
    if cible:
        versions.append(cible)
    versions += [v for v in donnees if v not in versions]
    versions.sort(
        key=lambda v: float(v) if re.match(r"^\d+(\.\d+)?$", v) else 0
    )
    kinds = [
        k
        for k in view_error_log.KIND_ORDER
        if any((d.get("by_kind") or {}).get(k) for d in donnees.values())
    ]
    colonnes = 3 + len(kinds)
    out.append(
        f"<table><tr><th>{esc(t('Version'))}</th>"
        f"<th>{esc(t('Total'))}</th><th>{esc(t('Distinct'))}</th>"
        + "".join(f"<th>{esc(view_error_kind_label(k))}</th>" for k in kinds)
        + f"<th>{esc(t('Attempts'))}</th></tr>"
    )
    for version in versions:
        d = donnees.get(version)
        if d is None:
            out.append(
                f"<tr><td>{esc(version)}</td><td colspan='{colonnes}'>"
                f"{esc(t('no step log'))}</td></tr>"
            )
        elif not d.get("logged", True):
            out.append(
                f"<tr><td>{esc(version)}</td><td colspan='{colonnes}'>"
                f"{esc(t('not logged by OpenUpgrade'))}"
                f" {esc(version.split('.')[0])}</td></tr>"
            )
        else:
            par_kind = d.get("by_kind") or {}
            out.append(
                f"<tr><td>{esc(version)}</td><td>{esc(d.get('total', 0))}</td>"
                f"<td>{esc(d.get('distinct', 0))}</td>"
                + "".join(f"<td>{esc(par_kind.get(k, 0))}</td>" for k in kinds)
                + f"<td>{esc(d.get('attempts', 0))}</td></tr>"
            )
    out.append("</table>")
    for version in versions:
        d = donnees.get(version) or {}
        if not d.get("rows"):
            continue
        out.append(
            f"<details><summary>Odoo {esc(version)} — {esc(d.get('total', 0))}"
            f" {esc(t('problems'))}, {esc(d.get('distinct', 0))}"
            f" {esc(t('distinct (problems)'))}</summary>"
            f"<table><tr><th>{esc(t('View'))}</th><th>{esc(t('Model'))}</th>"
            f"<th>{esc(t('Kind'))}</th><th>{esc(t('Message'))}</th>"
            f"<th>{esc(t('Count'))}</th></tr>"
        )
        for row in d["rows"]:
            out.append(
                f"<tr><td><code>{esc(row.get('view') or '—')}</code></td>"
                f"<td><code>{esc(row.get('model') or '—')}</code></td>"
                f"<td>{esc(view_error_kind_label(row.get('kind')))}</td>"
                f"<td><code>{esc(row.get('message'))}</code></td>"
                f"<td>{esc(row.get('count', 0))}</td></tr>"
            )
        out.append("</table>")
        if d.get("dropped"):
            out.append(
                f"<p class='sub'>{esc(d['dropped'])}"
                f" {esc(t('more distinct problems not shown.'))}</p>"
            )
        out.append("</details>")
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
        f"<a href='#reinstalled'>{esc(t('Modules reinstalled'))}</a>"
        f"<a href='#decisions'>{esc(t('Decisions'))}</a>"
        f"<a href='#migration'>{esc(t('Migration details'))}</a>"
        f"<a href='#view-errors'>{esc(t('View problems'))}</a>"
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
    out.append(languages_html(report))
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

    # Plusieurs langues : chaque page porte la sienne.
    lst_lang = report.get("languages") or []
    defaut = lst_lang[0] if len(lst_lang) > 1 else None

    # À revoir
    a_revoir = sum(1 for item in entries if to_review(item))
    out.append(
        f"<h2 id='todo'>{esc(t('To review'))} ({a_revoir})</h2>"
        "<ol class='todo'>"
    )
    for index, item in enumerate(entries):
        if not to_review(item):
            continue
        cle = esc(entry_key(item, index, defaut))
        cible = (
            f" → {esc(item['new_path'])}"
            if item.get("new_path") and item["new_path"] != item["path"]
            else ""
        )
        out.append(
            f"<li data-page='{cle}'><span class='badge s-{item['state']}'>"
            f"{esc(t(STATE_LABEL[item['state']]))}</span>"
            f" <a href='#p{index}'>{esc(item['path'])}{cible}</a>"
            f"{lang_html(item, defaut)}</li>"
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
        out.append(
            page_card(item, index, label_old, label_new, mobile, defaut)
        )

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

    out.append(reinstalled_html(report))
    out.append(outbound_html(report))
    out.append(decisions_html(report))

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
    out.append(view_errors_by_hop_html(report))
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
    langues = languages_option(config)
    source, photo = None, None
    if not getattr(config, "fresh_source", False):
        source, photo = load_snapshot(out_dir, config.source)
    if source is not None:
        log(
            f"✅ {t('Source taken from the snapshot made before the')}"
            f" {t('migration changed it:')} {photo}"
        )
    else:
        source = crawl_source(
            config, config.source, versions["source"], settings, out_dir, log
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
        extra=list(
            dict.fromkeys(p["path"] for p in source["pages"] if is_ok(p))
        ),
        backoffice=not config.no_backoffice,
        languages=langues,
    )
    lst_lang = list(source.get("languages") or [])
    lst_lang += [
        lang for lang in target.get("languages") or [] if lang not in lst_lang
    ]
    entries = compare_by_lang(source["pages"], target["pages"], lst_lang)
    add_visual(entries, out_dir)
    hops, hop_modules = [], []
    if not config.no_hops:
        paths = sorted({e["path"] for e in entries if e.get("path")})
        for version, database in intermediate_databases(
            config.source, config.target
        ):
            hop_modules.append(
                (version, version, installed_modules(database), database)
            )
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
                        languages=langues,
                    )
                )
            except RuntimeError as exc:
                log(f"⚠ {database} : {exc}")
    else:
        hop_modules = [
            (version, version, installed_modules(database), database)
            for version, database in intermediate_databases(
                config.source, config.target
            )
        ]
    add_timeline(entries, source, hops, target, out_dir)
    sitewide = split_sitewide(entries)
    report_path = os.path.join(out_dir, "report.json")
    script = "./script/odoo/migration/report_migration.py"
    defaut = lst_lang[0] if lst_lang else None
    modules = compare_modules(
        source["modules"],
        target["modules"],
        successors(versions["source"], versions["target"]),
    )
    # Les modules de chaque étape : la source photographiée (avant le
    # retrait du thème et des modules de l'étape 1), la source telle
    # qu'elle est, chaque palier, la cible.
    chain = []
    if photo:
        chain.append(
            (
                f"{versions['source']} ({t('snapshot')})",
                versions["source"],
                source["modules"],
                config.source,
            )
        )
    chain.append(
        (
            versions["source"],
            versions["source"],
            installed_modules(config.source),
            config.source,
        )
    )
    chain += hop_modules
    chain.append(
        (
            versions["target"],
            versions["target"],
            target["modules"],
            config.target,
        )
    )
    progression, answers, progression_path = migration_state(
        config.source, checkout=getattr(config, "checkout", None)
    )
    report = {
        "generated": datetime.datetime.now().strftime("%Y-%m-%d %H:%M"),
        "mobile": mobile,
        "source": {
            **{k: source[k] for k in ("version", "database")},
            "snapshot": photo,
        },
        "target": {k: target[k] for k in ("version", "database")},
        "languages": lst_lang,
        "entries": entries,
        "hops": [h["version"] for h in hops],
        "view_errors": view_error_log.scan_step_logs(
            step_log_dir(config.source, progression_path)
        ),
        "sitewide": sitewide,
        "menus": compare_menus(source["menus"], target["menus"]),
        "apps": compare_apps(source.get("apps"), target.get("apps")),
        "backoffice_checks": compare_backoffice_checks(
            source.get("backoffice_checks"), target.get("backoffice_checks")
        ),
        "modules": modules,
        "reinstalled": reinstalled_rows(progression, target["modules"]),
        "decisions": decisions(
            progression,
            answers,
            chain,
            config.source,
            config.target,
            versions["target"],
            modules[0],
            snapshot=bool(photo),
        ),
        "progression": progression_path,
        "outbound": outbound_section(progression, config.target),
        "cow_history": cow_history(config.target),
        "put_aside": put_aside_views(config.target),
        "redirects": proposed_redirects(primary_entries(entries, defaut)),
        "restorable": mark_restorable(
            primary_entries(entries, defaut), config.source, report_path
        ),
        "theme": {
            **source_theme(
                config.source, settings, versions["source"], versions["target"]
            ),
            "target": read_palette(config.target, settings, custom_only=True),
            "target_values": read_user_values(config.target, settings),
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
        "--languages",
        help="comma-separated Odoo language codes to crawl (default: every"
        " language of the websites)",
    )
    parser.add_argument(
        "--snapshot-source",
        metavar="DATABASE",
        help="crawl only this source database and keep it as the report's"
        " reference, before the migration changes it (theme, modules)",
    )
    parser.add_argument(
        "--fresh-source",
        action="store_true",
        help="crawl the source again even when a snapshot of it exists",
    )
    parser.add_argument(
        "--checkout",
        help="checkout where the migration ran, to read its progression and"
        " answers (default: this one, then the working checkouts)",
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
    if config.snapshot_source:
        try:
            chemin = snapshot_source(config)
        except RuntimeError as exc:
            print(f"❌ {exc}")
            return 2
        print(f"✅ -> {t('Source snapshot written:')} {chemin}")
        return 0
    if not (config.source and config.target):
        parser.error("--source and --target are required")
    try:
        index, report = build(config)
    except RuntimeError as exc:
        print(f"❌ {exc}")
        return 2
    a_revoir = sum(1 for e in report["entries"] if to_review(e))
    print(
        f"✅ -> {t('Migration report written:')} {index}"
        f" ({len(report['entries'])} {t('page(s)')}, {a_revoir}"
        f" {t('to review')})"
    )
    return 0


if __name__ == "__main__":
    # Ici et non dans main() : main() sert aussi de bibliothèque. Un
    # SIGTERM ou un SIGHUP déroule ainsi le finally qui arrête Odoo.
    lib_processus.sortir_sur_signal()
    sys.exit(main())
