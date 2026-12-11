#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""demo_data.py de Tryton, sur un proteus simulé.

proteus n'est pas dans le venv des tests : un faux Model et un faux Wizard
tiennent les enregistrements en mémoire et jouent les assistants comme
Tryton les enchaîne. Ce qui se garde :
- une base vide reçoit la devise CAD, une société, le plan universel en
  français, l'exercice de l'année civile et les taxes TPS et TVQ ;
- les comptes par défaut sont ceux des modèles du plan désignés par leur
  identifiant XML, et respectent le domaine de l'assistant : un compte
  client ou fournisseur exige un tiers, le compte de charges est celui des
  achats et non « Charges à payer » ;
- TPS et TVQ portent leurs montants sur deux comptes distincts, créés
  sous le parent des comptes de taxe du plan, avec son type ;
- les types de séquence se trouvent par identifiant XML, jamais par leur
  nom traduit ;
- relancé, le script ne crée rien de plus et le dit par « - » ;
- relancé après un assistant ou un bouton en échec, il complète ce qui
  manque : le tiers de la société n'est pas doublé, les comptes par
  défaut et les périodes de l'exercice sont posés ;
- relancé sur une base dont le défaut de charges vaut « Charges à payer »
  et dont les taxes partagent le compte 6.3.6, il les corrige ; un autre
  choix est gardé.
"""

import contextlib
import datetime
import io
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.tryton import demo_data  # noqa: E402

AUJOURD_HUI = datetime.date(2031, 5, 17)


class Fiche:
    """Un enregistrement : des attributs et un identifiant une fois sauvé."""

    def __init__(self, base, modele, **valeurs):
        self._base = base
        self._modele = modele
        self.id = None
        for k, v in valeurs.items():
            setattr(self, k, v)
        if modele == "account.fiscalyear":
            self.invoice_sequences = [Fiche(base, "seq.line")]
            self.periods = []

    def save(self):
        if self.id is None:
            self._base.sauver(self)

    def click(self, bouton):
        self._base.clics.append((self._modele, bouton))
        if (self._modele, bouton) in self._base.pannes:
            self._base.pannes.remove((self._modele, bouton))
            raise RuntimeError(bouton)
        if bouton == "create_period":
            self.periods = [Fiche(self._base, "account.period")]


def _valeur(fiche, chemin):
    for part in chemin.split("."):
        fiche = getattr(fiche, part, None)
    return fiche


def _vrai(fiche, cle, op, attendu):
    v = _valeur(fiche, cle)
    if isinstance(v, Fiche) and isinstance(attendu, int):
        v = v.id
    return {
        "=": v == attendu,
        "!=": v != attendu,
        "<=": v is not None and v <= attendu,
        ">=": v is not None and v >= attendu,
    }[op]


class Base:
    """Les tables de la base simulée et les appels qu'elle a reçus."""

    def __init__(self):
        self.tables = {}
        self.clics = []
        self.xml = {}
        self.recherches = []
        # (assistant ou modèle, état ou bouton) qui échouent une fois.
        self.pannes = []
        # Singleton account.configuration : les comptes par défaut, propres
        # à la société du contexte.
        self.configuration = Fiche(self, "account.configuration")
        for champ in CHAMPS_DEFAUT:
            setattr(self.configuration, champ, None)
        self.configuration.id = 0

    def sauver(self, fiche):
        table = self.tables.setdefault(fiche._modele, [])
        fiche.id = 1 + sum(len(t) for t in self.tables.values())
        table.append(fiche)

    def classe(self, nom):
        base = self

        class Modele:
            def __new__(cls, id=None, **valeurs):
                if nom == "account.configuration":
                    return base.configuration
                if id is not None:
                    return base.par_id(id)
                return Fiche(base, nom, **valeurs)

            @staticmethod
            def find(domaine=(), limit=None):
                base.recherches.append((nom, list(domaine)))
                out = [
                    f
                    for f in base.tables.get(nom, [])
                    if all(_vrai(f, *c) for c in domaine)
                ]
                return out[:limit] if limit else out

            @staticmethod
            def get_id(xml_id, _context):
                if xml_id not in base.xml:
                    raise KeyError(xml_id)
                return base.xml[xml_id].id

            @staticmethod
            def get_preferences(_context_only, _ctx):
                return {"company": 1}

        return Modele

    def par_id(self, id):
        for table in self.tables.values():
            for f in table:
                if f.id == id:
                    return f
        raise KeyError(id)

    def creer(self, nom, **valeurs):
        f = Fiche(self, nom, **valeurs)
        self.sauver(f)
        return f


class Form:
    pass


