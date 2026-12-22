#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les paquets Python que déclarent les modules installés et que le venv
de la version cible n'a pas, installés par pip avant OpenUpgrade.

La sonde tourne dans le Python de ce test ; les manifestes, les modules
x_mod, y_mod et le paquet x_absent_pkg sont inventés.
"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from script.odoo.migration import python_dependencies as pyd
from script.odoo.migration import report_migration as rm
from script.todo import todo_upgrade as tu
from script.todo.todo_upgrade import TodoUpgrade

PILOTE = Path(tu.__file__)


class TestManifests(unittest.TestCase):
    def test_python_list_of_a_manifest(self):
        texte = "{'external_dependencies': {'python': ['a_pkg', 'b<2', '']}}"
        self.assertEqual(pyd.python_dependencies(texte), ["a_pkg", "b<2"])
        self.assertEqual(pyd.python_dependencies("{'name': 'x'}"), [])
        self.assertEqual(pyd.python_dependencies("{oops"), [])

    def test_declared_reads_the_target_sources_of_carried_modules(self):
        with tempfile.TemporaryDirectory() as racine:
            for module, deps in (("x_mod", "['a_pkg']"), ("y_mod", "['b_pkg']")):
                dossier = Path(racine, "odoo16.0", "addons", "repo", module)
                dossier.mkdir(parents=True)
                (dossier / "__manifest__.py").write_text(
                    "{'external_dependencies': {'python': %s}}" % deps
                )
            test = Path(racine, "odoo16.0", "addons", "repo", "x_mod", "tests")
            test.mkdir()
            self.assertEqual(
                pyd.declared("16.0", ["x_mod"], racine), {"x_mod": ["a_pkg"]}
            )

    def test_pip_name_keeps_the_constraint(self):
        self.assertEqual(pyd.pip_name("ldap"), "python-ldap")
        self.assertEqual(pyd.pip_name("paramiko<4.0.0"), "paramiko<4.0.0")
        self.assertEqual(pyd.pip_name("yaml>=6"), "PyYAML>=6")


class TestProbe(unittest.TestCase):
    def test_distribution_module_constraint(self):
        absents, erreur = pyd.missing(
            sys.executable,
            ["json", "pip", "pip<1", "x_absent_pkg", "x_absent_pkg>=1"],
        )
        self.assertEqual(erreur, "")
        self.assertEqual(sorted(absents), ["pip<1", "x_absent_pkg", "x_absent_pkg>=1"])


def ligne(module="x_mod", name="x_absent_pkg"):
    return {"module": module, "name": name, "pip": pyd.pip_name(name)}


class FauxPilote:
    def __init__(self, reponse="y", status=0):
        self.reponse = reponse
        self.status = status
        self.questions = []
        self.commandes = []
        self.dct_progression = {}
        self.lst_command_executed = []

    def ask(self, prompt, default=""):
        self.questions.append((prompt, default))
        return self.reponse if self.reponse is not None else default

    def todo_upgrade_execute(self, cmd, **kw):
        self.commandes.append(cmd)
        return self.status, cmd

    def write_config(self):
        pass


class TestPilot(unittest.TestCase):
    def lancer(self, obj, scans):
        with (
            mock.patch.object(pyd, "scan", side_effect=scans),
            mock.patch("builtins.print"),
        ):
            return TodoUpgrade.install_python_dependencies(obj, "x_base", 16)

    def rapport(self, lignes, erreur=""):
        return {"rows": lignes, "venv": "./.venv.odoo16.0_x/bin/python", "error": erreur}

    def test_yes_by_default_installs_and_keeps_the_trace(self):
        obj = FauxPilote(reponse=None)
        rendu = self.lancer(obj, [self.rapport([ligne()]), self.rapport([])])
        self.assertEqual(obj.questions[0][1], "y")
        self.assertEqual(
            obj.commandes, ["./.venv.odoo16.0_x/bin/python -m pip install x_absent_pkg"]
        )
        self.assertEqual(rendu[0]["action"], "installed")
        lignes = rm.python_dependency_rows(obj.dct_progression)
        self.assertEqual([r["action"] for r in lignes], ["installed"])
        self.assertEqual(lignes[0]["version"], "16.0")
        self.assertIn("s-modified", rm.python_dependency_row_html(lignes[0]))

    def test_declined_installs_nothing(self):
        obj = FauxPilote(reponse="n")
        rendu = self.lancer(obj, [self.rapport([ligne()])])
        self.assertEqual(obj.commandes, [])
        self.assertEqual(rendu[0]["action"], "declined")

    def test_a_package_still_missing_is_a_failure(self):
        obj = FauxPilote()
        autre = ligne("y_mod", "y_absent_pkg")
        rendu = self.lancer(
            obj, [self.rapport([ligne(), autre]), self.rapport([autre])]
        )
        self.assertEqual([r["action"] for r in rendu], ["installed", "failed"])

    def test_pip_failing_marks_every_package(self):
        obj = FauxPilote(status=1)
        rendu = self.lancer(obj, [self.rapport([ligne()]), self.rapport([])])
        self.assertEqual(rendu[0]["action"], "failed")

    def test_nothing_missing_asks_nothing(self):
        obj = FauxPilote()
        self.assertIsNone(self.lancer(obj, [self.rapport([])]))
        self.assertEqual(obj.questions, [])

    def test_check_failure_is_kept(self):
        obj = FauxPilote()
        self.assertIs(self.lancer(obj, [self.rapport([], "boom")]), False)
        lignes = rm.python_dependency_rows(obj.dct_progression)
        self.assertEqual([r["action"] for r in lignes], ["check_failed"])


class TestWiring(unittest.TestCase):
    def test_before_openupgrade_on_the_hop_database(self):
        texte = PILOTE.read_text(encoding="utf-8")
        appel = texte.index("self.install_python_dependencies(\n")
        self.assertIn("database_name_upgrade, next_version", texte[appel : appel + 120])
        openupgrade = texte.index("lst_upgrade_odoo[index] = cmd_upgrade")
        self.assertLess(appel, openupgrade)

    def test_a_rewind_forgets_it(self):
        self.assertIn("python_dependencies", tu.STEP_OWNED_KEY[4])

    def test_messages_are_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        cles = [
            tu.MSG_PYTHON_DEPENDENCIES_ASK,
            rm.PYTHON_DEPENDENCIES_INTRO,
            "Python packages installed in the target venv",
            "Cannot check the Python packages of",
            "Every declared Python package is in the venv",
            "Package",
            "Module",
            "No virtual environment for Odoo",
        ] + list(rm.PYTHON_DEPENDENCIES_ACTION.values())
        for cle in cles:
            self.assertIn(cle, TRANSLATIONS)

    def test_section_in_the_report(self):
        html = rm.decisions_html(
            {
                "decisions": {
                    "python_dependencies": rm.python_dependency_rows(
                        {
                            "python_dependencies": {
                                "x_base": {
                                    "version": "16.0",
                                    "rows": [dict(ligne(), action="installed")],
                                    "error": "",
                                }
                            }
                        }
                    )
                }
            }
        )
        self.assertIn(rm.t("Python packages installed in the target venv"), html)
        self.assertIn("x_absent_pkg", html)


if __name__ == "__main__":
    unittest.main()
