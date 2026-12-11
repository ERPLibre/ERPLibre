#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Inscrire dans la page « Contactez-nous » du site son formulaire de la 14.

En 14, la copie de site de `website.contactus` ne porte qu'un bouton
« Envoyez-nous un email » ; deux extensions le remplacent par le
formulaire : `website_form.contactus_form`, puis
`website_crm.contactus_form`, qui en fait un formulaire de piste. La 15
fusionne `website_form` dans `website` et livre le formulaire dans la page
générique : l'extension disparaît, et la copie garde son bouton. Pire,
l'extension de `website_crm` en 15 vise un élément du formulaire que la
copie n'a pas.

Sur la base encore en 14, juste avant OpenUpgrade, l'outil applique ces
deux extensions à la copie, telles qu'Odoo 14 les applique au rendu, et
copie leurs traductions sur la page. Il désactive ensuite leurs copies de
site, rattachées à la page : une copie de site inactive l'emporte sur la
vue générique de même clé, donc ni l'une ni l'autre ne s'applique plus à
la page, en 14 comme dans les versions suivantes.

Une copie de site d'extension peut garder l'arch d'une version plus
ancienne, dont les xpath ne trouvent plus leur ancre dans la page : l'arch
de la vue générique de même clé, celle que livre le module en 14, la
remplace alors, et le rapport la nomme. Sans module website, l'outil n'a
rien à faire.

Codes de sortie : 0 rien à faire ou fait, 1 il y a à faire (simulation),
2 échec.
"""

import argparse
import inspect
import json
import os
import subprocess
import sys

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import report_migration as report  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

# La seule version dont la suivante retire l'extension du formulaire.
VERSION = 14
SENTINEL = "ERPLIBRE_CONTACTUS_BAKE "


def apply_chain(parent, source, tree, apply, fallback, lst_stale):
    """`source` avec les extensions de `parent` appliquées, récursivement.

    Suit `tree` ({vue: [extensions]}) comme `_apply_view_inheritance`.
    `apply(vue, arbre)` rend l'arbre modifié ou lève ValueError quand un
    xpath ne trouve pas son ancre ; `fallback(vue)` rend la vue qui la
    remplace alors, ou None, et l'erreur remonte. Chaque essai part d'une
    copie : un échec ne laisse rien d'une extension à moitié appliquée.
    Les paires (vue, remplaçante) s'ajoutent à `lst_stale` ; les enfants
    d'une vue remplacée restent ceux de la vue de départ. Fonction pure,
    recopiée dans le shell Odoo par build_script().
    """
    import copy

    for vue in tree.get(parent, []):
        try:
            resultat = apply(vue, copy.deepcopy(source))
        except ValueError:
            remplacante = fallback(vue)
            if remplacante is None:
                raise
            resultat = apply(remplacante, copy.deepcopy(source))
            lst_stale.append((vue, remplacante))
        source = apply_chain(vue, resultat, tree, apply, fallback, lst_stale)
    return source


SCRIPT = r"""
import collections
import json

from lxml import etree

DRY = %(dry)s
CHAIN = ("website_form.contactus_form", "website_crm.contactus_form")
resultat = {"pages": []}

%(functions)s

def appliquer(vue, arbre):
    specs = etree.fromstring(vue.arch.encode("utf-8"))
    return vue.apply_inheritance_specs(arbre, specs)


def generique(vue):
    # La vue du module de même clé, pour une copie de site seulement.
    if not vue.website_id:
        return None
    return View.with_context(active_test=False).search(
        [("key", "=", vue.key), ("website_id", "=", False)], limit=1) or None


