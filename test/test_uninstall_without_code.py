#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Un module installé dont le code manque se retire quand même de la base.

uninstall_addons.sh refuse tout nom sans code (check_addons_exist.py), mais
Odoo, lui, n'en a pas besoin : la commande « module uninstall » marque le
module « to remove » et l'étape de chargement qui suit appelle
module_uninstall sur sa fiche. Ces tests conduisent uninstall_from_database
sur une base simulée : chaque commande est interprétée comme le ferait la
vraie, et la vérification relit l'état simulé.
"""

import contextlib
import inspect
import io
import os
import re
import sys
import unittest

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
)

from script.todo.todo_upgrade import TodoUpgrade  # noqa: E402


class FausseBase(TodoUpgrade):
    """Un pilote dont les commandes agissent sur une base en mémoire.

    installes : les modules « installed ». sans_code : ceux que le code
    actif n'a pas. dependants : module -> modules installés qui en
    dépendent, retirés avec lui comme le fait Odoo. resiste : ceux
    qu'aucune commande ne retire. reponse : ce que l'on tape, vide = Entrée ;
    une liste donne les réponses successives. verif_en_echec : rangs (à
    partir de 1) des relectures d'état qui échouent. orphelins : nombre de
    xmlid que la requête de drop_xmlids_of_unloaded_models retire.
    """

    def __init__(
        self,
        installes,
        sans_code=(),
        dependants=None,
        resiste=(),
        reponse="",
        lisible=True,
        verif_en_echec=(),
        orphelins=0,
    ):
        self.installes = set(installes)
        self.sans_code = set(sans_code)
        self.dependants = dependants or {}
        self.resiste = set(resiste)
        self.reponse = reponse
        self.lisible = lisible
        self.verif_en_echec = set(verif_en_echec)
        self.verifications = 0
        self.orphelins = orphelins
        self.commandes = []
        self.commentaires = []
        self.questions = []
        self.dct_progression = {}
        self.dct_module_per_version = {12: sorted(installes)}

    def ask(self, prompt, default=""):
        self.questions.append((prompt, default))
        if isinstance(self.reponse, list):
            return self.reponse.pop(0) if self.reponse else default
        return self.reponse or default

    def write_config(self):
        pass

    def add_comment_progression(self, msg):
        self.commentaires.append(msg)

    def check_addons_exist(
        self, lst_module_to_check, ignore_error=True, get_all_info=False
    ):
        return [m for m in lst_module_to_check if m in self.sans_code], []

    def todo_upgrade_execute(self, cmd, **kwargs):
        self.commandes.append(cmd)
        if cmd.startswith("psql"):
            if not self.lisible:
                return 1, cmd, None
            if "WITH RECURSIVE" in cmd:
                module = re.search(r"d\.name = '(\w+)'", cmd).group(1)
                return (
                    0,
                    cmd,
                    [
                        d
                        for d in self.dependants.get(module, [])
                        if d in self.installes
                    ],
                )
            if "DELETE FROM ir_module_module WHERE" in cmd:
                noms = re.findall(r"'([\w.-]+)'", cmd.split("IN (")[1])
                supprimes = sorted(n for n in noms if n in self.installes)
                self.installes -= set(supprimes)
                return 0, cmd, supprimes
            if "DELETE FROM ir_model_data" in cmd:
                return 0, cmd, [str(self.orphelins)]
            self.verifications += 1
            if self.verifications in self.verif_en_echec:
                return 1, cmd, None
            noms = re.findall(
                r"'([\w.-]+)'", cmd.split("IN (")[1].split(")")[0]
            )
            return 0, cmd, [n for n in noms if n in self.installes]
        noms = cmd.split()[-1].split(",")
        if "uninstall_addons.sh" in cmd:
            # check_addons_exist.py refuse le lot entier pour un seul absent.
            if any(n in self.sans_code for n in noms):
                return 1, cmd
            self.retirer(noms)
        elif "odoo_bin.sh module uninstall" in cmd:
            self.retirer(noms)
        return 0, cmd

    def retirer(self, noms):
        for nom in noms:
            if nom in self.resiste:
                continue
            self.installes.discard(nom)
            for dependant in self.dependants.get(nom, []):
                if dependant not in self.resiste:
                    self.installes.discard(dependant)

    def commandes_de(self, motif):
        return [c for c in self.commandes if motif in c]


class TestEnterRemovesTheMissingModules(unittest.TestCase):
    def test_enter_uninstalls_the_present_and_removes_the_missing(self):
        base = FausseBase(
            ["wfu_present", "wfu_absent", "base"], sans_code=["wfu_absent"]
        )
        base.uninstall_from_database(["wfu_present", "wfu_absent"], "db", 12)
        self.assertEqual(base.installes, {"base"})
        self.assertEqual(base.dct_module_per_version[12], ["base"])

    def test_the_present_ones_never_go_with_a_missing_name(self):
        # uninstall_addons.sh refuserait tout le lot pour un seul absent.
        base = FausseBase(
            ["wfu_present", "wfu_absent"], sans_code=["wfu_absent"]
        )
        base.uninstall_from_database(["wfu_present", "wfu_absent"], "db", 12)
        classique = base.commandes_de("uninstall_addons.sh")
        self.assertEqual(len(classique), 1)
        self.assertNotIn("wfu_absent", classique[0])
        directe = base.commandes_de("odoo_bin.sh module uninstall")
        self.assertEqual(len(directe), 1)
        self.assertTrue(directe[0].endswith(" wfu_absent"))

    def test_without_a_present_module_enter_still_removes(self):
        base = FausseBase(["wfu_absent"], sans_code=["wfu_absent"])
        base.uninstall_from_database(["wfu_absent"], "db", 12)
        self.assertEqual(base.installes, set())
        self.assertEqual(base.commandes_de("uninstall_addons.sh"), [])
        self.assertEqual(base.questions[0][1], "1")

    def test_the_default_is_one_whatever_the_list(self):
        for installes in (["wfu_absent"], ["wfu_absent", "wfu_present"]):
            base = FausseBase(installes, sans_code=["wfu_absent"])
            base.uninstall_from_database(installes, "db", 12)
            self.assertEqual([d for _q, d in base.questions], ["1"])


class TestTheOtherChoices(unittest.TestCase):
    def test_two_keeps_the_missing_installed(self):
        base = FausseBase(
            ["wfu_present", "wfu_absent"],
            sans_code=["wfu_absent"],
            reponse="2",
        )
        base.uninstall_from_database(["wfu_present", "wfu_absent"], "db", 12)
        self.assertEqual(base.installes, {"wfu_absent"})
        self.assertEqual(base.commandes_de("odoo_bin.sh module uninstall"), [])
        self.assertIn("wfu_absent", base.dct_module_per_version[12])

    def test_three_uninstalls_nothing(self):
        base = FausseBase(
            ["wfu_present", "wfu_absent"],
            sans_code=["wfu_absent"],
            reponse="3",
        )
        base.uninstall_from_database(["wfu_present", "wfu_absent"], "db", 12)
        self.assertEqual(base.installes, {"wfu_present", "wfu_absent"})
        self.assertEqual(
            [c for c in base.commandes if not c.startswith("psql")], []
        )

    def test_a_choice_not_offered_asks_again(self):
        # [2] n'est pas offert sans module présent : la question revient,
        # au lieu de tomber sur [1] qui retire des données.
        base = FausseBase(
            ["wfu_absent"], sans_code=["wfu_absent"], reponse=["2", "x", "3"]
        )
        base.uninstall_from_database(["wfu_absent"], "db", 12)
        self.assertEqual(len(base.questions), 3)
        self.assertEqual(base.installes, {"wfu_absent"})
        self.assertEqual(base.commandes_de("odoo_bin.sh module uninstall"), [])


class TestTheDependents(unittest.TestCase):
    def base(self, **kwargs):
        return FausseBase(
            ["wfu_absent", "wfu_enfant", "base"],
            sans_code=["wfu_absent"],
            dependants={"wfu_absent": ["wfu_enfant"]},
            **kwargs,
        )

    def test_they_are_announced_before_the_choice(self):
        base = self.base(reponse="3")
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            base.uninstall_from_database(["wfu_absent"], "db", 12)
        self.assertIn("wfu_enfant", sortie.getvalue())

    def test_they_leave_the_bookkeeping_with_their_parent(self):
        base = self.base()
        base.uninstall_from_database(["wfu_absent"], "db", 12)
        self.assertEqual(base.dct_module_per_version[12], ["base"])

    def test_a_dependent_that_resists_is_named_and_kept(self):
        base = self.base(resiste=["wfu_enfant"])
        base.uninstall_from_database(["wfu_absent"], "db", 12)
        self.assertIn("wfu_enfant", base.dct_module_per_version[12])
        trace = " ".join(base.commentaires)
        self.assertIn("no code, not removed: wfu_enfant", trace)


class TestWhatResistsIsReported(unittest.TestCase):
    def test_a_missing_module_left_in_place_stays_counted(self):
        base = FausseBase(
            ["wfu_absent"], sans_code=["wfu_absent"], resiste=["wfu_absent"]
        )
        base.uninstall_from_database(["wfu_absent"], "db", 12)
        self.assertEqual(base.dct_module_per_version[12], ["wfu_absent"])
        self.assertIn(
            "uninstall - no code, not removed: wfu_absent", base.commentaires
        )

    def test_an_unreadable_database_does_not_crash(self):
        base = FausseBase(
            ["wfu_absent"], sans_code=["wfu_absent"], lisible=False
        )
        base.uninstall_from_database(["wfu_absent"], "db", 12)
        self.assertEqual(base.dct_module_per_version[12], [])

    def test_a_failed_check_keeps_what_the_other_one_found(self):
        # La relecture des présents répond, celle des absents non : le
        # présent resté installé reste compté et signalé.
        base = FausseBase(
            ["wfu_present", "wfu_absent", "base"],
            sans_code=["wfu_absent"],
            resiste=["wfu_present"],
            verif_en_echec=[2],
        )
        base.uninstall_from_database(["wfu_present", "wfu_absent"], "db", 12)
        self.assertIn("wfu_present", base.dct_module_per_version[12])
        self.assertIn(
            "uninstall - still installed: wfu_present", base.commentaires
        )

    def test_a_failed_first_check_keeps_the_missing_that_resist(self):
        base = FausseBase(
            ["wfu_present", "wfu_absent"],
            sans_code=["wfu_absent"],
            resiste=["wfu_present", "wfu_absent"],
            verif_en_echec=[1],
        )
        base.uninstall_from_database(["wfu_present", "wfu_absent"], "db", 12)
        self.assertIn("wfu_absent", base.dct_module_per_version[12])

    def test_a_name_that_is_not_a_module_never_reaches_the_shell(self):
        base = FausseBase(["x"], sans_code=["x;rm"])
        base.uninstall_from_database(["x;rm"], "db", 12)
        self.assertEqual(base.commandes_de("odoo_bin.sh module uninstall"), [])
        self.assertIn(
            "uninstall - no code, not removed: x;rm", base.commentaires
        )


class TestNameThatIsNotAModule(unittest.TestCase):
    """Un nom à tirets ne porte aucun code : sa fiche est supprimée."""

    def test_enter_deletes_its_row(self):
        base = FausseBase(
            ["wfu-depot-addons", "base"], sans_code=["wfu-depot-addons"]
        )
        base.uninstall_from_database(["wfu-depot-addons"], "db", 12)
        self.assertEqual(base.installes, {"base"})
        self.assertEqual(base.dct_module_per_version[12], ["base"])
        self.assertEqual(base.commandes_de("odoo_bin.sh module uninstall"), [])
        self.assertNotIn(
            "uninstall - no code, not removed: wfu-depot-addons",
            base.commentaires,
        )

    def test_its_dependencies_and_xmlids_go_with_it(self):
        base = FausseBase(
            ["wfu-depot-addons"], sans_code=["wfu-depot-addons"]
        )
        base.uninstall_from_database(["wfu-depot-addons"], "db", 12)
        (requete,) = base.commandes_de("DELETE FROM ir_module_module WHERE")
        self.assertIn("DELETE FROM ir_module_module_dependency", requete)
        self.assertIn("model = 'ir.module.module'", requete)
        self.assertIn("'wfu-depot-addons'", requete)

    def test_three_deletes_nothing(self):
        base = FausseBase(
            ["wfu-depot-addons"], sans_code=["wfu-depot-addons"], reponse="3"
        )
        base.uninstall_from_database(["wfu-depot-addons"], "db", 12)
        self.assertEqual(base.commandes_de("DELETE FROM ir_module_module"), [])
        self.assertEqual(base.installes, {"wfu-depot-addons"})

    def test_a_valid_missing_module_still_goes_through_odoo(self):
        base = FausseBase(
            ["wfu-depot-addons", "wfu_absent"],
            sans_code=["wfu-depot-addons", "wfu_absent"],
        )
        base.uninstall_from_database(
            ["wfu-depot-addons", "wfu_absent"], "db", 12
        )
        self.assertEqual(base.installes, set())
        (commande,) = base.commandes_de("odoo_bin.sh module uninstall")
        self.assertTrue(commande.endswith(" wfu_absent"))


class TestXmlidsOfUnloadedModels(unittest.TestCase):
    """Odoo 13 à 16 lèvent KeyError sur un xmlid vers un modèle absent."""

    def test_they_are_dropped_before_the_uninstall(self):
        base = FausseBase(
            ["wfu_absent", "wfu_enfant"],
            sans_code=["wfu_absent"],
            dependants={"wfu_absent": ["wfu_enfant"]},
        )
        base.uninstall_from_database(["wfu_absent"], "db", 12)
        rangs = [
            i
            for i, c in enumerate(base.commandes)
            if "DELETE FROM ir_model_data" in c
            or "odoo_bin.sh module uninstall" in c
        ]
        self.assertEqual(len(rangs), 2)
        requete, commande = (base.commandes[i] for i in rangs)
        self.assertIn("DELETE FROM ir_model_data", requete)
        self.assertIn("odoo_bin.sh module uninstall", commande)
        # Les dépendants partent avec l'absent : leurs xmlid aussi.
        self.assertIn("'wfu_enfant'", requete)
        self.assertIn("'wfu_absent'", requete)

    def test_the_count_is_returned(self):
        base = FausseBase([], orphelins=3)
        self.assertEqual(
            base.drop_xmlids_of_unloaded_models("db", ["wfu_absent"]), 3
        )

    def test_an_unreadable_database_returns_none(self):
        base = FausseBase([], lisible=False)
        self.assertIsNone(
            base.drop_xmlids_of_unloaded_models("db", ["wfu_absent"])
        )

    def test_a_name_that_is_not_a_module_is_not_sent(self):
        base = FausseBase([])
        self.assertEqual(
            base.drop_xmlids_of_unloaded_models("db", ["x;rm"]), 0
        )
        self.assertEqual(base.commandes, [])


class TestStepOneReceivesTheMissingModules(unittest.TestCase):
    """execute_odoo_upgrade se conduit en heures : on lit son écriture."""

    @classmethod
    def setUpClass(cls):
        cls.source = inspect.getsource(TodoUpgrade.execute_odoo_upgrade)

    def test_a_resume_reads_the_list_back(self):
        self.assertIn(
            'self.dct_progression.get("lst_module_missing")', self.source
        )
        self.assertNotIn("# TODO fill from config", self.source)

    def test_step_one_adds_what_the_database_still_holds(self):
        ajout = self.source.index(
            "self.missing_still_in_base(\n"
            "                            database_name, lst_module_missing"
        )
        appel = self.source.index(
            "self.uninstall_from_database(\n"
            "                    lst_module_to_uninstall, database_name,"
        )
        self.assertLess(ajout, appel)


if __name__ == "__main__":
    unittest.main()
