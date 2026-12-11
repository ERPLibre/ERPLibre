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
  (account.account_template_root_fr), avec ses comptes par défaut, chacun
  désigné par l'identifiant XML de son modèle de compte ;
- l'exercice de l'année civile courante, ses séquences de pièces et de
  factures, et ses périodes mensuelles ;
- les comptes « TPS à payer » et « TVQ à payer », sous le compte des
  impôts courants du plan, et les taxes TPS (5 %) et TVQ (9,975 %), chacune
  sur le sien.

Chaque élément se constate avant d'être créé : relancé, le script ne
crée rien de plus, et corrige un défaut ou une taxe restés sur un compte
qui ne convient pas (LEGACY_DEFAULTS, LEGACY_TAX_TEMPLATE). La dernière
ligne écrite est « ERPLIBRE_DEMO » suivi de ce qui a été créé ou
déplacé, ou de « - » si rien ne l'a été ; l'installateur la lit.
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

# Les identifiants XML ci-dessous sont ceux d'account_chart_fr.xml du module
# account de la série 8.0 : ils ne dépendent ni de la langue de la base ni
# de l'ordre des comptes.

# Compte parent des comptes de taxe : « 6.3.0 Impôts (autres que sur le
# revenu et les salaires) et frais », du type des passifs et actifs
# d'impôt courant, un type de bilan. C'est sous lui que le plan range ses
# comptes de taxe.
TAX_PARENT_TEMPLATE = "account.account_template_6_3_0_fr"

# Compte de taxe unique que le plan propose (« 6.3.6 TVA non déductible
# (TPS) ») : une taxe qui y porte encore ses montants est déplacée sur son
# propre compte, TPS et TVQ ne se déclarant pas ensemble.
LEGACY_TAX_TEMPLATE = "account.account_template_6_3_6_fr"

