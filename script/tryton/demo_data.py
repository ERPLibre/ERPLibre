#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Données de démonstration d'une base Tryton, posées par proteus.

    <venv>/bin/python script/tryton/demo_data.py -c trytond.conf -d BASE

Lancé par l'interpréteur du venv de l'instance, le seul qui porte proteus
et trytond ; il n'importe rien d'ERPLibre. proteus ouvre la base en
processus, par la configuration reçue, sous le compte « admin ».

Ce que l'assistant de démarrage ferait à la main :
- la devise CAD, créée si la base ne la porte pas ;
- une société de démonstration en CAD, et l'administrateur rattaché à
  elle ;
- le plan comptable universel en français du module account
  (account.account_template_root_fr), avec ses comptes par défaut ;
- l'exercice de l'année civile courante, ses séquences de pièces et de
  factures, et ses périodes mensuelles ;
- les taxes TPS (5 %) et TVQ (9,975 %), sur le compte de taxe du plan.

Chaque élément se constate avant d'être créé : relancé, le script ne
crée rien de plus. La dernière ligne écrite est « ERPLIBRE_DEMO » suivi de
ce qui a été créé, ou de « - » si rien ne l'a été ; l'installateur la lit.
"""

import argparse
import datetime
import sys
from decimal import Decimal

MARKER = "ERPLIBRE_DEMO"

CURRENCY = {
    "code": "CAD",
    "name": "Dollar canadien",
    "symbol": "$",
    "rounding": Decimal("0.01"),
}
COMPANY_NAME = "Entreprise de démonstration"
CHART = "account.account_template_root_fr"
MOVE_SEQUENCE_TYPE = "account.sequence_type_account_move"
INVOICE_SEQUENCE_TYPE = "account_invoice.sequence_type_account_invoice"

# Code du compte de taxe dans le plan universel : un compte de bilan du type
# des impôts courants, celui que l'outillage de test de Tryton donne aussi à
# ses taxes. Les taxes y portent leurs montants sur factures et avoirs.
TAX_ACCOUNT_CODE = "6.3.6"

# (nom, taux) des taxes de vente du Québec : TPS fédérale, TVQ provinciale.
TAXES = (
    ("TPS 5 %", Decimal("0.05")),
    ("TVQ 9,975 %", Decimal("0.09975")),
)


def fiscal_dates(today):
    """(nom, début, fin) de l'exercice : l'année civile de `today`."""
    return (
        str(today.year),
        datetime.date(today.year, 1, 1),
        datetime.date(today.year, 12, 31),
    )


def ensure_currency(Model):
    """La devise CAD ; (devise, créée ?)."""
    Currency = Model.get("currency.currency")
    found = Currency.find([("code", "=", CURRENCY["code"])])
    if found:
        return found[0], False
    currency = Currency(**CURRENCY)
    currency.save()
    return currency, True


def ensure_company(Model, Wizard, config, currency):
    """La société ; (société, créée ?). Une société présente est reprise
    telle quelle, quelle qu'elle soit : la base n'en reçoit pas une
    seconde.

    Le tiers et l'assistant sont deux transactions : un tiers COMPANY_NAME
    déjà là, laissé par un assistant qui a échoué, est repris plutôt que
    doublé.
    """
    Company = Model.get("company.company")
    found = Company.find()
    if found:
        return found[0], False
    Party = Model.get("party.party")
    parties = Party.find([("name", "=", COMPANY_NAME)], limit=1)
    if parties:
        party = parties[0]
    else:
        party = Party(name=COMPANY_NAME)
        party.save()
    wizard = Wizard("company.company.config")
    wizard.execute("company")
    wizard.form.party = party
    wizard.form.currency = currency
    wizard.execute("add")
    User = Model.get("res.user")
    # Le contexte de proteus prend la société que l'assistant vient de
    # donner à l'administrateur.
    config._context = User.get_preferences(True, {})
    return Company.find()[0], True


def find_account(Model, company, domain):
    Account = Model.get("account.account")
    found = Account.find(
        [("company", "=", company.id), ("closed", "!=", True)] + domain,
        limit=1,
    )
    return found[0] if found else None


# (champ de l'assistant account.create_chart, champ de
# account.configuration, domaine du compte). Un compte client ou
# fournisseur par défaut doit exiger un tiers. Les catégories viennent de
# account_product, et n'existent qu'avec lui.
DEFAULT_ACCOUNTS = (
    (
        "account_receivable",
        "default_account_receivable",
        [("type.receivable", "=", True), ("party_required", "=", True)],
    ),
    (
        "account_payable",
        "default_account_payable",
        [("type.payable", "=", True), ("party_required", "=", True)],
    ),
    (
        "category_account_revenue",
        "default_category_account_revenue",
        [("type.revenue", "=", True)],
    ),
    (
        "category_account_expense",
        "default_category_account_expense",
        [("type.expense", "=", True)],
    ),
)


def ensure_chart(Model, Wizard, config, company):
    """Le plan comptable de CHART ; vrai s'il a été créé.

    Un plan déjà présent pour la société n'est pas recréé. Les comptes
    clients, fournisseurs, produits et charges par défaut sont les
    premiers de leur type dans le plan. L'assistant pose les comptes puis
    les défauts en deux transactions : un plan présent dont un défaut
    manque les reçoit par ensure_default_accounts.
    """
    Account = Model.get("account.account")
    if Account.find([("company", "=", company.id)], limit=1):
        ensure_default_accounts(Model, company)
        return False
    Template = Model.get("account.account.template")
    ModelData = Model.get("ir.model.data")
    template = Template(ModelData.get_id(CHART, config.context))
    wizard = Wizard("account.create_chart")
    wizard.execute("account")
    wizard.form.account_template = template
    wizard.form.company = company
    wizard.execute("create_account")
    form = wizard.form
    for field, _conf_field, domain in DEFAULT_ACCOUNTS:
        if hasattr(form, field):
            account = find_account(Model, company, domain)
            if account is not None:
                setattr(form, field, account)
    wizard.execute("create_properties")
    return True


def ensure_default_accounts(Model, company):
    """Pose sur account.configuration chaque compte par défaut vide ;
    rend les noms des champs posés. Un défaut déjà choisi est gardé. Les
    champs sont propres à la société du contexte de proteus."""
    Configuration = Model.get("account.configuration")
    configuration = Configuration(1)
    filled = []
    for _field, conf_field, domain in DEFAULT_ACCOUNTS:
        if not hasattr(configuration, conf_field):
            continue
        if getattr(configuration, conf_field) is not None:
            continue
        account = find_account(Model, company, domain)
        if account is not None:
            setattr(configuration, conf_field, account)
            filled.append(conf_field)
    if filled:
        configuration.save()
    return filled


def ensure_fiscalyear(Model, config, company, today):
    """L'exercice de l'année civile ; vrai s'il a été créé.

    Ses séquences strictes de pièces et de factures portent le nom de
    l'exercice ; ses périodes sont mensuelles, créées aussi pour un
    exercice présent qui n'en a pas. Les types de séquence se
    trouvent par leur identifiant XML : leur nom est traduit dans la
    langue de la base, et une recherche par « Account Move » ne trouve
    rien dans une base en français.
    """
    FiscalYear = Model.get("account.fiscalyear")
    name, start, end = fiscal_dates(today)
    found = FiscalYear.find(
        [
            ("company", "=", company.id),
            ("start_date", "<=", today),
            ("end_date", ">=", today),
        ]
    )
    if found:
        # L'enregistrement et ses périodes sont deux transactions : un
        # exercice sans période reçoit les siennes.
        if not found[0].periods:
            found[0].click("create_period")
        return False
    Sequence = Model.get("ir.sequence.strict")
    SequenceType = Model.get("ir.sequence.type")
    ModelData = Model.get("ir.model.data")

    def sequence(xml_id):
        kind = SequenceType(ModelData.get_id(xml_id, config.context))
        record = Sequence(name=name, sequence_type=kind, company=company)
        record.save()
        return record

    fiscalyear = FiscalYear(name=name, start_date=start, end_date=end)
    fiscalyear.company = company
    fiscalyear.move_sequence = sequence(MOVE_SEQUENCE_TYPE)
    if hasattr(fiscalyear, "invoice_sequences"):
        invoice_sequence = sequence(INVOICE_SEQUENCE_TYPE)
        for line in fiscalyear.invoice_sequences:
            line.out_invoice_sequence = invoice_sequence
            line.in_invoice_sequence = invoice_sequence
            line.out_credit_note_sequence = invoice_sequence
            line.in_credit_note_sequence = invoice_sequence
    fiscalyear.save()
    fiscalyear.click("create_period")
    return True


def ensure_taxes(Model, company):
    """Les taxes de TAXES absentes de la société ; rend leurs noms créés."""
    Tax = Model.get("account.tax")
    account = find_account(Model, company, [("code", "=", TAX_ACCOUNT_CODE)])
    created = []
    for name, rate in TAXES:
        if Tax.find([("company", "=", company.id), ("name", "=", name)]):
            continue
        if account is None:
            raise SystemExit(
                f"no tax account {TAX_ACCOUNT_CODE} in the chart of accounts"
            )
        tax = Tax(
            name=name,
            description=name,
            type="percentage",
            rate=rate,
            company=company,
        )
        tax.invoice_account = account
        tax.credit_note_account = account
        tax.save()
        created.append(name)
    return created


def populate(Model, Wizard, config, today):
    """Pose tout ce qui manque ; rend la liste de ce qui a été créé."""
    done = []
    currency, new = ensure_currency(Model)
    if new:
        done.append(CURRENCY["code"])
    company, new = ensure_company(Model, Wizard, config, currency)
    if new:
        done.append("company")
    if ensure_chart(Model, Wizard, config, company):
        done.append("chart")
    if ensure_fiscalyear(Model, config, company, today):
        done.append(f"fiscal year {today.year}")
    done += ensure_taxes(Model, company)
    return done


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-c", "--config", required=True)
    parser.add_argument("-d", "--database", required=True)
    args = parser.parse_args(argv)
    from proteus import Model, Wizard
    from proteus import config as proteus_config

    config = proteus_config.set_trytond(
        database=args.database, config_file=args.config
    )
    done = populate(Model, Wizard, config, datetime.date.today())
    print(f"{MARKER} {', '.join(done) if done else '-'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