CHAMPS_DEFAUT = (
    "default_account_receivable",
    "default_account_payable",
    "default_category_account_revenue",
    "default_category_account_expense",
)


GENRES = ("receivable", "payable", "revenue", "expense")

# Extrait du plan universel en français (account_chart_fr.xml du module
# account 8.0) : (identifiant XML du modèle, code, drapeau du type, tiers
# exigé, fermé). Les leurres viennent en premier dans l'ordre des codes :
# un compte client sans tiers, 2.2.1 « Charges à payer » dont le type porte
# « dépense », et les parents fermés.
PLAN = (
    (None, "1.2.0", "receivable", False, False),
    ("account_template_1_2_1_fr", "1.2.1", "receivable", True, False),
    ("account_template_2_1_1_fr", "2.1.1", "payable", True, False),
    ("account_template_2_2_1_fr", "2.2.1", "expense", False, False),
    ("account_template_4_1_0_fr", "4.1.0", "revenue", False, True),
    ("account_template_4_1_1_fr", "4.1.1", "revenue", False, False),
    ("account_template_5_1_1_fr", "5.1.1", "expense", False, False),
    ("account_template_6_3_0_fr", "6.3.0", None, False, True),
    ("account_template_6_3_6_fr", "6.3.6", None, False, False),
)


def type_de(base, genre):
    """Un type de compte dont seul le drapeau `genre` est vrai."""
    t = base.creer("account.account.type")
    for g in GENRES:
        setattr(t, g, g == genre)
    return t


def creer_plan(base, societe):
    """Les comptes de PLAN pour `societe`, chacun relié à son modèle."""
    for xml_id, code, genre, tiers, ferme in PLAN:
        modele = base.xml.get(f"account.{xml_id}") if xml_id else None
        compte = base.creer(
            "account.account",
            company=societe,
            type=type_de(base, genre),
            party_required=tiers,
            code=code,
            name=code,
            template=modele,
            closed=ferme,
        )
        if code == "6.3.0":
            base.parent_taxes = compte
        if code.startswith("6.3.") and code != "6.3.0":
            compte.parent = base.parent_taxes


def faux_proteus(base):
    class Model:
        @staticmethod
        def get(nom):
            return base.classe(nom)

    class Wizard:
        def __init__(self, nom):
            self.nom = nom
            self.form = Form()

        def execute(self, etat):
            if (self.nom, etat) in base.pannes:
                base.pannes.remove((self.nom, etat))
                raise RuntimeError(etat)
            if (self.nom, etat) == ("company.company.config", "add"):
                base.creer(
                    "company.company",
                    party=self.form.party,
                    currency=self.form.currency,
                )
            elif (self.nom, etat) == ("account.create_chart", "account"):
                self.form = Form()
            elif (self.nom, etat) == (
                "account.create_chart",
                "create_account",
            ):
                creer_plan(base, self.form.company)
                for champ in (
                    "account_receivable",
                    "account_payable",
                    "category_account_revenue",
                    "category_account_expense",
                ):
                    setattr(self.form, champ, None)
            elif (self.nom, etat) == (
                "account.create_chart",
                "create_properties",
            ):
                base.proprietes = dict(vars(self.form))
                for champ in CHAMPS_DEFAUT:
                    setattr(
                        base.configuration,
                        champ,
                        getattr(self.form, champ.replace("default_", "")),
                    )

    class Config:
        context = {}
        _context = {}

    return Model, Wizard, Config()


def nouvelle_base():
    base = Base()
    base.xml = {
        demo_data.CHART: base.creer("account.account.template"),
        demo_data.MOVE_SEQUENCE_TYPE: base.creer("ir.sequence.type"),
        demo_data.INVOICE_SEQUENCE_TYPE: base.creer("ir.sequence.type"),
    }
    for xml_id, *_reste in PLAN:
        if xml_id:
            base.xml[f"account.{xml_id}"] = base.creer(
                "account.account.template"
            )
    return base


def compte(base, code):
    (trouve,) = [c for c in base.tables["account.account"] if c.code == code]
    return trouve


