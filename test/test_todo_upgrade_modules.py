#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Ce que la base doit être avant chaque étape qui la lit ou la monte.

Trois garanties, chacune sur un pilote dont les entrées et sorties sont
simulées (psql, apriori, graphe des dépendances, commandes) :

- le code source en avance sur la base est mis à jour à la version source,
  sans question, avant la neutralisation et le nettoyage ;
- une fusion d'OpenUpgrade vers un module que la base ne porte pas ne
  rallume pas une cible sans tables : les modules fusionnés qui n'ont plus
  rien à porter partent, la cible d'auxiliaires encore utiles est installée
  à la source, une tête garde le chemin de la fusion, et la garde refuse le
  palier quand rien de cela n'a suffi ;
- tout module sans code au palier suivant est retiré avant lui, avec ses
  dépendants, même après une reprise.

Les noms de modules sont inventés.
"""

import ast
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from script.odoo.migration import report_migration as rm
from script.odoo.migration import schema_behind_code as sbc
from script.todo import todo_upgrade as tu
from script.todo.todo_i18n import t
from script.todo.todo_upgrade import TodoUpgrade

PILOTE = (
    Path(__file__).resolve().parent.parent
    / "script"
    / "todo"
    / "todo_upgrade.py"
)


def pilote(**reponses):
    """Un vrai TodoUpgrade dont chaque entrée-sortie est remplacée.

    Les méthodes de décision restent les vraies ; celles qui lisent la base
    ou lancent une commande rendent ce que le test choisit, et notent leurs
    appels dans `appels`.
    """
    obj = TodoUpgrade.__new__(TodoUpgrade)
    obj.dct_progression = {}
    obj.dct_module_per_version = {12: [], 13: []}
    obj.lst_command_executed = []
    obj.appels = []

    def note(nom, rendu=None):
        def faux(*args, **kwargs):
            obj.appels.append((nom, args))
            valeur = reponses.get(nom, rendu)
            if callable(valeur):
                return valeur(*args, **kwargs)
            return valeur

        return faux

    for nom, rendu in (
        ("write_config", None),
        ("switch_odoo", None),
        ("uninstall_from_database", None),
        ("install_from_database", None),
        ("forget_modules", []),
        ("note_removed_without_code", []),
        ("record_event", None),
        ("still_installed", []),
        ("installed_among", []),
        ("module_applications", set()),
        ("targets_with_models", set()),
        ("module_states", None),
        ("restore_pending", {}),
        ("settle_pending_modules", []),
        ("todo_upgrade_execute", (0, "")),
        ("deactivate_orphan_views", None),
        ("ask", ""),
    ):
        setattr(obj, nom, note(nom, rendu))
    for nom in (
        "read_apriori",
        "modules_of_database",
        "installed_dependents",
        "check_addons_exist",
        "psql_lines",
        "code_ahead",
    ):
        if nom in reponses:
            setattr(obj, nom, note(nom))
    return obj


def appels(obj, nom):
    return [args for n, args in obj.appels if n == nom]


def dependants(dct):
    """installed_dependents(base, module) lu dans {base: {module: [...]}}."""
    return lambda base, module, **_kw: dct.get(base, {}).get(module, [])


# ---------------------------------------------------------------------------
# A. Fusions d'apriori vers un module non installé
# ---------------------------------------------------------------------------


class TestClassifyMerges(unittest.TestCase):
    def test_helpers_left_behind_are_orphans_together(self):
        # x_util sert x_vac et x_web, qui ne servaient que des thèmes
        # retirés au palier : les trois tombent ensemble.
        groupes = tu.classify_merges(
            {"x_util": "x_doc", "x_vac": "x_doc", "x_web": "x_doc"},
            {"base", "x_util", "x_vac", "x_web"},
            {
                "x_util": ["x_vac", "x_theme"],
                "x_vac": ["x_web"],
                "x_web": ["x_theme"],
            },
            {"x_util": ["x_vac"], "x_vac": ["x_web"], "x_web": []},
            set(),
        )
        self.assertEqual(
            groupes,
            [
                {
                    "target": "x_doc",
                    "heads": [],
                    "orphans": ["x_util", "x_vac", "x_web"],
                    "helpers": [],
                }
            ],
        )

    def test_a_lone_module_that_is_not_an_application_is_an_orphan(self):
        # Rien n'en dépend et ce n'est pas une application : rien à porter,
        # et sa fusion rallumerait une cible sans tables.
        groupes = tu.classify_merges(
            {"x_lone": "x_doc", "x_util": "x_doc"},
            {"x_lone", "x_util"},
            {"x_lone": [], "x_util": ["x_lone"]},
            {"x_lone": [], "x_util": ["x_lone"]},
            set(),
        )
        self.assertEqual(groupes[0]["heads"], [])
        self.assertEqual(groupes[0]["orphans"], ["x_lone", "x_util"])
        self.assertEqual(groupes[0]["helpers"], [])

    def test_an_application_is_a_head_and_keeps_its_helpers(self):
        groupes = tu.classify_merges(
            {"x_app": "x_doc", "x_util": "x_doc"},
            {"x_app", "x_util"},
            {"x_app": [], "x_util": ["x_app"]},
            {"x_app": [], "x_util": ["x_app"]},
            {"x_app"},
        )
        self.assertEqual(groupes[0]["heads"], ["x_app"])
        self.assertEqual(groupes[0]["helpers"], ["x_util"])
        self.assertEqual(groupes[0]["orphans"], [])

    def test_orphans_of_another_group_do_not_hold_a_module(self):
        # x_web (fusionné ailleurs) ne sert plus rien : il ne retient pas
        # x_util, et aucune cible n'est installée pour rien.
        groupes = tu.classify_merges(
            {"x_util": "x_doc", "x_web": "x_preview"},
            {"x_util", "x_web"},
            {"x_util": ["x_web"], "x_web": ["x_theme"]},
            {"x_util": ["x_web"], "x_web": []},
            set(),
        )
        self.assertEqual(
            [(g["target"], g["orphans"], g["helpers"]) for g in groupes],
            [("x_doc", ["x_util"], []), ("x_preview", ["x_web"], [])],
        )

    def test_an_application_or_an_unknown_graph_is_a_head(self):
        groupes = tu.classify_merges(
            {"x_app": "x_doc", "x_util": "x_doc"},
            {"x_app", "x_util"},
            {"x_app": ["x_ext"], "x_util": None},
            {"x_app": [], "x_util": []},
            {"x_app"},
        )
        self.assertEqual(groupes[0]["heads"], ["x_app", "x_util"])

    def test_a_target_already_installed_is_not_a_case(self):
        self.assertEqual(
            tu.classify_merges(
                {"x_util": "x_doc"}, {"x_util", "x_doc"}, {}, {}, set()
            ),
            [],
        )

    def test_blocking_needs_no_head_and_no_model(self):
        groupe = {
            "target": "x_doc",
            "heads": [],
            "orphans": [],
            "helpers": ["x_util"],
        }
        self.assertEqual(tu.blocking_merges([groupe], set()), [groupe])
        self.assertEqual(tu.blocking_merges([groupe], {"x_doc"}), [])
        tete = dict(groupe, heads=["x_app"])
        # Une tête qui a ses propres modèles porte ce que la cible reprend.
        self.assertEqual(tu.blocking_merges([tete], {"x_app"}), [])
        # Une tête sans modèle, vers une cible sans modèle : refusé.
        self.assertEqual(tu.blocking_merges([tete], set()), [tete])

    def test_a_target_without_scripts_passes_as_a_rename(self):
        groupe = {
            "target": "x_doc",
            "heads": [],
            "orphans": [],
            "helpers": ["x_util"],
        }
        self.assertEqual(tu.blocking_merges([groupe], set(), set()), [])
        self.assertEqual(
            tu.blocking_merges([groupe], set(), {"x_doc"}), [groupe]
        )
        # Une cible avec modèles passe, scripts ou non.
        self.assertEqual(
            tu.blocking_merges([groupe], {"x_doc"}, {"x_doc"}), []
        )


class TestMergeTargetScripts(unittest.TestCase):
    """Un checkout inventé dans un dossier temporaire."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.racine = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def fichier(self, *morceaux):
        chemin = os.path.join(self.racine, *morceaux)
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "w", encoding="utf-8") as handle:
            handle.write("")
        return chemin

    def module(self, *dossier):
        self.fichier(*dossier, "__manifest__.py")

    def test_analysis_only_is_a_rename(self):
        ou = ("odoo11.0", "OCA_OpenUpgrade", "addons", "x_doc")
        self.module(*ou)
        self.fichier(*ou, "migrations", "11.0.1.0", "openupgrade_analysis.txt")
        self.fichier(*ou, "migrations", "11.0.1.0", "x_helper.py")
        self.assertEqual(
            tu.merge_target_scripts(["x_doc"], 11, self.racine), {"x_doc": []}
        )

    def test_a_post_script_counts(self):
        ou = ("odoo11.0", "OCA_OpenUpgrade", "odoo", "addons", "x_doc")
        self.module(*ou)
        script = self.fichier(
            *ou, "migrations", "11.0.1.0", "post-migration.py"
        )
        self.assertEqual(
            tu.merge_target_scripts(["x_doc"], 11, self.racine),
            {"x_doc": [script]},
        )

    def test_another_series_is_ignored_and_0_0_0_counts(self):
        ou = ("odoo11.0", "OCA_OpenUpgrade", "addons", "x_doc")
        self.module(*ou)
        self.fichier(*ou, "migrations", "9.0.1.0", "pre-migration.py")
        self.fichier(*ou, "migrations", "12.0.1.0", "pre-migration.py")
        self.assertEqual(
            tu.merge_target_scripts(["x_doc"], 11, self.racine), {"x_doc": []}
        )
        script = self.fichier(*ou, "migrations", "0.0.0", "end-check.py")
        sans_serie = self.fichier(*ou, "migrations", "1.1", "pre-move.py")
        self.assertEqual(
            tu.merge_target_scripts(["x_doc"], 11, self.racine),
            {"x_doc": sorted([script, sans_serie])},
        )

    def test_the_14_layout_counts(self):
        self.module("odoo14.0", "odoo", "addons", "x_doc")
        script = self.fichier(
            "odoo14.0",
            "OCA_OpenUpgrade",
            "openupgrade_scripts",
            "scripts",
            "x_doc",
            "14.0.1.0",
            "pre-migration.py",
        )
        self.assertEqual(
            tu.merge_target_scripts(["x_doc"], 14, self.racine),
            {"x_doc": [script]},
        )

    def test_an_addons_repository_counts(self):
        depot = ("odoo16.0", "addons", "x_org_x_repo", "x_doc")
        self.module(*depot)
        script = self.fichier(
            *depot, "migrations", "16.0.2.0", "post-migrate.py"
        )
        self.assertEqual(
            tu.merge_target_scripts(["x_doc"], 16, self.racine),
            {"x_doc": [script]},
        )

    def test_a_target_without_code_is_unknown(self):
        self.assertEqual(
            tu.merge_target_scripts(["x_doc"], 11, self.racine),
            {"x_doc": None},
        )

    def test_folder_rule_follows_odoo(self):
        self.assertTrue(tu.migration_folder_applies("0.0.0", 11))
        self.assertTrue(tu.migration_folder_applies("11.0.1.0", 11))
        self.assertTrue(tu.migration_folder_applies("1.0", 11))
        self.assertFalse(tu.migration_folder_applies("10.0.1.0", 11))
        # Avant 10, « 0.0.0 » n'est qu'une version plus ancienne que tout.
        self.assertFalse(tu.migration_folder_applies("0.0.0", 9))
        # Depuis 17, deux points ne portent pas encore de série.
        self.assertTrue(tu.migration_folder_applies("1.0.1", 17))
        self.assertFalse(tu.migration_folder_applies("1.0.1", 16))

    def test_the_upgrades_folder_counts_from_13(self):
        depot = ("odoo13.0", "addons", "x_org_x_repo", "x_doc")
        self.module(*depot)
        script = self.fichier(*depot, "upgrades", "1.1", "post-move.py")
        self.assertEqual(
            tu.merge_target_scripts(["x_doc"], 13, self.racine),
            {"x_doc": [script]},
        )
        depot = ("odoo12.0", "addons", "x_org_x_repo", "x_doc")
        self.module(*depot)
        self.fichier(*depot, "upgrades", "1.1", "post-move.py")
        self.assertEqual(
            tu.merge_target_scripts(["x_doc"], 12, self.racine),
            {"x_doc": []},
        )


