#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

# This script need to be run when upgrade 14 to 15 when database is created from ERPLibre.
# It is piped into the Odoo 15 shell on the database still at the 14 schema,
# before OpenUpgrade runs: the SQL below names the 14 tables.

# The 15.0.1.1 post-migration of stock writes return_type_id on every
# warehouse, and that write re-checks EVERY check_company field of the
# warehouse. A multi-company database coming from Odoo 8 can hold a warehouse
# whose address, or whose routes, belong to another company: 14 tolerates it,
# 15 stops the migration on "Incompatible companies on records".

# The warehouse address owned by another company becomes shared (NULL), the
# value check_company accepts from any company and that keeps every other
# record pointing at this partner valid.
SQL_ADRESSE_ENTREPOT = """
UPDATE res_partner p
   SET company_id = NULL
  FROM stock_warehouse w
 WHERE w.partner_id = p.id
   AND p.company_id IS NOT NULL
   AND p.company_id <> w.company_id
"""

# A route linked to a warehouse of another company takes the company of its
# warehouses when they all share one and neither its rules nor its products
# belong elsewhere; otherwise it becomes shared (NULL), which the warehouse,
# the rules and the products all accept.
SQL_ROUTES_ENTREPOT = """
WITH lien AS (
    SELECT rel.route_id,
           min(w.company_id) AS societe,
           count(DISTINCT w.company_id) AS nombre
      FROM stock_route_warehouse rel
      JOIN stock_warehouse w ON w.id = rel.warehouse_id
     GROUP BY rel.route_id
), cible AS (
    SELECT r.id,
           CASE WHEN l.nombre = 1
                 AND NOT EXISTS (
                     SELECT 1 FROM stock_rule s
                      WHERE s.route_id = r.id
                        AND s.company_id IS NOT NULL
                        AND s.company_id <> l.societe)
                 AND NOT EXISTS (
                     SELECT 1 FROM stock_route_product rp
                       JOIN product_template t ON t.id = rp.product_id
                      WHERE rp.route_id = r.id
                        AND t.company_id IS NOT NULL
                        AND t.company_id <> l.societe)
                THEN l.societe
           END AS societe
      FROM stock_location_route r
      JOIN lien l ON l.route_id = r.id
     WHERE r.company_id IS NOT NULL
       AND EXISTS (
           SELECT 1 FROM stock_route_warehouse rel
             JOIN stock_warehouse w ON w.id = rel.warehouse_id
            WHERE rel.route_id = r.id
              AND w.company_id <> r.company_id)
)
UPDATE stock_location_route r
   SET company_id = cible.societe
  FROM cible
 WHERE r.id = cible.id
"""

# The same post-migration then writes the receipt and delivery operation
# types of each warehouse. A sequence numbering operation types of another
# company takes their company when they all share one, otherwise it becomes
# shared (NULL).
SQL_SEQUENCES_TYPES = """
WITH cible AS (
    SELECT s.id,
           CASE WHEN count(DISTINCT t.company_id) = 1
                THEN min(t.company_id)
           END AS societe
      FROM ir_sequence s
      JOIN stock_picking_type t ON t.sequence_id = s.id
     WHERE s.company_id IS NOT NULL
     GROUP BY s.id
    HAVING bool_or(t.company_id IS NOT NULL AND t.company_id <> s.company_id)
)
UPDATE ir_sequence s
   SET company_id = cible.societe
  FROM cible
 WHERE s.id = cible.id
"""

print("Running a script in the Odoo shell!")

i = 0
print(
    f"{i}. Remove project_type because OCA project_category migrating to OCA project_type and conflict with odoo14.0/addons/Numigi_odoo-project-addons"
)
# TODO do a migration, copy data to another temporary table
env["ir.module.module"].search([("name", "=", "project_type")]).unlink()
i += 1

# print(
#     f"{i}. Remove project_type because OCA project_category migrating to OCA project_type"
# )
# env["ir.module.module"].search([("name", "=", "l10n_eu_oss_oca")]).unlink()
# i += 1

env.cr.execute("SELECT to_regclass('stock_warehouse')")
if env.cr.fetchone()[0]:
    print(f"{i}. Align the companies of warehouses and their operation types")
    env.cr.execute(SQL_ADRESSE_ENTREPOT)
    print(f"   warehouse addresses made shared: {env.cr.rowcount}")
    env.cr.execute(SQL_ROUTES_ENTREPOT)
    print(f"   warehouse routes realigned: {env.cr.rowcount}")
    env.cr.execute(SQL_SEQUENCES_TYPES)
    print(f"   operation type sequences realigned: {env.cr.rowcount}")
    i += 1

env.cr.commit()

print("End fix migration Odoo 14.0 to Odoo 15.0")
