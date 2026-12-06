#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le correctif de palier 14 → 15, son SQL exécuté contre un vrai PostgreSQL.

En 15, le post-migration de stock écrit return_type_id sur chaque entrepôt,
et cette écriture revérifie toutes ses relations check_company. Le correctif
rend partagée l'adresse d'un entrepôt tenue par une autre société, et
réaligne la société des routes de l'entrepôt. Le fichier est passé au shell
d'Odoo, qui fournit `env` : le test en lit les requêtes par `ast`, sans
l'exécuter.
"""

import ast
import os
import shutil
import subprocess
import unittest

RACINE = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
CORRECTIF = os.path.join(
    RACINE,
    "script",
    "odoo",
    "migration",
    "fix_migration_odoo140_to_odoo150.py",
)


def requetes():
    """Rend {nom: SQL} des constantes SQL_* du correctif."""
    with open(CORRECTIF, encoding="utf-8") as fichier:
        arbre = ast.parse(fichier.read())
    return {
        noeud.targets[0].id: noeud.value.value
        for noeud in arbre.body
        if isinstance(noeud, ast.Assign)
        and isinstance(noeud.targets[0], ast.Name)
        and noeud.targets[0].id.startswith("SQL_")
    }


TABLES = (
    "stock_picking_type",
    "ir_sequence",
    "stock_route_product",
    "stock_rule",
    "stock_route_warehouse",
    "stock_location_route",
    "stock_warehouse",
    "product_template",
    "res_partner",
)


class TestSocietesEntrepot(unittest.TestCase):
    BASE = "tmp_fix_140_150_test"

    @classmethod
    def setUpClass(cls):
        if not shutil.which("psql") or not shutil.which("createdb"):
            raise unittest.SkipTest("PostgreSQL absent")
        subprocess.run(
            ["dropdb", "-w", "--if-exists", cls.BASE], capture_output=True
        )
        if subprocess.run(
            ["createdb", "-w", cls.BASE], capture_output=True
        ).returncode:
            raise unittest.SkipTest("createdb impossible")

    @classmethod
    def tearDownClass(cls):
        subprocess.run(
            ["dropdb", "-w", "--if-exists", cls.BASE], capture_output=True
        )

    def sql(self, requete):
        fait = subprocess.run(
            ["psql", "-X", "-w", "-q", "-d", self.BASE, "-tAc", requete],
            capture_output=True,
            text=True,
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        return fait.stdout.strip()

    def appliquer(self):
        for requete in requetes().values():
            self.sql(requete)

    def setUp(self):
        self.sql("DROP TABLE IF EXISTS " + ", ".join(TABLES))
        self.sql(
            "CREATE TABLE res_partner (id serial PRIMARY KEY,"
            " company_id integer)"
        )
        self.sql(
            "CREATE TABLE product_template (id serial PRIMARY KEY,"
            " company_id integer)"
        )
        self.sql(
            "CREATE TABLE stock_warehouse (id serial PRIMARY KEY,"
            " company_id integer NOT NULL, partner_id integer)"
        )
        self.sql(
            "CREATE TABLE stock_location_route (id serial PRIMARY KEY,"
            " company_id integer)"
        )
        self.sql(
            "CREATE TABLE stock_route_warehouse"
            " (route_id integer, warehouse_id integer)"
        )
        self.sql(
            "CREATE TABLE stock_rule (id serial PRIMARY KEY,"
            " route_id integer, company_id integer)"
        )
        self.sql(
            "CREATE TABLE stock_route_product"
            " (route_id integer, product_id integer)"
        )
        self.sql(
            "CREATE TABLE ir_sequence (id serial PRIMARY KEY,"
            " company_id integer)"
        )
        self.sql(
            "CREATE TABLE stock_picking_type (id serial PRIMARY KEY,"
            " company_id integer, sequence_id integer)"
        )

    def entrepot(self, societe, partenaire="NULL"):
        return self.sql(
            "INSERT INTO stock_warehouse (company_id, partner_id)"
            f" VALUES ({societe}, {partenaire}) RETURNING id"
        )

    def route(self, societe, *entrepots):
        route = self.sql(
            "INSERT INTO stock_location_route (company_id)"
            f" VALUES ({societe}) RETURNING id"
        )
        for entrepot in entrepots:
            self.sql(
                "INSERT INTO stock_route_warehouse VALUES"
                f" ({route}, {entrepot})"
            )
        return route

    def societe_route(self, route):
        return self.sql(
            f"SELECT company_id FROM stock_location_route WHERE id = {route}"
        )

    def test_constants_are_found(self):
        self.assertEqual(
            sorted(requetes()),
            [
                "SQL_ADRESSE_ENTREPOT",
                "SQL_ROUTES_ENTREPOT",
                "SQL_SEQUENCES_TYPES",
            ],
        )

    def test_address_of_another_company_becomes_shared(self):
        etrangere = self.sql(
            "INSERT INTO res_partner (company_id) VALUES (1) RETURNING id"
        )
        propre = self.sql(
            "INSERT INTO res_partner (company_id) VALUES (3) RETURNING id"
        )
        self.entrepot(3, etrangere)
        self.entrepot(3, propre)
        self.appliquer()
        self.assertEqual(
            self.sql(
                "SELECT coalesce(company_id::text, 'partagée')"
                " FROM res_partner ORDER BY id"
            ),
            "partagée\n3",
        )

    def test_route_takes_the_company_of_its_warehouse(self):
        entrepot = self.entrepot(3)
        route = self.route(1, entrepot)
        self.sql(
            f"INSERT INTO stock_rule (route_id, company_id) VALUES ({route}, 3)"
        )
        self.appliquer()
        self.assertEqual(self.societe_route(route), "3")

    def test_route_whose_rule_belongs_elsewhere_becomes_shared(self):
        entrepot = self.entrepot(3)
        route = self.route(1, entrepot)
        self.sql(
            f"INSERT INTO stock_rule (route_id, company_id) VALUES ({route}, 1)"
        )
        self.appliquer()
        self.assertEqual(self.societe_route(route), "")

    def test_route_whose_product_belongs_elsewhere_becomes_shared(self):
        entrepot = self.entrepot(3)
        route = self.route(1, entrepot)
        produit = self.sql(
            "INSERT INTO product_template (company_id) VALUES (1) RETURNING id"
        )
        self.sql(
            f"INSERT INTO stock_route_product VALUES ({route}, {produit})"
        )
        self.appliquer()
        self.assertEqual(self.societe_route(route), "")

    def test_route_of_warehouses_of_two_companies_becomes_shared(self):
        route = self.route(1, self.entrepot(1), self.entrepot(3))
        self.appliquer()
        self.assertEqual(self.societe_route(route), "")

    def test_consistent_and_shared_routes_stay(self):
        entrepot = self.entrepot(3)
        coherente = self.route(3, entrepot)
        partagee = self.route("NULL", entrepot)
        self.appliquer()
        self.assertEqual(self.societe_route(coherente), "3")
        self.assertEqual(self.societe_route(partagee), "")

    def sequence(self, societe, *types):
        sequence = self.sql(
            f"INSERT INTO ir_sequence (company_id) VALUES ({societe})"
            " RETURNING id"
        )
        for type_ in types:
            self.sql(
                "INSERT INTO stock_picking_type (company_id, sequence_id)"
                f" VALUES ({type_}, {sequence})"
            )
        return sequence

    def societe_sequence(self, sequence):
        return self.sql(
            "SELECT coalesce(company_id::text, 'partagée')"
            f" FROM ir_sequence WHERE id = {sequence}"
        )

    def test_sequence_takes_the_company_of_its_operation_types(self):
        sequence = self.sequence(1, 3, 3)
        coherente = self.sequence(3, 3)
        self.appliquer()
        self.assertEqual(self.societe_sequence(sequence), "3")
        self.assertEqual(self.societe_sequence(coherente), "3")

    def test_sequence_of_types_of_two_companies_becomes_shared(self):
        sequence = self.sequence(1, 1, 3)
        self.appliquer()
        self.assertEqual(self.societe_sequence(sequence), "partagée")

    def test_editor_copies_read_without_the_website_module(self):
        # Sans le module website, ir_ui_view n'a pas de website_id : la
        # lecture des copies de l'éditeur ne doit pas faire tomber le
        # correctif.
        with open(CORRECTIF, encoding="utf-8") as fichier:
            arbre = ast.parse(fichier.read())
        (requete,) = [
            n.value.value
            for n in arbre.body
            if isinstance(n, ast.Assign)
            and getattr(n.targets[0], "id", "") == "VUES_COPIES_SQL"
        ]
        self.sql("DROP TABLE IF EXISTS ir_ui_view")
        self.sql(
            "CREATE TABLE ir_ui_view (id serial PRIMARY KEY, key varchar,"
            " arch_db text, active boolean)"
        )
        self.sql(
            "INSERT INTO ir_ui_view (key, arch_db, active) VALUES"
            " ('web_editor.scss_x', '<a x=\".custom.\"/>', true)"
        )
        self.assertEqual(self.sql(requete).split("|")[1], "")
        self.sql("ALTER TABLE ir_ui_view ADD COLUMN website_id integer")
        self.sql("UPDATE ir_ui_view SET website_id = 3")
        self.assertEqual(self.sql(requete).split("|")[1], "3")
        self.sql("DROP TABLE ir_ui_view")

    def test_it_can_run_twice(self):
        route = self.route(1, self.entrepot(3))
        self.appliquer()
        self.appliquer()
        self.assertEqual(self.societe_route(route), "3")


if __name__ == "__main__":
    unittest.main()