APRIORI = {
    "renamed": {},
    "merged": {"x_util": "x_doc", "x_vac": "x_doc", "x_app": "x_doc"},
    "deleted": [],
}


class TestHandleAprioriMerges(unittest.TestCase):
    def lancer(self, obj):
        with mock.patch("builtins.print"):
            return TodoUpgrade.handle_apriori_merges(
                obj, "base_12", "base_13", 13
            )

    def test_orphan_merge_sources_are_uninstalled_at_the_source(self):
        obj = pilote(
            read_apriori=APRIORI,
            modules_of_database=mock.Mock(
                side_effect=[["base", "x_util", "x_vac"], ["base"]]
            ),
            installed_dependents=dependants(
                {
                    "base_12": {"x_util": ["x_theme"], "x_vac": ["x_theme"]},
                    "base_13": {"x_util": [], "x_vac": []},
                }
            ),
        )
        self.assertTrue(self.lancer(obj))
        self.assertEqual(
            appels(obj, "uninstall_from_database"),
            [(["x_util", "x_vac"], "base_13", 12)],
        )
        self.assertEqual(appels(obj, "install_from_database"), [])
        self.assertIn(("switch_odoo", (12,)), obj.appels)
        # Relue après le retrait : plus rien ne fusionne, la garde passe.
        self.assertEqual(len(appels(obj, "modules_of_database")), 2)
        self.assertEqual(appels(obj, "targets_with_models"), [])
        actions = obj.dct_progression["module_actions"]
        self.assertEqual(
            [(a["action"], a["module"]) for a in actions],
            [
                ("merge_orphan_uninstalled", "x_util"),
                ("merge_orphan_uninstalled", "x_vac"),
            ],
        )
        self.assertEqual(
            actions[0]["detail"],
            "merged into x_doc, not installed: nothing to carry",
        )
        self.assertEqual(actions[0]["step"], "12.0")

    def test_a_source_still_needed_installs_the_target_at_the_source(self):
        obj = pilote(
            read_apriori=APRIORI,
            modules_of_database=mock.Mock(
                side_effect=[
                    ["x_util", "x_keep"],
                    ["x_util", "x_keep", "x_doc"],
                ]
            ),
            installed_dependents=dependants(
                {
                    "base_12": {"x_util": ["x_keep"]},
                    "base_13": {"x_util": ["x_keep"]},
                }
            ),
            installed_among=["x_doc"],
        )
        with mock.patch.object(
            tu, "module_code_versions", return_value={"x_doc": [12]}
        ):
            self.assertTrue(self.lancer(obj))
        self.assertEqual(appels(obj, "uninstall_from_database"), [])
        self.assertEqual(
            appels(obj, "install_from_database"), [(["x_doc"], "base_13", 12)]
        )
        self.assertEqual(
            [
                (a["action"], a["module"])
                for a in obj.dct_progression["module_actions"]
            ],
            [("merge_target_installed", "x_doc")],
        )

    def test_a_head_keeps_the_merge_path_unchanged(self):
        # La tête (une application, avec ses modèles) porte les données que
        # la migration de la cible reprend : ni désinstallation ni
        # installation.
        obj = pilote(
            read_apriori=APRIORI,
            modules_of_database=["x_app", "x_util"],
            installed_dependents=dependants(
                {
                    "base_12": {"x_app": [], "x_util": ["x_app"]},
                    "base_13": {"x_app": [], "x_util": ["x_app"]},
                }
            ),
            module_applications={"x_app"},
            targets_with_models={"x_app"},
        )
        with mock.patch.object(
            tu, "module_code_versions", return_value={"x_app": [12]}
        ):
            self.assertTrue(self.lancer(obj))
        self.assertEqual(appels(obj, "uninstall_from_database"), [])
        self.assertEqual(appels(obj, "install_from_database"), [])
        self.assertEqual(appels(obj, "switch_odoo"), [])
        self.assertNotIn("module_actions", obj.dct_progression)
        self.assertEqual(
            appels(obj, "targets_with_models"),
            [("base_13", ["x_doc", "x_app"])],
        )

    def test_a_head_without_code_at_the_source_installs_the_target(self):
        # L'application est dans la base sans son code à la source : la
        # cible y est installée, comme le faisait le cas particulier qu'on
        # remplace.
        obj = pilote(
            read_apriori=APRIORI,
            modules_of_database=mock.Mock(
                side_effect=[["x_app"], ["x_app", "x_doc"]]
            ),
            installed_dependents=dependants({}),
            module_applications={"x_app"},
            installed_among=["x_doc"],
        )
        with mock.patch.object(
            tu,
            "module_code_versions",
            return_value={"x_app": [], "x_doc": [12]},
        ):
            self.assertTrue(self.lancer(obj))
        self.assertEqual(
            appels(obj, "install_from_database"), [(["x_doc"], "base_13", 12)]
        )
        self.assertEqual(appels(obj, "uninstall_from_database"), [])

    def test_a_head_without_model_is_refused_by_the_guard(self):
        obj = pilote(
            read_apriori=APRIORI,
            modules_of_database=["x_app"],
            installed_dependents=dependants({}),
            module_applications={"x_app"},
        )
        with mock.patch.object(
            tu, "module_code_versions", return_value={"x_app": [12]}
        ), mock.patch.object(
            tu, "merge_target_scripts", return_value={"x_doc": None}
        ):
            self.assertFalse(self.lancer(obj))

    def test_the_guard_refuses_the_hop_with_a_message(self):
        # La cible n'a pas de code à la source : rien ne peut lui donner
        # ses tables, et un auxiliaire reste fusionné dans elle.
        obj = pilote(
            read_apriori=APRIORI,
            modules_of_database=["x_util", "x_keep"],
            installed_dependents=dependants(
                {
                    "base_12": {"x_util": ["x_keep"]},
                    "base_13": {"x_util": ["x_keep"]},
                }
            ),
        )
        with mock.patch.object(
            tu, "module_code_versions", return_value={"x_doc": []}
        ), mock.patch.object(
            tu, "merge_target_scripts", return_value={"x_doc": None}
        ), mock.patch(
            "builtins.print"
        ) as imprime:
            refus = TodoUpgrade.handle_apriori_merges(
                obj, "base_12", "base_13", 13
            )
        self.assertFalse(refus)
        texte = "\n".join(
            " ".join(str(a) for a in c.args) for c in imprime.call_args_list
        )
        self.assertIn(
            t("OpenUpgrade would merge an installed module into a"), texte
        )
        self.assertIn("x_util → x_doc", texte)
        self.assertEqual(appels(obj, "install_from_database"), [])
        # Rien à installer ni à désinstaller : la version reste active.
        self.assertEqual(appels(obj, "switch_odoo"), [])
        self.assertEqual(
            appels(obj, "record_event")[0][1], "apriori_merge_guard"
        )

    def test_a_target_without_scripts_passes_as_a_rename(self):
        obj = pilote(
            read_apriori=APRIORI,
            modules_of_database=["x_util", "x_keep"],
            installed_dependents=dependants(
                {
                    "base_12": {"x_util": ["x_keep"]},
                    "base_13": {"x_util": ["x_keep"]},
                }
            ),
        )
        with mock.patch.object(
            tu, "module_code_versions", return_value={"x_doc": []}
        ), mock.patch.object(
            tu, "merge_target_scripts", return_value={"x_doc": []}
        ):
            self.assertTrue(self.lancer(obj))
        self.assertEqual(appels(obj, "record_event"), [])
        self.assertEqual(appels(obj, "switch_odoo"), [])
        self.assertEqual(
            [
                (a["step"], a["action"], a["module"])
                for a in obj.dct_progression["module_actions"]
            ],
            [("13.0", "merge_as_rename", "x_doc")],
        )

    def test_a_target_with_scripts_is_refused(self):
        obj = pilote(
            read_apriori=APRIORI,
            modules_of_database=["x_util", "x_keep"],
            installed_dependents=dependants(
                {
                    "base_12": {"x_util": ["x_keep"]},
                    "base_13": {"x_util": ["x_keep"]},
                }
            ),
        )
        with mock.patch.object(
            tu, "module_code_versions", return_value={"x_doc": []}
        ), mock.patch.object(
            tu,
            "merge_target_scripts",
            return_value={"x_doc": ["x_doc/migrations/13.0.1.0/post-m.py"]},
        ):
            self.assertFalse(self.lancer(obj))
        self.assertNotIn("module_actions", obj.dct_progression)

    def test_no_merge_in_apriori_reads_nothing(self):
        obj = pilote(
            read_apriori={
                "renamed": {"x_a": "x_b"},
                "merged": {},
                "deleted": [],
            }
        )
        self.assertTrue(self.lancer(obj))
        self.assertEqual([n for n, _a in obj.appels], ["read_apriori"])


