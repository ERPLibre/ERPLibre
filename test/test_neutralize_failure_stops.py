#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Une neutralisation qui échoue arrête la migration.

`update_prod_to_dev.sh` coupe les serveurs de courriel, les fournisseurs
de paiement et les tâches planifiées de la copie. L'invite d'erreur de
`todo_upgrade_execute` rend « continuer » par défaut, et le mode auto la
prend seul après quelques secondes : sans arrêt explicite, la migration
poursuit sur une copie qui parle encore au monde extérieur.

Les tests conduisent `execute_odoo_upgrade` jusqu'à l'étape 1 avec un
lanceur de commandes simulé : rien ne s'exécute, aucune base n'est lue.
"""

import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
import zipfile
from unittest import mock

from script.todo import todo_i18n, todo_upgrade
from script.todo.todo_upgrade import TodoUpgrade

BASE = "base_inventee"


class _AvantEtape2(Exception):
    """Levée par la première action qui suit la neutralisation."""


class NeutralizeCase(unittest.TestCase):
    def setUp(self):
        self.addCleanup(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "en"
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.zip_path = os.path.join(self.tmp, "sauvegarde_inventee.zip")
        with zipfile.ZipFile(self.zip_path, "w") as zf:
            zf.writestr(
                "manifest.json",
                json.dumps({"version": "8.0", "modules": {"base": "1.0"}}),
            )

    def lancer(self, code_neutralisation, progression=None):
        """Conduit la migration jusqu'après la neutralisation.

        Rend (objet, commandes lancées, sortie, arrêt atteint) : « arrêt
        atteint » vaut True quand l'exécution a dépassé la neutralisation.
        """
        obj = TodoUpgrade(todo=mock.MagicMock())
        obj.dct_progression = {
            "migration_file": self.zip_path,
            "target_odoo_version": "18.0",
            "state_0_install_odoo": True,
            "state_0_search_missing_module": True,
            "config_database_name": BASE,
            "state_1_restore_database": True,
            "state_1_update_all": True,
        }
        obj.dct_progression.update(progression or {})
        commandes = []

        def exec_command_live(cmd, **kwargs):
            commandes.append(cmd)
            code = code_neutralisation if "update_prod_to_dev" in cmd else 0
            if kwargs.get("return_status_and_output_and_command"):
                return code, cmd, ["sortie simulée"]
            return code, cmd

        obj.execute = mock.MagicMock()
        obj.execute.exec_command_live.side_effect = exec_command_live
        etapes = []
        obj.print_step = etapes.append

        def apres_neutralisation(_database_name):
            raise _AvantEtape2()

        patches = [
            mock.patch.object(
                todo_upgrade,
                "UPGRADE_DATABASE_CONFIG_LOG",
                os.path.join(self.tmp, "absent.json"),
            ),
            mock.patch.object(
                todo_upgrade,
                "get_odoo_version",
                return_value=(
                    [{"odoo_version": "18.0"}],
                    ["odoo8.0", "odoo18.0"],
                    "odoo8.0",
                ),
            ),
            mock.patch.object(TodoUpgrade, "ask_ui", staticmethod(lambda preset=None: "cli")),
            mock.patch.object(obj, "prompt_auto_execute"),
            mock.patch.object(obj, "write_config"),
            mock.patch.object(obj, "add_comment_progression"),
            mock.patch.object(obj, "record_event"),
            mock.patch.object(obj, "switch_odoo"),
            mock.patch.object(obj, "verifier_postgresql", return_value=True),
            mock.patch.object(
                obj, "reparer_not_null_postgresql_18", return_value=False
            ),
            # La réponse par défaut partout, comme le mode auto à échéance.
            mock.patch.object(obj, "ask", side_effect=lambda p, default="": default),
            mock.patch.object(
                obj, "ask_gate", side_effect=lambda p, default="": default
            ),
            # L'invite d'erreur répond « continuer », son défaut sans base.
            mock.patch.object(obj, "_prompt_on_error", return_value=("", False)),
            mock.patch.object(
                obj, "prompt_uninstall_theme", side_effect=apres_neutralisation
            ),
        ]
        with contextlib.ExitStack() as pile:
            for p in patches:
                pile.enter_context(p)
            sortie = io.StringIO()
            depasse = False
            with contextlib.redirect_stdout(sortie):
                try:
                    obj.execute_odoo_upgrade()
                except _AvantEtape2:
                    depasse = True
        return obj, commandes, sortie.getvalue(), depasse, etapes


class TestANeutralizationFailureStops(NeutralizeCase):
    def test_failure_stops_before_step_2(self):
        obj, commandes, sortie, depasse, etapes = self.lancer(1)
        self.assertTrue(
            any("update_prod_to_dev.sh" in c for c in commandes),
            "la neutralisation doit avoir été lancée",
        )
        self.assertFalse(depasse, "la migration a continué après l'échec")
        self.assertFalse(any(e.startswith("2 ") for e in etapes), etapes)
        self.assertIn("The neutralization failed: the migration stops", sortie)

    def test_failure_is_not_recorded_as_done(self):
        # La reprise doit refaire la neutralisation, pas la sauter.
        obj, *_ = self.lancer(1)
        self.assertFalse(obj.dct_progression.get("state_1_neutralize_database"))

    def test_a_status_none_counts_as_a_failure(self):
        obj, _, _, depasse, _ = self.lancer(None)
        self.assertFalse(depasse)
        self.assertFalse(obj.dct_progression.get("state_1_neutralize_database"))

    def test_resume_neutralizes_the_same_copy(self):
        # La reprise relit le nom déjà suffixé : elle vise la même copie,
        # pas une base « _neutralize_neutralize » jamais restaurée.
        premier, *_ = self.lancer(1)
        nom = premier.dct_progression["config_database_name"]
        self.assertEqual(nom, f"{BASE}_neutralize")
        obj, commandes, _, depasse, _ = self.lancer(
            0, progression={"config_database_name": nom}
        )
        self.assertTrue(depasse)
        self.assertEqual(obj.dct_progression["config_database_name"], nom)
        neutralisation = [c for c in commandes if "update_prod_to_dev" in c]
        self.assertEqual(
            neutralisation, [f"./script/addons/update_prod_to_dev.sh {nom}"]
        )

    def test_success_goes_on(self):
        obj, _, sortie, depasse, _ = self.lancer(0)
        self.assertTrue(depasse, "une neutralisation réussie doit continuer")
        self.assertTrue(obj.dct_progression.get("state_1_neutralize_database"))
        self.assertNotIn("The neutralization failed", sortie)


class TestTheMessageIsTranslated(unittest.TestCase):
    def test_fr_and_en(self):
        cle = (
            "The neutralization failed: the migration stops, it would"
            " otherwise migrate a copy that is not neutralized."
        )
        entree = todo_i18n.TRANSLATIONS[cle]
        self.assertEqual(entree["en"], cle)
        self.assertIn("neutralisation", entree["fr"])


if __name__ == "__main__":
    unittest.main()
