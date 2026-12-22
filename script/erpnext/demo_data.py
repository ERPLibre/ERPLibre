#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Données de démonstration d'un site ERPNext, posées par l'API de frappe.

    <bench>/env/bin/python script/erpnext/demo_data.py --site SITE \\
        [--lang fr|en]

Lancé par le Python du bench depuis son dossier sites/, le seul qui porte
frappe et erpnext ; il n'importe rien d'ERPLibre. Il ouvre le site en
processus, sous le compte Administrator.

Ce que l'utilisateur ferait à la main :
- l'assistant de configuration terminé par son API
  (frappe.desk.page.setup_wizard.setup_wizard.setup_complete) : langue,
  Canada, fuseau America/Toronto, devise CAD, société de démonstration et
  son plan comptable canadien en français, exercice de l'année civile
  courante ;
- les comptes « TPS à payer » et « TVP/TVQ à payer » du plan, sous
  « Impôts à payer », marqués comptes de taxe avec leur taux, et créés
  s'ils manquent ;
- un modèle de taxes de vente « TPS et TVQ (Québec) », par défaut pour la
  société : TPS 5 % et TVQ 9,975 %, chacune sur le total net et sur son
  propre compte.

Chaque élément se constate avant d'être créé : relancé, le script ne crée
rien de plus, et remet sur son compte et à son taux une taxe du modèle qui
s'en est écartée. La dernière ligne écrite est « ERPLIBRE_DEMO » suivi de
ce qui a été créé ou corrigé, ou de « - » si rien ne l'a été ;
l'installateur la lit.
"""

import argparse
import datetime
import sys
import time

MARKER = "ERPLIBRE_DEMO"

COMPANY_NAME = "Entreprise de démonstration"
COMPANY_ABBR = "ED"
COUNTRY = "Canada"
CURRENCY = "CAD"
TIMEZONE = "America/Toronto"
# Le plan comptable que erpnext livre pour le Canada francophone
# (chart_of_accounts/verified/ca_plan_comptable_pour_les_provinces_
# francophones.json), sous le nom que l'assistant attend.
CHART = "Canada - Plan comptable pour les provinces francophones"

# Nom de langue que l'assistant reçoit (language_name du doctype Language,
# frappe/geo/languages.csv), par code.
LANGUAGES = {"fr": "Français", "en": "English"}

# Groupe de passif du plan sous lequel vivent les comptes de taxe à payer ;
# « Duties and Taxes » est son pendant du plan standard, en repli.
TAX_PARENTS = ("Impôts à payer", "Duties and Taxes")

# (description de la taxe, taux en pour cent, compte) des taxes de vente du
# Québec : TPS fédérale, TVQ provinciale, chacune sur le total net.
TAXES = (
    ("TPS 5 %", 5.0, "TPS à payer"),
    ("TVQ 9,975 %", 9.975, "TVP/TVQ à payer"),
)
TEMPLATE_TITLE = "TPS et TVQ (Québec)"


def fiscal_dates(today):
    """(début, fin) de l'exercice : l'année civile de `today`, en ISO."""
    return f"{today.year}-01-01", f"{today.year}-12-31"


def setup_args(today, lang):
    """Les réponses de l'assistant de configuration, pour la langue `lang`
    (« fr » ou « en ») et l'exercice de l'année de `today`. Aucun
    courriel : l'assistant ne crée alors pas d'utilisateur de plus."""
    start, end = fiscal_dates(today)
    return {
        "language": LANGUAGES.get(lang, LANGUAGES["fr"]),
        "country": COUNTRY,
        "timezone": TIMEZONE,
        "currency": CURRENCY,
        "company_name": COMPANY_NAME,
        "company_abbr": COMPANY_ABBR,
        "chart_of_accounts": CHART,
        "fy_start_date": start,
        "fy_end_date": end,
        "enable_telemetry": 0,
    }


# Essais de l'assistant, et secondes entre deux, quand setup_complete rend
# « ok » sans avoir rien fait : SETUP_TRIES * SETUP_WAIT secondes laissent
# finir un assistant mené ailleurs au même moment.
SETUP_TRIES = 60
SETUP_WAIT = 5


def ensure_setup(frappe, args, sleep=None):
    """Termine l'assistant s'il ne l'est pas ; vrai s'il a fallu le faire.

    setup_complete rend {"status": "ok"} ou lève : un échec remonte tel
    quel, avec son message. Il rend aussi « ok » SANS RIEN FAIRE quand un
    autre processus tient son verrou « setup_wizard » plus d'une
    demi-seconde (LockTimeoutError, pris pour une requête en double) :
    l'assistant n'est jugé fait que si frappe.is_setup_complete le dit
    après le commit. Sinon il est repris SETUP_TRIES fois, à SETUP_WAIT
    secondes d'intervalle (`sleep`, time.sleep par défaut) ; un assistant que l'autre processus
    termine entre-temps rend faux. Lève RuntimeError, qui nomme le verrou,
    quand aucun essai n'aboutit."""
    if frappe.is_setup_complete():
        return False
    from frappe.desk.page.setup_wizard.setup_wizard import setup_complete

    for essai in range(SETUP_TRIES):
        if essai:
            (sleep or time.sleep)(SETUP_WAIT)
            frappe.db.commit()
            if frappe.is_setup_complete():
                return False
        result = setup_complete(args)
        if not (isinstance(result, dict) and result.get("status") == "ok"):
            raise RuntimeError(f"setup wizard: {result!r}")
        # Le commit clôt la transaction : la relecture voit ce qu'un autre
        # processus a validé depuis.
        frappe.db.commit()
        if frappe.is_setup_complete():
            return True
    raise RuntimeError(
        "setup wizard: setup_complete answered ok without completing the"
        f" setup, {SETUP_TRIES} times over {SETUP_TRIES * SETUP_WAIT} s:"
        " another process holds the setup_wizard lock (a setup run from"
        " the desk?). Let it finish, then run demo_data.py again."
    )