class TestTheDriverCallsIt(unittest.TestCase):
    """Lu dans l'arbre syntaxique : une vérification écrite et jamais
    appelée ne fait rien échouer."""

    @classmethod
    def setUpClass(cls):
        arbre = ast.parse(PILOTE.read_text(encoding="utf-8"))
        cls.source = PILOTE.read_text(encoding="utf-8")
        cls.methode = next(
            n
            for n in ast.walk(arbre)
            if isinstance(n, ast.FunctionDef)
            and n.name == "execute_odoo_upgrade"
        )
        cls.texte = ast.get_source_segment(cls.source, cls.methode)

    def test_the_hardcoded_dms_case_is_gone(self):
        self.assertNotIn('"muk_dms"', self.texte)
        self.assertNotIn('["dms"]', self.texte)

    def test_the_hop_is_prepared_before_openupgrade(self):
        prepare = self.texte.index("self.prepare_hop_modules(")
        self.assertLess(prepare, self.texte.index("cmd_upgrade = "))
        self.assertLess(self.texte.index("Migrate module"), prepare)

    def test_code_ahead_runs_before_neutralizing_and_cleaning(self):
        mise_a_jour = self.texte.index("self.update_code_ahead(")
        self.assertLess(
            mise_a_jour,
            self.texte.index("Do you need to upgrade before neutralizing"),
        )
        self.assertLess(mise_a_jour, self.texte.index("update_prod_to_dev.sh"))
        self.assertLess(
            mise_a_jour, self.texte.index("self.prompt_database_cleanup(")
        )

    def test_a_failed_hop_replays_the_search_for_modules_without_code(self):
        # Le chemin d'échec du palier remet les drapeaux du clone ; la
        # recherche des modules sans code en fait partie.
        clone = self.texte.index("lst_clone_odoo[index] = False")
        bloc = self.texte[clone : clone + 3000]
        self.assertIn("lst_module_search_missing_module[index] = False", bloc)
        self.assertLess(
            bloc.index("lst_module_search_missing_module[index] = False"),
            bloc.index("return"),
        )


