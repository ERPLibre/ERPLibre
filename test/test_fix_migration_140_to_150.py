#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le correctif de palier 14 → 15, exécuté par psql contre un vrai
PostgreSQL, comme le pilote le passe.

En 15, le post-migration de stock écrit return_type_id sur chaque entrepôt,
et cette écriture revérifie toutes ses relations check_company. Le correctif
rend partagée l'adresse d'un entrepôt tenue par une autre société, et
réaligne la société des routes de l'entrepôt. Il passe par psql et non par
le shell d'Odoo 15 : sur un schéma 14, le registre de la 15 lit des
colonnes qui n'existent pas encore.
"""

import json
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
    "fix_migration_odoo140_to_odoo150.sql",
)

# Les tables que le correctif lit toujours : modules, données, vues,
# paramètres. Les tables de stock, optionnelles, s'y ajoutent.
TABLES_TOUJOURS = (
    "ir_module_module",
    "ir_model_data",
    "ir_ui_view",
    "ir_config_parameter",
)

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
        fait = subprocess.run(
            [
                "psql",
                "-X",
                "-w",
                "-q",
                "-v",
                "ON_ERROR_STOP=1",
                "-d",
                self.BASE,
                "-f",
                CORRECTIF,
            ],
            capture_output=True,
            text=True,
        )
        self.assertEqual(fait.returncode, 0, fait.stderr)
        return fait.stderr

    def setUp(self):
        self.sql(
            "DROP TABLE IF EXISTS " + ", ".join(TABLES + TABLES_TOUJOURS)
        )
        self.sql(
            "CREATE TABLE ir_module_module (id serial PRIMARY KEY,"
            " name varchar, state varchar)"
        )
        self.sql(
            "CREATE TABLE ir_model_data (id serial PRIMARY KEY,"
            " module varchar, name varchar, model varchar, res_id integer)"
        )
        self.sql(
            "CREATE TABLE ir_ui_view (id serial PRIMARY KEY, key varchar,"
            " arch_db text, active boolean)"
        )
        self.sql(
            "CREATE TABLE ir_config_parameter (id serial PRIMARY KEY,"
            " key varchar UNIQUE, value text, create_date timestamp,"
            " write_date timestamp)"
        )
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

    def test_the_driver_runs_it_through_psql(self):
        # Le pilote prend le .sql avant le .py : un .py resté à côté
        # repasserait par le shell d'Odoo 15.
        self.assertFalse(os.path.exists(CORRECTIF[: -len(".sql")] + ".py"))

    def test_without_stock_the_warehouse_part_is_skipped(self):
        self.sql("DROP TABLE " + ", ".join(TABLES))
        self.appliquer()

    def test_an_uninstalled_project_type_record_is_removed(self):
        module = self.sql(
            "INSERT INTO ir_module_module (name, state)"
            " VALUES ('project_type', 'uninstalled') RETURNING id"
        )
        self.sql(
            "INSERT INTO ir_model_data (module, name, model, res_id) VALUES"
            f" ('base', 'module_project_type', 'ir.module.module', {module})"
        )
        self.appliquer()
        self.assertEqual(self.sql("SELECT count(*) FROM ir_module_module"), "0")
        self.assertEqual(self.sql("SELECT count(*) FROM ir_model_data"), "0")

    def test_an_installed_project_type_stops_the_hop(self):
        self.sql(
            "INSERT INTO ir_module_module (name, state)"
            " VALUES ('project_type', 'installed')"
        )
        fait = subprocess.run(
            ["psql", "-X", "-w", "-q", "-v", "ON_ERROR_STOP=1",
             "-d", self.BASE, "-f", CORRECTIF],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(fait.returncode, 0)
        self.assertIn("project_type is installed", fait.stderr)
        self.assertEqual(self.sql("SELECT count(*) FROM ir_module_module"), "1")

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
        # lecture des copies de l'éditeur ne fait pas tomber le correctif.
        self.sql(
            "INSERT INTO ir_ui_view (key, arch_db, active) VALUES"
            " ('web_editor.scss_x', '<xpath expr=\"//link[@href=''/a.scss'']\">"
            "<attribute name=\"href\">/a.custom.b.scss</attribute></xpath>',"
            " true)"
        )
        self.appliquer()
        valeur = self.sql(
            "SELECT value FROM ir_config_parameter"
            " WHERE key = 'erplibre.migration.view_assets'"
        )
        self.assertEqual(
            json.loads(valeur),
            [{"path": "/a.custom.b.scss", "target": "/a.scss", "website_id": False}],
        )

    def test_it_can_run_twice(self):
        route = self.route(1, self.entrepot(3))
        self.appliquer()
        self.appliquer()
        self.assertEqual(self.societe_route(route), "3")


if __name__ == "__main__":
    unittest.main()
