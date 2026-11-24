#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Schéma pur de la configuration d'une instance Dolibarr.

Une configuration est un dict dont toutes les clés existent toujours
(empty) : société, pays, région, devise, langue, assujettissement à la TVA,
modules, API, jeu de démonstration. Une valeur vide veut dire « ne pas
toucher » : effective ne remplit devise et langue que si elles sont vides et
que le pays est connu, et ne remplace jamais une valeur saisie.

encode produit du base64 standard d'un JSON compact trié : l'alphabet
A-Za-z0-9+/= ne contient pas « _ », que les noms de formulaire et les
séparateurs de ligne de commande utilisent. La dernière saisie vit sous
$XDG_STATE_HOME (ou ~/.local/state), dossier 0700, fichier 0600 : elle porte
les coordonnées d'une société.

Rien ici ne lance de commande ni n'écrit hors de save_last.
"""

import base64
import json
import os
import re

COMPANY_FIELDS = ("name", "address", "zip", "town", "email", "phone", "web")
DEMO_CHOICES = ("none", "generated", "official")

_COMMERCIAL = (
    "societe",
    "product",
    "propale",
    "commande",
    "facture",
    "banque",
)
PRESETS = {
    "minimal": ("societe",),
    "commercial": _COMMERCIAL,
    "complete": _COMMERCIAL + ("stock", "projet", "agenda", "fournisseur"),
}

# pays -> (devise, langue) ; une région peut affiner la langue (_lang_for).
COUNTRY_DEFAULTS = {
    "CA": ("CAD", "en_CA"),
    "US": ("USD", "en_US"),
    "FR": ("EUR", "fr_FR"),
    "BE": ("EUR", "fr_BE"),
    "CH": ("CHF", "fr_CH"),
}

FICTIVE = {
    "company": {
        "name": "Boulangerie Zéphyrine Quenelle inc.",
        "address": "12 rue des Tilleuls",
        "zip": "G1A 0A1",
        "town": "Québec",
        "email": "contact@exemple.invalid",
        "phone": "418 555 0100",
        "web": "https://exemple.invalid",
    },
    "country": "CA",
    "state": "QC",
    "modules": {"preset": "commercial", "extra": []},
}

_RE_COUNTRY = re.compile(r"^[A-Z]{2}$")
_RE_STATE = re.compile(r"^[A-Z0-9-]{1,6}$")
_RE_CURRENCY = re.compile(r"^[A-Z]{3}$")
_RE_LANG = re.compile(r"^[a-z]{2}_[A-Z]{2}$")
_RE_MODULE = re.compile(r"^[a-z][a-z0-9_]{1,40}$")
_RE_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+$")
_RE_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def t(key):
    """Traduction si l'outillage TODO est là ; la clé sinon."""
    try:
        from script.todo.todo_i18n import t as _t
    except Exception:
        return key
    return _t(key)


def empty():
    """Configuration vierge, toutes les clés présentes."""
    return {
        "company": {k: "" for k in COMPANY_FIELDS},
        "country": "",
        "state": "",
        "currency": "",
        "lang": "",
        "vat_subject": True,
        "modules": {"preset": "", "extra": []},
        "api": False,
        "demo": "none",
    }


def _s(value):
    return value.strip() if isinstance(value, str) else value


def normalize(raw):
    """empty() recouvert par raw : textes rognés, codes en majuscules,
    modules en minuscules sans doublon. Les clés inconnues sont ignorées."""
    cfg = empty()
    raw = raw if isinstance(raw, dict) else {}
    company = raw.get("company")
    if isinstance(company, dict):
        for k in COMPANY_FIELDS:
            if k in company:
                cfg["company"][k] = _s(company[k])
    for k in ("country", "state", "currency"):
        if k in raw:
            v = _s(raw[k])
            cfg[k] = v.upper() if isinstance(v, str) else v
    if "lang" in raw:
        cfg["lang"] = _s(raw["lang"])
    if "demo" in raw:
        cfg["demo"] = _s(raw["demo"])
    for k in ("vat_subject", "api"):
        if k in raw:
            cfg[k] = raw[k]
    modules = raw.get("modules")
    if isinstance(modules, dict):
        cfg["modules"]["preset"] = _s(modules.get("preset", ""))
        extra = modules.get("extra", [])
        if isinstance(extra, str):
            extra = [extra]
        seen = []
        for name in extra if isinstance(extra, (list, tuple)) else []:
            name = _s(name)
            name = name.lower() if isinstance(name, str) else name
            if name not in seen:
                seen.append(name)
        cfg["modules"]["extra"] = seen
    return cfg


def _bad(name):
    return t("Invalid value for « %s ».") % name


