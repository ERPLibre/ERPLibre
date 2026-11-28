#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""demo_data.py de Tryton, sur un proteus simulé.

proteus n'est pas dans le venv des tests : un faux Model et un faux Wizard
tiennent les enregistrements en mémoire et jouent les assistants comme
Tryton les enchaîne. Ce qui se garde :
- une base vide reçoit la devise CAD, une société, le plan universel en
  français, l'exercice de l'année civile et les taxes TPS et TVQ ;
- les comptes par défaut du plan respectent le domaine de l'assistant :
  un compte client ou fournisseur exige un tiers ;
- les types de séquence se trouvent par identifiant XML, jamais par leur
  nom traduit ;
- relancé, le script ne crée rien de plus et le dit par « - » ;
- relancé après un assistant ou un bouton en échec, il complète ce qui
  manque : le tiers de la société n'est pas doublé, les comptes par
  défaut et les périodes de l'exercice sont posés.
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
                c = self.form.company
                types = {}
                for genre in ("receivable", "payable", "revenue", "expense"):
                    t = Form()
                    for g in ("receivable", "payable", "revenue", "expense"):
                        setattr(t, g, g == genre)
                    types[genre] = t
                rien = Form()
                for g in ("receivable", "payable", "revenue", "expense"):
                    setattr(rien, g, False)
                base.creer("account.account", company=c, type=rien, code="1")
                # Un compte client sans tiers exigé précède le bon : le
                # domaine de l'assistant le refuserait.
                base.creer(
                    "account.account",
                    company=c,
                    type=types["receivable"],
                    party_required=False,
                    code="1.2",
                )
                for genre, tiers in (
                    ("receivable", True),
                    ("payable", True),
                    ("revenue", False),
                    ("expense", False),
                ):
                    base.creer(
                        "account.account",
                        company=c,
                        type=types[genre],
                        party_required=tiers,
                        code=genre,
                    )
                base.creer(
                    "account.account",
                    company=c,
                    type=rien,
                    code=demo_data.TAX_ACCOUNT_CODE,
                )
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
    return base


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
        for tax in base.tables["account.tax"]:
            self.assertEqual(tax.invoice_account.code, "6.3.6")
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
        self.assertEqual(
            base.proprietes["account_receivable"].code, "receivable"
        )
        self.assertTrue(base.proprietes["account_receivable"].party_required)
        self.assertEqual(
            base.proprietes["category_account_revenue"].code, "revenue"
        )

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
        self.assertEqual(conf.default_account_receivable.code, "receivable")
        self.assertTrue(conf.default_account_receivable.party_required)
        self.assertEqual(conf.default_account_payable.code, "payable")
        self.assertEqual(conf.default_category_account_expense.code, "expense")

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
