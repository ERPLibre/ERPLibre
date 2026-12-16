#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""L'archive commune des rapports de migration (migration_archive).

Tout se joue dans des dossiers temporaires qui imitent un checkout
principal et un checkout de travail : ni Odoo, ni base, ni git requis.
Les noms de bases sont inventés.
"""

import datetime
import inspect
import json
import os
import re
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
)

from script.odoo.migration import migration_archive as ma  # noqa: E402
from script.todo import auto_ask, migration_state  # noqa: E402
from script.todo.todo_i18n import TRANSLATIONS  # noqa: E402

BASE = "demo_alpha"
DATABASE = f"{BASE}_neutralize"


def progression(finished=False, done=(True, False), **extra):
    """Une progression de 12.0 vers 14.0 : paliers 13 et 14."""
    commandes = ["# 0 - Inspect zip", "# 4 - Upgrade version"]
    if finished:
        commandes.append(ma.FINISHED_MARK)
    dct = {
        "config_database_name": DATABASE,
        "target_odoo_version": "14.0",
        "date_create": "2026-01-05 10:00:00.000001",
        "date_update": "2026-01-05 12:30:00.000001",
        "state_4_clone_odoo_lst": [True, True],
        "state_4_upgrade_odoo_lst": list(done),
        "command_executed": commandes,
    }
    dct.update(extra)
    return dct


def ecrire(chemin, contenu="x"):
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with open(chemin, "w", encoding="utf-8") as fichier:
        fichier.write(
            contenu if isinstance(contenu, str) else json.dumps(contenu)
        )


def lire(chemin):
    with open(chemin, encoding="utf-8") as fichier:
        return fichier.read()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="migration_archive_")
        self.principal = os.path.join(self.tmp, "main")
        os.makedirs(self.principal)
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def checkout(self, racine, dct, report=True, tools=()):
        """Remplit racine comme une migration le laisse."""
        ecrire(os.path.join(racine, migration_state.PROGRESSION), dct)
        ecrire(os.path.join(racine, ma.ANSWERS_FILE), '{"a": 1}\n')
        dossier = os.path.join(racine, ma.PATH_MIGRATION_PRIVATE, DATABASE)
        if report:
            ecrire(os.path.join(dossier, "report_migration", "index.html"))
            ecrire(
                os.path.join(dossier, "report_migration", "images", "p.png")
            )
        ecrire(os.path.join(dossier, "step_log", "events.jsonl"))
        for nom in tools:
            ecrire(os.path.join(racine, migration_state.STATE_DIR, nom), {})


class NamesCase(unittest.TestCase):
    def test_base_name_strips_neutralize(self):
        self.assertEqual(ma.base_name(DATABASE), BASE)
        self.assertEqual(ma.base_name(BASE), BASE)
        self.assertEqual(ma.base_name(None), "unknown")

    def test_session_log_from_env(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        journal = os.path.join(tmp, "mig_x.log")
        invite = os.path.join(tmp, "mig_x.prompt.json")
        env = {auto_ask.ENV_PROMPT_FILE: invite}
        self.assertIsNone(ma.session_log_from_env(env))
        ecrire(journal)
        self.assertEqual(ma.session_log_from_env(env), journal)
        self.assertIsNone(ma.session_log_from_env({}))

    def test_main_root_follows_the_marker(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp)
        travail = os.path.join(tmp, "wt")
        ecrire(
            os.path.join(travail, ".erplibre-worktree.json"),
            {"main": os.path.join(tmp, "main")},
        )
        self.assertEqual(ma.main_root(travail), os.path.join(tmp, "main"))
        self.assertEqual(ma.main_root(tmp), tmp)

    def test_finished_mark_is_the_one_todo_upgrade_writes(self):
        from script.todo.todo_upgrade import TodoUpgrade

        source = inspect.getsource(TodoUpgrade.execute_odoo_upgrade)
        self.assertIn('"6 - Migration finished"', source)
        self.assertEqual(ma.FINISHED_MARK, "# 6 - Migration finished")


class SummarizeCase(unittest.TestCase):
    def test_failed_on_a_hop(self):
        meta = ma.summarize(progression())
        self.assertEqual(meta["state"], ma.STATE_FAILED)
        self.assertEqual(meta["failed_hop"], [13, 14])
        self.assertEqual(meta["source_version"], "12.0")
        self.assertEqual(meta["target_version"], "14.0")
        self.assertIn("13 → 14", ma.state_label(meta))

    def test_finished_from_the_marker(self):
        meta = ma.summarize(progression(finished=True, done=(True, True)))
        self.assertEqual(meta["state"], ma.STATE_SUCCEEDED)
        self.assertIsNone(meta["failed_hop"])

    def test_failed_before_step_4_names_the_step(self):
        dct = {
            "config_database_name": DATABASE,
            "target_odoo_version": "14.0",
            "command_executed": ["# 1 - Restore"],
        }
        meta = ma.summarize(dct, finished=False, source_version="12.0")
        self.assertIsNone(meta["failed_hop"])
        self.assertEqual(meta["last_step"], "1 - Restore")
        self.assertEqual(meta["source_version"], "12.0")
        self.assertIn("1 - Restore", ma.state_label(meta))
        self.assertNotIn(ma.t("Failed"), ma.state_label(meta))

    def test_rewound(self):
        meta = ma.summarize(progression(), rewound=True)
        self.assertEqual(meta["state"], ma.STATE_REWOUND)
        self.assertEqual(meta["failed_hop"], [13, 14])
        self.assertIn(ma.t("Rewound at"), ma.state_label(meta))


class SourcesCase(Base):
    def test_tool_json_of_the_database_only(self):
        self.checkout(
            self.principal,
            progression(),
            tools=(
                f"website_header_demo_{DATABASE}_upgrade_14.json",
                f"website_header_demo_{DATABASE}.json",
                # Une autre base dont le nom finit par celui de la nôtre.
                f"website_header_demo_autre_{DATABASE}_upgrade_14.json",
                f"website_header_demo_{BASE}_2_neutralize.json",
                f"outil_inconnu_{DATABASE}.json",
                "batch.json",
            ),
        )
        noms = [n for _s, n in ma.attempt_sources(self.principal, DATABASE)]
        self.assertIn("progression.json", noms)
        self.assertIn("answers.jsonl", noms)
        self.assertIn("report_migration", noms)
        self.assertIn("step_log", noms)
        outils = sorted(n for n in noms if n.startswith("tools"))
        self.assertEqual(
            outils,
            [
                os.path.join("tools", f"website_header_demo_{DATABASE}.json"),
                os.path.join(
                    "tools",
                    f"website_header_demo_{DATABASE}_upgrade_14.json",
                ),
            ],
        )

    def vieillir(self, *chemins):
        """Recule l'heure de modification de chemins d'un jour."""
        passe = datetime.datetime.now() - datetime.timedelta(days=1)
        for chemin in chemins:
            os.utime(chemin, (passe.timestamp(), passe.timestamp()))

    def test_since_leaves_out_an_earlier_attempt(self):
        """Le rapport et les journaux d'étape d'un essai antérieur restent
        dans private/odoo/migration/<base>/ : seuls ceux écrits depuis le
        début de l'essai sont pris, fichier par fichier."""
        self.checkout(self.principal, progression())
        dossier = os.path.join(
            self.principal, ma.PATH_MIGRATION_PRIVATE, DATABASE
        )
        rapport = os.path.join(dossier, "report_migration")
        self.vieillir(
            os.path.join(rapport, "index.html"),
            os.path.join(rapport, "images", "p.png"),
            os.path.join(dossier, "step_log", "events.jsonl"),
        )
        ecrire(os.path.join(rapport, "source_snapshot.json"), "{}")
        ecrire(os.path.join(dossier, "step_log", "4_upgrade.log"))
        debut = datetime.datetime.now() - datetime.timedelta(minutes=5)
        noms = sorted(
            n
            for _s, n in ma.attempt_sources(
                self.principal, DATABASE, since=debut
            )
        )
        self.assertIn(
            os.path.join("report_migration", "source_snapshot.json"), noms
        )
        self.assertIn(os.path.join("step_log", "4_upgrade.log"), noms)
        self.assertNotIn(os.path.join("report_migration", "index.html"), noms)
        self.assertNotIn(os.path.join("step_log", "events.jsonl"), noms)
        self.assertNotIn("report_migration", noms)
        # Sans index.html copié, l'essai lie son dossier, pas un rapport.
        chemin = ma.archive_attempt(
            self.principal,
            progression(),
            ma.attempt_sources(self.principal, DATABASE, since=debut),
            started=debut,
        )
        meta = ma.read_attempt(chemin)
        self.assertIn("report_migration", meta["files"])
        self.assertFalse(meta["report_html"])
        index = lire(ma.index_path(self.principal))
        self.assertNotIn("report_migration/index.html", index)
        self.assertIn(f'href="{BASE}/{debut:%Y-%m-%d_%Hh%M}/"', index)

    def test_session_log_belongs_to_the_progression(self):
        journal = os.path.join(self.tmp, "mig_demo.log")
        ecrire(journal)
        maintenant = datetime.datetime.now()
        dct = {
            "date_create": str(maintenant - datetime.timedelta(hours=1)),
            "date_update": str(maintenant - datetime.timedelta(minutes=1)),
        }
        wt_a = os.path.join(self.tmp, "wt_a")
        wt_b = os.path.join(self.tmp, "wt_b")
        self.assertEqual(
            ma.log_of_progression([(journal, wt_a)], wt_a, dct), journal
        )
        self.assertEqual(
            ma.log_of_progression([(journal, None)], wt_a, dct), journal
        )
        # Lancé dans un autre checkout : pas le sien.
        self.assertIsNone(ma.log_of_progression([(journal, wt_b)], wt_a, dct))
        # Réécrit par une migration bien plus tardive de la même base.
        ancienne = {
            "date_create": str(maintenant - datetime.timedelta(days=3)),
            "date_update": str(maintenant - datetime.timedelta(days=2)),
        }
        self.assertIsNone(
            ma.log_of_progression([(journal, None)], wt_a, ancienne)
        )
        # Écrit avant que la progression n'existe.
        future = {"date_create": str(maintenant + datetime.timedelta(hours=1))}
        self.assertIsNone(
            ma.log_of_progression([(journal, None)], wt_a, future)
        )