class TestDemo(unittest.TestCase):
    def test_base_vide_puis_relance(self):
        base = nouvelle_base()
        Model, Wizard, config = faux_proteus(base)
        fait = demo_data.populate(Model, Wizard, config, AUJOURD_HUI)
        self.assertEqual(
            fait,
            [
                "CAD",
                "company",
                "chart",
                "fiscal year 2031",
                "TPS à payer",
                "TVQ à payer",
                "TPS 5 %",
                "TVQ 9,975 %",
            ],
        )
        (devise,) = base.tables["currency.currency"]
        self.assertEqual(devise.code, "CAD")
        (societe,) = base.tables["company.company"]
        self.assertIs(societe.currency, devise)
        (exercice,) = base.tables["account.fiscalyear"]
        self.assertEqual(exercice.start_date, datetime.date(2031, 1, 1))
        self.assertEqual(exercice.end_date, datetime.date(2031, 12, 31))
        self.assertIsNotNone(
            exercice.invoice_sequences[0].out_invoice_sequence
        )
        self.assertIn(("account.fiscalyear", "create_period"), base.clics)
        taux = {t.name: t.rate for t in base.tables["account.tax"]}
        self.assertEqual(
            taux,
            {"TPS 5 %": Decimal("0.05"), "TVQ 9,975 %": Decimal("0.09975")},
        )
        comptes = {
            t.name: (t.invoice_account.code, t.credit_note_account.code)
            for t in base.tables["account.tax"]
        }
        self.assertEqual(
            comptes,
            {
                "TPS 5 %": ("6.3.12", "6.3.12"),
                "TVQ 9,975 %": ("6.3.13", "6.3.13"),
            },
        )
        parent = compte(base, "6.3.0")
        for code, nom in (
            ("6.3.12", "TPS à payer"),
            ("6.3.13", "TVQ à payer"),
        ):
            c = compte(base, code)
            self.assertEqual(c.name, nom)
            self.assertIs(c.parent, parent)
            self.assertIs(c.type, parent.type)
        # Aucun type de séquence cherché par son nom traduisible.
        self.assertFalse(
            any(nom == "ir.sequence.type" for nom, _d in base.recherches)
        )
        # Relance : rien de plus.
        avant = {k: len(v) for k, v in base.tables.items()}
        self.assertEqual(
            demo_data.populate(Model, Wizard, config, AUJOURD_HUI), []
        )
        self.assertEqual({k: len(v) for k, v in base.tables.items()}, avant)

    def test_comptes_par_defaut_exigent_un_tiers(self):
        base = nouvelle_base()
        Model, Wizard, config = faux_proteus(base)
        demo_data.populate(Model, Wizard, config, AUJOURD_HUI)
        self.assertEqual(base.proprietes["account_receivable"].code, "1.2.1")
        self.assertTrue(base.proprietes["account_receivable"].party_required)
        self.assertEqual(base.proprietes["account_payable"].code, "2.1.1")
        self.assertEqual(
            base.proprietes["category_account_revenue"].code, "4.1.1"
        )

    def test_compte_de_charges_est_celui_des_achats(self):
        # 2.2.1 « Charges à payer » vient avant 5.1.1 et son type porte
        # « dépense » : le défaut se choisit par le modèle, pas par l'ordre.
        base = nouvelle_base()
        Model, Wizard, config = faux_proteus(base)
        demo_data.populate(Model, Wizard, config, AUJOURD_HUI)
        self.assertEqual(
            base.proprietes["category_account_expense"].code, "5.1.1"
        )
        self.assertEqual(
            base.configuration.default_category_account_expense.code, "5.1.1"
        )

    def test_relance_corrige_ce_qu_un_premier_passage_avait_mal_pose(self):
        # Une base où le défaut de charges vaut 2.2.1 et où les deux taxes
        # portent leurs montants sur 6.3.6.
        base = nouvelle_base()
        Model, Wizard, config = faux_proteus(base)
        demo_data.populate(Model, Wizard, config, AUJOURD_HUI)
        base.configuration.default_category_account_expense = compte(
            base, "2.2.1"
        )
        for tax in base.tables["account.tax"]:
            tax.invoice_account = tax.credit_note_account = compte(
                base, "6.3.6"
            )
        fait = demo_data.populate(Model, Wizard, config, AUJOURD_HUI)
        self.assertEqual(fait, ["TPS 5 % -> 6.3.12", "TVQ 9,975 % -> 6.3.13"])
        self.assertEqual(
            base.configuration.default_category_account_expense.code, "5.1.1"
        )
        codes = sorted(
            t.invoice_account.code for t in base.tables["account.tax"]
        )
        self.assertEqual(codes, ["6.3.12", "6.3.13"])
        self.assertEqual(len(base.tables["account.tax"]), 2)
        self.assertEqual(
            demo_data.populate(Model, Wizard, config, AUJOURD_HUI), []
        )

    def test_taxe_posee_ailleurs_gardee(self):
        base = nouvelle_base()
        Model, Wizard, config = faux_proteus(base)
        demo_data.populate(Model, Wizard, config, AUJOURD_HUI)
        autre = base.creer("account.account", code="9")
        tps = base.tables["account.tax"][0]
        tps.invoice_account = autre
        demo_data.populate(Model, Wizard, config, AUJOURD_HUI)
        self.assertIs(tps.invoice_account, autre)

    def test_compte_de_taxe_present_repris(self):
        base = nouvelle_base()
        Model, Wizard, config = faux_proteus(base)
        demo_data.populate(Model, Wizard, config, AUJOURD_HUI)
        n = len(base.tables["account.account"])
        tvq = compte(base, "6.3.13")
        base.tables["account.tax"].clear()
        fait = demo_data.populate(Model, Wizard, config, AUJOURD_HUI)
        self.assertEqual(fait, ["TPS 5 %", "TVQ 9,975 %"])
        self.assertEqual(len(base.tables["account.account"]), n)
        self.assertIs(base.tables["account.tax"][1].invoice_account, tvq)

    def test_societe_existante_reprise(self):
        base = nouvelle_base()
        base.creer("company.company", party=None, currency=None)
        Model, Wizard, config = faux_proteus(base)
        fait = demo_data.populate(Model, Wizard, config, AUJOURD_HUI)
        self.assertNotIn("company", fait)
        self.assertEqual(len(base.tables["company.company"]), 1)

    def test_societe_reprise_apres_assistant_en_echec(self):
        base = nouvelle_base()
        base.pannes.append(("company.company.config", "add"))
        Model, Wizard, config = faux_proteus(base)
        with self.assertRaises(RuntimeError):
            demo_data.populate(Model, Wizard, config, AUJOURD_HUI)
        demo_data.populate(Model, Wizard, config, AUJOURD_HUI)
        self.assertEqual(len(base.tables["party.party"]), 1)
        (societe,) = base.tables["company.company"]
        self.assertIs(societe.party, base.tables["party.party"][0])

    def test_defauts_poses_apres_create_properties_en_echec(self):
        base = nouvelle_base()
        base.pannes.append(("account.create_chart", "create_properties"))
        Model, Wizard, config = faux_proteus(base)
        with self.assertRaises(RuntimeError):
            demo_data.populate(Model, Wizard, config, AUJOURD_HUI)
        self.assertIsNone(base.configuration.default_account_receivable)
        fait = demo_data.populate(Model, Wizard, config, AUJOURD_HUI)
        self.assertNotIn("chart", fait)
        conf = base.configuration
        self.assertEqual(conf.default_account_receivable.code, "1.2.1")
        self.assertTrue(conf.default_account_receivable.party_required)
        self.assertEqual(conf.default_account_payable.code, "2.1.1")
        self.assertEqual(conf.default_category_account_expense.code, "5.1.1")

    def test_defaut_choisi_garde(self):
        base = nouvelle_base()
        Model, Wizard, config = faux_proteus(base)
        demo_data.populate(Model, Wizard, config, AUJOURD_HUI)
        autre = base.creer("account.account", code="9")
        base.configuration.default_category_account_revenue = autre
        demo_data.populate(Model, Wizard, config, AUJOURD_HUI)
        self.assertIs(
            base.configuration.default_category_account_revenue, autre
        )

    def test_periodes_posees_apres_create_period_en_echec(self):
        base = nouvelle_base()
        base.pannes.append(("account.fiscalyear", "create_period"))
        Model, Wizard, config = faux_proteus(base)
        with self.assertRaises(RuntimeError):
            demo_data.populate(Model, Wizard, config, AUJOURD_HUI)
        (exercice,) = base.tables["account.fiscalyear"]
        self.assertEqual(exercice.periods, [])
        demo_data.populate(Model, Wizard, config, AUJOURD_HUI)
        self.assertEqual(len(base.tables["account.fiscalyear"]), 1)
        self.assertEqual(len(exercice.periods), 1)

    def test_ligne_temoin(self):
        sortie = io.StringIO()
        fake = type(sys)("proteus")
        base = nouvelle_base()
        Model, Wizard, config = faux_proteus(base)
        fake.Model, fake.Wizard = Model, Wizard
        fake_config = type(sys)("proteus.config")
        fake_config.set_trytond = lambda database, config_file: config
        fake.config = fake_config
        modules = {"proteus": fake, "proteus.config": fake_config}
        with mock.patch.dict(sys.modules, modules):
            with contextlib.redirect_stdout(sortie):
                demo_data.main(["-c", "/c", "-d", "tryton_demo"])
                demo_data.main(["-c", "/c", "-d", "tryton_demo"])
        lignes = sortie.getvalue().splitlines()
        self.assertTrue(lignes[0].startswith("ERPLIBRE_DEMO CAD"))
        self.assertEqual(lignes[1], "ERPLIBRE_DEMO -")


if __name__ == "__main__":
    unittest.main()
