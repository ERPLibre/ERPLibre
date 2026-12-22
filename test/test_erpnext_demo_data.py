#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""demo_data.py d'ERPNext, sur un frappe simulé.

Un faux module frappe tient en mémoire les comptes, la société et les
modèles de taxes ; l'assistant de configuration y crée la société et le
plan comme le ferait erpnext.

Ce qui se garde :
- l'assistant reçoit le Canada, le CAD, la langue, le plan canadien en
  français et l'exercice de l'année civile, sans courriel ;
- TPS et TVQ portent chacune sur son propre compte, marqué compte de
  taxe, à 5 % et 9,975 % du total net ;
- un compte de taxe absent du plan est créé sous « Impôts à payer » ;
- relancé, le script ne crée rien et l'écrit « - » ; une ligne du modèle
  qui s'est écartée de son compte est remise.
"""

import contextlib
import datetime
import io
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))

from script.erpnext import demo_data  # noqa: E402

AUJOURD_HUI = datetime.date(2026, 6, 15)


class Doc(types.SimpleNamespace):
    """Un document : ses champs en attributs ; insert et save le rangent
    dans la base simulée."""

    def __init__(self, base, **champs):
        super().__init__(**champs)
        self._base = base

    def set(self, champ, valeur):
        setattr(self, champ, [types.SimpleNamespace(**v) for v in valeur])

    def insert(self):
        self._base.ranger(self)
        return self

    def save(self):
        self._base.ranger(self)
        return self


class FauxFrappe:
    def __init__(self, avec_tvq=True):
        self.setup_fait = False
        self.args_setup = None
        self.comptes = {}
        self.modeles = {}
        self.societe = None
        self.avec_tvq = avec_tvq
        self.commits = 0
        self.db = types.SimpleNamespace(
            get_value=self.get_value,
            exists=self.exists,
            commit=self.commit,
        )
        self.defaults = types.SimpleNamespace(
            get_global_default=lambda cle: self.societe
        )

    # -- assistant ---------------------------------------------------------

    def is_setup_complete(self):
        return self.setup_fait

    def setup_complete(self, args):
        self.args_setup = dict(args)
        self.societe = args["company_name"]
        abbr = args["company_abbr"]
        self.abbr = abbr
        self.comptes[f"Impôts à payer - {abbr}"] = {
            "account_name": "Impôts à payer",
            "is_group": 1,
        }
        noms = ["TPS à payer"] + (["TVP/TVQ à payer"] if self.avec_tvq else [])
        for nom in noms:
            self.comptes[f"{nom} - {abbr}"] = {
                "account_name": nom,
                "is_group": 0,
                "account_type": "",
                "tax_rate": 0,
            }
        self.setup_fait = True
        return {"status": "ok"}

    # -- base --------------------------------------------------------------

    def commit(self):
        self.commits += 1

    def get_value(self, doctype, filtre, champ):
        if doctype == "Company":
            if isinstance(filtre, dict):
                if filtre.get("company_name") == self.societe:
                    return self.societe
                return None
            return self.abbr, f"Main - {self.abbr}"
        if doctype == "Account":
            for nom, compte in self.comptes.items():
                if (
                    compte["account_name"] == filtre["account_name"]
                    and compte["is_group"] == filtre["is_group"]
                ):
                    return nom
            return None
        raise AssertionError(doctype)

    def exists(self, doctype, nom):
        return nom in self.modeles

    def get_doc(self, doctype_ou_champs, nom=None):
        if isinstance(doctype_ou_champs, dict):
            champs = dict(doctype_ou_champs)
            doc = Doc(self, **champs)
            if champs["doctype"] == "Account":
                doc.name = f"{champs['account_name']} - {self.abbr}"
            else:
                doc.name = f"{champs['title']} - {self.abbr}"
                doc.set("taxes", champs["taxes"])
            return doc
        if doctype_ou_champs == "Account":
            return Doc(self, doctype="Account", name=nom, **self.comptes[nom])
        modele = self.modeles[nom]
        doc = Doc(self, doctype=doctype_ou_champs, name=nom)
        doc.taxes = [types.SimpleNamespace(**v) for v in modele["taxes"]]
        return doc

    def ranger(self, doc):
        if doc.doctype == "Account":
            self.comptes[doc.name] = {
                "account_name": doc.name.rsplit(" - ", 1)[0],
                "is_group": doc.is_group if hasattr(doc, "is_group") else 0,
                "account_type": doc.account_type,
                "tax_rate": doc.tax_rate,
                "parent_account": getattr(doc, "parent_account", None),
            }
        else:
            self.modeles[doc.name] = {
                "taxes": [vars(r) for r in doc.taxes],
                "is_default": getattr(doc, "is_default", None),
            }


class Base(unittest.TestCase):
    def appliquer(self, frappe):
        module = types.ModuleType("frappe.desk.page.setup_wizard.setup_wizard")
        module.setup_complete = frappe.setup_complete
        modules = {
            "frappe": types.ModuleType("frappe"),
            "frappe.desk": types.ModuleType("frappe.desk"),
            "frappe.desk.page": types.ModuleType("frappe.desk.page"),
            "frappe.desk.page.setup_wizard": types.ModuleType(
                "frappe.desk.page.setup_wizard"
            ),
            "frappe.desk.page.setup_wizard.setup_wizard": module,
        }
        with mock.patch.dict(sys.modules, modules):
            return demo_data.apply(
                frappe, demo_data.setup_args(AUJOURD_HUI, "fr")
            )


class FrappeVerrouille(FauxFrappe):
    """Un assistant dont le verrou « setup_wizard » est tenu ailleurs :
    setup_complete rend « ok » sans rien faire `occupe` fois, puis fait
    l'assistant."""

    def __init__(self, occupe):
        super().__init__()
        self.occupe = occupe
        self.appels = 0

    def setup_complete(self, args):
        self.appels += 1
        if self.appels <= self.occupe:
            return {"status": "ok"}
        return super().setup_complete(args)


