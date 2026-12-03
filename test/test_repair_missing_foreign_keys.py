#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les clés étrangères déclarées par Odoo et absentes de PostgreSQL.

Odoo jusqu'à 16 échoue en silence à recréer une clé que des lignes
orphelines bloquent ; Odoo 17 refuse alors de charger le registre. Ces
tests tiennent la logique de l'outil sur une base EN MÉMOIRE qui répond
aux mêmes appels que `PsqlDatabase` : ce qui est déclaré, ce qui est
présent, ce qu'on fait des orphelines selon le `ondelete`, l'ordre des
chaînes, et qu'un passage sans --apply n'écrit rien. Les tables et les
valeurs sont inventées.
"""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
)

from script.odoo.migration import (  # noqa: E402
    repair_missing_foreign_keys as rfk,
)

DELTYPE = {v: k for k, v in rfk.CONFDELTYPE.items()}


class FakeDatabase:
    """Une base minimale : tables de lignes, métadonnées d'Odoo.

    `tables` : {table: {"cols": {colonne: not_null}, "rows": [dict]}}.
    Toute colonne est entière. `writes` compte chaque écriture.
    """

    database = "fausse_base"

    def __init__(self, tables, fields, models=(), constraints=(), present=()):
        self.tables = tables
        self.fields = list(fields)
        self.models = list(models)
        self.constraints = list(constraints)
        self.present = list(present)
        self.writes = []
        self.last_error = ""
        self.refuse_add = set()

    def ids(self, table):
        return {r["id"] for r in self.tables[table]["rows"]}

    def catalogue(self):
        colonnes = [
            [table, col, nn]
            for table, d in self.tables.items()
            for col, nn in d["cols"].items()
        ]
        return {
            "models": [list(m) for m in self.models],
            "fields": self.fields,
            "columns": colonnes,
            "constraints": [list(c) for c in self.constraints],
            "present": [list(p) for p in self.present],
        }

    def _orphelines(self, fk):
        cibles = self.ids(fk["target"])
        return [
            r
            for r in self.tables[fk["table"]]["rows"]
            if r.get(fk["column"]) is not None
            and r[fk["column"]] not in cibles
        ]

    def orphans(self, lst_fk):
        return {
            (fk["table"], fk["column"]): len(self._orphelines(fk))
            for fk in lst_fk
        }

    def delete_orphans(self, fk):
        lot = self._orphelines(fk)
        self.writes.append(("delete", fk["table"], len(lot)))
        rows = self.tables[fk["table"]]["rows"]
        self.tables[fk["table"]]["rows"] = [r for r in rows if r not in lot]
        return len(lot)

    def null_orphans(self, fk):
        lot = self._orphelines(fk)
        self.writes.append(("null", fk["table"], len(lot)))
        for r in lot:
            r[fk["column"]] = None
        return len(lot)

    def add_foreign_key(self, fk):
        self.writes.append(("add", fk["table"], fk["column"]))
        if (fk["table"], fk["column"]) in self.refuse_add:
            self.last_error = "ERROR: inventée"
            return False
        self.present.append(
            (
                fk["table"],
                fk["column"],
                fk["target"],
                DELTYPE[fk["ondelete"]],
                f"{fk['table']}_{fk['column']}_fkey",
            )
        )
        return True


def m2o(model, name, relation, on_delete=None, **extra):
    champ = {
        "model": model,
        "name": name,
        "ttype": "many2one",
        "relation": relation,
        "on_delete": on_delete,
    }
    champ.update(extra)
    return champ


def table(cols, rows):
    return {"cols": cols, "rows": rows}


def base_simple(on_delete="cascade", not_null=False, transient=False):
    """Un enfant `x_lot` qui pointe vers `x_cible` ; 2 et 3 orphelins."""
    tables = {
        "x_cible": table({"id": True}, [{"id": 1}]),
        "x_lot": table(
            {"id": True, "cible_id": not_null},
            [
                {"id": 1, "cible_id": 1},
                {"id": 2, "cible_id": 40},
                {"id": 3, "cible_id": 41},
                {"id": 4, "cible_id": None},
            ],
        ),
    }
    return FakeDatabase(
        tables,
        [m2o("x.lot", "cible_id", "x.cible", on_delete)],
        models=[("x.lot", transient), ("x.cible", False)],
    )


def par_cle(rapport):
    return {(fk["table"], fk["column"]): fk for fk in rapport["missing"]}


class TestWhatCountsAsPresent(unittest.TestCase):
    def test_a_key_under_another_name_is_present(self):
        db = base_simple()
        db.present.append(("x_lot", "cible_id", "x_cible", "c", "nom_libre"))
        rapport = rfk.repair(db, apply=True)
        self.assertEqual(rapport["missing"], [])
        self.assertEqual(rapport["present"], 1)
        self.assertEqual(db.writes, [], "une table dont la clé existe")

    def test_a_key_with_another_ondelete_is_still_present(self):
        db = base_simple(on_delete="cascade")
        db.present.append(("x_lot", "cible_id", "x_cible", "r", "x"))
        self.assertEqual(rfk.repair(db, apply=True)["missing"], [])

    def test_a_key_to_another_table_is_a_mismatch_left_alone(self):
        db = base_simple()
        db.tables["x_autre"] = table({"id": True}, [])
        db.present.append(("x_lot", "cible_id", "x_autre", "c", "x"))
        rapport = rfk.repair(db, apply=True)
        self.assertEqual(rapport["missing"], [])
        self.assertEqual(len(rapport["mismatch"]), 1)
        self.assertEqual(rapport["mismatch"][0]["orphans"], 2)
        self.assertEqual(db.writes, [])

    def test_nothing_to_do(self):
        db = base_simple()
        db.tables["x_lot"]["rows"] = [{"id": 1, "cible_id": 1}]
        db.present.append(("x_lot", "cible_id", "x_cible", "c", "k"))
        rapport = rfk.repair(db, apply=True)
        self.assertEqual(rfk.findings(rapport), [])
        self.assertIn("✅", rfk.render(rapport)[0])


class TestWhatIsDeclared(unittest.TestCase):
    def test_a_column_that_does_not_exist_is_ignored(self):
        db = base_simple()
        db.fields.append(m2o("x.lot", "fantome_id", "x.cible", "cascade"))
        noms = [fk["column"] for fk in rfk.repair(db)["missing"]]
        self.assertEqual(noms, ["cible_id"])

    def test_a_target_table_that_does_not_exist_is_ignored(self):
        db = base_simple()
        db.fields = [m2o("x.lot", "cible_id", "x.modele.a.table.propre")]
        self.assertEqual(rfk.repair(db)["missing"], [])

    def test_a_non_stored_field_is_ignored(self):
        db = base_simple()
        db.fields[0]["store"] = "false"
        self.assertEqual(rfk.repair(db)["missing"], [])

    def test_a_field_of_an_uninstalled_module_is_ignored(self):
        db = base_simple()
        db.fields[0]["live"] = False
        self.assertEqual(rfk.repair(db)["missing"], [])

    def test_the_constraint_row_is_reconciled_with_the_field(self):
        db = base_simple()
        db.constraints = [
            ("x.lot", "x_lot_cible_id_fkey"),
            ("x.lot", "x_lot_disparue_fkey"),
        ]
        rapport = rfk.repair(db)
        fk = rapport["missing"][0]
        self.assertEqual(fk["declared_by"], ["fields", "constraint"])
        self.assertEqual(fk["name"], "x_lot_cible_id_fkey")
        self.assertEqual(
            rapport["unresolved_constraints"], ["x_lot_disparue_fkey"]
        )

    def test_many2many_columns_are_declared_in_cascade(self):
        db = base_simple()
        db.tables["x_lot_cible_rel"] = table(
            {"lot_id": False, "cible_id": False},
            [{"lot_id": 1, "cible_id": 1}, {"lot_id": 9, "cible_id": 1}],
        )
        db.fields.append(
            {
                "model": "x.lot",
                "name": "cible_ids",
                "ttype": "many2many",
                "relation": "x.cible",
                "relation_table": "x_lot_cible_rel",
                "column1": "lot_id",
                "column2": "cible_id",
            }
        )
        cles = par_cle(rfk.repair(db))
        self.assertEqual(
            cles[("x_lot_cible_rel", "lot_id")]["target"], "x_lot"
        )
        self.assertEqual(
            cles[("x_lot_cible_rel", "lot_id")]["ondelete"], "cascade"
        )
        self.assertEqual(cles[("x_lot_cible_rel", "lot_id")]["orphans"], 1)

    def test_default_ondelete_follows_odoo(self):
        self.assertEqual(rfk.default_ondelete(False, False, False), "set null")
        self.assertEqual(rfk.default_ondelete(True, False, False), "restrict")
        self.assertEqual(rfk.default_ondelete(True, True, False), "cascade")


def m2m_partage(*declarants, cible_assistant="x_assistant"):
    """Une table de relation `x_lien_rel(lot_id, etiquette_id)` que
    plusieurs modèles déclarent. `declarants` : (modèle, transitoire),
    dans l'ordre où le catalogue les rend. `x_lot` a 2 lignes, la table
    de relation 3 liens valides ; l'assistant n'a aucune ligne."""
    tables = {
        "x_lot": table({"id": True}, [{"id": 1}, {"id": 2}]),
        "x_etiquette": table({"id": True}, [{"id": 7}]),
        cible_assistant: table({"id": True}, []),
        "x_autre_lot": table({"id": True}, [{"id": 1}]),
        "x_lien_rel": table(
            {"lot_id": True, "etiquette_id": True},
            [
                {"lot_id": 1, "etiquette_id": 7},
                {"lot_id": 2, "etiquette_id": 7},
                {"lot_id": 2, "etiquette_id": 7},
            ],
        ),
    }
    champs = [
        {
            "model": modele,
            "name": "etiquette_ids",
            "ttype": "many2many",
            "relation": "x.etiquette",
            "relation_table": "x_lien_rel",
            "column1": "lot_id",
            "column2": "etiquette_id",
        }
        for modele, _transitoire in declarants
    ]
    modeles = list(declarants) + [("x.etiquette", False)]
    return FakeDatabase(tables, champs, models=modeles)


class TestASharedRelationTable(unittest.TestCase):
    """Un assistant qui recopie le many2many d'un modèle ordinaire
    déclare la même table de relation, sa propre table en source."""

    def test_the_regular_model_is_the_target_whatever_the_order(self):
        for ordre in (
            [("x.lot", False), ("x.assistant", True)],
            [("x.assistant", True), ("x.lot", False)],
        ):
            with self.subTest(ordre=ordre):
                db = m2m_partage(*ordre)
                rapport = rfk.repair(db, apply=True)
                cles = par_cle(rapport)
                fk = cles[("x_lien_rel", "lot_id")]
                self.assertEqual(fk["target"], "x_lot")
                self.assertFalse(fk["transient"])
                self.assertFalse(
                    cles[("x_lien_rel", "etiquette_id")]["transient"]
                )
                self.assertEqual(fk["orphans"], 0)
                self.assertEqual(
                    len(db.tables["x_lien_rel"]["rows"]), 3, "aucun lien perdu"
                )
                self.assertIn(
                    (
                        "x_lien_rel",
                        "lot_id",
                        "x_lot",
                        "c",
                        "x_lien_rel_lot_id_fkey",
                    ),
                    db.present,
                )

    def test_a_key_to_any_declared_target_is_present(self):
        db = m2m_partage(("x.lot", False), ("x.assistant", True))
        db.present += [
            ("x_lien_rel", "lot_id", "x_assistant", "c", "a"),
            ("x_lien_rel", "etiquette_id", "x_etiquette", "c", "b"),
        ]
        rapport = rfk.repair(db, apply=True)
        self.assertEqual(rapport["missing"], [])
        self.assertEqual(rapport["mismatch"], [])
        self.assertEqual(db.writes, [])

    def test_two_regular_targets_are_reported_never_repaired(self):
        db = m2m_partage(("x.lot", False), ("x.autre.lot", False))
        rapport = rfk.repair(db, apply=True)
        fk = par_cle(rapport)[("x_lien_rel", "lot_id")]
        self.assertTrue(fk["ambiguous"])
        self.assertEqual(fk["targets"], ["x_autre_lot", "x_lot"])
        self.assertEqual(fk["action"], "report")
        self.assertFalse(fk["applied"])
        self.assertNotIn(("delete", "x_lien_rel", 2), db.writes)
        self.assertNotIn(("add", "x_lien_rel", "lot_id"), db.writes)
        self.assertEqual(len(db.tables["x_lien_rel"]["rows"]), 3)
        self.assertIn(fk, rfk.findings(rapport))
        self.assertTrue(
            any("x_autre_lot, x_lot" in ligne for ligne in rfk.render(rapport))
        )

    def test_a_relation_table_of_wizards_only_stays_transient(self):
        db = m2m_partage(("x.assistant", True))
        fk = par_cle(rfk.repair(db))[("x_lien_rel", "lot_id")]
        self.assertTrue(fk["transient"])
        self.assertEqual(fk["target"], "x_assistant")


class TestOrphansPerOndelete(unittest.TestCase):
    def test_cascade_deletes_the_orphans_then_creates_the_key(self):
        db = base_simple("cascade")
        fk = rfk.repair(db, apply=True)["missing"][0]
        self.assertEqual((fk["orphans"], fk["removed"]), (2, 2))
        self.assertEqual(fk["action"], "delete")
        self.assertTrue(fk["applied"])
        ids = [r["id"] for r in db.tables["x_lot"]["rows"]]
        self.assertEqual(ids, [1, 4], "la ligne sans référence reste")
        self.assertIn(
            ("x_lot", "cible_id", "x_cible", "c", mock.ANY),
            [tuple(p) for p in db.present],
        )

    def test_set_null_empties_the_reference(self):
        db = base_simple("set null")
        fk = rfk.repair(db, apply=True)["missing"][0]
        self.assertEqual(fk["action"], "set_null")
        self.assertTrue(fk["applied"])
        self.assertEqual(len(db.tables["x_lot"]["rows"]), 4)
        valeurs = [r["cible_id"] for r in db.tables["x_lot"]["rows"]]
        self.assertEqual(valeurs, [1, None, None, None])

    def test_set_null_on_a_not_null_column_is_only_reported(self):
        db = base_simple("set null", not_null=True)
        fk = rfk.repair(db, apply=True)["missing"][0]
        self.assertEqual(fk["action"], "report")
        self.assertFalse(fk["applied"])
        self.assertEqual(db.writes, [])

    def test_restrict_with_orphans_is_reported_and_not_created(self):
        db = base_simple("restrict")
        rapport = rfk.repair(db, apply=True)
        fk = rapport["missing"][0]
        self.assertEqual(fk["action"], "report")
        self.assertFalse(fk["applied"])
        self.assertEqual(db.writes, [], "ni ligne touchée ni clé posée")
        self.assertEqual(len(rfk.findings(rapport)), 1)

    def test_restrict_without_orphans_is_simply_created(self):
        db = base_simple("restrict")
        db.tables["x_lot"]["rows"] = [{"id": 1, "cible_id": 1}]
        fk = rfk.repair(db, apply=True)["missing"][0]
        self.assertEqual(fk["action"], "create")
        self.assertTrue(fk["applied"])
        self.assertEqual(db.present[-1][3], "r")

    def test_a_wizard_table_drops_its_orphans_whatever_the_ondelete(self):
        db = base_simple("restrict", not_null=True, transient=True)
        fk = rfk.repair(db, apply=True)["missing"][0]
        self.assertTrue(fk["transient"])
        self.assertEqual(fk["action"], "delete")
        self.assertTrue(fk["applied"])
        self.assertEqual(len(db.tables["x_lot"]["rows"]), 2)

    def test_a_failed_creation_is_recorded_not_raised(self):
        db = base_simple("cascade")
        db.refuse_add.add(("x_lot", "cible_id"))
        fk = rfk.repair(db, apply=True)["missing"][0]
        self.assertEqual(fk["action"], "failed")
        self.assertIn("inventée", fk["error"])


class TestChains(unittest.TestCase):
    def base_chaine(self):
        """x_haut ← x_milieu ← x_bas, tout en cascade, aucune clé.

        Le milieu 2 pointe vers un haut disparu ; le bas 2 pointe vers
        lui et n'est orphelin qu'UNE FOIS le milieu nettoyé.
        """
        tables = {
            "x_haut": table({"id": True}, [{"id": 1}]),
            "x_milieu": table(
                {"id": True, "haut_id": False},
                [{"id": 1, "haut_id": 1}, {"id": 2, "haut_id": 50}],
            ),
            "x_bas": table(
                {"id": True, "milieu_id": False},
                [{"id": 1, "milieu_id": 1}, {"id": 2, "milieu_id": 2}],
            ),
        }
        # Déclarées dans l'ordre défavorable : le bas d'abord.
        return FakeDatabase(
            tables,
            [
                m2o("x.bas", "milieu_id", "x.milieu", "cascade"),
                m2o("x.milieu", "haut_id", "x.haut", "cascade"),
            ],
        )

    def test_dry_run_counts_the_first_level_only(self):
        cles = par_cle(rfk.repair(self.base_chaine()))
        self.assertEqual(cles[("x_bas", "milieu_id")]["orphans"], 0)
        self.assertEqual(cles[("x_milieu", "haut_id")]["orphans"], 1)

    def test_the_chain_is_followed_in_dependency_order(self):
        db = self.base_chaine()
        cles = par_cle(rfk.repair(db, apply=True))
        self.assertEqual(cles[("x_milieu", "haut_id")]["removed"], 1)
        self.assertEqual(cles[("x_bas", "milieu_id")]["removed"], 1)
        self.assertEqual([r["id"] for r in db.tables["x_bas"]["rows"]], [1])
        self.assertTrue(all(fk["applied"] for fk in cles.values()))

    def test_dependency_order_puts_the_source_of_a_target_first(self):
        bas = {"table": "x_bas", "target": "x_milieu"}
        milieu = {"table": "x_milieu", "target": "x_haut"}
        self.assertEqual(rfk.dependency_order([bas, milieu]), [milieu, bas])

    def test_a_cycle_does_not_hang(self):
        a = {"table": "x_a", "target": "x_b"}
        b = {"table": "x_b", "target": "x_a"}
        self.assertEqual(len(rfk.dependency_order([a, b])), 2)

    def test_a_self_reference_repeats_until_no_orphan(self):
        tables = {
            "x_noeud": table(
                {"id": True, "parent_id": False},
                [
                    {"id": 1, "parent_id": None},
                    {"id": 2, "parent_id": 70},
                    {"id": 3, "parent_id": 2},
                    {"id": 4, "parent_id": 3},
                    {"id": 5, "parent_id": 1},
                ],
            )
        }
        db = FakeDatabase(
            tables, [m2o("x.noeud", "parent_id", "x.noeud", "cascade")]
        )
        fk = rfk.repair(db, apply=True)["missing"][0]
        self.assertEqual(fk["removed"], 3)
        self.assertEqual(
            [r["id"] for r in db.tables["x_noeud"]["rows"]], [1, 5]
        )


class TestDryRun(unittest.TestCase):
    def test_dry_run_writes_nothing(self):
        for ondelete in ("cascade", "set null", "restrict"):
            db = base_simple(ondelete)
            rapport = rfk.repair(db, apply=False)
            self.assertEqual(db.writes, [], ondelete)
            self.assertFalse(rapport["applied"])
            self.assertFalse(rapport["missing"][0]["applied"])
            self.assertEqual(rapport["missing"][0]["orphans"], 2)

    def test_dry_run_tells_what_it_would_do(self):
        actions = {
            o: rfk.repair(base_simple(o))["missing"][0]["action"]
            for o in ("cascade", "set null", "restrict")
        }
        self.assertEqual(
            actions,
            {
                "cascade": "delete",
                "set null": "set_null",
                "restrict": "report",
            },
        )

    def test_render_invites_to_apply(self):
        texte = "\n".join(rfk.render(rfk.repair(base_simple())))
        self.assertIn("x_lot.cible_id", texte)
        self.assertIn("--apply", texte)


class TestSql(unittest.TestCase):
    FK = {
        "table": 'x_"lot',
        "column": "cible_id",
        "target": "x_cible",
        "ondelete": "set null",
    }

    def test_identifiers_are_quoted(self):
        self.assertIn('"x_""lot"', rfk.delete_sql(self.FK))

    def test_the_key_is_created_like_odoo_does(self):
        self.assertEqual(
            rfk.add_sql(self.FK),
            'ALTER TABLE "x_""lot" ADD FOREIGN KEY ("cible_id")'
            ' REFERENCES "x_cible"(id) ON DELETE SET NULL',
        )

    def test_the_count_is_a_single_union(self):
        sql = rfk.count_sql([self.FK, dict(self.FK, column="autre_id")])
        self.assertEqual(sql.count("UNION ALL"), 1)
        self.assertIn("'x_\"lot'", sql)


class TestMain(unittest.TestCase):
    def test_json_report_and_exit_code(self):
        db = base_simple("restrict")
        with tempfile.TemporaryDirectory() as dossier, mock.patch.object(
            rfk, "PsqlDatabase", return_value=db
        ), mock.patch("builtins.print"):
            chemin = os.path.join(dossier, "sous", "fk.json")
            code = rfk.main(["-d", "fausse_base", "--json", chemin])
            with open(chemin, encoding="utf-8") as fichier:
                rapport = json.load(fichier)
        self.assertEqual(code, 1)
        self.assertEqual(rapport["missing"][0]["column"], "cible_id")
        self.assertEqual(db.writes, [])

    def test_unreadable_database_is_exit_2(self):
        class Muette(FakeDatabase):
            def catalogue(self):
                return None

        db = Muette({}, [])
        with mock.patch.object(
            rfk, "PsqlDatabase", return_value=db
        ), mock.patch("builtins.print"):
            self.assertEqual(rfk.main(["-d", "fausse_base"]), 2)


if __name__ == "__main__":
    unittest.main()
