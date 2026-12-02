#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Une copie non neutralisée n'envoie rien au-dehors une fois archivée.

Serveurs de courriel, sauvegardes planifiées, fournisseurs de paiement :
archivés par `odoo shell`, jamais supprimés, et proposés par la migration
quand la neutralisation est ignorée.
"""

import ast
import os
import sys
import unittest
from unittest import mock

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
)
sys.path.insert(
    0,
    os.path.normpath(
        os.path.join(os.path.dirname(__file__), "..", "script", "database")
    ),
)

import db_archive_outbound as outbound  # noqa: E402
from script.todo import todo_i18n  # noqa: E402

RAPPORT = {
    "dry_run": True,
    "items": [
        {"key": "mail_out", "model": "ir.mail_server", "count": 2},
        {"key": "payment", "model": "payment.provider", "count": 0},
    ],
}


class TestTheShellScript(unittest.TestCase):
    def arbre(self, dry):
        return ast.parse(outbound.build_script(dry))

    def test_it_runs_under_python_2(self):
        # Odoo 8 à 10 exécutent le shell sous Python 2 : pas de f-string.
        for dry in (True, False):
            noeuds = [
                n
                for n in ast.walk(self.arbre(dry))
                if isinstance(n, ast.JoinedStr)
            ]
            self.assertEqual(noeuds, [])

    def test_it_archives_and_never_deletes(self):
        script = outbound.build_script(False)
        self.assertNotIn("unlink", script)
        self.assertIn('{"active": False}', script)
        self.assertIn("env.cr.commit()", script)

    def test_the_dry_run_neither_writes_nor_commits(self):
        script = outbound.build_script(True)
        self.assertIn("DRY = True", script)
        self.assertIn("if lst and not DRY:", script)
        self.assertIn("if not DRY:\n        env.cr.commit()", script)

    def test_the_report_sits_between_the_sentinels(self):
        script = outbound.build_script(True)
        self.assertIn(repr(outbound.database_cleanup.START), script)
        self.assertIn(repr(outbound.database_cleanup.END), script)

    def test_each_kind_of_record_is_covered(self):
        script = outbound.build_script(False)
        for modele in (
            "ir.mail_server",
            "fetchmail.server",
            "db.backup",
            "payment.provider",
            "payment.acquirer",
        ):
            self.assertIn(f'"{modele}"', script)
        # db.backup n'a pas de champ active : ses tâches planifiées, oui.
        self.assertIn('archiver("backup", "ir.cron"', script)


class TestTheCommand(unittest.TestCase):
    def lancer(self, argv, rapport=RAPPORT, souci=None):
        with mock.patch.object(
            outbound.database_cleanup,
            "require_matching_version",
            return_value=souci,
        ), mock.patch.object(
            outbound.database_cleanup, "run_shell", return_value=rapport
        ) as run_shell, mock.patch(
            "builtins.print"
        ):
            code = outbound.main(argv)
        return code, run_shell

    def test_the_dry_run_reports_what_is_left(self):
        code, run_shell = self.lancer(["-d", "db"])
        self.assertEqual(code, 1)
        self.assertIn("DRY = True", run_shell.call_args.args[2])

    def test_nothing_active_is_success(self):
        rapport = {"items": [{"key": "mail_out", "model": "m", "count": 0}]}
        self.assertEqual(self.lancer(["-d", "db"], rapport)[0], 0)

    def test_apply_writes(self):
        code, run_shell = self.lancer(["-d", "db", "--apply"])
        self.assertEqual(code, 0)
        self.assertIn("DRY = False", run_shell.call_args.args[2])

    def test_another_odoo_version_is_refused(self):
        code, run_shell = self.lancer(["-d", "db", "--apply"], souci="x")
        self.assertEqual(code, 2)
        run_shell.assert_not_called()

    def test_an_error_in_the_shell_is_a_failure(self):
        self.assertEqual(self.lancer(["-d", "db"], {"error": "x"})[0], 2)

    def test_the_render_names_each_kind(self):
        lignes = outbound.render(RAPPORT, True)
        self.assertEqual(len(lignes), 2)
        self.assertIn("ir.mail_server", lignes[0])


class TestTheMigrationOffersIt(unittest.TestCase):
    def offre(self, reponse, status=0):
        from script.todo.todo_upgrade import TodoUpgrade

        obj = TodoUpgrade.__new__(TodoUpgrade)
        obj.dct_progression = {}
        obj.write_config = mock.Mock()
        obj.ask = mock.Mock(return_value=reponse)
        obj.todo_upgrade_execute = mock.Mock(return_value=(status, "cmd"))
        obj.prompt_archive_outbound("copie")
        return obj

    def test_yes_by_default_archives(self):
        obj = self.offre("")
        cmd = obj.todo_upgrade_execute.call_args.args[0]
        self.assertIn("db_archive_outbound.py -d copie --apply", cmd)
        self.assertTrue(obj.dct_progression["state_1_archive_outbound"])

    def test_no_skips_and_is_remembered(self):
        obj = self.offre("n")
        obj.todo_upgrade_execute.assert_not_called()
        self.assertTrue(obj.dct_progression["state_1_archive_outbound"])

    def test_a_failure_is_asked_again_on_resume(self):
        obj = self.offre("y", status=1)
        self.assertNotIn("state_1_archive_outbound", obj.dct_progression)

    def test_a_neutralized_copy_is_not_asked(self):
        chemin = os.path.join(
            os.path.dirname(__file__),
            "..",
            "script",
            "todo",
            "todo_upgrade.py",
        )
        with open(chemin, encoding="utf-8") as fichier:
            source = fichier.read()
        bloc = source.split("self.prompt_archive_outbound(database_name)")[0]
        self.assertIn('"_neutralize" not in database_name', bloc[-400:])

    def test_the_neutralize_prompt_says_how_to_refuse(self):
        cle = "Neutralize the database? Enter = yes, n = no"
        self.assertIn("n = non", todo_i18n.TRANSLATIONS[cle]["fr"])
        chemin = os.path.join(
            os.path.dirname(__file__),
            "..",
            "script",
            "todo",
            "todo_upgrade.py",
        )
        with open(chemin, encoding="utf-8") as fichier:
            source = fichier.read()
        self.assertIn(f't("{cle}")', source)
        self.assertIn('not in ("n", "non", "no", "1")', source)


class TestTheMessagesAreTranslated(unittest.TestCase):
    def test_every_key_exists_in_both_languages(self):
        for cle in list(outbound.LABEL.values()) + [
            "nothing active",
            "to archive",
            "archived item(s)",
            "No mail server, backup or payment provider.",
            "Archived in",
            "Dry-run. Add --apply to archive them in",
            "Without neutralization, archive the mail servers, backups and",
            "payment providers of the copy?",
        ]:
            entree = todo_i18n.TRANSLATIONS.get(cle)
            self.assertIsNotNone(entree, cle)
            self.assertTrue(entree.get("fr") and entree.get("en"), cle)


if __name__ == "__main__":
    unittest.main()