class TestVerrouDeLAssistant(Base):
    def setUp(self):
        self.attentes = []
        patcher = mock.patch.object(
            demo_data.time, "sleep", self.attentes.append
        )
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_un_ok_sans_effet_est_repris(self):
        frappe = FrappeVerrouille(occupe=2)
        fait = self.appliquer(frappe)
        self.assertIn("setup", fait)
        self.assertEqual(3, frappe.appels)
        self.assertEqual([demo_data.SETUP_WAIT] * 2, self.attentes)

    def test_un_verrou_jamais_rendu_le_dit(self):
        frappe = FrappeVerrouille(occupe=demo_data.SETUP_TRIES)
        with self.assertRaises(RuntimeError) as erreur:
            self.appliquer(frappe)
        self.assertIn("setup_wizard lock", str(erreur.exception))
        self.assertEqual(demo_data.SETUP_TRIES, frappe.appels)
        self.assertIsNone(frappe.societe)

    def test_un_assistant_fini_ailleurs_n_est_pas_refait(self):
        frappe = FrappeVerrouille(occupe=1)

        def fini_ailleurs(_s):
            frappe.setup_fait = True
            frappe.societe = demo_data.COMPANY_NAME

        with mock.patch.object(demo_data.time, "sleep", fini_ailleurs):
            module = types.ModuleType("m")
            module.setup_complete = frappe.setup_complete
            with mock.patch.dict(
                sys.modules,
                {"frappe.desk.page.setup_wizard.setup_wizard": module},
            ):
                self.assertFalse(
                    demo_data.ensure_setup(
                        frappe, demo_data.setup_args(AUJOURD_HUI, "fr")
                    )
                )
        self.assertEqual(1, frappe.appels)


class TestDemo(Base):
    def test_assistant(self):
        frappe = FauxFrappe()
        fait = self.appliquer(frappe)
        self.assertIn("setup", fait)
        args = frappe.args_setup
        self.assertEqual(args["country"], "Canada")
        self.assertEqual(args["currency"], "CAD")
        self.assertEqual(args["language"], "Français")
        self.assertEqual(args["timezone"], "America/Toronto")
        self.assertEqual(args["chart_of_accounts"], demo_data.CHART)
        self.assertEqual(args["fy_start_date"], "2026-01-01")
        self.assertEqual(args["fy_end_date"], "2026-12-31")
        self.assertNotIn("email", args)
        self.assertEqual(
            demo_data.setup_args(AUJOURD_HUI, "en")["language"], "English"
        )

    def test_taxes_sur_deux_comptes(self):
        frappe = FauxFrappe()
        self.appliquer(frappe)
        (modele,) = frappe.modeles.values()
        lignes = modele["taxes"]
        self.assertEqual(
            [(r["account_head"], r["rate"]) for r in lignes],
            [("TPS à payer - ED", 5.0), ("TVP/TVQ à payer - ED", 9.975)],
        )
        for ligne in lignes:
            self.assertEqual(ligne["charge_type"], "On Net Total")
            self.assertEqual(ligne["cost_center"], "Main - ED")
        self.assertEqual(modele["is_default"], 1)
        for nom in ("TPS à payer - ED", "TVP/TVQ à payer - ED"):
            self.assertEqual(frappe.comptes[nom]["account_type"], "Tax")
        self.assertEqual(frappe.comptes["TPS à payer - ED"]["tax_rate"], 5.0)

    def test_compte_absent_cree_sous_le_groupe(self):
        frappe = FauxFrappe(avec_tvq=False)
        fait = self.appliquer(frappe)
        self.assertIn("TVP/TVQ à payer", fait)
        compte = frappe.comptes["TVP/TVQ à payer - ED"]
        self.assertEqual(compte["parent_account"], "Impôts à payer - ED")

    def test_relance_ne_cree_rien(self):
        frappe = FauxFrappe()
        self.appliquer(frappe)
        self.assertEqual(self.appliquer(frappe), [])

    def test_ligne_ecartee_remise(self):
        frappe = FauxFrappe()
        self.appliquer(frappe)
        (modele,) = frappe.modeles.values()
        modele["taxes"][1]["account_head"] = "TPS à payer - ED"
        self.assertEqual(self.appliquer(frappe), [demo_data.TEMPLATE_TITLE])
        (modele,) = frappe.modeles.values()
        self.assertEqual(
            modele["taxes"][1]["account_head"], "TVP/TVQ à payer - ED"
        )

    def test_marqueur(self):
        frappe = FauxFrappe()
        frappe.init = lambda **kw: None
        frappe.connect = lambda: None
        frappe.set_user = lambda u: None
        frappe.destroy = lambda: None
        module = types.ModuleType("frappe.desk.page.setup_wizard.setup_wizard")
        module.setup_complete = frappe.setup_complete
        sortie = io.StringIO()
        with mock.patch.dict(
            sys.modules,
            {
                "frappe": frappe,
                "frappe.desk.page.setup_wizard.setup_wizard": module,
            },
        ):
            with contextlib.redirect_stdout(sortie):
                demo_data.main(["--site", "demo.localhost"], AUJOURD_HUI)
                demo_data.main(["--site", "demo.localhost"], AUJOURD_HUI)
        lignes = sortie.getvalue().splitlines()
        self.assertTrue(lignes[0].startswith("ERPLIBRE_DEMO setup"))
        self.assertEqual(lignes[1], "ERPLIBRE_DEMO -")


if __name__ == "__main__":
    unittest.main()
