#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Rendre son formulaire à la page « Contactez-nous » d'un site migré en 16+.

Jusqu'à la 14, la page ne porte qu'un bouton « Envoyez-nous un email »
(`div[@name='mail_button']`) ; une vue d'extension, `website_form` puis
`website_crm`, le remplace par le formulaire. La 15 fusionne `website_form`
dans `website` et met le formulaire dans la page elle-même : une copie de
site faite avant la 15 garde son bouton, et perd le formulaire.

L'outil greffe dans cette copie, à la place du bouton, le formulaire que la
version de la base livre dans sa page générique, langue par langue : les
libellés traduits viennent avec. Quand `website_crm` est installé, le
formulaire crée une piste, comme avant la 15 : modèle `crm.lead`, champs
contact_name, partner_name, name (le sujet), phone, email_from, description.

Il rend aussi à la copie la clé `website.contactus` quand elle a été
détachée (`website.contactus_page<id>`), et retire la seconde page
`/contactus-<n>` qu'une montée crée à côté d'une copie détachée.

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

# La première version dont arch_db porte toutes les langues (jsonb).
FIRST_JSONB = 16
SENTINEL = "ERPLIBRE_CONTACTUS "

SCRIPT = r"""
import copy
import json
import re

from lxml import etree

DRY = %(dry)s
CRM_FIELDS = {"name": "contact_name", "company": "partner_name",
              "subject": "name"}
resultat = {"pages": [], "dropped": []}


def lire(view_id):
    env.cr.execute("SELECT arch_db FROM ir_ui_view WHERE id = %%s", (view_id,))
    valeur = env.cr.fetchone()[0]
    return valeur if isinstance(valeur, dict) else json.loads(valeur)


def classes(noeud, retirer=(), ajouter=()):
    lst = [c for c in (noeud.get("class") or "").split() if c not in retirer]
    lst += [c for c in ajouter if c not in lst]
    noeud.set("class", " ".join(lst))


def en_piste(section):
    form = section.xpath(".//form[@id='contactus_form']")[0]
    form.set("data-model_name", "crm.lead")
    for entree in section.xpath(".//*[@name='email_to']"):
        champ = entree.xpath("ancestor::div[contains(@class,"
                             " 's_website_form_field')][1]")
        if champ:
            champ[0].getparent().remove(champ[0])
    for entree in section.xpath(".//*[@name]"):
        nom = entree.get("name")
        if not entree.get("class", "").startswith("form-control"):
            continue
        nouveau = CRM_FIELDS.get(nom, nom)
        entree.set("name", nouveau)
        champ = entree.xpath("ancestor::div[contains(@class,"
                             " 's_website_form_field')][1]")
        if champ:
            classes(champ[0], retirer=("s_website_form_custom",))
            if nouveau == "name":
                classes(champ[0], ajouter=("s_website_form_model_required",))


def greffer(cible, generique, crm):
    arbre = etree.fromstring(cible)
    if arbre.xpath("//form[@id='contactus_form']"):
        return None
    bouton = arbre.xpath("//div[@name='mail_button']")
    mise_en_page = arbre.xpath("//t[@t-call='website.layout']")
    if not bouton or not mise_en_page:
        return None
    modele = etree.fromstring(generique)
    lst_section = modele.xpath(
        "//section[.//form[@id='contactus_form']]"
    )
    if not lst_section:
        return None
    section = copy.deepcopy(lst_section[-1])
    if crm:
        en_piste(section)
    # Les valeurs préremplies et l'ancre que les extensions visent
    # (website_crm : //t[@t-set='contactus_form_values']).
    lst_avant = modele.xpath(
        "//t[@t-set='logged_partner'] | //t[@t-set='contactus_form_values']"
        " | //span[@data-for='contactus_form']"
    )
    for position, noeud in enumerate(lst_avant):
        mise_en_page[0].insert(position, copy.deepcopy(noeud))
    section.tail = bouton[0].tail
    bouton[0].getparent().replace(bouton[0], section)
    return etree.tostring(arbre, encoding="unicode")


try:
    generique = env.ref("website.contactus")
    arch_generique = lire(generique.id)
    crm = bool(env["ir.module.module"].sudo().search(
        [("name", "=", "website_crm"), ("state", "=", "installed")]))
    Page = env["website.page"].sudo().with_context(active_test=False)
    for site in env["website"].search([]):
        page = Page.search([("url", "=", "/contactus"),
                            ("website_id", "=", site.id)], limit=1)
        vue = page.view_id
        if not vue or not re.match(r"^website\.contactus(_page\d+)?$",
                                   vue.key or ""):
            continue
        arch = lire(vue.id)
        neuf = {}
        for langue, texte in arch.items():
            greffe = greffer(texte, arch_generique.get(langue)
                             or arch_generique["en_US"], crm)
            neuf[langue] = greffe or texte
        change = neuf != arch
        cle = vue.key != "website.contactus"
        lst_double = Page.search([
            ("website_id", "=", site.id), ("id", "!=", page.id),
            ("url", "=like", "/contactus-%%"),
        ]).filtered(lambda p: re.match(r"^/contactus-\d+$", p.url) and re.match(
            r"^website\.contactus(_page\d+)?$", p.view_id.key or ""))
        if not (change or cle or lst_double):
            continue
        resultat["pages"].append({"site": site.id, "view": vue.id,
                                  "form": change, "key": cle,
                                  "model": "crm.lead" if crm else "mail.mail"})
        resultat["dropped"] += lst_double.mapped("url")
        if DRY:
            continue
        # Les doubles d'abord : ils portent la clé que la copie reprend.
        lst_double.unlink()
        env.cr.execute(
            "UPDATE ir_ui_view SET arch_db = %%s::jsonb, key = %%s"
            " WHERE id = %%s",
            (json.dumps(neuf), "website.contactus", vue.id),
        )
        env.invalidate_all()
        vue.with_context(website_id=site.id)._check_xml()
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
    if int(version.split(".")[0]) < FIRST_JSONB:
        print(
            f"ℹ {t('The contact form repair needs Odoo 16 or later:')}"
            f" {version}."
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
            f" {t('form') if page['form'] else '-'} {page['model']},"
            f" {t('key restored') if page['key'] else '-'}"
        )
    for url in rapport["dropped"]:
        print(f"   {t('Duplicate page removed')} : {url}")
    if not args.apply:
        print(f"ℹ {t('Dry-run. Add --apply to repair')} '{args.database}'.")
        return 1
    print(f"✅ -> {t('Contact page repaired in')} '{args.database}'.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