class ArchiveCase(Base):
    def archive(self, dct, started, **kw):
        return ma.archive_attempt(
            self.principal,
            dct,
            ma.attempt_sources(self.principal, DATABASE),
            started=started,
            ended=started + datetime.timedelta(hours=2, minutes=5),
            **kw,
        )

    def test_layout_and_index(self):
        self.checkout(self.principal, progression())
        debut = datetime.datetime(2026, 1, 5, 9, 7)
        chemin = self.archive(progression(), debut)
        self.assertEqual(
            chemin,
            os.path.join(
                ma.reports_root(self.principal), BASE, "2026-01-05_09h07"
            ),
        )
        for nom in (
            "attempt.json",
            "progression.json",
            "answers.jsonl",
            os.path.join("report_migration", "images", "p.png"),
            os.path.join("step_log", "events.jsonl"),
        ):
            self.assertTrue(os.path.exists(os.path.join(chemin, nom)), nom)
        meta = ma.read_attempt(chemin)
        self.assertEqual(meta["duration_s"], 7500)
        self.assertEqual(meta["failed_hop"], [13, 14])
        index = lire(ma.index_path(self.principal))
        self.assertIn(
            f"{BASE}/2026-01-05_09h07/report_migration/index.html", index
        )
        self.assertIn("2 h 05 min", index)
        self.assertIn(f"1 {ma.t('database')}, 1 {ma.t('attempt')}", index)
        self.assertNotIn(self.tmp, index)
        self.assertNotIn('href="/', index)

    def test_never_overwrites_another_attempt(self):
        self.checkout(self.principal, progression())
        debut = datetime.datetime(2026, 1, 5, 9, 7)
        premier = self.archive(progression(), debut)
        second = self.archive(
            progression(finished=True, done=(True, True)),
            debut + datetime.timedelta(seconds=20),
        )
        self.assertNotEqual(premier, second)
        self.assertTrue(second.endswith("_2"))
        # Le second essai lie le premier dans l'index.
        index = lire(ma.index_path(self.principal))
        self.assertIn(f'href="{BASE}/2026-01-05_09h07/report_migration', index)
        self.assertEqual(index.count("<tr>"), 3)

    def test_same_id_replaces_its_own_folder(self):
        self.checkout(self.principal, progression())
        debut = datetime.datetime(2026, 1, 5, 9, 7)
        premier = self.archive(progression(), debut, attempt_id="x")
        second = self.archive(
            progression(finished=True, done=(True, True)),
            debut,
            attempt_id="x",
        )
        self.assertEqual(premier, second)
        self.assertEqual(ma.read_attempt(second)["state"], ma.STATE_SUCCEEDED)
        self.assertEqual(len(os.listdir(os.path.dirname(second))), 1)

    def test_failed_attempt_without_report(self):
        self.checkout(self.principal, progression(), report=False)
        chemin = self.archive(
            progression(), datetime.datetime(2026, 1, 5, 9, 7)
        )
        meta = ma.read_attempt(chemin)
        self.assertNotIn("report_migration", meta["files"])
        self.assertIn("progression.json", meta["files"])
        index = lire(ma.index_path(self.principal))
        self.assertIn(f'href="{BASE}/2026-01-05_09h07/"', index)
        # Le lien dit qu'il n'y a pas de rapport, pas seulement « Dossier ».
        self.assertIn(ma.t("Folder, no HTML report"), index)

    def test_a_failed_copy_leaves_no_partial_folder(self):
        self.checkout(self.principal, progression())
        with mock.patch.object(ma, "_write_index", side_effect=OSError(28)):
            with self.assertRaises(OSError):
                self.archive(progression(), datetime.datetime(2026, 1, 5, 9))
        dossier = os.path.join(ma.reports_root(self.principal), BASE)
        self.assertEqual(
            [n for n in os.listdir(dossier) if n.endswith(".partial")], []
        )

    def test_no_database_no_archive(self):
        self.assertIsNone(
            ma.archive_attempt(self.principal, {}, [], started=None)
        )

    def test_archive_session_from_a_working_checkout(self):
        travail = os.path.join(self.tmp, "wt")
        ecrire(
            os.path.join(travail, ".erplibre-worktree.json"),
            {"main": self.principal},
        )
        self.checkout(travail, progression())
        journal = os.path.join(self.tmp, "mig_demo.log")
        ecrire(journal, "sortie")
        chemin = ma.archive_session(
            travail,
            progression(),
            started=datetime.datetime(2026, 1, 5, 9, 7),
            finished=False,
            session_log=journal,
        )
        self.assertTrue(chemin.startswith(ma.reports_root(self.principal)))
        self.assertTrue(os.path.isfile(os.path.join(chemin, "migration.log")))


