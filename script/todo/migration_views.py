#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les vues modifiées d'une migration — les copies COW de site — lues dans
les instantanés que la migration prend avant et après chaque palier.

snapshot_cow_views.py écrit, pour chaque palier N, deux fichiers sous
private/odoo/migration/<base>_upgrade_N/cow_snapshots/ : before_N.json et
after_N.json. Chacun liste les vues dont website_id est posé, arch
comprise, et, depuis qu'il la relève, l'arch de la vue standard de même
clé (std_arch_db).

Une vue se suit d'un instantané à l'autre par sa CLÉ et son site, pas par
son id : un palier supprime et recrée des copies sous un nouvel id, et
l'archivage de l'outil renomme la clé en « zz_cow_archive.<clé> ».

Entre deux instantanés, ce qui change est attribué :
  before_N → after_N       au palier N (OpenUpgrade et la montée de version)
  after_N  → before_N+1    à l'outil, en préparant le palier N+1
"""

import difflib
import glob
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
)

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key):
        return key


ARCHIVE_PREFIX = "zz_cow_archive."
RE_LABEL = re.compile(r"^(before|after)_(\d+)$")

# {chemin: (mtime, contenu)} : un instantané pèse jusqu'à quelques Mo et
# l'onglet se relit à chaque rafraîchissement du tableau de bord.
_CACHE = {}


def snapshot_files(database, racine="."):
    """[(version, phase, chemin)] des instantanés de la migration de
    database, dans l'ordre : before_13, after_13, before_14…

    database est le nom de la session, sans suffixe : la base migrée
    s'appelle <database>_neutralize_upgrade_N, ou <database>_upgrade_N en
    production."""
    lst = []
    for motif in (f"{database}_upgrade_*", f"{database}_neutralize_upgrade_*"):
        for chemin in glob.glob(
            os.path.join(
                racine,
                "private",
                "odoo",
                "migration",
                motif,
                "cow_snapshots",
                "*.json",
            )
        ):
            m = RE_LABEL.match(os.path.basename(chemin)[: -len(".json")])
            if m:
                lst.append((int(m.group(2)), m.group(1), chemin))
    return sorted(set(lst), key=lambda x: (x[0], x[1] == "after"))


def load(chemin):
    """Le contenu d'un instantané, gardé en cache tant que le fichier ne
    change pas ; None s'il est illisible."""
    try:
        mtime = os.path.getmtime(chemin)
    except OSError:
        return None
    garde = _CACHE.get(chemin)
    if garde and garde[0] == mtime:
        return garde[1]
    try:
        with open(chemin, encoding="utf-8") as fh:
            contenu = json.load(fh)
    except (OSError, ValueError):
        return None
    _CACHE[chemin] = (mtime, contenu)
    return contenu


def label(version, phase):
    return f"{phase}_{version}"


def odoo_version(lab):
    """La version d'Odoo de la base photographiée : before_N la montre
    encore en N-1, after_N en N."""
    m = RE_LABEL.match(lab or "")
    if not m:
        return None
    return int(m.group(2)) - (1 if m.group(1) == "before" else 0)


def transition(precedent, suivant):
    """Le libellé de ce qui s'est passé entre deux instantanés."""
    (v1, p1), (v2, p2) = precedent, suivant
    if p1 == "before" and p2 == "after" and v1 == v2:
        return f"{t('hop')} {v2}"
    return f"{t('tool, before hop')} {v2}"


def base_key(key):
    """La clé d'origine d'une copie, sans le préfixe d'archivage."""
    key = key or ""
    return key[len(ARCHIVE_PREFIX) :] if key.startswith(ARCHIVE_PREFIX) else key


def arch_text(arch):
    """L'arch en texte : Odoo 16 et suivants la gardent en jsonb traduit
    ({"en_US": "…", "fr_FR": "…"}), dont on prend l'anglais."""
    arch = arch or ""
    if arch.startswith("{"):
        try:
            dct = json.loads(arch)
        except ValueError:
            return arch
        if isinstance(dct, dict) and dct:
            return dct.get("en_US") or next(iter(dct.values())) or ""
    return arch


def state(vue):
    """Ce qui compte pour dire qu'une vue a changé."""
    if vue is None:
        return None
    return (
        vue.get("id"),
        vue.get("arch_md5"),
        str(vue.get("active")),
        vue.get("mode"),
        (vue.get("key") or "").startswith(ARCHIVE_PREFIX),
    )


