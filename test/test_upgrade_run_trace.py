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


class TestTheUninstallChoiceStops(unittest.TestCase):
    """[0] et Ctrl+D au choix de ce qu'il faut désinstaller, quand un module
    de la liste n'a plus de code, arrêtent la migration (MigrationStop),
    sans lancer `uninstall_addons.sh` : à l'étape 1, au palier C et au
    palier F, ce dernier juste après avoir recréé sa base. Une relance
    reprend au palier F, sur la version du palier, et ne refait ni
    l'étape 1 ni le palier C."""

    QUESTION = "What to uninstall?"
    MISSING = "What to do with the missing modules"
    GONE = f"{trace.MODULE}_gone"
    WEB = f"{trace.MODULE}_web"

    def play(self, replies, missing=None, runs=1):
        """La trace d'un scénario forgé : la liste du palier 16 → 17 nomme
        WEB, présent, et GONE, que le code d'Odoo 16 n'a plus ; `missing`
        complète."""
        forged = {
            "forged_scenario": {
                "replies": replies,
                "files": {
                    trace.UNINSTALL_16_TO_17: (
                        f"{self.WEB}  # forged\n{self.GONE}  # forged\n"
                    ),
                },
                "missing": {16: (self.GONE,), **(missing or {})},
                "runs": runs,
            }
        }
        with mock.patch.dict(trace.SCENARIOS, forged):
            return trace.run("forged_scenario")

    @staticmethod
    def runs(events):
        """Les événements de chaque lancement, séparés par `run`."""
        lancements = [[]]
        for event in events:
            if "run" in event:
                lancements.append([])
            else:
                lancements[-1].append(event)
        return lancements

    @staticmethod
    def uninstalled(events):
        """Les modules de chaque `uninstall_addons.sh` lancé."""
        return [
            event["args"][0].rsplit(" ", 1)[-1]
            for event in events
            if event.get("call") == "todo_upgrade_execute"
            and "uninstall_addons.sh" in event["args"][0]
        ]

    def stops(self, events, mark):
        """Vérifie que `events` finit par MigrationStop, sa dernière marque
        d'étape étant `mark` et sa dernière question celle de QUESTION."""
        marks = [
            event["mark"]
            for event in events
            if not event.get("mark", "uninstall - ").startswith("uninstall - ")
        ]
        asked = [event["text"] for event in events if "port" in event]
        self.assertEqual(events[-1], {"raise": "MigrationStop"})
        self.assertEqual(marks[-1], mark)
        self.assertIn(self.QUESTION, asked[-1])

    def test_at_step_1(self):
        for reponse in ("0", EOFError()):
            with self.subTest(reponse=reponse):
                events = self.play((*trace.FRESH, (self.QUESTION, reponse)))
                self.stops(events, "1 - Import database from zip")
                self.assertEqual(self.uninstalled(events), [])

    def test_at_bump_c(self):
        for reponse in ("0", EOFError()):
            with self.subTest(reponse=reponse):
                events = self.play(
                    (
                        *trace.FRESH,
                        (self.QUESTION, ""),
                        (self.QUESTION, reponse),
                    )
                )
                self.stops(events, "4.0.C - Uninstall module")
                self.assertEqual(self.uninstalled(events), [self.WEB])

    def test_at_bump_f_then_a_relaunch_resumes_there(self):
        events = self.play(
            (
                *trace.FRESH,
                (self.QUESTION, ""),
                (self.QUESTION, ""),
                (self.MISSING, ""),
                (self.QUESTION, EOFError()),
                *trace.RESUMED,
                ("Your choice", ""),
                (self.MISSING, ""),
                (self.QUESTION, ""),
            ),
            missing={17: trace.MODULES},
            runs=2,
        )
        premier, relance = self.runs(events)
        self.stops(premier, "4.0.F.option - Choose delete missing module")
        self.assertEqual(self.uninstalled(premier), [self.WEB, self.WEB])
        # Le palier F a basculé le checkout sur 16 pour supprimer : l'arrêt
        # le rend à 17, la version que la progression dit active.
        switches = [
            e["args"] for e in premier if e.get("call") == "switch_odoo"
        ]
        self.assertEqual(switches[-2:], [["16"], ["17"]])
        # Seul le palier F désinstalle à la relance : ses modules
        # manquants, le module que ce palier retire toujours, et WEB.
        retires = (*trace.MODULES, "export_delete_login_log")
        self.assertEqual(self.uninstalled(relance), [",".join(retires)])
        self.assertEqual(relance[-1], {"return": "None"})


