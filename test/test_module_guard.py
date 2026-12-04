#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La garde de module_guard : aucun module installé ni désinstallé pendant
le chargement du registre d'une montée OpenUpgrade.

Sans Odoo : de faux modèles portent les deux formes de méthode (ancienne
API de 8 et 9, nouvelle depuis 10), un faux registre son état de
chargement, et un faux xml_import la donnée en cours.
"""

import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)

from script.todo.todo_upgrade import (  # noqa: E402
    MODULE_GUARD_ACTION,
    MODULE_GUARD_JOURNAL_ENV,
    OPENUPGRADE_COMPAT_MODULE,
    TodoUpgrade,
    openupgrade_addons,
    openupgrade_full_tree_command,
    parse_transient_purge,
    read_module_guard_journal,
    transient_purge_sql,
)

COMPAT = os.path.join(
    RACINE, "script", "odoo", "openupgrade_addons", OPENUPGRADE_COMPAT_MODULE
)


def charger_garde():
    spec = importlib.util.spec_from_file_location(
        "module_guard_test", os.path.join(COMPAT, "module_guard.py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


garde = charger_garde()


class Registre:
    def __init__(self, ready, init=False):
        self.ready = ready
        self._init = init


class Enregistrements:
    """Un faux recordset de la nouvelle API : des noms et un registre."""

    def __init__(self, noms, registre):
        self.noms = list(noms)
        self.pool = registre
        self.appels = []

    def mapped(self, champ):
        assert champ == "name"
        return list(self.noms)


def faux_modele():
    class Module(Enregistrements):
        _name = "ir.module.module"

        def button_immediate_install(self):
            self.appels.append("install")
            return {"tag": "reload"}

        def button_immediate_uninstall(self):
            self.appels.append("uninstall")
            return {"tag": "reload"}

    return Module


def enveloppe_odoo8(methode):
    """L'enveloppe que l'api.Meta d'Odoo 8 et 9 pose sur chaque méthode
    publique (api.make_wrapper) : (self, *args, **kwargs), `_api` et
    `_orig`. Elle choisit l'API à l'appel ; ici, l'ancienne toujours."""

    def wrapper(self, *args, **kwargs):
        return methode(self, *args, **kwargs)

    wrapper._api = "cr_uid_ids_context"
    wrapper._orig = methode
    return wrapper


def faux_modele_ancien():
    class Ligne:
        def __init__(self, name):
            self.name = name

    class Module:
        _name = "ir.module.module"

        def __init__(self, noms, registre):
            self.noms = noms
            self.pool = registre
            self.appels = []

        def browse(self, cr, uid, ids, context=None):
            return [Ligne(self.noms[i]) for i in ids]

        @enveloppe_odoo8
        def button_immediate_install(self, cr, uid, ids, context=None):
            self.appels.append(("install", ids))
            return {"tag": "reload"}

        @enveloppe_odoo8
        def button_immediate_uninstall(self, cr, uid, ids, context=None):
            self.appels.append(("uninstall", ids))
            return {"tag": "reload"}

    return Module


class xml_import:  # noqa: N801 - le nom que cherche la garde
    def __init__(self, module, xml_filename):
        self.module = module
        self.xml_filename = xml_filename

    def charger(self, fonction):
        return fonction()


class AvecJournal(unittest.TestCase):
    def setUp(self):
        fd, self.journal = tempfile.mkstemp(suffix=".jsonl")
        os.close(fd)
        os.remove(self.journal)
        self.ancien = os.environ.get(garde.JOURNAL_ENV)
        os.environ[garde.JOURNAL_ENV] = self.journal

    def tearDown(self):
        if self.ancien is None:
            os.environ.pop(garde.JOURNAL_ENV, None)
        else:
            os.environ[garde.JOURNAL_ENV] = self.ancien
        if os.path.exists(self.journal):
            os.remove(self.journal)

    def lignes(self):
        if not os.path.exists(self.journal):
            return []
        with open(self.journal) as fichier:
            return [json.loads(ligne) for ligne in fichier]


