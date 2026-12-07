#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le rapport de sûreté des envois : la référence prise après la
restauration, le relevé final, le journal du verrou et la section HTML.

Quand PostgreSQL répond, le relevé s'exerce sur une petite base inventée ;
les modèles x_* et les tâches sont inventés.
"""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from script.odoo.migration import outbound_report as orp
from script.odoo.migration import report_migration as rm
from script.todo import todo_upgrade as tu

PILOTE = Path(tu.__file__)


class TestPure(unittest.TestCase):
    def test_verdict(self):
        prouve = {"armed": 3, "netns": "armed"}
        self.assertEqual(orp.verdict({"created": {"outgoing": 2}, "journal": prouve}), "ok")
        self.assertEqual(orp.verdict({"created": {"sent": 1}, "journal": prouve}), "fail")
        self.assertEqual(orp.verdict({"created": {"exception": 1}, "journal": prouve}), "fail")
        self.assertEqual(orp.verdict({"journal": {"armed": 0, "netns": "armed"}}), "warn")
        self.assertEqual(
            orp.verdict({"journal": {"armed": 2, "netns": "unavailable"}}), "warn"
        )

    def test_journal_since_the_attempt(self):
        with tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False) as fh:
            for ligne in (
                {"event": "armed", "time": 5},
                {"event": "armed", "time": 20},
                {"event": "mail_blocked", "time": 21},
                {"event": "netns_unavailable", "time": 22, "reason": "x_why"},
            ):
                fh.write(json.dumps(ligne) + "\n")
            fh.write("pas du json\n")
        self.addCleanup(os.remove, fh.name)
        resume = orp.read_journal(fh.name, depuis=10)
        self.assertEqual(resume["armed"], 1)
        self.assertEqual(resume["events"]["mail_blocked"], 1)
        self.assertEqual((resume["netns"], resume["reason"]), ("unavailable", "x_why"))
        self.assertEqual(orp.read_journal("/x_none")["armed"], 0)

    def test_cron_name_translated_or_plain(self):
        self.assertEqual(orp.cron_name('{"en_US": "x_job", "fr_CA": "y"}'), "x_job")
        self.assertEqual(orp.cron_name("x_job"), "x_job")


class TestHtml(unittest.TestCase):
    def test_section_highlights_doubt_and_lists_go_live_risks(self):
        rapport = {
            "outbound": {
                "verdict": "warn",
                "created": {"outgoing": 2},
                "inherited": {},
                "outgoing_models": {"x_model": 2},
                "overdue_crons": ["x_queue", "x_backup"],
                "mail_servers": 1,
                "fetchmail_servers": -1,
                "backups": 0,
                "baseline": {"mail_servers": 1},
                "journal": {"armed": 4, "events": {"mail_blocked": 1}, "netns": "armed"},
            }
        }
        html = rm.outbound_html(rapport)
        self.assertIn("s-modified", html)
        self.assertIn("x_queue, x_backup", html)
        self.assertIn("x_model 2", html)
        self.assertEqual(rm.outbound_html({}), "")

    def test_messages_translated(self):
        from script.todo.todo_i18n import TRANSLATIONS

        for cle in [rm.OUTBOUND_INTRO, "Outbound safety"] + list(
            rm.OUTBOUND_VERDICT.values()
        ):
            self.assertIn(cle, TRANSLATIONS)


class TestWiring(unittest.TestCase):
    def test_baseline_right_after_the_restore_before_any_update(self):
        texte = PILOTE.read_text(encoding="utf-8")
        reference = texte.index('self.dct_progression["outbound_baseline"]')
        self.assertLess(reference, texte.index("self.repair_missing_foreign_keys(database_name)"))
        self.assertIn("outbound_baseline", tu.STEP_OWNED_KEY[1])

    def test_section_in_the_report_before_the_decisions(self):
        import inspect

        source = inspect.getsource(rm)
        self.assertLess(
            source.index("out.append(outbound_html(report))"),
            source.index("out.append(decisions_html(report))"),
        )


def _psql_disponible():
    try:
        return (
            subprocess.run(
                ["psql", "-X", "-w", "-d", "postgres", "-tAc", "SELECT 1"],
                capture_output=True,
                timeout=10,
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


SCHEMA = """
CREATE TABLE mail_message (id serial PRIMARY KEY, model varchar);
CREATE TABLE mail_mail (id serial PRIMARY KEY, state varchar,
    mail_message_id int);
CREATE TABLE ir_act_server (id serial PRIMARY KEY, name jsonb);
CREATE TABLE ir_cron (id serial PRIMARY KEY, active boolean,
    nextcall timestamp, ir_actions_server_id int);
CREATE TABLE ir_mail_server (id serial PRIMARY KEY, active boolean);
INSERT INTO mail_message (model) VALUES ('x_model');
INSERT INTO mail_mail (state, mail_message_id) VALUES ('sent', 1), ('outgoing', 1);
INSERT INTO ir_act_server (name) VALUES ('{"en_US": "x_late"}'), ('{"en_US": "x_later"}');
INSERT INTO ir_cron (active, nextcall, ir_actions_server_id) VALUES
    (true, now() - interval '2 days', 1), (true, now() + interval '2 days', 2),
    (false, now() - interval '2 days', 2);
INSERT INTO ir_mail_server (active) VALUES (true);
"""


@unittest.skipUnless(_psql_disponible(), "PostgreSQL absent")
class TestOnARealDatabase(unittest.TestCase):
    def setUp(self):
        self.base = f"test_outbound_report_{os.getpid()}"
        subprocess.run(["dropdb", "--if-exists", self.base], stderr=subprocess.DEVNULL)
        subprocess.run(["createdb", self.base], check=True)
        self.addCleanup(
            subprocess.run, ["dropdb", "--if-exists", self.base], stderr=subprocess.DEVNULL
        )
        subprocess.run(
            ["psql", "-X", "-w", "-q", "-d", self.base, "-c", SCHEMA], check=True
        )

    def test_baseline_then_mail_created_during_the_migration(self):
        base = orp.baseline(self.base)
        self.assertEqual(base["mail_max_id"], 2)
        self.assertEqual(base["mail_servers"], 1)
        self.assertEqual(base["backups"], -1)
        subprocess.run(
            ["psql", "-X", "-w", "-q", "-d", self.base, "-c",
             "INSERT INTO mail_mail (state, mail_message_id) VALUES ('outgoing', 1)"],
            check=True,
        )
        etat = orp.final(self.base, base, "/x_none")
        self.assertEqual(etat["created"], {"outgoing": 1})
        self.assertEqual(etat["inherited"], {"sent": 1, "outgoing": 1})
        self.assertEqual(etat["outgoing_models"], {"x_model": 2})
        self.assertEqual(etat["overdue_crons"], ["x_late"])
        self.assertEqual(etat["verdict"], "warn")


if __name__ == "__main__":
    unittest.main()