class TestThePausesStop(unittest.TestCase):
    """Les pauses de la migration (`pause`) : avant OpenUpgrade, après les
    doublons du palier F, après le test Selenium d'un palier, et celles de
    la migration du code d'un module au palier G
    (`internal_module_upgrade`). [0] et
    Ctrl+D y arrêtent la migration (MigrationStop) sans rien écrire de
    plus dans la progression ; Entrée continue (la référence). Ctrl+D à
    la sauvegarde de la fin n'en lance aucune et la migration finit."""

    OPENUPGRADE = "OpenUpgrade runs once"
    DUPLICATE = "Handle the duplicate modules"
    SELENIUM = "once the Selenium test is done"

    def play(self, replies, **spec):
        forged = {"forged_scenario": {"replies": replies, **spec}}
        with mock.patch.dict(trace.SCENARIOS, forged):
            return trace.run("forged_scenario")

    def stops_at(self, needle, replies, **spec):
        """Vérifie que la pause de `needle`, à [0] puis à Ctrl+D, arrête
        la migration sans écriture après elle."""
        for reponse in ("0", EOFError()):
            with self.subTest(needle=needle, reponse=reponse):
                events = self.play((*replies, (needle, reponse)), **spec)
                paused = [
                    i
                    for i, event in enumerate(events)
                    if "port" in event and needle in event["text"]
                ]
                self.assertEqual(len(paused), 1)
                after = events[paused[0] + 1 :]
                self.assertEqual(after, [{"raise": "MigrationStop"}])
                self.assertEqual(events[paused[0]]["port"], "choose")

    def test_before_openupgrade(self):
        self.stops_at(self.OPENUPGRADE, trace.FRESH)

    def test_after_the_duplicates(self):
        self.stops_at(
            self.DUPLICATE, trace.FRESH, duplicate={17: (trace.MODULE,)}
        )

    def test_after_the_selenium_test(self):
        self.stops_at(
            self.SELENIUM,
            (*trace.FRESH, ("Open the server with Selenium", "y")),
        )

    def test_after_the_code_of_the_missing_modules_is_migrated(self):
        self.stops_at(
            "Check the migrated code",
            (*trace.FRESH, ("What to do with the missing modules", "3")),
            missing={17: trace.MODULES},
        )

    def test_each_pause_after_the_copy_says_a_stop_copies_again(self):
        # Le code copié n'est consigné qu'après la dernière pause du palier
        # G : chacune prévient qu'un arrêt recopie le module à la relance.
        events = self.play(
            (*trace.FRESH, ("What to do with the missing modules", "3")),
            missing={17: trace.MODULES},
        )
        texts = [
            event["text"]
            for event in events
            if "port" in event
            and (
                "Check the migrated code" in event["text"]
                or "views_migration_17" in event["text"]
            )
        ]
        self.assertEqual(len(texts), 3, texts)
        for text in texts:
            with self.subTest(text=text):
                self.assertIn("Stopping here copies the module code", text)

    def test_before_the_views_are_migrated(self):
        for version in (17, 18):
            self.stops_at(
                f"ready to run views_migration_{version}", trace.FRESH
            )

    def test_the_pause_before_openupgrade_offers_b_and_t(self):
        events = self.play(trace.FRESH)
        (pause, *_) = [
            event
            for event in events
            if "port" in event and self.OPENUPGRADE in event["text"]
        ]
        self.assertEqual(
            [option.split("]")[0] for option in pause["options"]],
            ["[c", "[b", "[t", "[0"],
        )

    def test_ctrl_d_at_the_backup_makes_none(self):
        events = self.play((*trace.FRESH, ("Export a backup", EOFError())))
        dumps = [
            event
            for event in events
            if event.get("call") == "todo_upgrade_execute"
            and "db dump" in event["args"][0]
        ]
        self.assertEqual(dumps, [])
        asked = [event["text"] for event in events if "port" in event]
        self.assertIn("Test the migration?", asked[-1])
        self.assertEqual(events[-1], {"return": "None"})


if __name__ == "__main__":
    unittest.main()