class TestLaNouvelleApi(AvecJournal):
    def setUp(self):
        super().setUp()
        self.Module = faux_modele()
        self.assertEqual(
            ["button_immediate_install", "button_immediate_uninstall"],
            garde.appliquer(self.Module),
        )

    def test_registre_en_chargement_rien_n_est_desinstalle(self):
        modules = self.Module(["b_mod", "a_mod"], Registre(ready=False))
        with self.assertLogs(garde._logger, "WARNING") as logs:
            self.assertEqual({}, modules.button_immediate_uninstall())
        self.assertEqual([], modules.appels)
        self.assertIn("uninstall of a_mod, b_mod skipped", logs.output[0])
        self.assertEqual(
            [
                {"operation": "uninstall", "module": "a_mod", "source": ""},
                {"operation": "uninstall", "module": "b_mod", "source": ""},
            ],
            self.lignes(),
        )

    def test_registre_en_init_rien_n_est_installe(self):
        modules = self.Module(["a_mod"], Registre(ready=True, init=True))
        with self.assertLogs(garde._logger, "WARNING"):
            self.assertEqual({}, modules.button_immediate_install())
        self.assertEqual([], modules.appels)
        self.assertEqual("install", self.lignes()[0]["operation"])

    def test_registre_pret_l_operation_a_lieu(self):
        modules = self.Module(["a_mod"], Registre(ready=True))
        self.assertEqual({"tag": "reload"}, modules.button_immediate_install())
        self.assertEqual(
            {"tag": "reload"}, modules.button_immediate_uninstall()
        )
        self.assertEqual(["install", "uninstall"], modules.appels)
        self.assertEqual([], self.lignes())

    def test_la_donnee_en_cours_est_nommee(self):
        modules = self.Module(["a_mod"], Registre(ready=False))
        donnees = xml_import("mod_x", "mod_x/views/res_config_settings.xml")
        with self.assertLogs(garde._logger, "WARNING") as logs:
            donnees.charger(modules.button_immediate_uninstall)
        self.assertIn("mod_x/views/res_config_settings.xml", logs.output[0])
        self.assertEqual(
            "mod_x/views/res_config_settings.xml", self.lignes()[0]["source"]
        )

    def test_un_nom_de_fichier_relatif_prend_le_module(self):
        donnees = xml_import("mod_x", "data.xml")
        self.assertEqual(
            "mod_x/data.xml", donnees.charger(garde.donnees_en_cours)
        )

    def test_un_chemin_absolu_est_coupe_au_module(self):
        self.assertEqual(
            "mod_x/views/a.xml",
            garde.chemin_relatif("mod_x", "/srv/addons/mod_x/views/a.xml"),
        )
        self.assertEqual(
            "mod_x/a.xml", garde.chemin_relatif("mod_x", "/srv/ailleurs/a.xml")
        )
        self.assertEqual("mod_x", garde.chemin_relatif("mod_x", ""))

    def test_appliquer_deux_fois_n_enveloppe_qu_une_fois(self):
        self.assertEqual([], garde.appliquer(self.Module))
        modules = self.Module(["a_mod"], Registre(ready=True))
        modules.button_immediate_install()
        self.assertEqual(["install"], modules.appels)

    def test_sans_journal_la_garde_tient(self):
        os.environ.pop(garde.JOURNAL_ENV)
        modules = self.Module(["a_mod"], Registre(ready=False))
        with self.assertLogs(garde._logger, "WARNING"):
            modules.button_immediate_uninstall()
        self.assertEqual([], modules.appels)
        self.assertFalse(os.path.exists(self.journal))


class TestLAncienneApi(AvecJournal):
    def setUp(self):
        super().setUp()
        self.Module = faux_modele_ancien()
        garde.appliquer(self.Module)

    def test_registre_en_chargement_rien_n_est_desinstalle(self):
        modele = self.Module({7: "a_mod"}, Registre(ready=False))
        with self.assertLogs(garde._logger, "WARNING"):
            self.assertEqual(
                {}, modele.button_immediate_uninstall(None, 1, 7, context={})
            )
        self.assertEqual([], modele.appels)
        self.assertEqual("a_mod", self.lignes()[0]["module"])

    def test_registre_pret_les_arguments_passent(self):
        modele = self.Module({7: "a_mod"}, Registre(ready=True))
        modele.button_immediate_install(None, 1, [7], context={})
        self.assertEqual([("install", [7])], modele.appels)

    def test_le_contexte_positionnel_passe(self):
        modele = self.Module({7: "a_mod"}, Registre(ready=False))
        with self.assertLogs(garde._logger, "WARNING"):
            self.assertEqual(
                {}, modele.button_immediate_install(None, 1, [7], {})
            )
        self.assertEqual([], modele.appels)

    def test_les_attributs_de_l_orm_sont_gardes(self):
        methode = self.Module.button_immediate_install
        self.assertEqual("cr_uid_ids_context", methode._api)
        self.assertTrue(callable(methode._orig))