def describe(avant, apres):
    """La nature d'un changement entre deux états d'une même vue."""
    if avant is None:
        return t("appeared")
    if apres is None:
        return t("disappeared")
    lst = []
    if (avant.get("key") or "").startswith(ARCHIVE_PREFIX) != (
        apres.get("key") or ""
    ).startswith(ARCHIVE_PREFIX):
        lst.append(t("archived by the tool"))
    if str(avant.get("active")) != str(apres.get("active")):
        lst.append(
            t("reactivated")
            if str(apres.get("active")) == "True"
            else t("deactivated")
        )
    if avant.get("mode") != apres.get("mode"):
        lst.append(f"{t('mode')} {avant.get('mode')} → {apres.get('mode')}")
    if avant.get("arch_md5") != apres.get("arch_md5"):
        if avant.get("id") != apres.get("id"):
            lst.append(t("recreated under a new id, different arch"))
        else:
            lst.append(
                f"{t('arch rewritten')} ({avant.get('arch_len')} → "
                f"{apres.get('arch_len')} {t('chars')})"
            )
    elif avant.get("id") != apres.get("id"):
        lst.append(t("recreated under a new id"))
    return ", ".join(lst) or t("modified")


def timeline(database, racine="."):
    """Les vues modifiées de la migration, une entrée par (clé, site) :

    {key, website_id, name, states: {label: vue ou None},
     events: [{label, when, change}], last: (label, vue) du dernier
     instantané où elle existe, first_impact: libellé ou ""}

    Rend aussi la liste ordonnée des (version, phase) lus."""
    fichiers = snapshot_files(database, racine)
    etapes = []
    vues = {}
    for version, phase, chemin in fichiers:
        contenu = load(chemin)
        if contenu is None:
            continue
        etapes.append((version, phase))
        lab = label(version, phase)
        for vue in contenu.get("views") or []:
            cle = (base_key(vue.get("key")), str(vue.get("website_id")))
            entree = vues.setdefault(
                cle,
                {
                    "key": cle[0],
                    "website_id": cle[1],
                    "name": vue.get("name") or "",
                    "states": {},
                },
            )
            # Deux copies de même clé sur le même site : garder la plus
            # récente, celle que le site rend.
            garde = entree["states"].get(lab)
            if garde is None or int(vue.get("id") or 0) > int(
                garde.get("id") or 0
            ):
                entree["states"][lab] = vue
    for entree in vues.values():
        evenements = []
        precedent = None
        for i, (version, phase) in enumerate(etapes):
            vue = entree["states"].get(label(version, phase))
            if i and state(vue) != state(precedent):
                evenements.append(
                    {
                        "label": label(version, phase),
                        "when": transition(etapes[i - 1], (version, phase)),
                        "change": describe(precedent, vue),
                        "before": precedent,
                        "after": vue,
                    }
                )
            precedent = vue
        entree["events"] = evenements
        entree["first_impact"] = evenements[0]["when"] if evenements else ""
        derniere = None
        for version, phase in etapes:
            vue = entree["states"].get(label(version, phase))
            if vue is not None:
                derniere = (label(version, phase), vue)
        entree["last"] = derniere
        entree["present_at_end"] = bool(
            etapes
            and entree["states"].get(label(*etapes[-1])) is not None
        )
    lst = sorted(vues.values(), key=lambda e: (e["key"], e["website_id"]))
    return lst, etapes


# -- l'arch standard ------------------------------------------------------- #


def _addons_dirs(version, racines):
    """Les dossiers d'addons d'une version, dans les checkouts donnés."""
    lst = []
    for racine in racines:
        base = os.path.join(racine, f"odoo{version}.0")
        if not os.path.isdir(base):
            continue
        lst.extend(
            [
                os.path.join(base, "odoo", "addons"),
                os.path.join(base, "odoo", "odoo", "addons"),
                os.path.join(base, "odoo", "openerp", "addons"),
            ]
        )
        lst.extend(sorted(glob.glob(os.path.join(base, "*"))))
    return [d for d in lst if os.path.isdir(d)]


