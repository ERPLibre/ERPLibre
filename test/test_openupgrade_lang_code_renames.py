#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les codes de langue renommés par les pre-migrations base d'OpenUpgrade.

La 13.0 renomme `ar_AA` en `ar_001` et `fil` en `fil_PH`, la 14.0 fond
`fil_PH` dans `tl_PH`, la 18.0 renomme `sr_RS` en `sr@Cyrl`. Le code vit
ailleurs que dans `res_lang` : clé étrangère sans ON UPDATE CASCADE
(`ir_translation.lang` jusqu'en 15.0), colonnes sans clé
(`res_partner.lang`...), références à l'id (`website.default_lang_id`),
clés des valeurs traduites jsonb depuis 16.0. Les tests chargent les
fonctions depuis les dépôts OpenUpgrade posés par Google Repo, avec un
curseur factice qui consigne les requêtes : ils vérifient l'ordre et
l'ensemble des requêtes, sans base. Sans le dépôt, ou à une révision qui
ne porte pas encore le correctif, ils sont sautés. `openupgradelib`,
`psycopg2.sql` et les modules Odoo importés au chargement sont remplacés
le temps de l'import.
"""

import importlib.util
import os
import sys
import types
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT_13 = os.path.join(
    REPO,
    "odoo13.0",
    "OCA_OpenUpgrade",
    "odoo",
    "addons",
    "base",
    "migrations",
    "13.0.1.3",
    "pre-migration.py",
)
SCRIPT_14 = os.path.join(
    REPO,
    "odoo14.0",
    "OCA_OpenUpgrade",
    "openupgrade_scripts",
    "scripts",
    "base",
    "14.0.1.3",
    "pre-migrate.py",
)
SCRIPT_18 = os.path.join(
    REPO,
    "odoo18.0",
    "OCA_OpenUpgrade",
    "openupgrade_scripts",
    "scripts",
    "base",
    "18.0.1.3",
    "pre-migration.py",
)

FK_DEF = "FOREIGN KEY (lang) REFERENCES res_lang(code)"


def _porte(script, marqueur):
    """Vrai si `script` existe et contient `marqueur`.

    Le dépôt OpenUpgrade est figé par le manifeste de Google Repo : à une
    révision antérieure au correctif, le fichier existe sans la fonction
    testée, et le test est sauté plutôt qu'échoué.
    """
    try:
        with open(script, encoding="utf-8") as fichier:
            return marqueur in fichier.read()
    except OSError:
        return False


class _SQL(str):
    """Remplace psycopg2.sql.SQL : la requête composée reste une chaîne."""

    def format(self, *args, **kwargs):
        return _SQL(str.format(self, *args, **kwargs))

    def join(self, parts):
        return _SQL(str.join(self, parts))


def _identifier(nom):
    return _SQL('"%s"' % nom)


class FauxCurseur:
    """Consigne chaque requête ; `reponses` donne les lignes rendues.

    `reponses` est une liste de (fragment, lignes) : la première entrée
    dont le fragment figure dans la requête fournit le résultat.
    """

    def __init__(self, reponses):
        self.reponses = reponses
        self.requetes = []
        self._lignes = []

    def execute(self, requete, args=None):
        self.requetes.append((" ".join(str(requete).split()), args))
        self._lignes = []
        for fragment, lignes in self.reponses:
            if fragment in requete and (
                not callable(lignes) or lignes(args) is not None
            ):
                self._lignes = lignes(args) if callable(lignes) else lignes
                break

    def fetchone(self):
        return self._lignes[0] if self._lignes else None

    def fetchall(self):
        return list(self._lignes)


def _charger(script, nom, odoo_modules):
    """Charge un script de migration avec des dépendances factices."""
    fusions = []

    def logged_query(cr, query, args=None, skip_no_result=False):
        cr.execute(query, args)

    openupgrade = types.SimpleNamespace(
        migrate=lambda **kw: lambda f: f,
        logged_query=logged_query,
        get_model2table=lambda model: {
            "ir.actions.act_window": "ir_actions",
            "ir.actions.server": "ir_actions",
        }.get(model, model.replace(".", "_")),
    )
    merge = types.SimpleNamespace(
        merge_records=lambda env, *a, **kw: fusions.append((a, kw))
    )
    faux = {
        "openupgradelib": types.SimpleNamespace(
            openupgrade=openupgrade, openupgrade_merge_records=merge
        ),
        "openupgradelib.openupgrade": openupgrade,
        "openupgradelib.openupgrade_merge_records": merge,
        "psycopg2": types.SimpleNamespace(),
        "psycopg2.sql": types.SimpleNamespace(
            SQL=_SQL,
            Identifier=_identifier,
            Literal=lambda valeur: _SQL("'%s'" % valeur),
        ),
    }
    faux["psycopg2"].sql = faux["psycopg2.sql"]
    faux.update(odoo_modules)
    anciens = {k: sys.modules.get(k) for k in faux}
    sys.modules.update(faux)
    try:
        spec = importlib.util.spec_from_file_location(nom, script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module, fusions
    finally:
        for cle, ancien in anciens.items():
            if ancien is None:
                sys.modules.pop(cle, None)
            else:
                sys.modules[cle] = ancien


def _modules_odoo_13():
    apriori = types.SimpleNamespace(renamed_modules={}, merged_modules={})
    lib = types.SimpleNamespace(apriori=apriori)
    module = types.SimpleNamespace(get_module_resource=lambda *a: None)
    return {
        "odoo": types.SimpleNamespace(),
        "odoo.addons": types.SimpleNamespace(),
        "odoo.addons.openupgrade_records": types.SimpleNamespace(lib=lib),
        "odoo.addons.openupgrade_records.lib": lib,
        "odoo.modules": types.SimpleNamespace(module=module),
        "odoo.modules.module": module,
    }


def _modules_odoo_18():
    apriori = types.SimpleNamespace(renamed_modules={}, merged_modules={})
    scripts = types.SimpleNamespace(apriori=apriori)
    return {
        "odoo": types.SimpleNamespace(),
        "odoo.addons": types.SimpleNamespace(),
        "odoo.addons.openupgrade_scripts": scripts,
        "odoo.addons.openupgrade_scripts.apriori": apriori,
    }


def _modules_odoo_14():
    apriori = types.SimpleNamespace(renamed_modules={}, merged_modules={})
    scripts = types.SimpleNamespace(apriori=apriori)
    return {
        "odoo": types.SimpleNamespace(tools=types.SimpleNamespace(config={})),
        "odoo.addons": types.SimpleNamespace(),
        "odoo.addons.openupgrade_scripts": scripts,
        "odoo.addons.openupgrade_scripts.apriori": apriori,
    }


def _res_lang(codes):
    """Réponse à « SELECT ... FROM res_lang WHERE code = %s »."""

    def lignes(args):
        return codes.get(args[0], [])

    return lignes


@unittest.skipUnless(
    _porte(SCRIPT_13, "pg_constraint"), "OpenUpgrade 13.0 sans le correctif"
)
class TestFixLangTable13(unittest.TestCase):
    COLONNES = [
        ("ir_translation", "lang"),
        ("res_partner", "lang"),
        ("website", "default_lang_code"),
    ]

    def _lancer(self, codes):
        module, fusions = _charger(
            SCRIPT_13, "ou_base_13_pre", _modules_odoo_13()
        )
        cr = FauxCurseur(
            [
                ("FROM res_lang WHERE code", _res_lang(codes)),
                (
                    "FROM pg_constraint",
                    [("ir_translation", "fk_lang", FK_DEF)],
                ),
                ("FROM information_schema.columns", self.COLONNES),
            ]
        )
        module.fix_lang_table(types.SimpleNamespace(cr=cr))
        return [q for q, _a in cr.requetes], cr.requetes, fusions

    def _index(self, requetes, debut):
        return next(i for i, q in enumerate(requetes) if q.startswith(debut))

    def test_aucun_ancien_code_aucune_requete_d_ecriture(self):
        requetes, _tout, fusions = self._lancer({"en_US": [(1, True)]})
        self.assertFalse(
            [q for q in requetes if not q.startswith("SELECT")], requetes
        )
        self.assertFalse(fusions)

    def test_renommage_cle_levee_puis_restauree(self):
        requetes, tout, fusions = self._lancer({"ar_AA": [(3, True)]})
        drop = self._index(requetes, "ALTER TABLE ir_translation DROP")
        trad = self._index(requetes, 'UPDATE "ir_translation" SET "lang"')
        partner = self._index(requetes, 'UPDATE "res_partner" SET "lang"')
        lang = self._index(requetes, "UPDATE res_lang SET code")
        add = self._index(requetes, "ALTER TABLE ir_translation ADD")
        self.assertLess(drop, trad)
        self.assertLess(trad, lang)
        self.assertLess(partner, lang)
        self.assertEqual(add, len(requetes) - 1)
        self.assertEqual(
            requetes[add],
            "ALTER TABLE ir_translation ADD CONSTRAINT fk_lang " + FK_DEF,
        )
        self.assertIn(
            ("ar_001", 3), [a for q, a in tout if q == requetes[lang]]
        )
        self.assertIn(
            'UPDATE "website" SET "default_lang_code" = %(new)s '
            'WHERE "default_lang_code" = %(old)s',
            requetes,
        )
        self.assertTrue(any("UPDATE ir_default" in q for q in requetes))
        self.assertFalse(
            any("DELETE FROM ir_translation" in q for q in requetes)
        )
        self.assertFalse(fusions)

    def test_nouveau_code_existant_fusion(self):
        requetes, tout, fusions = self._lancer(
            {"fil": [(23, True)], "fil_PH": [(90,)]}
        )
        dedoublon = self._index(requetes, "DELETE FROM ir_translation o")
        trad = self._index(requetes, 'UPDATE "ir_translation" SET "lang"')
        xmlid = self._index(requetes, "UPDATE ir_model_data SET res_id")
        self.assertLess(dedoublon, trad)
        self.assertLess(trad, xmlid)
        self.assertEqual(tout[xmlid][1], (90, 23))
        # L'ancienne langue active garde le nouveau code actif.
        self.assertIn(
            "UPDATE res_lang SET active = TRUE WHERE id = %s", requetes
        )
        self.assertFalse(
            any(q.startswith("UPDATE res_lang SET code") for q in requetes)
        )
        self.assertEqual(
            fusions,
            [
                (
                    ("res.lang", [23], 90),
                    {"method": "sql", "model_table": "res_lang"},
                )
            ],
        )
        self.assertTrue(
            requetes[-1].startswith("ALTER TABLE ir_translation ADD")
        )


@unittest.skipUnless(
    _porte(SCRIPT_14, "def merge_filipino_into_tagalog"),
    "OpenUpgrade 14.0 sans le correctif",
)
class TestFilipinoTagalog14(unittest.TestCase):
    COLONNES = [("ir_translation", "lang"), ("res_partner", "lang")]
    CLES_ID = [
        ("crm_lead", "lang_id", False),
        ("website", "default_lang_id", False),
        ("website_lang_rel", "lang_id", True),
    ]

    def _lancer(self, fil, tl):
        module, _fusions = _charger(
            SCRIPT_14, "ou_base_14_pre", _modules_odoo_14()
        )
        cr = FauxCurseur(
            [
                ("FROM res_lang WHERE code = 'fil_PH'", fil),
                ("FROM res_lang WHERE code = 'tl_PH'", tl),
                ("table_name = 'res_lang'", [("active",), ("direction",)]),
                ("INSERT INTO res_lang", [(86,)]),
                ("c.column_name ~", self.COLONNES),
                ("FROM pg_constraint con", self.CLES_ID),
            ]
        )
        module.merge_filipino_into_tagalog(cr)
        return [q for q, _a in cr.requetes], cr.requetes

    def _index(self, requetes, debut):
        return next(i for i, q in enumerate(requetes) if q.startswith(debut))

    def test_sans_filipino_rien(self):
        requetes, _tout = self._lancer([], [(79,)])
        self.assertEqual(len(requetes), 1)

    def test_fusion_dans_tagalog_puis_desactivation(self):
        requetes, tout = self._lancer([(23, True)], [(79,)])
        self.assertFalse(any("INSERT INTO" in q for q in requetes))
        actif = self._index(requetes, "UPDATE res_lang SET active = TRUE")
        self.assertEqual(tout[actif][1], (79,))
        dedoublon = self._index(requetes, "DELETE FROM ir_translation o")
        trad = self._index(requetes, 'UPDATE "ir_translation" SET "lang"')
        self.assertLess(dedoublon, trad)
        self.assertIn(
            'UPDATE "res_partner" SET "lang" = \'tl_PH\' '
            "WHERE \"lang\" = 'fil_PH'",
            requetes,
        )
        self.assertTrue(any("UPDATE ir_default" in q for q in requetes))
        # La table de relation perd d'abord les paires déjà présentes.
        rel = self._index(requetes, 'DELETE FROM "website_lang_rel" o')
        maj_rel = self._index(requetes, 'UPDATE "website_lang_rel"')
        self.assertLess(rel, maj_rel)
        self.assertFalse(any('DELETE FROM "website" ' in q for q in requetes))
        defaut = self._index(requetes, 'UPDATE "website" SET')
        self.assertEqual(tout[defaut][1], {"old": 23, "new": 79})
        self.assertEqual(
            tout[-1],
            ("UPDATE res_lang SET active = FALSE WHERE id = %s", (23,)),
        )

    def test_tagalog_absent_cree_avec_son_xmlid(self):
        requetes, tout = self._lancer([(23, False)], [])
        ins = self._index(requetes, "INSERT INTO res_lang")
        imd = self._index(requetes, "INSERT INTO ir_model_data")
        self.assertLess(ins, imd)
        self.assertIn('"active", "direction"', requetes[ins])
        self.assertEqual(tout[imd][1], (86,))
        self.assertIn("'lang_tl'", requetes[imd])
        # Une langue inactive n'en active pas une autre.
        self.assertFalse(
            any(
                q.startswith("UPDATE res_lang SET active = TRUE")
                for q in requetes
            )
        )
        defaut = self._index(requetes, 'UPDATE "website" SET')
        self.assertEqual(tout[defaut][1], {"old": 23, "new": 86})


@unittest.skipUnless(
    _porte(SCRIPT_18, "jsonb_build_object"),
    "OpenUpgrade 18.0 sans le correctif",
)
class TestSerbianLangCode18(unittest.TestCase):
    COLONNES = [
        ("res_partner", "lang", "character varying"),
        ("res_lang", "code", "character varying"),
        ("res_lang", "lang", "character varying"),
        ("ir_actions", "name", "jsonb"),
        ("ir_actions", "help", "jsonb"),
        ("ir_ui_view", "arch_db", "jsonb"),
        ("account_move_line", "analytic_distribution", "jsonb"),
    ]
    CHAMPS = [
        ("ir.actions.act_window", "name"),
        ("ir.actions.server", "name"),
        ("ir.actions.act_window", "help"),
        ("ir.ui.view", "arch_db"),
        ("res.partner", "comment"),
    ]

    def _lancer(self, sr_rs):
        module, _fusions = _charger(
            SCRIPT_18, "ou_base_18_pre", _modules_odoo_18()
        )
        cr = FauxCurseur(
            [
                ("FROM res_lang WHERE code", [(1,)] if sr_rs else []),
                ("FROM information_schema.columns", self.COLONNES),
                ("FROM ir_model_fields", self.CHAMPS),
            ]
        )
        module._fix_serbian_res_lang_record(cr)
        return [q for q, _a in cr.requetes]

    def test_sans_serbe_rien(self):
        self.assertEqual(len(self._lancer(False)), 1)

    def test_colonnes_et_cles_jsonb_deplacees(self):
        requetes = self._lancer(True)
        self.assertTrue(requetes[1].startswith("UPDATE res_lang SET code"))
        self.assertIn(
            'UPDATE "res_partner" SET "lang" = %(new)s '
            'WHERE "lang" = %(old)s',
            requetes,
        )
        self.assertFalse(any('UPDATE "res_lang"' in q for q in requetes))
        jsonb = [q for q in requetes if "jsonb_build_object" in q]
        # Une requête par table ; deux modèles sur ir_actions, une seule
        # affectation par colonne.
        self.assertEqual(
            [q.split('"')[1] for q in jsonb], ["ir_actions", "ir_ui_view"]
        )
        self.assertEqual(jsonb[0].count('"name" = CASE'), 1)
        self.assertEqual(jsonb[0].count('"help" = CASE'), 1)
        self.assertFalse(any("analytic_distribution" in q for q in requetes))


if __name__ == "__main__":
    unittest.main()
