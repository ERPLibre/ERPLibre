# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les scripts d'outillage de la migration tournent sous PYTHON_BIN.

Le venv de la version restaurée est en Python 2.7 pour Odoo 8 à 10, 3.7
pour 11 à 13 et 3.8 pour 14 et 15 : un script d'ERPLibre lancé par lui
échoue sur une syntaxe ou un appel d'un Python plus récent. Seuls Odoo et les scripts shell qui le lancent y passent.
"""
import ast
import os
import sys
import unittest
from unittest import mock

RACINE = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, RACINE)

from script.todo import todo_upgrade  # noqa: E402
from script.todo.todo_upgrade import PYTHON_BIN, TodoUpgrade  # noqa: E402

SOURCE = os.path.join(RACINE, "script", "todo", "todo_upgrade.py")


def lire_source():
    with open(SOURCE, encoding="utf-8") as fichier:
        return fichier.read()


def appels_sous_venv_odoo():
    """Les premiers arguments des appels qui passent single_source_odoo=True."""
    for noeud in ast.walk(ast.parse(lire_source())):
        if not isinstance(noeud, ast.Call) or not noeud.args:
            continue
        for mot in noeud.keywords:
            if (
                mot.arg == "single_source_odoo"
                and isinstance(mot.value, ast.Constant)
                and mot.value.value is True
            ):
                yield noeud.args[0]


class TestOutillageSousPythonBin(unittest.TestCase):
    def test_la_restauration_passe_par_python_bin(self):
        cmd = TodoUpgrade.restore_command("x_base", "/x/s.zip", "/x/f.json", False)
        self.assertTrue(cmd.startswith(PYTHON_BIN + " ./script/database/db_restore.py"))

    def test_l_archivage_des_envois_passe_par_python_bin(self):
        obj = TodoUpgrade.__new__(TodoUpgrade)
        obj.dct_progression = {}
        obj.write_config = mock.Mock()
        obj.ask = mock.Mock(return_value="")
        obj.todo_upgrade_execute = mock.Mock(return_value=(0, "cmd"))
        obj.prompt_archive_outbound("copie")
        appel = obj.todo_upgrade_execute.call_args
        self.assertTrue(appel.args[0].startswith(PYTHON_BIN + " ./script/"))
        self.assertFalse(appel.kwargs.get("single_source_odoo"))

    def test_aucun_script_d_erplibre_sous_le_venv_d_odoo(self):
        trouves = []
        for argument in appels_sous_venv_odoo():
            for sous in ast.walk(argument):
                texte = str(getattr(sous, "value", ""))
                if isinstance(sous, ast.Constant) and "./script/" in texte and ".py" in texte:
                    trouves.append(sous.value)
                if isinstance(sous, ast.Attribute) and sous.attr == "restore_command":
                    trouves.append("restore_command")
        self.assertEqual([], trouves)


class TestRestaurationManquee(unittest.TestCase):
    def test_un_echec_arrete_avant_la_suite(self):
        src = lire_source()
        debut = src.index("self.restore_command(")
        succes = src.index('"state_1_restore_database"] = True', debut)
        bloc = src[debut:succes]
        self.assertIn("if status:", bloc)
        self.assertIn("return", bloc[bloc.index("if status:"):])

    def test_le_message_est_traduit(self):
        from script.todo.todo_i18n import TRANSLATIONS

        cle = (
            "The restore failed: the migration stops, the next steps would"
            " run on an empty database Odoo creates."
        )
        self.assertIn(cle, TRANSLATIONS)
        self.assertIn(cle, lire_source().replace('"\n                        "', ""))


if __name__ == "__main__":
    unittest.main()