class TestLaClasseTrouvee(unittest.TestCase):
    def test_le_premier_emplacement_present(self):
        paquet = types.ModuleType("odoo.addons.base.module.module")
        Module = faux_modele()
        Module.__module__ = paquet.__name__
        paquet.Module = Module
        anciens = {n: sys.modules.get(n) for n in garde.EMPLACEMENTS}
        for nom in garde.EMPLACEMENTS:
            sys.modules[nom] = None
        sys.modules["odoo.addons.base.module.module"] = paquet
        try:
            self.assertIs(Module, garde.classe_module())
        finally:
            for nom, valeur in anciens.items():
                if valeur is None:
                    sys.modules.pop(nom, None)
                else:
                    sys.modules[nom] = valeur

    def test_aucun_emplacement_rend_none(self):
        anciens = {n: sys.modules.get(n) for n in garde.EMPLACEMENTS}
        for nom in garde.EMPLACEMENTS:
            sys.modules[nom] = None
        try:
            self.assertIsNone(garde.classe_module())
        finally:
            for nom, valeur in anciens.items():
                if valeur is None:
                    sys.modules.pop(nom, None)
                else:
                    sys.modules[nom] = valeur


class TestLeRegistre(unittest.TestCase):
    def test_etats(self):
        self.assertTrue(garde.registre_en_chargement(Registre(False)))
        self.assertTrue(garde.registre_en_chargement(Registre(True, True)))
        self.assertFalse(garde.registre_en_chargement(Registre(True)))
        self.assertFalse(garde.registre_en_chargement(None))
        self.assertFalse(garde.registre_en_chargement(object()))


class TestLeJournalLuParLOutil(unittest.TestCase):
    def test_lecture_dedoublonnee_et_tolerante(self):
        with tempfile.NamedTemporaryFile(
            "w", suffix=".jsonl", delete=False
        ) as f:
            f.write(
                '{"operation": "uninstall", "module": "a_mod", "source": "s"}\n'
                "pas du json\n"
                '{"operation": "uninstall", "module": "a_mod", "source": "t"}\n'
                '{"operation": "install", "module": "b_mod"}\n'
                '{"operation": "autre", "module": "c_mod"}\n'
                "[1]\n"
            )
        try:
            self.assertEqual(
                [("uninstall", "a_mod", "s"), ("install", "b_mod", "")],
                read_module_guard_journal(f.name),
            )
        finally:
            os.remove(f.name)

    def test_journal_absent(self):
        self.assertEqual([], read_module_guard_journal("/nonexistent/j"))

    def test_la_variable_et_les_actions_concordent(self):
        self.assertEqual(garde.JOURNAL_ENV, MODULE_GUARD_JOURNAL_ENV)
        self.assertEqual(
            {o for _m, o in garde.OPERATIONS}, set(MODULE_GUARD_ACTION)
        )


class Pilote:
    """Le strict nécessaire de TodoUpgrade pour note_module_guard."""

    def __init__(self, notes=None):
        self.notes = list(notes or [])

    def note_module_action(self, step, action, module, detail=""):
        self.notes.append((step, action, module, detail))

    def forget_module_actions(self, step, lst_action):
        self.notes = [
            n for n in self.notes if not (n[0] == step and n[1] in lst_action)
        ]


