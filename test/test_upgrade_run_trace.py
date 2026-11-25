#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La migration de base fait ce que dit sa trace de référence.

test/todo_upgrade_trace_golden.json fige, pour chaque scénario de
`todo_upgrade_trace.SCENARIOS`, ce que fait `execute_odoo_upgrade` : ses
étapes, ses commandes, ses questions et leurs réponses, ce qu'elle écrit
dans sa progression, ce qu'elle rend. test/todo_upgrade_trace.py dit
comment chaque scénario se joue et réécrit la référence. Une méthode
déplacée, une question posée ailleurs ou une écriture de plus rougit le
scénario qui la traverse.
"""

import json
import unittest
from unittest import mock

import todo_upgrade_trace as trace


class TestTheRunTrace(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = trace.GOLDEN.read_text(encoding="utf-8")
        cls.reference = json.loads(cls.text)

    def test_the_reference_covers_each_scenario(self):
        self.assertEqual(sorted(self.reference), sorted(trace.SCENARIOS))

    def test_each_scenario_keeps_its_trace(self):
        for name in trace.SCENARIOS:
            with self.subTest(scenario=name):
                self.assertEqual(trace.run(name), self.reference[name])

    def test_the_reference_is_written_as_the_harness_writes_it(self):
        self.assertEqual(trace.dump(self.reference), self.text)

    def test_the_reference_names_nothing_of_the_machine(self):
        self.assertIn(trace.DB, self.text)
        for fragment in ("/tmp/", "/home/", "upgrade_trace_"):
            self.assertNotIn(fragment, self.text)


class TestTheHarness(unittest.TestCase):
    """Un scénario mal écrit échoue au lieu de passer pour une trace."""

    def play(self, replies):
        forged = {"forged_scenario": {"replies": replies}}
        with mock.patch.dict(trace.SCENARIOS, forged):
            return trace.run("forged_scenario")

    def test_a_reply_never_asked_fails(self):
        with self.assertRaises(AssertionError):
            self.play(
                (
                    ("Auto-run", ""),
                    ("Interface", "0"),
                    ("forged question nobody asks", "x"),
                )
            )

    def test_the_file_browser_does_not_open(self):
        with self.assertRaises(trace.Escape):
            self.play(
                (
                    ("Auto-run", ""),
                    ("Interface", "2"),
                    ("Give the path", ""),
                )
            )

    def test_a_cancelled_interface_leaves_at_once(self):
        # [0] et Ctrl+D au choix d'interface : rien n'est écrit.
        for reponse in ("0", EOFError()):
            with self.subTest(reponse=reponse):
                events = [
                    event
                    for event in self.play(
                        (("Auto-run", ""), ("Interface", reponse))
                    )
                    if "out" not in event
                ]
                self.assertEqual(events[-1], {"return": "None"})
                self.assertEqual(len(events), 3)


if __name__ == "__main__":
    unittest.main()