# (nom de la taxe, taux, code et nom de son compte) des taxes de vente du
# Québec : TPS fédérale, TVQ provinciale. Les codes suivent le dernier
# compte de 6.3.0 (6.3.11) ; un compte déjà là sous ce code est repris.
TAXES = (
    ("TPS 5 %", Decimal("0.05"), "6.3.12", "TPS à payer"),
    ("TVQ 9,975 %", Decimal("0.09975"), "6.3.13", "TVQ à payer"),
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


def template_id(Model, config, xml_id):
    """L'identifiant du modèle de compte d'identifiant XML `xml_id`."""
    return Model.get("ir.model.data").get_id(xml_id, config.context)


def account_of_template(Model, config, company, xml_id, domain=()):
    """Le compte ouvert de la société créé depuis le modèle `xml_id` et
    qui satisfait `domain`, ou None."""
    return find_account(
        Model,
        company,
        [("template", "=", template_id(Model, config, xml_id))] + list(domain),
    )


# (champ de l'assistant account.create_chart, champ de
# account.configuration, identifiant XML du modèle de compte, domaine que
# le compte doit satisfaire). Un compte client ou fournisseur par défaut
# doit exiger un tiers. Les catégories viennent de account_product, et
# n'existent qu'avec lui. Les comptes : 1.2.1 « Comptes, effets et prêts à
# recevoir », 2.1.1 « Dettes commerciales », 4.1.1 « Marchandises » (ventes
# reconnues à un moment donné), 5.1.1 « Marchandises, matériel, pièces et
# fournitures » (coût des ventes).
DEFAULT_ACCOUNTS = (
    (
        "account_receivable",
        "default_account_receivable",
        "account.account_template_1_2_1_fr",
        [("type.receivable", "=", True), ("party_required", "=", True)],
    ),
    (
        "account_payable",
        "default_account_payable",
        "account.account_template_2_1_1_fr",
        [("type.payable", "=", True), ("party_required", "=", True)],
    ),
    (
        "category_account_revenue",
        "default_category_account_revenue",
        "account.account_template_4_1_1_fr",
        [("type.revenue", "=", True)],
    ),
    (
        "category_account_expense",
        "default_category_account_expense",
        "account.account_template_5_1_1_fr",
        [("type.expense", "=", True)],
    ),
)

# {champ de account.configuration: modèle de compte qui n'y convient pas}.
# Le premier compte ouvert du plan dont le type porte « dépense » est 2.2.1
# « Charges à payer », un passif : une catégorie de produits y porterait
# ses achats. Un défaut qui le vaut est remplacé par celui de
# DEFAULT_ACCOUNTS ; tout autre choix est gardé.
LEGACY_DEFAULTS = {
    "default_category_account_expense": "account.account_template_2_2_1_fr",
}


def ensure_chart(Model, Wizard, config, company):
    """Le plan comptable de CHART ; vrai s'il a été créé.

    Un plan déjà présent pour la société n'est pas recréé. Les comptes
    clients, fournisseurs, produits et charges par défaut sont ceux de
    DEFAULT_ACCOUNTS. L'assistant pose les comptes puis les défauts en deux
    transactions : un plan présent dont un défaut manque, ou vaut un compte
    de LEGACY_DEFAULTS, le reçoit par ensure_default_accounts.
    """
    Account = Model.get("account.account")
    if Account.find([("company", "=", company.id)], limit=1):
        ensure_default_accounts(Model, config, company)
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
    for field, _conf_field, xml_id, domain in DEFAULT_ACCOUNTS:
        if hasattr(form, field):
            account = account_of_template(
                Model, config, company, xml_id, domain
            )
            if account is not None:
                setattr(form, field, account)
    wizard.execute("create_properties")
    return True


def _is_template(Model, config, account, xml_id):
    """Vrai si `account` a été créé depuis le modèle `xml_id`."""
    template = getattr(account, "template", None)
    return template is not None and template.id == template_id(
        Model, config, xml_id
    )


def ensure_default_accounts(Model, config, company):
    """Pose sur account.configuration chaque compte par défaut vide, ou
    resté sur le compte de LEGACY_DEFAULTS ; rend les noms des champs
    posés. Tout autre défaut déjà choisi est gardé. Les champs sont propres
    à la société du contexte de proteus."""
    Configuration = Model.get("account.configuration")
    configuration = Configuration(1)
    filled = []
    for _field, conf_field, xml_id, domain in DEFAULT_ACCOUNTS:
        if not hasattr(configuration, conf_field):
            continue
        current = getattr(configuration, conf_field)
        legacy = LEGACY_DEFAULTS.get(conf_field)
        if current is not None and not (
            legacy and _is_template(Model, config, current, legacy)
        ):
            continue
        account = account_of_template(Model, config, company, xml_id, domain)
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


def ensure_tax_accounts(Model, config, company):
    """{code: compte} des comptes de taxe de TAXES ; rend aussi les noms
    des comptes créés.

    Un compte de la société qui porte déjà le code est repris tel quel.
    Les autres naissent ouverts sous le compte de TAX_PARENT_TEMPLATE,
    fermé comme tout parent du plan, avec son type : un passif d'impôt
    courant, au bilan, ce que le domaine du compte d'une taxe exige. Sans
    ce parent, le plan n'est pas celui de CHART et le script s'arrête."""
    Account = Model.get("account.account")
    accounts, created, parent = {}, [], None
    for _name, _rate, code, account_name in TAXES:
        found = find_account(Model, company, [("code", "=", code)])
        if found is not None:
            accounts[code] = found
            continue
        if parent is None:
            # Un compte parent du plan est fermé : il ne reçoit aucune
            # ligne, ses enfants ouverts les reçoivent.
            parents = Account.find(
                [
                    ("company", "=", company.id),
                    (
                        "template",
                        "=",
                        template_id(Model, config, TAX_PARENT_TEMPLATE),
                    ),
                ],
                limit=1,
            )
            parent = parents[0] if parents else None
            if parent is None:
                raise SystemExit(
                    "no tax parent account (6.3.0) in the chart of accounts"
                )
        account = Account(
            name=account_name,
            code=code,
            company=company,
            parent=parent,
            type=parent.type,
        )
        account.save()
        accounts[code] = account
        created.append(account_name)
    return accounts, created


def ensure_taxes(Model, config, company):
    """Les taxes de TAXES, chacune sur son compte (ensure_tax_accounts) ;
    rend ce qui a été créé ou déplacé.

    Une taxe absente est créée. Une taxe présente dont les montants vont
    encore au compte de LEGACY_TAX_TEMPLATE est déplacée sur le sien ; une
    taxe posée ailleurs est gardée."""
    Tax = Model.get("account.tax")
    accounts, done = ensure_tax_accounts(Model, config, company)
    for name, rate, code, _account_name in TAXES:
        account = accounts[code]
        found = Tax.find([("company", "=", company.id), ("name", "=", name)])
        if found:
            tax = found[0]
            if not _is_template(
                Model, config, tax.invoice_account, LEGACY_TAX_TEMPLATE
            ):
                continue
            done.append(f"{name} -> {code}")
        else:
            tax = Tax(
                name=name,
                description=name,
                type="percentage",
                rate=rate,
                company=company,
            )
            done.append(name)
        tax.invoice_account = account
        tax.credit_note_account = account
        tax.save()
    return done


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
    done += ensure_taxes(Model, config, company)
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