# ---------------------------------------------------------------------------
# C. Code source en avance sur la base
# ---------------------------------------------------------------------------


class TestCodeAheadDetection(unittest.TestCase):
    def test_the_series_is_prefixed_like_odoo_does(self):
        self.assertEqual(
            tu.adapt_manifest_version("2.2.2", "12.0"), "12.0.2.2.2"
        )
        self.assertEqual(
            tu.adapt_manifest_version("12.0.1.0.0", "12.0"), "12.0.1.0.0"
        )
        self.assertEqual(tu.adapt_manifest_version(None, "12.0"), "12.0.1.0")

    def test_version_ahead_and_missing_dependency(self):
        dct = tu.code_ahead_of_database(
            {
                "x_edit": "12.0.1.1.0",
                "x_repair": "12.0.1.0.0",
                "x_same": "12.0.1.0.10",
                "x_nocode": "12.0.1.0.0",
            },
            {
                "x_edit": {"version": "12.0.2.2.2", "depends": ["base"]},
                "x_repair": {
                    "version": "12.0.1.0.0",
                    "depends": ["x_stock", "base"],
                },
                "x_same": {"version": "12.0.1.0.10", "depends": ["base"]},
            },
            "12.0",
            ["base", "x_edit", "x_repair", "x_same", "x_nocode"],
        )
        self.assertEqual(
            dct,
            {
                "x_edit": {
                    "db_version": "12.0.1.1.0",
                    "code_version": "12.0.2.2.2",
                    "missing_depends": [],
                },
                "x_repair": {
                    "db_version": "12.0.1.0.0",
                    "code_version": "12.0.1.0.0",
                    "missing_depends": ["x_stock"],
                },
            },
        )

    def test_version_compare_is_numeric(self):
        self.assertGreater(
            tu.version_key("12.0.1.0.10"), tu.version_key("12.0.1.0.9")
        )


