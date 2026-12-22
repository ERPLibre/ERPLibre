#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""La post-migration website 15.0 du fork OpenUpgrade, côté /contactus.

`contactus_company_description_arch` est une fonction pure (arch en
entrée, arch ou None en sortie) : elle se teste sans Odoo. Le script la
charge depuis le dépôt OpenUpgrade de la version 15.0 posé par Google
Repo ; sans ce dépôt, les tests sont sautés. `openupgradelib` n'étant pas
dans le venv ERPLibre, un module factice le remplace le temps du
chargement : seul le décorateur `migrate` est lu à l'import.

Les adresses et noms des exemples sont inventés.
"""

import importlib.util
import os
import sys
import types
import unittest

from lxml import etree

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(
    REPO,
    "odoo15.0",
    "OCA_OpenUpgrade",
    "openupgrade_scripts",
    "scripts",
    "website",
    "15.0.1.0",
    "post-migration.py",
)

# La colonne telle que la livre le gabarit 15.0, placeholder compris.
ARCH_15_STOCK = """<t name="Contact Us" t-name="website.contactus">
  <div class="row">
    <div class="col-lg-8 mt-4 mt-lg-0"><p>Écrivez-nous</p></div>
    <div class="col-lg-4 mt-4 mt-lg-0">
      <ul class="list-unstyled mb-0 pl-2">
        <li>My Company</li>
        <li><span class="o_force_ltr">3575 Fake Buena Vista Avenue</span></li>
        <li><span>info@yourcompany.example.com</span></li>
      </ul>
    </div>
  </div>
</t>"""

# Une copie de site faite en 14.0 : la colonne appelle le gabarit retiré.
ARCH_14_COPY = """<t name="Contact Us" t-name="website.contactus">
  <div class="row">
    <div class="col-lg-7 col-xl-6 mr-lg-auto"><p>Texte retouché</p></div>
    <div class="col-lg-4 mt-4 mt-lg-0">
      <t t-call="website.company_description"/>
      <p>Après</p>
    </div>
  </div>
</t>"""

# Une colonne déjà personnalisée : rien à toucher.
ARCH_CUSTOM = """<t t-name="website.contactus">
  <div class="col-lg-4 mt-4 mt-lg-0">
    <ul class="list-unstyled"><li>Atelier Exemple</li><li>12 rue Inventée</li></ul>
  </div>
</t>"""


def _charger_script():
    """Charge post-migration.py avec un openupgradelib factice."""
    faux = types.ModuleType("openupgradelib")
    faux.openupgrade = types.SimpleNamespace(migrate=lambda: lambda f: f)
    anciens = {k: sys.modules.get(k) for k in ("openupgradelib",)}
    sys.modules["openupgradelib"] = faux
    try:
        spec = importlib.util.spec_from_file_location(
            "ou_website_15_post", SCRIPT
        )
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        for nom, ancien in anciens.items():
            if ancien is None:
                sys.modules.pop(nom, None)
            else:
                sys.modules[nom] = ancien


@unittest.skipUnless(os.path.isfile(SCRIPT), "dépôt OpenUpgrade 15.0 absent")
class TestContactusCompanyDescription(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.script = _charger_script()

    def _colonne(self, arch):
        racine = etree.fromstring(arch.encode())
        (colonne,) = racine.xpath("//div[contains(@class, 'col-lg-4')]")
        return colonne

    def test_placeholder_15_remplace_colonne_gardee(self):
        arch = self.script.contactus_company_description_arch(ARCH_15_STOCK)
        self.assertIsNotNone(arch)
        self.assertNotIn("Fake Buena Vista", arch)
        self.assertNotIn("My Company", arch)
        colonne = self._colonne(arch)
        self.assertEqual(colonne.get("class"), "col-lg-4 mt-4 mt-lg-0")
        champ = colonne.xpath(".//div[@t-field='res_company.partner_id']")
        self.assertEqual(len(champ), 1)
        self.assertIn('"widget": "contact"', champ[0].get("t-options"))
        # La colonne de gauche et son texte non ASCII sont intacts.
        self.assertIn("Écrivez-nous", arch)

    def test_lignes_conditionnelles_sans_valeur_figee(self):
        arch = self.script.contactus_company_description_arch(ARCH_15_STOCK)
        colonne = self._colonne(arch)
        lien = colonne.xpath(".//a[contains(@t-att-href, 'google_map_link')]")
        self.assertEqual(len(lien), 1)
        self.assertTrue(lien[0].getparent().get("t-if"))
        # Aucune valeur de la société n'est recopiée dans l'arch.
        self.assertNotIn("&amp;nbsp;", arch)
        self.assertNotIn("&nbsp;", arch)

    def test_t_call_retire_remplace_dans_la_colonne(self):
        arch = self.script.contactus_company_description_arch(ARCH_14_COPY)
        self.assertIsNotNone(arch)
        self.assertNotIn("website.company_description", arch)
        colonne = self._colonne(arch)
        self.assertTrue(
            colonne.xpath(".//div[@t-field='res_company.partner_id']")
        )
        # Le contenu qui suivait l'appel reste à sa place, après le bloc.
        self.assertEqual(colonne[-1].tag, "p")
        self.assertEqual(colonne[-1].text, "Après")
        self.assertIn("Texte retouché", arch)

    def test_t_call_hors_contactus(self):
        arch = (
            '<data><xpath expr="//footer" position="inside">'
            '<t t-call="website.company_description"/></xpath></data>'
        )
        nouveau = self.script.contactus_company_description_arch(arch)
        self.assertNotIn("website.company_description", nouveau)
        self.assertIn("res_company.partner_id", nouveau)

    def test_colonne_personnalisee_intacte(self):
        self.assertIsNone(
            self.script.contactus_company_description_arch(ARCH_CUSTOM)
        )

    def test_t_call_racine_ignore(self):
        arch = '<t t-call="website.company_description"/>'
        self.assertIsNone(self.script.contactus_company_description_arch(arch))

    def test_idempotent(self):
        une = self.script.contactus_company_description_arch(ARCH_15_STOCK)
        self.assertIsNone(self.script.contactus_company_description_arch(une))


if __name__ == "__main__":
    unittest.main()