try:
    View = env["ir.ui.view"].sudo()
    Page = env["website.page"].sudo().with_context(active_test=False)
    for site in env["website"].search([]):
        page = Page.search([("url", "=", "/contactus"),
                            ("website_id", "=", site.id)], limit=1)
        vue = page.view_id
        if (not vue or not vue.website_id
                or 'name="mail_button"' not in (vue.arch_db or "")
                or 'id="contactus_form"' in (vue.arch_db or "")):
            continue
        contexte = vue.with_context(website_id=site.id)
        arbre = collections.defaultdict(list)
        for extension in contexte.get_inheriting_views_arch(vue.model):
            if extension.key in CHAIN:
                arbre[extension.inherit_id].append(extension)
        chaine = [v for lst in arbre.values() for v in lst]
        if not chaine:
            continue
        source = etree.fromstring(vue.arch_db.encode("utf-8"))
        perimees = []
        arch = etree.tostring(
            apply_chain(vue, source, arbre, appliquer, generique, perimees),
            encoding="unicode",
        )
        # Les traductions suivent l'arch appliquée : celles de la vue du
        # module pour une copie périmée.
        traduction = {v.id: g.id for v, g in perimees}
        resultat["pages"].append({"site": site.id, "view": vue.id,
                                  "extensions": [v.key for v in chaine],
                                  "stale": [v.key for v, g in perimees]})
        if DRY:
            continue
        # La dernière extension d'abord : celle de website_crm renomme les
        # libellés de celle de website_form, sa traduction l'emporte.
        for extension in reversed(chaine):
            env.cr.execute(
                "INSERT INTO ir_translation"
                " (name, res_id, lang, type, src, value, module, state)"
                " SELECT t.name, %%s, t.lang, t.type, t.src, t.value,"
                " t.module, t.state FROM ir_translation t"
                " WHERE t.name = 'ir.ui.view,arch_db' AND t.res_id = %%s"
                " AND t.type = 'model_terms' AND NOT EXISTS ("
                " SELECT 1 FROM ir_translation x WHERE x.name = t.name"
                " AND x.type = t.type AND x.res_id = %%s"
                " AND x.lang = t.lang AND x.src = t.src)",
                (vue.id, traduction.get(extension.id, extension.id), vue.id),
            )
        env.cr.execute("UPDATE ir_ui_view SET arch_db = %%s WHERE id = %%s",
                       (arch, vue.id))
        for extension in chaine:
            if extension.website_id:
                env.cr.execute(
                    "UPDATE ir_ui_view SET active = false, inherit_id = %%s"
                    " WHERE id = %%s", (vue.id, extension.id))
            else:
                extension.with_context(no_cow=True).copy({
                    "website_id": site.id, "key": extension.key,
                    "active": False, "inherit_id": vue.id,
                })
        View.invalidate_cache()
        View.clear_caches()
        contexte.read_combined(["arch"])
    if not DRY:
        env.cr.commit()
except Exception as exc:
    env.cr.rollback()
    resultat["error"] = "%%s: %%s" %% (type(exc).__name__, exc)
print(%(sentinel)r + json.dumps(resultat))
"""


def build_script(dry):
    return SCRIPT % {
        "dry": bool(dry),
        "sentinel": SENTINEL,
        "functions": inspect.getsource(apply_chain),
    }


def run(database, version, settings, dry):
    done = subprocess.run(
        report.shell_argv(version, database, settings),
        input=build_script(dry),
        capture_output=True,
        text=True,
    )
    for ligne in done.stdout.splitlines():
        if ligne.startswith(SENTINEL):
            return json.loads(ligne[len(SENTINEL) :])
    return {"error": report.shell_failure(done.stderr or done.stdout)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-d", "--database", required=True)
    parser.add_argument("-c", "--config", default="./config.conf")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)

    version = report.database_version(args.database)
    if not version:
        print(f"❌ {t('Cannot read the Odoo version of')} '{args.database}'.")
        return 2
    if int(version.split(".")[0]) != VERSION:
        return 0
    site = report.module_installed(args.database, "website")
    if site is None:
        print(f"❌ {t('Cannot read the modules of')} '{args.database}'.")
        return 2
    if not site:
        print(
            f"ℹ {t('The website module is not installed in')}"
            f" '{args.database}'."
        )
        return 0
    rapport = run(
        args.database,
        version,
        report.read_settings(args.config),
        not args.apply,
    )
    if rapport.get("error"):
        print(f"❌ {rapport['error']}")
        return 2
    if not rapport["pages"]:
        print(f"✅ -> {t('The contact page already has its form.')}")
        return 0
    for page in rapport["pages"]:
        print(
            f"   {t('Contact page')} (view {page['view']}) :"
            f" {', '.join(page['extensions'])}"
        )
        for cle in page.get("stale") or []:
            print(
                f"⚠ {t('Outdated website copy replaced by its module view:')}"
                f" {cle} (view {page['view']})"
            )
    if not args.apply:
        print(
            f"ℹ {t('Dry-run. Add --apply to write the form into the page of')}"
            f" '{args.database}'."
        )
        return 1
    print(
        f"✅ -> {t('Form written into the contact page of')} '{args.database}'."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