class TestLeJournalInscrit(unittest.TestCase):
    def test_chaque_module_ecarte_entre_dans_module_actions(self):
        with tempfile.NamedTemporaryFile(
            "w", suffix=".jsonl", delete=False
        ) as f:
            f.write(
                '{"operation": "uninstall", "module": "a_mod",'
                ' "source": "mod_x/data.xml"}\n'
                '{"operation": "install", "module": "b_mod", "source": ""}\n'
            )
        pilote = Pilote()
        lst = TodoUpgrade.note_module_guard(pilote, 13, f.name)
        self.assertEqual(2, len(lst))
        self.assertEqual(
            [
                ("13.0", "hop_uninstall_skipped", "a_mod", "mod_x/data.xml"),
                ("13.0", "hop_install_skipped", "b_mod", ""),
            ],
            pilote.notes,
        )
        self.assertFalse(os.path.exists(f.name))

    def test_une_tentative_precedente_est_oubliee(self):
        pilote = Pilote(
            [
                ("13.0", "hop_uninstall_skipped", "a_mod", "x"),
                ("13.0", "no_code_uninstalled", "c_mod", ""),
                ("14.0", "hop_install_skipped", "d_mod", ""),
            ]
        )
        TodoUpgrade.note_module_guard(pilote, 13, "/nonexistent/j")
        self.assertEqual(
            [
                ("13.0", "no_code_uninstalled", "c_mod", ""),
                ("14.0", "hop_install_skipped", "d_mod", ""),
            ],
            pilote.notes,
        )

    def test_sans_journal_rien_n_est_inscrit(self):
        pilote = Pilote()
        self.assertEqual(
            [], TodoUpgrade.note_module_guard(pilote, 13, "/nonexistent/j")
        )
        self.assertEqual([], pilote.notes)


class TestLaPurgeDesAssistants(unittest.TestCase):
    def test_la_colonne_d_ir_model_est_celle_de_la_version(self):
        self.assertIn("WHERE m.transient", transient_purge_sql("transient"))
        self.assertIn("WHERE m.osv_memory", transient_purge_sql("osv_memory"))
        with self.assertRaises(ValueError):
            transient_purge_sql("transient; DROP TABLE x")

    def test_les_xmlids_partent_avec_la_table(self):
        sql = transient_purge_sql("transient")
        self.assertIn("DELETE FROM ir_model_data WHERE model = r.model", sql)
        self.assertLess(
            sql.index("DELETE FROM %I"),
            sql.index("DELETE FROM ir_model_data"),
        )

    def test_lecture_des_lignes(self):
        self.assertEqual(
            [
                ("res.config.settings", 3, ""),
                ("x.wizard", 0, "violates foreign key | constraint"),
            ],
            parse_transient_purge(
                [
                    "res.config.settings|3|",
                    "DO",
                    "x.wizard|0|violates foreign key | constraint",
                    "a|b|c",
                ]
            ),
        )
        self.assertEqual([], parse_transient_purge(None))


class TestLaCommandeJusquA13(unittest.TestCase):
    def test_le_module_est_charge(self):
        commande = openupgrade_full_tree_command("odoo13.0_x", 13, "b_up")
        self.assertIn(f"--load=base,web,{OPENUPGRADE_COMPAT_MODULE}", commande)
        self.assertIn("--no-http", commande)
        self.assertTrue(commande.endswith("-d b_up"))

    def test_odoo_10_et_avant_gardent_no_xmlrpc(self):
        self.assertIn(
            "--no-xmlrpc", openupgrade_full_tree_command("e", 10, "b")
        )

    def test_le_dossier_est_dans_les_addons(self):
        chemins = openupgrade_addons("/ou", 12, racine=RACINE).split(",")
        self.assertTrue(
            os.path.isfile(
                os.path.join(
                    chemins[-1], OPENUPGRADE_COMPAT_MODULE, "__init__.py"
                )
            )
        )

    def test_les_deux_manifestes_existent(self):
        # 8 et 9 ne lisent que __openerp__.py, 19 et plus __manifest__.py.
        for nom in ("__manifest__.py", "__openerp__.py"):
            self.assertTrue(os.path.isfile(os.path.join(COMPAT, nom)), nom)
        with open(os.path.join(COMPAT, "__openerp__.py"), "rb") as fichier:
            fichier.read().decode("ascii")


if __name__ == "__main__":
    unittest.main()
