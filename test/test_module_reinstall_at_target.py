#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les modules retirés faute de code à un palier reviennent à la cible.

Un module sans code dans une version intermédiaire se retire de la base à
ce palier ; s'il a de nouveau du code à la cible, il y est réinstallé et sa
configuration réécrite. dct_progression["modules_reinstalled"] en garde la
trace pour le rapport. Les arbres de modules sont construits dans un
dossier temporaire, avec des noms inventés.
"""

import contextlib
import inspect
import io
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
)

from script.todo import todo_upgrade  # noqa: E402
from script.todo.todo_upgrade import TodoUpgrade  # noqa: E402

RACINE = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))


def silence():
    return contextlib.redirect_stdout(io.StringIO())


class ArbreCase(unittest.TestCase):
    """Un checkout factice : odoo<N>.0/addons/<dépôt>/<module>/."""

    def setUp(self):
        self.precedent = os.getcwd()
        self.racine = tempfile.mkdtemp(prefix="wfm_arbre_")
        self.addCleanup(shutil.rmtree, self.racine, True)
        os.chdir(self.racine)
        self.addCleanup(os.chdir, self.precedent)

    def module(self, version, nom, depot="Depot_x", manifeste="{}"):
        chemin = os.path.join(f"odoo{version}.0", "addons", depot, nom)
        os.makedirs(chemin, exist_ok=True)
        with open(os.path.join(chemin, "__manifest__.py"), "w") as handle:
            handle.write(manifeste)
        return chemin


class TestCodeVersions(ArbreCase):
    def test_a_module_is_found_in_a_repository_and_in_the_core(self):
        self.module(14, "wfm_a")
        coeur = os.path.join("odoo14.0", "odoo", "addons", "wfm_b")
        os.makedirs(coeur)
        open(os.path.join(coeur, "__manifest__.py"), "w").close()
        self.assertEqual(
            todo_upgrade.module_code_versions(["wfm_a", "wfm_b"], [14]),
            {"wfm_a": [14], "wfm_b": [14]},
        )

    def test_a_folder_without_manifest_is_no_code(self):
        os.makedirs(os.path.join("odoo14.0", "addons", "Depot_x", "wfm_a"))
        self.assertEqual(
            todo_upgrade.module_code_versions(["wfm_a"], [14]),
            {"wfm_a": []},
        )

    def test_openerp_manifest_counts_for_old_versions(self):
        chemin = os.path.join("odoo9.0", "addons", "Depot_x", "wfm_a")
        os.makedirs(chemin)
        open(os.path.join(chemin, "__openerp__.py"), "w").close()
        self.assertEqual(
            todo_upgrade.module_code_versions(["wfm_a"], ["9.0"]),
            {"wfm_a": [9]},
        )

    def test_a_missing_version_holds_nothing(self):
        self.assertEqual(todo_upgrade.addons_dirs_of_version(16), [])

    def test_back_at_target_names_the_gap(self):
        # 12 a le code, 13 non, 14 et la cible 15 oui.
        for version in (12, 14, 15):
            self.module(version, "wfm_retour")
        # Sans code à la cible : rien ne le ramène.
        self.module(12, "wfm_perdu")
        # Partout : aucun trou.
        for version in (12, 13, 14, 15):
            self.module(version, "wfm_partout")
        self.assertEqual(
            todo_upgrade.back_at_target(
                ["wfm_retour", "wfm_perdu", "wfm_partout"], 12, 15
            ),
            {"wfm_retour": [13]},
        )

    def test_missing_at_the_start_counts(self):
        self.module(15, "wfm_tard")
        self.assertEqual(
            todo_upgrade.back_at_target(["wfm_tard"], 14, 15),
            {"wfm_tard": [14]},
        )


class TestManifestExcludes(ArbreCase):
    def test_it_reads_excludes_without_running_the_manifest(self):
        chemin = self.module(
            18, "wfm_theme", manifeste="{'excludes': ['wfm_autre']}"
        )
        self.assertEqual(todo_upgrade.manifest_excludes(chemin), ["wfm_autre"])

    def test_no_key_or_unreadable_is_empty(self):
        self.assertEqual(
            todo_upgrade.manifest_excludes(self.module(18, "wfm_a")), []
        )
        self.assertEqual(
            todo_upgrade.manifest_excludes(
                self.module(18, "wfm_b", manifeste="import os")
            ),
            [],
        )


class TestConditionalListLines(unittest.TestCase):
    def ecrire(self, texte):
        dossier = tempfile.mkdtemp(prefix="wfm_liste_")
        self.addCleanup(shutil.rmtree, dossier, True)
        chemin = os.path.join(dossier, "liste.txt")
        with open(chemin, "w") as handle:
            handle.write(texte)
        return chemin

    def test_the_condition_is_not_a_module(self):
        chemin = self.ecrire(
            "wfm_a  if_installed=wfm_b|wfm_c  # raison\nwfm_d # autre\n"
        )
        self.assertEqual(
            TodoUpgrade.parse_module_list_entries(chemin),
            [
                ("wfm_a", "raison", ["wfm_b", "wfm_c"]),
                ("wfm_d", "autre", []),
            ],
        )
        self.assertEqual(
            TodoUpgrade.parse_module_list_file(chemin),
            [("wfm_a", "raison"), ("wfm_d", "autre")],
        )

    def test_unmet_needs_one_of_the_required(self):
        conditions = {"wfm_a": ["wfm_b", "wfm_c"], "wfm_d": []}
        self.assertEqual(
            todo_upgrade.unmet_conditions(conditions, ["wfm_x"]),
            {"wfm_a": ["wfm_b", "wfm_c"]},
        )
        self.assertEqual(
            todo_upgrade.unmet_conditions(conditions, ["wfm_c"]), {}
        )

    def test_a_silent_database_applies_the_whole_list(self):
        self.assertEqual(
            todo_upgrade.unmet_conditions({"wfm_a": ["wfm_b"]}, None), {}
        )

    def test_web_responsive_goes_only_with_the_muk_theme(self):
        # La 18 fait s'exclure les deux ; sans le thème MuK, retirer
        # web_responsive laisserait le back-office sans aucun des deux.
        lecteur = TodoUpgrade.__new__(TodoUpgrade)
        conditions = lecteur.uninstall_list_conditions(17, "wfm_base")
        self.assertEqual(conditions.get("web_responsive"), ["muk_web_theme"])


class FauxPilote(TodoUpgrade):
    """Le pilote, sans base ni Odoo : chaque accès est simulé."""

    def __init__(self, installes=(), dependants=None, reponse=""):
        self.dct_progression = {"config_database_name": "wfm_base"}
        self.installes = list(installes)
        self.dependants = dependants or {}
        self.reponse = reponse
        self.commandes = []
        self.sauves = []
        self.restaures = []
        self.refus_installation = set()
        self.sans_code_actif = set()
        self.chemins = {}
        self.ecritures = 0

    def write_config(self):
        self.ecritures += 1

    def modules_of_database(self, database_name):
        return list(self.installes)

    def dependents_of(self, database_name, lst_module, lst_exclude=()):
        trouves = set()
        for module in lst_module:
            trouves.update(self.dependants.get(module, []))
        return sorted(trouves - set(lst_module) - set(lst_exclude))

    def save_module_settings(self, database_name, module):
        self.sauves.append((database_name, module))
        return f"/sauve/{module}.json"

    def restore_module_settings(self, database_name, chemin):
        self.restaures.append(chemin)
        return {"written": 2, "skipped": []}

    def ask(self, prompt, default=""):
        return self.reponse or default

    def check_addons_exist(
        self, lst_module_to_check, ignore_error=True, get_all_info=False
    ):
        manquants = [
            m for m in lst_module_to_check if m in self.sans_code_actif
        ]
        existe = [
            (m, self.chemins.get(m, f"/nulle/part/{m}"))
            for m in lst_module_to_check
            if m not in self.sans_code_actif
        ]
        return manquants, [], existe, []

    def todo_upgrade_execute(self, cmd, **kwargs):
        self.commandes.append(cmd)
        if "install_addons.sh" in cmd:
            noms = cmd.split()[-1].split(",")
            if not self.refus_installation.intersection(noms):
                self.installes.extend(noms)
        return 0, cmd

    def installed_among(self, database_name, lst_module):
        return [m for m in lst_module if m in self.installes]


class TestNoteRemovedWithoutCode(ArbreCase):
    def test_the_entry_follows_the_contract(self):
        self.module(15, "wfm_theme")
        pilote = FauxPilote(installes=["wfm_theme"])
        with silence():
            retour = pilote.note_removed_without_code(
                "wfm_base_12", ["wfm_theme"], 13, 15
            )
        self.assertEqual(retour, ["wfm_theme"])
        entree = pilote.dct_progression["modules_reinstalled"]["wfm_theme"]
        self.assertEqual(entree["removed_at"], "13.0")
        self.assertEqual(entree["status"], "pending")
        self.assertIsNone(entree["reinstalled_at"])
        self.assertIn("13.0", entree["reason"])
        self.assertEqual(entree["detail"], "")
        self.assertEqual(entree["settings_file"], "/sauve/wfm_theme.json")
        # Sauvée depuis la base qui le porte encore.
        self.assertEqual(pilote.sauves, [("wfm_base_12", "wfm_theme")])

    def test_without_code_at_target_nothing_is_saved(self):
        pilote = FauxPilote()
        with silence():
            pilote.note_removed_without_code("b", ["wfm_perdu"], 13, 15)
        entree = pilote.dct_progression["modules_reinstalled"]["wfm_perdu"]
        self.assertEqual(entree["status"], "no_code_at_target")
        self.assertEqual(pilote.sauves, [])

    def test_dependents_removed_with_it_are_noted_too(self):
        self.module(15, "wfm_theme")
        self.module(15, "wfm_theme_mail")
        pilote = FauxPilote(dependants={"wfm_theme": ["wfm_theme_mail"]})
        with silence():
            pilote.note_removed_without_code("b", ["wfm_theme"], 13, 15)
        entree = pilote.dct_progression["modules_reinstalled"][
            "wfm_theme_mail"
        ]
        self.assertEqual(entree["status"], "pending")
        self.assertIn("wfm_theme", entree["reason"])

    def test_the_first_removal_wins(self):
        self.module(15, "wfm_theme")
        pilote = FauxPilote()
        with silence():
            pilote.note_removed_without_code("b", ["wfm_theme"], 13, 15)
            pilote.note_removed_without_code("b", ["wfm_theme"], 14, 15)
        self.assertEqual(
            pilote.dct_progression["modules_reinstalled"]["wfm_theme"][
                "removed_at"
            ],
            "13.0",
        )

    def test_a_replacement_comes_in_when_its_requirement_is_there(self):
        self.module(15, "wfm_marque")
        remplacement = {"wfm_ancien": ("wfm_marque", ("wfm_site",))}
        with mock.patch.object(
            todo_upgrade, "MODULE_REPLACEMENT", remplacement
        ):
            pilote = FauxPilote(installes=["wfm_site"])
            with silence():
                pilote.note_removed_without_code("b", ["wfm_ancien"], 13, 15)
            self.assertEqual(
                pilote.dct_progression["module_renamed"],
                {"wfm_ancien": "wfm_marque"},
            )
            dct = pilote.dct_progression["modules_reinstalled"]
            self.assertEqual(dct["wfm_ancien"]["status"], "no_code_at_target")
            self.assertEqual(dct["wfm_marque"]["status"], "pending")
            self.assertIn("wfm_ancien", dct["wfm_marque"]["reason"])

            sans_site = FauxPilote(installes=[])
            with silence():
                sans_site.note_removed_without_code(
                    "b", ["wfm_ancien"], 13, 15
                )
            self.assertEqual(sans_site.dct_progression["module_renamed"], {})
            self.assertNotIn(
                "wfm_marque",
                sans_site.dct_progression["modules_reinstalled"],
            )

    def test_the_branding_replacement_is_declared(self):
        self.assertEqual(
            todo_upgrade.MODULE_REPLACEMENT["muk_branding"][0],
            "erplibre_website_brand",
        )


class TestReinstallAtTarget(ArbreCase):
    def pilote(self, entrees, **kwargs):
        pilote = FauxPilote(**kwargs)
        pilote.dct_progression["modules_reinstalled"] = {
            nom: {
                "removed_at": "13.0",
                "reason": "no code in Odoo 13.0",
                "reinstalled_at": None,
                "status": statut,
                "detail": "",
                "settings_file": "/sauve/x.json",
            }
            for nom, statut in entrees.items()
        }
        return pilote

    def entree(self, pilote, nom):
        return pilote.dct_progression["modules_reinstalled"][nom]

    def test_a_pending_module_is_installed_and_its_settings_restored(self):
        pilote = self.pilote({"wfm_a": "pending"})
        with mock.patch("os.path.isfile", return_value=True), silence():
            ok = pilote.reinstall_modules_at_target("wfm_cible", 15)
        self.assertEqual(ok, ["wfm_a"])
        entree = self.entree(pilote, "wfm_a")
        self.assertEqual(entree["status"], "ok")
        self.assertEqual(entree["reinstalled_at"], "15.0")
        self.assertIn("settings restored: 2", entree["detail"])
        self.assertEqual(pilote.restaures, ["/sauve/x.json"])
        self.assertIn(
            "./script/addons/install_addons.sh wfm_cible wfm_a",
            pilote.commandes,
        )

    def test_no_code_at_the_active_target(self):
        pilote = self.pilote({"wfm_a": "pending"})
        pilote.sans_code_actif = {"wfm_a"}
        with silence():
            pilote.reinstall_modules_at_target("c", 15)
        self.assertEqual(
            self.entree(pilote, "wfm_a")["status"], "no_code_at_target"
        )
        self.assertEqual(pilote.commandes, [])

    def test_already_installed_is_ok_without_a_command(self):
        pilote = self.pilote({"wfm_a": "pending"}, installes=["wfm_a"])
        with silence():
            pilote.reinstall_modules_at_target("c", 15)
        self.assertEqual(self.entree(pilote, "wfm_a")["status"], "ok")
        self.assertEqual(pilote.commandes, [])

    def test_an_excluded_module_is_not_forced(self):
        chemin = self.module(
            15, "wfm_theme", manifeste="{'excludes': ['wfm_resp']}"
        )
        pilote = self.pilote({"wfm_theme": "pending"}, installes=["wfm_resp"])
        pilote.chemins = {"wfm_theme": chemin}
        with silence():
            pilote.reinstall_modules_at_target("c", 15)
        entree = self.entree(pilote, "wfm_theme")
        self.assertEqual(entree["status"], "failed")
        self.assertIn("wfm_resp", entree["detail"])
        self.assertEqual(pilote.commandes, [])

    def test_one_failure_does_not_take_the_others(self):
        pilote = self.pilote({"wfm_a": "pending", "wfm_b": "pending"})
        pilote.refus_installation = {"wfm_b"}
        with mock.patch("os.path.isfile", return_value=False), silence():
            pilote.reinstall_modules_at_target("c", 15)
        self.assertEqual(self.entree(pilote, "wfm_a")["status"], "ok")
        self.assertEqual(self.entree(pilote, "wfm_b")["status"], "failed")
        # Le groupe, puis chacun des restants.
        self.assertEqual(len(pilote.commandes), 3)

    def test_n_installs_nothing_and_says_so(self):
        pilote = self.pilote({"wfm_a": "pending"}, reponse="n")
        with silence():
            pilote.reinstall_modules_at_target("c", 15)
        entree = self.entree(pilote, "wfm_a")
        self.assertEqual(entree["status"], "failed")
        self.assertIn("declined", entree["detail"])
        self.assertEqual(pilote.commandes, [])

    def test_no_code_entries_are_left_alone(self):
        pilote = self.pilote({"wfm_a": "no_code_at_target"})
        with silence():
            self.assertEqual(pilote.reinstall_modules_at_target("c", 15), [])
        self.assertEqual(pilote.commandes, [])


class TestSaveModuleSettings(ArbreCase):
    def test_it_keeps_fields_on_surviving_models_and_parameters(self):
        pilote = FauxPilote()
        reponses = [
            ["wfm.site|wfm_url", "wfm.site|wfm_on"],
            [
                '{"model": "wfm.site", "field": "wfm_url",'
                ' "values": {"1": "https://exemple.invalid"}}',
                '{"model": "wfm.site", "field": "wfm_on", "values": null}',
                '{"config": {"wfm_a.cle": "v"}}',
            ],
        ]
        requetes = []

        def psql(base, sql):
            requetes.append(sql)
            return reponses.pop(0)

        pilote.psql_lines = psql
        chemin = TodoUpgrade.save_module_settings(pilote, "b", "wfm_a")
        import json

        with open(chemin) as handle:
            donnees = json.load(handle)
        self.assertEqual([b["field"] for b in donnees["fields"]], ["wfm_url"])
        self.assertEqual(donnees["config"], {"wfm_a.cle": "v"})
        self.assertIn("wfm_base", chemin)
        self.assertIn('"wfm_url"', requetes[1])

    def test_nothing_set_writes_nothing(self):
        pilote = FauxPilote()
        reponses = [[], ['{"config": null}']]
        pilote.psql_lines = lambda base, sql: reponses.pop(0)
        self.assertIsNone(TodoUpgrade.save_module_settings(pilote, "b", "m"))

    def test_a_name_that_is_not_a_module_is_refused(self):
        pilote = FauxPilote()
        pilote.psql_lines = lambda base, sql: self.fail("requête envoyée")
        self.assertIsNone(
            TodoUpgrade.save_module_settings(pilote, "b", "x';--")
        )


class TestWiring(unittest.TestCase):
    """execute_odoo_upgrade se conduit en heures : on lit son écriture."""

    @classmethod
    def setUpClass(cls):
        cls.source = inspect.getsource(TodoUpgrade.execute_odoo_upgrade)

    def test_both_removals_are_noted(self):
        self.assertEqual(
            self.source.count("self.note_removed_without_code("), 2
        )

    def test_step_one_notes_before_it_uninstalls(self):
        note = self.source.index("self.note_removed_without_code(")
        retrait = self.source.index(
            "self.uninstall_from_database(\n"
            "                    lst_module_to_uninstall, database_name,"
        )
        self.assertLess(note, retrait)

    def test_the_target_reinstalls_after_the_last_bump(self):
        self.assertLess(
            self.source.index("Migrate database"),
            self.source.index("self.reinstall_modules_at_target("),
        )

    def test_merges_are_decided_from_the_graph_not_a_hard_coded_dms(self):
        # Les fusions vers un module non installé passent par
        # prepare_hop_modules, qui lit le graphe de la base ; plus aucun
        # cas « dms » écrit en dur.
        self.assertNotIn('"dms" in lst_module_to_analyse', self.source)
        self.assertIn("self.prepare_hop_modules(", self.source)

    def test_every_step_four_list_reads_its_condition_in_the_clone(self):
        for appel in self.source.split("self.uninstall_list_for(")[1:]:
            self.assertIn("check_database=database_name_upgrade", appel[:300])

    def test_the_new_keys_are_classified(self):
        for cle in ("modules_reinstalled", "module_renamed"):
            self.assertEqual(todo_upgrade.flag_step(cle), 0)

    def test_replaying_a_bump_replays_the_reinstall(self):
        garde = TodoUpgrade.rewind_version_bump(
            {"state_4_reinstall_modules_at_target": True}, 0
        )
        self.assertNotIn("state_4_reinstall_modules_at_target", garde)


if __name__ == "__main__":
    unittest.main()