def _arch_from_file(chemin, xmlid):
    """L'arch déclarée sous xmlid dans un fichier de données : le contenu
    d'un <template id=…>, ou le champ arch d'un <record id=…>."""
    try:
        racine = ET.parse(chemin).getroot()
    except (ET.ParseError, OSError):
        return None
    for elem in racine.iter():
        if elem.get("id") not in (xmlid, xmlid.split(".")[-1]):
            continue
        if elem.tag == "template":
            interieur = (elem.text or "") + "".join(
                ET.tostring(e, encoding="unicode") for e in elem
            )
            return f'<t t-name="{xmlid}">{interieur}</t>'
        if elem.tag == "record":
            for champ in elem.findall("field"):
                if champ.get("name") == "arch":
                    return "".join(
                        ET.tostring(e, encoding="unicode") for e in champ
                    )
    return None


def standard_arch(vue, version, racines):
    """(arch, origine) de la vue standard qui correspond à une copie.

    L'instantané la porte (std_arch_db) depuis qu'il la relève ; sinon, le
    fichier que nomme arch_fs, cherché dans les addons de la version.
    (None, raison) quand rien ne la donne."""
    if vue.get("std_arch_db"):
        return arch_text(vue["std_arch_db"]), t("standard view of the database")
    arch_fs = vue.get("arch_fs")
    cle = base_key(vue.get("key"))
    if "." not in cle:
        return None, t("no standard view: the site's own copy")
    dossiers = _addons_dirs(version, racines)
    if arch_fs and arch_fs != "None":
        for dossier in dossiers:
            chemin = os.path.join(dossier, arch_fs)
            if os.path.isfile(chemin):
                arch = _arch_from_file(chemin, cle)
                if arch is not None:
                    return arch, os.path.relpath(chemin, dossier)
    # Une copie ne garde pas toujours arch_fs : le module qui préfixe la
    # clé déclare la vue standard dans l'un de ses fichiers XML.
    module = cle.split(".", 1)[0]
    for dossier in dossiers:
        chemin = _module_file(os.path.join(dossier, module), cle)
        if chemin:
            return _arch_from_file(chemin, cle), os.path.relpath(
                chemin, dossier
            )
    return None, (
        f"{t('no standard view')} « {cle} » {t('in the addons of Odoo')}"
        f" {version} : {t('page or block created on the site')}"
    )


# {dossier du module: {xmlid: fichier}}
_MODULE_INDEX = {}


def _module_file(dossier, xmlid):
    """Le fichier XML d'un module qui déclare xmlid, ou None. Les ids du
    module sont indexés à la première demande."""
    if not os.path.isdir(dossier):
        return None
    index = _MODULE_INDEX.get(dossier)
    if index is None:
        index = {}
        module = os.path.basename(dossier)
        for racine, sous, fichiers in os.walk(dossier):
            sous[:] = [d for d in sous if d not in ("tests", "static", "i18n")]
            for nom in fichiers:
                if not nom.endswith(".xml"):
                    continue
                chemin = os.path.join(racine, nom)
                try:
                    arbre = ET.parse(chemin).getroot()
                except (ET.ParseError, OSError):
                    continue
                for elem in arbre.iter():
                    if elem.tag not in ("template", "record"):
                        continue
                    ident = elem.get("id") or ""
                    if ident:
                        complet = ident if "." in ident else f"{module}.{ident}"
                        index.setdefault(complet, chemin)
        _MODULE_INDEX[dossier] = index
    return index.get(xmlid)


# -- l'affichage ---------------------------------------------------------- #


def pretty_lines(arch):
    """L'arch, une balise par ligne et indentée, pour un diff lisible.
    Le contenu de l'élément racine seul : son enveloppe (t-name, name)
    diffère entre une copie et sa vue standard sans rien dire."""
    texte = arch_text(arch)
    try:
        racine = ET.fromstring(texte)
    except ET.ParseError:
        return texte.splitlines()
    lignes = []
    for enfant in racine:
        enfant.tail = None
        ET.indent(enfant)
        lignes.extend(ET.tostring(enfant, encoding="unicode").splitlines())
    if racine.text and racine.text.strip():
        lignes.insert(0, racine.text.strip())
    return [ligne.rstrip() for ligne in lignes if ligne.strip()]


def diff_lines(avant, apres, nom_avant="standard", nom_apres="copie"):
    """Le diff unifié de deux arch, lignes sans fin de ligne."""
    return list(
        difflib.unified_diff(
            pretty_lines(avant),
            pretty_lines(apres),
            fromfile=nom_avant,
            tofile=nom_apres,
            lineterm="",
            n=2,
        )
    )