class ImportCase(Base):
    def test_import_is_a_copy_and_replayable(self):
        travail = os.path.join(self.tmp, "wt")
        # Une progression du jour : son rapport et le journal du lot sont
        # écrits pendant elle.
        maintenant = datetime.datetime.now()
        self.checkout(
            travail,
            progression(
                date_create=str(maintenant - datetime.timedelta(hours=1)),
                date_update=str(maintenant),
            ),
        )
        ancienne = os.path.join(
            travail,
            ma.PATH_MIGRATION_PRIVATE,
            DATABASE,
            "migration_log",
            f"{DATABASE}_2025.json",
        )
        ecrire(
            ancienne,
            progression(
                date_create="2025-12-01 08:00:00",
                date_update="2025-12-01 09:00:00",
            ),
        )
        ecrire(os.path.splitext(ancienne)[0] + ".answers.jsonl", "{}\n")
        journal = os.path.join(self.principal, ma.BATCH_DIR, f"mig_{BASE}.log")
        ecrire(journal, "sortie")
        avant = sorted(
            os.path.join(d, f) for d, _s, fs in os.walk(travail) for f in fs
        )

        lignes = []
        self.assertEqual(
            ma.run_import(
                self.principal, [travail], dry_run=True, log=lignes.append
            ),
            2,
        )
        self.assertFalse(os.path.exists(ma.reports_root(self.principal)))
        self.assertEqual(len(lignes), 2)

        self.assertEqual(
            ma.run_import(self.principal, [travail], log=lambda _l: None), 2
        )
        essais = list(ma.iter_attempts(self.principal))
        self.assertEqual(len(essais), 2)
        recent = max(essais, key=lambda m: m["started"])
        self.assertIn("migration.log", recent["files"])
        self.assertIn("report_migration", recent["files"])
        self.assertEqual(recent["origin"], "import")
        # Rejouer ne rapatrie rien de plus, et les originaux sont intacts.
        self.assertEqual(
            ma.run_import(self.principal, [travail], log=lambda _l: None), 0
        )
        apres = sorted(
            os.path.join(d, f) for d, _s, fs in os.walk(travail) for f in fs
        )
        self.assertEqual(avant, apres)


