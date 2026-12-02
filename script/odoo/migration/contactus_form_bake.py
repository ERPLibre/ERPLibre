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

Codes de sortie : 0 rien à faire ou fait, 1 il y a à faire (simulation),
2 échec.
"""

import argparse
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

SCRIPT = r"""
import collections
import json

from lxml import etree

DRY = %(dry)s
CHAIN = ("website_form.contactus_form", "website_crm.contactus_form")
resultat = {"pages": []}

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
        arch = etree.tostring(
            contexte._apply_view_inheritance(source, arbre), encoding="unicode"
        )
        resultat["pages"].append({"site": site.id, "view": vue.id,
                                  "extensions": [v.key for v in chaine]})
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
                (vue.id, extension.id, vue.id),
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
    return SCRIPT % {"dry": bool(dry), "sentinel": SENTINEL}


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
    return {"error": (done.stderr or done.stdout).strip()[-800:]}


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