class TestUpdateCodeAhead(unittest.TestCase):
    AHEAD = {
        "x_edit": {
            "db_version": "12.0.1.1.0",
            "code_version": "12.0.2.2.2",
            "missing_depends": ["x_abstract"],
        },
        "x_repair": {
            "db_version": "12.0.1.0.0",
            "code_version": "12.0.1.0.0",
            "missing_depends": ["x_gone"],
        },
    }

    def lancer(self, apres):
        obj = pilote(code_ahead=mock.Mock(side_effect=[self.AHEAD, apres]))

        def refuse(*args, **kwargs):
            raise AssertionError("aucune question ne doit être posée")

        obj.ask = refuse
        with mock.patch.object(
            tu,
            "module_code_versions",
            return_value={"x_abstract": [12], "x_gone": []},
        ), mock.patch("builtins.print"):
            rendu = TodoUpgrade.update_code_ahead(obj, "base_x", 12)
        return obj, rendu

    def test_the_update_command_covers_only_updatable_modules(self):
        obj, rendu = self.lancer({})
        commandes = [a[0] for a in appels(obj, "todo_upgrade_execute")]
        self.assertEqual(
            commandes,
            [
                "./run.sh --no-http --stop-after-init -d base_x -u x_edit",
            ],
        )
        self.assertEqual(rendu["x_edit"]["status"], "updated")
        self.assertEqual(rendu["x_repair"]["status"], "blocked")
        self.assertIn("x_gone", rendu["x_repair"]["detail"])

    def test_what_was_done_is_recorded(self):
        obj, rendu = self.lancer({})
        self.assertEqual(obj.dct_progression["code_ahead_updated"], rendu)
        self.assertEqual(
            [
                (a["step"], a["action"], a["module"])
                for a in obj.dct_progression["module_actions"]
            ],
            [
                ("12.0", "updated_at_source", "x_edit"),
                ("12.0", "not_loaded", "x_repair"),
            ],
        )

    def test_a_module_still_missing_a_dependency_is_not_loaded(self):
        obj, rendu = self.lancer({"x_edit": self.AHEAD["x_edit"]})
        self.assertEqual(rendu["x_edit"]["status"], "not_loaded")
        self.assertEqual(
            rendu["x_edit"]["detail"], "still not loaded, needs x_abstract"
        )

    def test_a_module_left_at_its_version_is_an_update_failure(self):
        obj, rendu = self.lancer(
            {"x_edit": dict(self.AHEAD["x_edit"], missing_depends=[])}
        )
        self.assertEqual(rendu["x_edit"]["status"], "failed")
        self.assertEqual(
            rendu["x_edit"]["detail"],
            "update failed, still 12.0.1.1.0 → 12.0.2.2.2",
        )
        self.assertEqual(
            obj.dct_progression["module_actions"][0]["action"],
            "update_failed",
        )

    def test_a_failed_batch_is_retried_module_by_module(self):
        ahead = {
            "x_a": {
                "db_version": "12.0.1.0.0",
                "code_version": "12.0.1.0.1",
                "missing_depends": [],
            },
            "x_b": {
                "db_version": "12.0.1.0.0",
                "code_version": "12.0.1.0.1",
                "missing_depends": [],
            },
        }
        obj = pilote(
            code_ahead=mock.Mock(
                side_effect=[ahead, {"x_b": ahead["x_b"]}, {}]
            ),
            todo_upgrade_execute=mock.Mock(side_effect=[(1, ""), (0, "")]),
        )
        with mock.patch.object(
            tu, "module_code_versions", return_value={}
        ), mock.patch("builtins.print"):
            rendu = TodoUpgrade.update_code_ahead(obj, "base_x", 12)
        commandes = [a[0] for a in appels(obj, "todo_upgrade_execute")]
        self.assertEqual(
            commandes,
            [
                "./run.sh --no-http --stop-after-init -d base_x -u x_a,x_b",
                "./run.sh --no-http --stop-after-init -d base_x -u x_b",
            ],
        )
        self.assertEqual(
            {m: e["status"] for m, e in rendu.items()},
            {"x_a": "updated", "x_b": "updated"},
        )

    def test_modules_left_pending_are_put_back_and_reported(self):
        # Le « -u » échoue et laisse « to upgrade » un dépendant sans code
        # et le module lui-même : chacun retrouve son état d'avant, avant
        # que la reprise un par un ne le recharge.
        ahead = {
            "x_a": {
                "db_version": "12.0.1.0.0",
                "code_version": "12.0.1.0.1",
                "missing_depends": [],
            }
        }
        obj = pilote(
            code_ahead=mock.Mock(side_effect=[ahead, ahead, ahead]),
            todo_upgrade_execute=mock.Mock(side_effect=[(1, ""), (1, "")]),
            module_states={"x_a": "installed", "x_nocode": "installed"},
            restore_pending=mock.Mock(
                side_effect=[
                    {"x_a": "installed", "x_nocode": "installed"},
                    {"x_new": "uninstalled"},
                ]
            ),
        )
        with mock.patch.object(
            tu, "module_code_versions", return_value={}
        ), mock.patch("builtins.print"):
            rendu = TodoUpgrade.update_code_ahead(obj, "base_x", 12)
        self.assertEqual(len(appels(obj, "restore_pending")), 2)
        self.assertEqual(rendu["x_a"]["status"], "failed")
        self.assertEqual(rendu["x_nocode"]["status"], "not_loaded")
        self.assertNotIn("x_new", rendu)
        self.assertIn(
            ("12.0", "not_loaded", "x_nocode"),
            [
                (a["step"], a["action"], a["module"])
                for a in obj.dct_progression["module_actions"]
            ],
        )

    def test_pending_to_restore_keeps_only_what_the_command_left(self):
        self.assertEqual(
            tu.pending_to_restore(
                {
                    "x_dep": "installed",
                    "x_was": "to upgrade",
                    "x_ok": "installed",
                },
                {
                    "x_dep": "to upgrade",
                    "x_was": "to upgrade",
                    "x_ok": "installed",
                    "x_new": "to install",
                },
            ),
            {"x_dep": "installed", "x_new": "uninstalled"},
        )

    def test_restore_pending_writes_each_state_back(self):
        obj = pilote(
            psql_lines=lambda base, sql: (
                ["x_dep|to upgrade", "x_new|to install", "x_ok|installed"]
                if sql.startswith("SELECT")
                else []
            )
        )
        obj.module_states = lambda base: TodoUpgrade.module_states(obj, base)
        rendu = TodoUpgrade.restore_pending(
            obj, "base_x", {"x_dep": "installed", "x_ok": "installed"}
        )
        self.assertEqual(rendu, {"x_dep": "installed", "x_new": "uninstalled"})
        ecritures = [
            a[1]
            for a in appels(obj, "psql_lines")
            if a[1].startswith("UPDATE")
        ]
        self.assertEqual(len(ecritures), 2)
        self.assertIn("SET state = 'installed'", ecritures[0])
        self.assertIn("'x_dep'", ecritures[0])
        self.assertIn("SET state = 'uninstalled'", ecritures[1])

    def test_nothing_ahead_runs_nothing(self):
        obj = pilote(code_ahead={})
        self.assertEqual(TodoUpgrade.update_code_ahead(obj, "base_x", 12), {})
        self.assertEqual(appels(obj, "todo_upgrade_execute"), [])

    def test_an_unreadable_database_leaves_the_step_to_redo(self):
        obj = pilote(code_ahead=None)
        with mock.patch("builtins.print"):
            self.assertIsNone(TodoUpgrade.update_code_ahead(obj, "base_x", 12))

    def test_odoo_10_and_older_use_their_own_http_switch(self):
        obj = pilote(
            code_ahead=mock.Mock(
                side_effect=[{"x_edit": self.AHEAD["x_edit"]}, {}]
            )
        )
        with mock.patch.object(
            tu, "module_code_versions", return_value={"x_abstract": [10]}
        ), mock.patch("builtins.print"):
            TodoUpgrade.update_code_ahead(obj, "base_x", 10)
        self.assertIn("--no-xmlrpc", appels(obj, "todo_upgrade_execute")[0][0])

    def test_code_ahead_reads_the_database_and_the_source_code(self):
        obj = pilote(
            psql_lines=[
                "base|installed|12.0.1.3",
                "x_edit|installed|12.0.1.1.0",
                "x_new|to install|",
            ]
        )
        obj.source_manifests = lambda lst, version: {
            "x_edit": {"version": "2.2.2", "depends": ["x_new", "x_abs"]}
        }
        with mock.patch.object(
            sbc, "scan", return_value={"rows": [], "error": ""}
        ):
            rendu = TodoUpgrade.code_ahead(obj, "base_x", 12)
        self.assertEqual(
            rendu,
            {
                "x_edit": {
                    "db_version": "12.0.1.1.0",
                    "code_version": "12.0.2.2.2",
                    "missing_depends": ["x_abs"],
                }
            },
        )