def validate(cfg):
    """Messages traduits, un par valeur refusée ; [] quand tout est valide."""
    errors = []

    def check(name, value, regex):
        if value != "" and not (isinstance(value, str) and regex.match(value)):
            errors.append(_bad(name))

    company = cfg.get("company", {})
    if not isinstance(company, dict):
        errors.append(_bad("company"))
        company = {}
    for k in COMPANY_FIELDS:
        v = company.get(k, "")
        if (
            not isinstance(v, str)
            or len(v) > 255
            or _RE_CONTROL.search(v)
            or (k == "email" and v and not _RE_EMAIL.match(v))
        ):
            errors.append(_bad("company." + k))
    check("country", cfg.get("country", ""), _RE_COUNTRY)
    check("state", cfg.get("state", ""), _RE_STATE)
    check("currency", cfg.get("currency", ""), _RE_CURRENCY)
    check("lang", cfg.get("lang", ""), _RE_LANG)
    if cfg.get("demo") not in DEMO_CHOICES:
        errors.append(_bad("demo"))
    for k in ("vat_subject", "api"):
        if not isinstance(cfg.get(k), bool):
            errors.append(_bad(k))
    modules = cfg.get("modules", {})
    if not isinstance(modules, dict):
        errors.append(_bad("modules"))
        return errors
    preset = modules.get("preset", "")
    if preset != "" and not (isinstance(preset, str) and preset in PRESETS):
        errors.append(_bad("modules.preset"))
    extra = modules.get("extra", [])
    if not isinstance(extra, list) or not all(
        isinstance(n, str) and _RE_MODULE.match(n) for n in extra
    ):
        errors.append(_bad("modules.extra"))
    return errors


def effective(cfg):
    """Copie où devise et langue vides suivent le pays, s'il est connu."""
    out = json.loads(json.dumps(cfg))
    default = COUNTRY_DEFAULTS.get(out.get("country", ""))
    if default:
        currency, lang = default
        if out.get("country") == "CA" and out.get("state") == "QC":
            lang = "fr_CA"
        if not out.get("currency"):
            out["currency"] = currency
        if not out.get("lang"):
            out["lang"] = lang
    return out


def modules_of(cfg):
    """Modules du préréglage puis les supplémentaires, ordre gardé."""
    modules = cfg.get("modules", {})
    names = list(PRESETS.get(modules.get("preset", ""), ()))
    for name in modules.get("extra", []):
        if name not in names:
            names.append(name)
    return names


def encode(cfg):
    raw = json.dumps(cfg, sort_keys=True, separators=(",", ":"))
    return base64.b64encode(raw.encode("utf-8")).decode("ascii")


def decode(text):
    return json.loads(base64.b64decode(text.encode("ascii")).decode("utf-8"))


def summary(cfg):
    """Une ligne : société, pays[-région], préréglage(+n), API, démo."""
    place = cfg.get("country", "")
    if cfg.get("state"):
        place += "-" + cfg["state"]
    modules = cfg.get("modules", {})
    mods = modules.get("preset", "")
    if modules.get("extra"):
        mods += "+%d" % len(modules["extra"])
    parts = [cfg.get("company", {}).get("name", ""), place, mods]
    if cfg.get("api"):
        parts.append("API")
    if cfg.get("demo", "none") != "none":
        parts.append(cfg["demo"])
    return " · ".join(p for p in parts if p).replace("\n", " ")


def last_path(environ=None):
    environ = os.environ if environ is None else environ
    base = environ.get("XDG_STATE_HOME") or os.path.join(
        os.path.expanduser("~"), ".local", "state"
    )
    return os.path.join(base, "erplibre", "todo", "dolibarr_setup.json")


def load_last(environ=None):
    """Dernière saisie normalisée, ou None si absente ou illisible."""
    try:
        with open(last_path(environ), encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return None
    return normalize(raw) if isinstance(raw, dict) else None


def save_last(cfg, environ=None):
    """Écrit la saisie (dossier 0700, fichier 0600) ; rend le chemin."""
    path = last_path(environ)
    folder = os.path.dirname(path)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    os.chmod(folder, 0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, ensure_ascii=False, indent=2, sort_keys=True)
    os.chmod(path, 0o600)
    return path


def initial(environ=None):
    """Dernière saisie, sinon la société fictive dans le pays de $LANG."""
    last = load_last(environ)
    if last is not None:
        return last
    environ = os.environ if environ is None else environ
    match = re.match(r"^[a-z]{2}_([A-Z]{2})", environ.get("LANG", ""))
    cfg = normalize(FICTIVE)
    if match:
        cfg["country"] = match.group(1)
        if cfg["country"] != FICTIVE["country"]:
            cfg["state"] = ""
    else:
        cfg["country"] = "CA"
    return cfg