class ImportRunningCase(Base):
    def test_a_running_migration_is_left_to_archive_itself(self):
        import fcntl

        self.checkout(self.principal, progression())
        verrou = os.path.join(self.principal, migration_state.LOCK)
        with open(verrou, "a+") as fichier:
            fcntl.flock(fichier.fileno(), fcntl.LOCK_EX)
            lignes = []
            self.assertEqual(
                ma.run_import(self.principal, dry_run=True, log=lignes.append),
                0,
            )
        self.assertEqual(len(lignes), 1)
        self.assertIn(self.principal, lignes[0])


class WiringCase(unittest.TestCase):
    def test_every_string_is_translated(self):
        source = inspect.getsource(ma)
        cles = set(re.findall(r"\bt\(\s*\"([^\"]+)\"", source))
        cles |= set(re.findall(r"\bt\(\s*'([^']+)'", source))
        cles |= {libelle for _n, libelle in ma.FILE_LINKS}
        manquantes = sorted(
            c
            for c in cles
            if c not in TRANSLATIONS
            or not {"fr", "en"} <= set(TRANSLATIONS[c])
        )
        self.assertEqual(manquantes, [])

    def test_todo_upgrade_archives_only_a_session_that_ran(self):
        from script.todo.todo_upgrade import TodoUpgrade

        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        upgrade.lst_command_executed = []
        upgrade.dct_progression = {"config_database_name": DATABASE}
        upgrade.session_started = datetime.datetime(2026, 1, 5, 9, 7)
        upgrade.finished = False
        upgrade.source_odoo_version = "12.0"
        with mock.patch.object(ma, "archive_session") as archiver:
            self.assertIsNone(upgrade.archive_session())
            archiver.assert_not_called()
            upgrade.lst_command_executed = ["# 0 - Inspect zip"]
            archiver.return_value = "/x"
            with mock.patch("builtins.print"):
                self.assertEqual(upgrade.archive_session(), "/x")
            archiver.assert_called_once()
            self.assertEqual(
                archiver.call_args.kwargs["source_version"], "12.0"
            )
            archiver.side_effect = OSError("disque plein")
            with mock.patch("builtins.print"):
                self.assertIsNone(upgrade.archive_session())

    def test_todo_upgrade_archives_the_progression_before_a_rewind(self):
        from script.todo.todo_upgrade import TodoUpgrade

        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        upgrade.lst_command_executed = ["# 4 - Upgrade version"]
        upgrade.dct_progression = {"config_database_name": DATABASE}
        upgrade.progression_before_rewind = progression()
        upgrade.session_started = datetime.datetime(2026, 1, 5, 9, 7)
        upgrade.finished = False
        upgrade.source_odoo_version = "12.0"
        with mock.patch.object(ma, "archive_session") as archiver:
            with mock.patch("builtins.print"):
                upgrade.archive_session(rewound=True)
        self.assertEqual(archiver.call_args.args[1], progression())
        self.assertTrue(archiver.call_args.kwargs["rewound"])
        self.assertFalse(archiver.call_args.kwargs["finished"])

    def test_migration_end_archives_also_on_rewind(self):
        from script.todo import todo

        source = inspect.getsource(todo.TODO._update_odoo_migration)
        self.assertIn("upgrade.archive_session(rewound=rembobine)", source)
        self.assertIn("rembobine = True", source)

    def test_reports_menu_survives_a_write_error(self):
        from script.todo import todo

        menu = todo.TODO.__new__(todo.TODO)
        menu.fill_help_info = lambda choices: ""
        with mock.patch.object(
            ma, "write_index", side_effect=PermissionError(13, "refusé")
        ), mock.patch.object(ma, "main_root", return_value="/principal"):
            with mock.patch.object(
                todo.click, "prompt", side_effect=["1", "0"]
            ), mock.patch("builtins.print") as dire:
                self.assertFalse(menu._migration_reports())
        self.assertIn("refusé", repr(dire.call_args_list))

    def test_dashboard_key_opens_the_index(self):
        chemin = os.path.join(
            os.path.dirname(__file__),
            "..",
            "script",
            "todo",
            "migration_batch_tui.py",
        )
        source = lire(chemin)
        self.assertRegex(source, r'Binding\(\s*"i",\s*"open_reports_index"')
        self.assertIn("def action_open_reports_index", source)
        self.assertIn('"open_reports_index",', source)


if __name__ == "__main__":
    unittest.main()