# ---------------------------------------------------------------------------
# D. Modules sans code au palier suivant
# ---------------------------------------------------------------------------


class TestUninstallNoCodeBeforeHop(unittest.TestCase):
    def lancer(self, obj):
        with mock.patch("builtins.print"):
            return TodoUpgrade.uninstall_no_code_before_hop(
                obj, "base_16", "base_17", 17, 18
            )

    def test_modules_without_code_are_removed_with_dependants(self):
        obj = pilote(
            read_apriori={
                "renamed": {"x_old": "x_new"},
                "merged": {},
                "deleted": ["x_dropped"],
            },
            modules_of_database=[
                "base",
                "x_old",
                "x_dropped",
                "x_tag",
                "x_tag_sec",
                "x_help",
            ],
            check_addons_exist=(["x_help", "x_tag", "x_tag_sec"], []),
            installed_dependents=dependants(
                {"base_17": {"x_tag": ["x_tag_sec"], "x_tag_sec": []}}
            ),
        )
        retires = self.lancer(obj)
        self.assertEqual(retires, ["x_help", "x_tag", "x_tag_sec"])
        # Le renommé se cherche sous son nouveau nom, le supprimé pas du
        # tout : c'est OpenUpgrade qui s'en charge.
        self.assertEqual(
            appels(obj, "check_addons_exist"),
            [(["base", "x_help", "x_new", "x_tag", "x_tag_sec"],)],
        )
        self.assertEqual(
            appels(obj, "uninstall_from_database"),
            [(["x_help", "x_tag", "x_tag_sec"], "base_17", 16)],
        )
        self.assertEqual(
            appels(obj, "note_removed_without_code"),
            [("base_17", ["x_help", "x_tag", "x_tag_sec"], 17, 18)],
        )
        self.assertEqual(
            appels(obj, "forget_modules"),
            [("base_17", ["x_help", "x_tag", "x_tag_sec"])],
        )
        self.assertEqual(appels(obj, "switch_odoo"), [(17,), (16,), (17,)])
        self.assertEqual(
            [
                (a["step"], a["action"], a["module"])
                for a in obj.dct_progression["module_actions"]
            ],
            [
                ("17.0", "no_code_uninstalled", "x_help"),
                ("17.0", "no_code_uninstalled", "x_tag"),
                ("17.0", "no_code_uninstalled", "x_tag_sec"),
            ],
        )

    def test_pending_modules_are_settled_before_the_uninstall(self):
        # « module uninstall » ne voit que « installed » : un module resté
        # en attente passerait à travers.
        obj = pilote(
            read_apriori={"renamed": {}, "merged": {}, "deleted": []},
            modules_of_database=["x_help"],
            check_addons_exist=(["x_help"], []),
            installed_dependents=dependants({}),
        )
        self.lancer(obj)
        noms = [n for n, _a in obj.appels]
        self.assertEqual(
            appels(obj, "settle_pending_modules"), [("base_17", ["x_help"])]
        )
        self.assertLess(
            noms.index("settle_pending_modules"),
            noms.index("uninstall_from_database"),
        )

    def test_overriding_an_earlier_answer_is_said(self):
        obj = pilote(
            read_apriori={"renamed": {}, "merged": {}, "deleted": []},
            modules_of_database=["x_help"],
            check_addons_exist=(["x_help"], []),
            installed_dependents=dependants({}),
        )
        obj.dct_progression["state_4_missing_kept"] = {"17": ["x_help"]}
        with mock.patch("builtins.print") as imprime:
            TodoUpgrade.uninstall_no_code_before_hop(
                obj, "base_16", "base_17", 17, 18
            )
        texte = "\n".join(
            " ".join(str(a) for a in c.args) for c in imprime.call_args_list
        )
        self.assertIn(
            t("Kept by an earlier answer, still without code:") + " x_help",
            texte,
        )

    def test_a_module_whose_dependant_survives_is_kept(self):
        obj = pilote(
            read_apriori={"renamed": {}, "merged": {}, "deleted": []},
            modules_of_database=["x_lib", "x_app"],
            check_addons_exist=(["x_lib"], []),
            installed_dependents=dependants({"base_17": {"x_lib": ["x_app"]}}),
        )
        self.assertEqual(self.lancer(obj), [])
        self.assertEqual(appels(obj, "uninstall_from_database"), [])

    def test_a_module_that_resists_is_not_recorded_as_removed(self):
        obj = pilote(
            read_apriori={"renamed": {}, "merged": {}, "deleted": []},
            modules_of_database=["x_help"],
            check_addons_exist=(["x_help"], []),
            installed_dependents=dependants({}),
            still_installed=["x_help"],
        )
        self.assertEqual(self.lancer(obj), [])
        self.assertNotIn("module_actions", obj.dct_progression)

    def test_everything_with_code_does_nothing(self):
        obj = pilote(
            read_apriori=None,
            modules_of_database=["base"],
            check_addons_exist=([], []),
        )
        self.assertEqual(self.lancer(obj), [])
        self.assertEqual(appels(obj, "uninstall_from_database"), [])

    def test_prepare_runs_the_no_code_check_then_the_merges(self):
        obj = pilote()
        ordre = []
        obj.uninstall_no_code_before_hop = lambda *a: ordre.append("code")
        obj.handle_apriori_merges = lambda *a: ordre.append("fusion") or False
        self.assertFalse(
            TodoUpgrade.prepare_hop_modules(obj, "b16", "b17", 17, 18)
        )
        self.assertEqual(ordre, ["code", "fusion"])

    def test_prepare_checks_again_after_the_merges(self):
        # Un module sans code est gardé pour un dépendant que la fusion
        # désinstalle ensuite comme orphelin : le second passage le retire.
        obj = pilote()
        ordre = []
        obj.uninstall_no_code_before_hop = lambda *a: ordre.append("code")
        obj.handle_apriori_merges = lambda *a: ordre.append("fusion") or True
        self.assertTrue(
            TodoUpgrade.prepare_hop_modules(obj, "b16", "b17", 17, 18)
        )
        self.assertEqual(ordre, ["code", "fusion", "code"])

    def test_a_kept_module_goes_once_its_merged_dependant_is_gone(self):
        lst_installe = ["x_lib", "x_lib_sec", "x_view"]

        def dependants_de(_base, module, with_pending=False):
            if module in ("x_lib", "x_lib_sec") and "x_view" in lst_installe:
                return ["x_view"]
            return []

        obj = pilote(
            read_apriori={
                "renamed": {},
                "merged": {"x_view": "x_target"},
                "deleted": [],
            },
            check_addons_exist=(["x_lib", "x_lib_sec"], []),
        )
        obj.modules_of_database = lambda _base: list(lst_installe)
        obj.installed_dependents = dependants_de

        def fusion(*_a):
            lst_installe.remove("x_view")
            return True

        obj.handle_apriori_merges = fusion
        with mock.patch("builtins.print"):
            self.assertTrue(
                TodoUpgrade.prepare_hop_modules(obj, "b12", "b13", 13, 18)
            )
        self.assertEqual(
            appels(obj, "uninstall_from_database"),
            [(["x_lib", "x_lib_sec"], "b13", 12)],
        )


class TestModuleActionsInTheReport(unittest.TestCase):
    def test_rows_and_section(self):
        progression = {
            "module_actions": [
                {
                    "step": "12.0",
                    "action": "not_loaded",
                    "module": "x_repair",
                    "detail": "x_gone",
                },
                "illisible",
            ]
        }
        lignes = rm.module_action_rows(progression)
        self.assertEqual(len(lignes), 1)
        self.assertEqual(
            lignes[0]["label"],
            "Installed module not loaded at the source version",
        )
        html = rm.decisions_html({"decisions": {"module_actions": lignes}})
        self.assertIn("x_repair", html)
        self.assertIn(
            rm.esc(rm.t("Modules handled by the migration tool")), html
        )

    def test_a_note_is_not_doubled_by_a_replay(self):
        obj = pilote()
        TodoUpgrade.note_module_action(obj, "13.0", "a", "x_m", "un")
        TodoUpgrade.note_module_action(obj, "13.0", "a", "x_m", "deux")
        self.assertEqual(
            obj.dct_progression["module_actions"],
            [
                {
                    "step": "13.0",
                    "action": "a",
                    "module": "x_m",
                    "detail": "deux",
                }
            ],
        )


if __name__ == "__main__":
    unittest.main()