def company_of(frappe):
    """(nom, abréviation, centre de coût par défaut) de la société : celle
    que l'assistant a créée, sinon la société par défaut. Lève RuntimeError
    sans société."""
    name = frappe.db.get_value(
        "Company", {"company_name": COMPANY_NAME}, "name"
    ) or frappe.defaults.get_global_default("company")
    if not name:
        raise RuntimeError("no company")
    abbr, cost_center = frappe.db.get_value(
        "Company", name, ["abbr", "cost_center"]
    )
    return name, abbr, cost_center


def tax_parent(frappe, company):
    """Le groupe de passif qui reçoit les comptes de taxe (TAX_PARENTS)."""
    for account_name in TAX_PARENTS:
        name = frappe.db.get_value(
            "Account",
            {
                "company": company,
                "account_name": account_name,
                "is_group": 1,
            },
            "name",
        )
        if name:
            return name
    raise RuntimeError(f"no tax group among {TAX_PARENTS} in {company}")


def ensure_tax_account(frappe, company, account_name, rate):
    """Le compte de taxe `account_name` de la société, au type « Tax » et
    au taux `rate` ; créé sous tax_parent s'il manque. Rend (nom du compte,
    vrai s'il a été créé ou corrigé)."""
    name = frappe.db.get_value(
        "Account",
        {"company": company, "account_name": account_name, "is_group": 0},
        "name",
    )
    if not name:
        doc = frappe.get_doc(
            {
                "doctype": "Account",
                "account_name": account_name,
                "parent_account": tax_parent(frappe, company),
                "company": company,
                "is_group": 0,
                "account_type": "Tax",
                "tax_rate": rate,
            }
        )
        doc.insert()
        return doc.name, True
    doc = frappe.get_doc("Account", name)
    if doc.account_type == "Tax" and float(doc.tax_rate or 0) == rate:
        return name, False
    doc.account_type = "Tax"
    doc.tax_rate = rate
    doc.save()
    return name, True


def template_rows(accounts, cost_center):
    """Les lignes du modèle : une par taxe de TAXES, sur le total net, sur
    le compte que `accounts` lui associe (par description)."""
    return [
        {
            "charge_type": "On Net Total",
            "account_head": accounts[description],
            "rate": rate,
            "description": description,
            "cost_center": cost_center,
        }
        for description, rate, _account in TAXES
    ]


def rows_match(doc_rows, wanted):
    """Vrai si les lignes `doc_rows` du modèle portent, dans l'ordre, les
    comptes et les taux de `wanted`."""
    have = [(r.account_head, float(r.rate or 0)) for r in doc_rows]
    return have == [(r["account_head"], r["rate"]) for r in wanted]


def ensure_template(frappe, company, abbr, rows):
    """Le modèle de taxes de vente TEMPLATE_TITLE de la société, par
    défaut, aux lignes `rows` ; vrai s'il a été créé ou corrigé."""
    name = f"{TEMPLATE_TITLE} - {abbr}"
    doctype = "Sales Taxes and Charges Template"
    if not frappe.db.exists(doctype, name):
        doc = frappe.get_doc(
            {
                "doctype": doctype,
                "title": TEMPLATE_TITLE,
                "company": company,
                "is_default": 1,
                "taxes": rows,
            }
        )
        doc.insert()
        return True
    doc = frappe.get_doc(doctype, name)
    if rows_match(doc.taxes, rows):
        return False
    doc.set("taxes", rows)
    doc.save()
    return True


def apply(frappe, args):
    """Pose tout ce que la démonstration demande ; rend la liste de ce qui
    a été créé ou corrigé, vide si rien ne l'a été."""
    done = []
    if ensure_setup(frappe, args):
        done.append("setup")
    company, abbr, cost_center = company_of(frappe)
    accounts = {}
    for description, rate, account_name in TAXES:
        name, changed = ensure_tax_account(frappe, company, account_name, rate)
        accounts[description] = name
        if changed:
            done.append(account_name)
    rows = template_rows(accounts, cost_center)
    if ensure_template(frappe, company, abbr, rows):
        done.append(TEMPLATE_TITLE)
    frappe.db.commit()
    return done


def main(argv=None, today=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", required=True)
    parser.add_argument("--lang", choices=sorted(LANGUAGES), default="fr")
    args = parser.parse_args(argv)
    import frappe

    frappe.init(site=args.site, sites_path=".")
    frappe.connect()
    try:
        frappe.set_user("Administrator")
        done = apply(
            frappe, setup_args(today or datetime.date.today(), args.lang)
        )
    finally:
        frappe.destroy()
    print(f"{MARKER} {', '.join(done) if done else '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
