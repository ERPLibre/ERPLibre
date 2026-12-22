#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le lot de migrations : préparation, état du lot, lancement et suivi.

tmux, la création des checkouts de travail et l'interrogation du serveur
PostgreSQL sont remplacés : ces tests vérifient ce qui est demandé et ce
qui est écrit sur disque, sans session réelle ni base.
"""

import datetime
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

RACINE = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.append(RACINE)

from script.git import worktree_checkout as wt  # noqa: E402
from script.todo import migration_batch as mb  # noqa: E402
from script.todo import migration_state  # noqa: E402

VERSIONS = ["12.0", "13.0", "14.0", "15.0", "16.0", "17.0", "18.0", "19.0"]


def aucune(_lst):
    return []


class FauxTmux:
    """Sessions en mémoire : {nom: état}."""

    def __init__(self):
        self.sessions = {}
        self.started = []
        self.killed = []
        self.refused = set()

    def session_name(self, base):
        return f"mig_{base}"

    def exists(self, name):
        return name in self.sessions

    def state(self, name):
        return self.sessions[name]

    def start(self, name, cwd, argv, env=None, log_path=None):
        self.started.append((name, cwd, list(argv), env, log_path))
        if name in self.refused:
            return False
        self.sessions[name] = {"alive": True, "dead": False}
        return True

    def kill(self, name):
        self.killed.append(name)
        self.sessions.pop(name, None)


class Base(unittest.TestCase):
    def setUp(self):
        self.dossier = tempfile.TemporaryDirectory()
        self.addCleanup(self.dossier.cleanup)
        self.principal = os.path.join(self.dossier.name, "erplibre")
        os.makedirs(self.principal)
        self.reglages = {
            "location": "common",
            "root": os.path.join(self.dossier.name, "wt"),
            "reference": "main",
            "mirror": "/nulle/part",
        }
        self.tmux = FauxTmux()
        for cible, valeur in (
            ("tmux_session", self.tmux),
            ("worktree_checkout.prefs", lambda: self.reglages),
            ("worktree_checkout.list_worktrees", lambda *_a: []),
        ):
            patcher = mock.patch.object(*self._cible(cible), new=valeur)
            patcher.start()
            self.addCleanup(patcher.stop)

    @staticmethod
    def _cible(chemin):
        if chemin.startswith("worktree_checkout."):
            return wt, chemin.split(".", 1)[1]
        return mb, chemin

    def sauvegarde(self, nom, version="12.0", manifest=True):
        chemin = os.path.join(self.dossier.name, nom)
        with zipfile.ZipFile(chemin, "w") as archive:
            if manifest:
                archive.writestr(
                    "manifest.json", json.dumps({"version": version})
                )
            archive.writestr("dump.sql", "x" * 100)
        return chemin

    def ligne(self, nom, version="12.0", existing=aucune):
        return mb.make_row(
            self.sauvegarde(nom, version), versions=VERSIONS, existing=existing
        )


class TestMakeRow(Base):
    def test_a_backup_describes_its_row(self):
        with mock.patch.object(
            mb, "erplibre_default_version", return_value=18
        ):
            row = self.ligne("Client Prod.zip", "12.0")
        self.assertEqual(row["database"], "client_prod")
        self.assertEqual(row["source"], "12.0")
        self.assertEqual(row["targets"], VERSIONS[1:])
        self.assertFalse(row["auto"])
        self.assertIsNone(row["problem"])
        self.assertEqual(row["overwrite"], [])
        self.assertTrue(os.path.isabs(row["file"]))

    def test_the_default_target_is_capped_at_erplibre_default(self):
        with mock.patch.object(
            mb, "erplibre_default_version", return_value=18
        ), mock.patch(
            "script.todo.todo_upgrade.openupgrade_declared", return_value=True
        ):
            row = self.ligne("base.zip", "16.0")
        self.assertEqual(row["target"], "18.0")

    def test_existing_databases_are_reported_as_overwritten(self):
        demandes = []

        def existe(lst):
            demandes.append(list(lst))
            return [nom for nom in lst if nom == "base_upgrade_13"]

        row = mb.make_row(
            self.sauvegarde("base.zip", "12.0"),
            versions=["13.0"],
            existing=existe,
        )
        self.assertEqual(row["overwrite"], ["base_upgrade_13"])
        self.assertIn("base_neutralize", demandes[0])

    def test_a_zip_without_manifest_is_a_problem(self):
        chemin = os.path.join(self.dossier.name, "vide.zip")
        with zipfile.ZipFile(chemin, "w") as archive:
            archive.writestr("dump.sql", "")
        row = mb.make_row(chemin, versions=VERSIONS, existing=aucune)
        self.assertTrue(row["problem"])
        self.assertEqual(row["targets"], [])

    def test_a_missing_file_is_a_problem(self):
        row = mb.make_row(
            os.path.join(self.dossier.name, "absent.zip"),
            versions=VERSIONS,
            existing=aucune,
        )
        self.assertTrue(row["problem"])
        self.assertIsNone(row["source"])


class TestCheckRows(Base):
    def test_a_clean_batch_passes(self):
        lst = [self.ligne("a.zip"), self.ligne("b.zip")]
        self.assertEqual(mb.check_rows(lst), ([], []))

    def test_the_same_database_twice_blocks(self):
        lst = [self.ligne("a.zip"), self.ligne("b.zip")]
        lst[1]["database"] = "a"
        erreurs, _avert = mb.check_rows(lst)
        self.assertEqual(len(erreurs), 1)

    def test_bad_name_missing_target_and_active_session_block(self):
        row = self.ligne("a.zip")
        row["database"] = "A-b"
        self.assertTrue(mb.check_rows([row])[0])
        row = self.ligne("a.zip")
        row["target"] = "11.0"
        self.assertTrue(mb.check_rows([row])[0])
        row = self.ligne("a.zip")
        self.assertTrue(mb.check_rows([row], active=["a"])[0])
        self.assertTrue(mb.check_rows([])[0])

    def test_overwriting_only_warns(self):
        row = self.ligne("a.zip")
        row["overwrite"] = ["a"]
        erreurs, avert = mb.check_rows([row])
        self.assertEqual(erreurs, [])
        self.assertEqual(len(avert), 1)


class TestResources(Base):
    def test_estimate_warns_on_memory_disk_and_cores(self):
        lst = [self.ligne("a.zip"), self.ligne("b.zip")]
        res = {"mem_available": 1, "disk_free": 1, "cpus": 1}
        estime = mb.estimate(lst, res)
        self.assertEqual(estime["ram_needed"], 2 * mb.RAM_PER_MIGRATION)
        taille = sum(os.path.getsize(r["file"]) for r in lst)
        self.assertEqual(estime["disk_needed"], taille * mb.DISK_FACTOR)
        self.assertEqual(len(estime["warnings"]), 3)

    def test_estimate_is_quiet_when_it_fits(self):
        res = {"mem_available": 10**12, "disk_free": 10**12, "cpus": 64}
        self.assertEqual(
            mb.estimate([self.ligne("a.zip")], res)["warnings"], []
        )

    def test_resources_reads_the_machine(self):
        res = mb.resources(self.principal)
        self.assertGreaterEqual(res["cpus"], 1)
        self.assertIsNotNone(res["disk_free"])
        self.assertEqual(
            set(res),
            {"mem_available", "mem_total", "cpus", "load1", "disk_free"},
        )


class TestPlan(Base):
    def test_each_database_gets_its_working_checkout(self):
        lst = [self.ligne("a.zip"), self.ligne("b.zip")]
        items = mb.plan(lst, principal=self.principal)
        self.assertEqual([i["cwd"] for i in items], [None, None])
        self.assertEqual([i["worktree_name"] for i in items], ["a", "b"])
        self.assertEqual(items[0]["session"], "mig_a")

    def test_first_here_runs_the_first_in_the_main_checkout(self):
        lst = [self.ligne("a.zip"), self.ligne("b.zip")]
        items = mb.plan(lst, first_here=True, principal=self.principal)
        self.assertEqual(items[0]["cwd"], self.principal)
        self.assertIsNone(items[0]["worktree_name"])
        self.assertEqual(items[1]["worktree_name"], "b")

    def test_a_taken_name_gets_a_suffix(self):
        os.makedirs(os.path.join(self.reglages["root"], "a"))
        with mock.patch.object(
            wt, "list_worktrees", return_value=[{"name": "a_2"}]
        ):
            nom = mb.free_worktree_name("a", principal=self.principal)
        self.assertEqual(nom, "a_3")

    def test_the_worktree_name_fits_the_checkout_rule(self):
        nom = mb.worktree_base_name("_" + "x" * 80)
        wt.check_name(nom)
        wt.check_name(nom + "_99")

    def test_first_here_is_refused_with_a_progression(self):
        self.assertTrue(mb.first_here_allowed(self.principal))
        chemin = os.path.join(self.principal, migration_state.PROGRESSION)
        os.makedirs(os.path.dirname(chemin))
        with open(chemin, "w") as fichier:
            json.dump({"config_database_name": "x"}, fichier)
        self.assertFalse(mb.first_here_allowed(self.principal))


class TestBatchState(Base):
    def entree(self, session="mig_a", **champs):
        dct = {"session": session, "database": session[4:]}
        dct.update(champs)
        return dct

    def test_load_is_empty_without_file(self):
        self.assertEqual(mb.load(self.principal), [])

    def test_add_replaces_the_same_session(self):
        mb.add(self.entree(target="17.0"), self.principal)
        mb.add(self.entree("mig_b"), self.principal)
        mb.add(self.entree(target="18.0"), self.principal)
        lst = mb.load(self.principal)
        self.assertEqual([e["session"] for e in lst], ["mig_b", "mig_a"])
        self.assertEqual(lst[1]["target"], "18.0")
        self.assertTrue(
            os.path.isfile(os.path.join(self.principal, mb.BATCH_FILE))
        )

    def test_update_changes_one_entry(self):
        mb.add(self.entree(), self.principal)
        mb.update("mig_a", self.principal, worktree="/wt/a")
        self.assertEqual(mb.load(self.principal)[0]["worktree"], "/wt/a")
        self.assertIsNone(mb.update("mig_z", self.principal, worktree="x"))

    def test_forget_kills_the_session_and_its_files(self):
        auto = os.path.join(self.principal, "a.auto")
        open(auto, "w").close()
        mb.add(
            self.entree(auto_file=auto, prompt_file="/nulle/part"),
            self.principal,
        )
        self.tmux.sessions["mig_a"] = {"alive": False, "dead": True}
        self.assertIsNotNone(mb.forget("mig_a", self.principal))
        self.assertEqual(mb.load(self.principal), [])
        self.assertEqual(self.tmux.killed, ["mig_a"])
        self.assertFalse(os.path.exists(auto))
        self.assertIsNone(mb.forget("mig_a", self.principal))


class TestLaunch(Base):
    def lancer(self, auto=False, first_here=False):
        row = self.ligne("a.zip")
        row["target"] = "13.0"
        row["auto"] = auto
        return mb.launch_all([row], first_here, self.principal)[0]

    def test_launch_starts_the_session_in_the_main_checkout(self):
        entree = self.lancer(auto=True)
        nom, cwd, argv, env, log = self.tmux.started[0]
        self.assertEqual(nom, "mig_a")
        self.assertEqual(cwd, self.principal)
        self.assertEqual(argv[2], "run")
        self.assertIn("--auto", argv)
        self.assertEqual(argv[argv.index("--worktree-name") + 1], "a")
        self.assertEqual(env[mb.ENV_AUTO_FILE], entree["auto_file"])
        self.assertEqual(env[mb.ENV_PROMPT_FILE], entree["prompt_file"])
        self.assertEqual(log, entree["log"])
        with open(entree["auto_file"]) as fichier:
            self.assertEqual(fichier.read().strip(), "1")
        self.assertEqual(mb.load(self.principal), [entree])
        self.assertIsNone(entree["worktree"])

    def test_first_here_runs_without_a_checkout(self):
        entree = self.lancer(first_here=True)
        argv = self.tmux.started[0][2]
        self.assertIn("--here", argv)
        self.assertIn("--no-auto", argv)
        self.assertEqual(entree["worktree"], self.principal)

    def test_an_existing_session_is_refused(self):
        self.tmux.sessions["mig_a"] = {"alive": True, "dead": False}
        with self.assertRaises(mb.BatchError):
            self.lancer()
        self.assertEqual(self.tmux.started, [])

    def lignes(self, *noms):
        rows = []
        for nom in noms:
            row = self.ligne(f"{nom}.zip")
            row["target"] = "13.0"
            rows.append(row)
        return rows

    def test_a_running_session_refuses_the_whole_batch(self):
        """Toutes les sessions sont vérifiées avant le premier départ :
        rien ne part quand une seule tourne encore."""
        self.tmux.sessions["mig_b"] = {"alive": True, "dead": False}
        with self.assertRaises(mb.BatchError):
            mb.launch_all(self.lignes("a", "b"), False, self.principal)
        self.assertEqual(self.tmux.started, [])

    def test_a_finished_session_is_replaced(self):
        """Une session finie (panneau mort) du même nom est retirée du
        tableau et tuée, puis la nouvelle part."""
        self.lancer()
        self.tmux.sessions["mig_a"] = {
            "alive": False,
            "dead": True,
            "exit_status": 0,
        }
        nouvelle = self.lancer()
        self.assertEqual(self.tmux.killed, ["mig_a"])
        self.assertEqual(len(self.tmux.started), 2)
        self.assertEqual(mb.load(self.principal), [nouvelle])

    def test_a_refused_session_is_reported_and_forgotten(self):
        self.tmux.refused.add("mig_a")
        with self.assertRaises(mb.BatchError):
            self.lancer()
        self.assertEqual(mb.load(self.principal), [])


class TestStatus(Base):
    def entree(self, **champs):
        dct = {
            "session": "mig_a",
            "prompt_file": os.path.join(self.principal, "p.json"),
            "worktree": None,
        }
        dct.update(champs)
        return dct

    def test_each_state(self):
        entree = self.entree()
        self.assertEqual(mb.status(entree)["status"], mb.STATUS_GONE)
        self.tmux.sessions["mig_a"] = {"alive": True, "dead": False}
        self.assertEqual(mb.status(entree)["status"], mb.STATUS_RUNNING)
        with open(entree["prompt_file"], "w") as fichier:
            json.dump({"prompt": "Continuer ?", "default": "y"}, fichier)
        dct = mb.status(entree)
        self.assertEqual(dct["status"], mb.STATUS_WAITING)
        self.assertEqual(dct["prompt"]["default"], "y")
        self.tmux.sessions["mig_a"] = {
            "alive": False,
            "dead": True,
            "exit_status": 0,
        }
        self.assertEqual(mb.status(entree)["status"], mb.STATUS_DONE)
        self.tmux.sessions["mig_a"]["exit_status"] = 2
        dct = mb.status(entree)
        self.assertEqual(dct["status"], mb.STATUS_FAILED)
        self.assertEqual(dct["exit_status"], 2)

    def test_the_step_comes_from_the_checkout_progression(self):
        worktree = os.path.join(self.dossier.name, "wt_a")
        chemin = os.path.join(worktree, migration_state.PROGRESSION)
        os.makedirs(os.path.dirname(chemin))
        with open(chemin, "w") as fichier:
            json.dump({"lst_event": [{"step": "Etape"}]}, fichier)
        self.tmux.sessions["mig_a"] = {"alive": True, "dead": False}
        dct = mb.status(self.entree(worktree=worktree))
        self.assertEqual(dct["step"], "Etape")
        self.assertIsNone(mb.status(self.entree())["step"])


class TestTiming(Base):
    """Durée d'une migration : du `created` de l'entrée à maintenant tant
    qu'elle tourne, à la mort de son panneau ou à son journal ensuite."""

    def entree(self, **champs):
        dct = {
            "session": "mig_a",
            "created": "2030-05-06T07:08:09",
            "log": os.path.join(self.principal, "a.log"),
        }
        dct.update(champs)
        return dct

    def debut(self):
        return datetime.datetime(2030, 5, 6, 7, 8, 9).timestamp()

    def test_running_and_waiting_are_live(self):
        for etat in (mb.STATUS_RUNNING, mb.STATUS_WAITING):
            tps = mb.timing(
                self.entree(), {"status": etat}, now=self.debut() + 725
            )
            self.assertEqual(tps["seconds"], 725)
            self.assertTrue(tps["live"])

    def test_finished_stops_at_the_dead_pane(self):
        mort = mock.Mock(return_value=self.debut() + 4980)
        for etat in (mb.STATUS_DONE, mb.STATUS_FAILED):
            tps = mb.timing(
                self.entree(),
                {"status": etat},
                now=self.debut() + 99999,
                dead_time=mort,
            )
            self.assertEqual(tps["seconds"], 4980)
            self.assertFalse(tps["live"])
        mort.assert_called_with("mig_a")

    def test_without_dead_time_the_log_dates_the_end(self):
        entree = self.entree()
        open(entree["log"], "w").close()
        os.utime(entree["log"], (self.debut() + 60, self.debut() + 60))
        mort = mock.Mock(return_value=None)
        tps = mb.timing(entree, {"status": mb.STATUS_DONE}, dead_time=mort)
        self.assertEqual(tps["seconds"], 60)
        tps = mb.timing(entree, {"status": mb.STATUS_GONE}, dead_time=mort)
        self.assertEqual(tps["seconds"], 60)
        # Une session fermée n'a plus de panneau à interroger.
        self.assertEqual(mort.call_count, 1)

    def test_unknown_end_or_start(self):
        mort = mock.Mock(return_value=None)
        tps = mb.timing(
            self.entree(log=None), {"status": mb.STATUS_GONE}, dead_time=mort
        )
        self.assertIsNone(tps["end"])
        self.assertIsNone(tps["seconds"])
        for created in (None, "pas une date"):
            self.assertIsNone(
                mb.timing(
                    self.entree(created=created),
                    {"status": mb.STATUS_RUNNING},
                )
            )
        self.assertIsNone(
            mb.timing({"session": "x"}, {"status": mb.STATUS_RUNNING})
        )

    def test_never_negative(self):
        tps = mb.timing(
            self.entree(), {"status": mb.STATUS_RUNNING}, now=self.debut() - 5
        )
        self.assertEqual(tps["seconds"], 0)

    def test_human_duration(self):
        self.assertEqual(mb.human_duration(None), "")
        self.assertEqual(mb.human_duration(0), "0 s")
        self.assertEqual(mb.human_duration(45), "45 s")
        self.assertEqual(mb.human_duration(725), "12 min 05 s")
        self.assertEqual(mb.human_duration(4980), "1 h 23 min")
        self.assertEqual(mb.human_duration(30 * 3600 + 59), "30 h 00 min")

    def test_pane_dead_time_reads_tmux(self):
        reponses = {
            "1796275262\n": 1796275262,
            "0\n": None,
            "\n": None,
        }
        for sortie, attendu in reponses.items():
            resultat = subprocess.CompletedProcess([], 0, sortie, "")
            with mock.patch.object(
                mb.tmux_session, "_tmux", return_value=resultat, create=True
            ), mock.patch.object(
                mb.tmux_session,
                "_session_target",
                lambda n: "=" + n,
                create=True,
            ):
                self.assertEqual(mb.pane_dead_time("mig_a"), attendu)
        absent = subprocess.CompletedProcess([], 1, "", "no server")
        with mock.patch.object(
            mb.tmux_session, "_tmux", return_value=absent, create=True
        ), mock.patch.object(
            mb.tmux_session, "_session_target", lambda n: "=" + n, create=True
        ):
            self.assertIsNone(mb.pane_dead_time("mig_a"))


def outillage(chemin, contenu):
    """Un checkout factice dont todo_upgrade.py porte contenu."""
    os.makedirs(os.path.join(chemin, "script", "todo"), exist_ok=True)
    with open(
        os.path.join(chemin, "script", "todo", "todo_upgrade.py"), "w"
    ) as fh:
        fh.write(contenu)


class TestToolingDrift(Base):
    """Un checkout de travail part du dernier commit du principal."""

    def test_old_tooling_is_refused_before_it_asks_everything(self):
        dest = os.path.join(self.dossier.name, "wt", "ancien")
        execv = mock.Mock()
        with mock.patch.object(
            wt, "create", lambda *a, **k: outillage(dest, "x = 1\n") or dest
        ), mock.patch("sys.stdout"), mock.patch.object(
            mb, "tooling_drift", return_value=[]
        ):
            mb.add({"session": "mig_a", "worktree": None}, self.principal)
            ancien = os.getcwd()
            self.addCleanup(os.chdir, ancien)
            os.chdir(self.principal)
            code = mb.run(
                TestRun.argv(None, "--worktree-name", "ancien"), execv=execv
            )
        self.assertEqual(code, 3)
        execv.assert_not_called()

    def test_supports_presets(self):
        dest = os.path.join(self.dossier.name, "neuf")
        self.assertFalse(mb.supports_presets(dest))
        outillage(dest, "def parse_migration_args(argv):\n")
        # L'ancienne marque ne suffit plus : sans --production, la session
        # mourrait sur l'option inconnue.
        self.assertFalse(mb.supports_presets(dest))
        outillage(dest, 'parser.add_argument(dest="neutralize")\n')
        self.assertTrue(mb.supports_presets(dest))

    def test_drift_lists_the_repositories_with_local_work(self):
        trouves = [
            {"path": ".", "dirty": ["script/x.py"], "ahead": 0},
            {"path": "odoo77.0/x_addons", "dirty": [], "ahead": 2},
        ]
        with mock.patch.object(wt, "local_changes", return_value=trouves):
            self.assertEqual(mb.tooling_drift(self.principal), trouves)
        avertissement = mb.drift_warning(trouves)
        self.assertTrue(avertissement.startswith("2 "))
        self.assertIn("ERPLibre, odoo77.0/x_addons", avertissement)
        self.assertEqual(mb.drift_warning([]), "")


class TestCleanEntry(Base):
    """Nettoyer : la session, le checkout, les fichiers, l'entrée — jamais
    les bases ni le journal."""

    def entree(self, **champs):
        dossier = os.path.join(self.dossier.name, "lot")
        os.makedirs(dossier, exist_ok=True)
        entry = {
            "session": "mig_a",
            "worktree": os.path.join(self.dossier.name, "wt", "a"),
            "here": False,
            "auto_file": os.path.join(dossier, "a.auto"),
            "prompt_file": os.path.join(dossier, "a.prompt.json"),
            "log": os.path.join(dossier, "a.log"),
        }
        entry.update(champs)
        for cle in ("auto_file", "prompt_file", "log"):
            open(entry[cle], "w").close()
        if entry["worktree"]:
            os.makedirs(entry["worktree"], exist_ok=True)
        mb.add(entry, self.principal)
        return entry

    def test_removes_checkout_files_and_entry_keeps_log(self):
        entry = self.entree()
        self.tmux.sessions["mig_a"] = {"alive": False, "dead": True}
        with mock.patch.object(
            wt, "is_busy", return_value=False
        ), mock.patch.object(wt, "remove", return_value="X") as remove:
            self.assertEqual(mb.clean_entry(entry, self.principal), "X")
        remove.assert_called_once_with(entry["worktree"], self.principal)
        self.assertIn("mig_a", self.tmux.killed)
        self.assertFalse(os.path.exists(entry["auto_file"]))
        self.assertFalse(os.path.exists(entry["prompt_file"]))
        self.assertTrue(os.path.exists(entry["log"]))
        self.assertEqual(mb.load(self.principal), [])

    def test_waits_for_the_lock_of_a_stopped_migration(self):
        entry = self.entree()
        sleep = mock.Mock()
        with mock.patch.object(
            wt, "is_busy", side_effect=[True, True, False]
        ), mock.patch.object(wt, "remove", return_value="X"):
            mb.clean_entry(entry, self.principal, sleep=sleep)
        self.assertEqual(sleep.call_count, 2)

    def test_a_running_session_is_refused_and_nothing_removed(self):
        entry = self.entree()
        self.tmux.sessions["mig_a"] = {"alive": True, "dead": False}
        with mock.patch.object(wt, "remove") as remove:
            with self.assertRaises(mb.BatchError):
                mb.clean_entry(entry, self.principal)
        remove.assert_not_called()
        self.assertEqual(len(mb.load(self.principal)), 1)

    def test_a_refused_removal_keeps_the_entry(self):
        entry = self.entree()
        with mock.patch.object(
            wt, "is_busy", return_value=False
        ), mock.patch.object(wt, "remove", side_effect=wt.Refused("non")):
            with self.assertRaises(mb.BatchError):
                mb.clean_entry(entry, self.principal)
        self.assertEqual(len(mb.load(self.principal)), 1)

    def test_a_vanished_checkout_is_pruned(self):
        entry = self.entree()
        os.rmdir(entry["worktree"])
        with mock.patch.object(wt, "remove") as remove, mock.patch.object(
            wt, "prune", return_value=entry["worktree"]
        ) as prune:
            self.assertIsNone(mb.clean_entry(entry, self.principal))
        remove.assert_not_called()
        prune.assert_called_once_with(entry["worktree"], self.principal)
        self.assertEqual(mb.load(self.principal), [])

    def test_the_main_checkout_is_never_removed(self):
        entry = self.entree(here=True, worktree=self.principal)
        with mock.patch.object(wt, "remove") as remove:
            self.assertIsNone(mb.clean_entry(entry, self.principal))
        remove.assert_not_called()
        self.assertEqual(mb.load(self.principal), [])


class TestResume(Base):
    def entree(self, worktree):
        return {
            "session": "mig_a",
            "database": "a",
            "file": "/sauvegardes/a.zip",
            "target": "18.0",
            "auto": False,
            "here": False,
            "worktree_name": "a",
            "worktree": worktree,
            "auto_file": os.path.join(self.dossier.name, "a.auto"),
            "prompt_file": os.path.join(self.dossier.name, "a.prompt.json"),
            "log": os.path.join(self.dossier.name, "a.log"),
            "created": "2026-01-01T00:00:00",
        }

    def test_only_failed_or_closed_with_a_checkout(self):
        dest = self.dossier.name
        for etat, attendu in (
            (mb.STATUS_FAILED, True),
            (mb.STATUS_GONE, True),
            (mb.STATUS_DONE, False),
            (mb.STATUS_RUNNING, False),
            (mb.STATUS_WAITING, False),
        ):
            self.assertEqual(
                mb.resumable(self.entree(dest), {"status": etat}), attendu, etat
            )
        self.assertFalse(
            mb.resumable(self.entree(None), {"status": mb.STATUS_FAILED})
        )
        self.assertFalse(
            mb.resumable(
                self.entree(os.path.join(dest, "x_gone")),
                {"status": mb.STATUS_FAILED},
            )
        )

    def test_resume_restarts_the_session_in_its_checkout(self):
        entree = self.entree(self.dossier.name)
        with (
            mock.patch.object(mb, "status", return_value={"status": mb.STATUS_FAILED}),
            mock.patch.object(mb, "release_session") as libere,
            mock.patch.object(mb, "start_session", side_effect=lambda e, a, p: (e, a)) as demarre,
        ):
            neuve, argv = mb.resume(entree, self.principal, auto=True)
        libere.assert_called_once_with("mig_a", self.principal)
        demarre.assert_called_once()
        self.assertEqual(argv[-2:], ["--resume-in", self.dossier.name])
        self.assertIn("--auto", argv)
        self.assertTrue(neuve["auto"])
        self.assertNotEqual(neuve["created"], entree["created"])
        self.assertEqual(neuve["log"], entree["log"])

    def test_a_running_migration_is_not_resumed(self):
        with mock.patch.object(mb, "status", return_value={"status": mb.STATUS_RUNNING}):
            with self.assertRaises(mb.BatchError):
                mb.resume(self.entree(self.dossier.name), self.principal)


class TestRun(Base):
    def argv(self, *extra):
        return [
            "--session",
            "mig_a",
            "--file",
            "/sauvegardes/a.zip",
            "--database",
            "a",
            "--target",
            "18.0",
            "--auto-file",
            "/f/a.auto",
            "--prompt-file",
            "/f/a.prompt.json",
        ] + list(extra)

    def setUp(self):
        super().setUp()
        self.ancien = os.getcwd()
        self.addCleanup(os.chdir, self.ancien)
        os.chdir(self.principal)
        self.env = mock.patch.dict(os.environ, {})
        self.env.start()
        self.addCleanup(self.env.stop)
        sortie = mock.patch("sys.stdout")
        sortie.start()
        self.addCleanup(sortie.stop)
        mb.add({"session": "mig_a", "worktree": None}, self.principal)

    def test_run_creates_the_checkout_then_becomes_the_migration(self):
        dest = os.path.join(self.dossier.name, "wt", "a")
        appels = []

        def creer(nom, principal=None, reglages=None):
            appels.append((nom, principal))
            outillage(dest, mb.PRESET_MARK)
            return dest

        execv = mock.Mock()
        with mock.patch.object(wt, "create", creer):
            mb.run(self.argv("--worktree-name", "a"), execv=execv)
        self.assertEqual(appels, [("a", self.principal)])
        self.assertEqual(os.getcwd(), os.path.realpath(dest))
        commande = execv.call_args[0][1]
        self.assertEqual(commande[:2], ["./todo.sh", "migration"])
        # Le drapeau décide seul : aucun préréglage ne l'écraserait.
        self.assertNotIn("--no-auto", commande)
        self.assertNotIn("--auto", commande)
        self.assertEqual(commande[-2:], ["--ui", "cli"])
        self.assertEqual(os.environ[mb.ENV_AUTO_FILE], "/f/a.auto")
        self.assertEqual(os.environ[mb.ENV_PROMPT_FILE], "/f/a.prompt.json")
        self.assertEqual(mb.load(self.principal)[0]["worktree"], dest)

    def test_resume_in_reuses_the_checkout_and_answers_continue(self):
        dest = os.path.join(self.dossier.name, "wt", "a")
        os.makedirs(dest)
        execv = mock.Mock()
        with mock.patch.object(wt, "create") as creer:
            mb.run(self.argv("--resume-in", dest), execv=execv)
        creer.assert_not_called()
        self.assertEqual(os.getcwd(), os.path.realpath(dest))
        self.assertEqual(
            execv.call_args[0][1],
            ["./todo.sh", "migration", "--resume", "c", "--ui", "cli", "--neutralize"],
        )
        self.assertEqual(os.environ[mb.ENV_AUTO_FILE], "/f/a.auto")

    def test_without_option_the_session_neutralizes(self):
        # Le défaut d'une session est la neutralisation, jamais la
        # production.
        dest = os.path.join(self.dossier.name, "wt", "a")
        os.makedirs(dest)
        execv = mock.Mock()
        mb.run(self.argv("--resume-in", dest), execv=execv)
        self.assertIn("--neutralize", execv.call_args[0][1])
        self.assertNotIn("--production", execv.call_args[0][1])
        execv = mock.Mock()
        mb.run(self.argv("--production", "--resume-in", dest), execv=execv)
        self.assertIn("--production", execv.call_args[0][1])

    def test_resume_in_a_missing_checkout_refuses(self):
        execv = mock.Mock()
        code = mb.run(
            self.argv("--resume-in", os.path.join(self.dossier.name, "x_gone")),
            execv=execv,
        )
        self.assertEqual(code, 1)
        execv.assert_not_called()

    def test_a_taken_name_is_replaced_at_creation(self):
        os.makedirs(os.path.join(self.reglages["root"], "a"))
        noms = []

        def creer(nom, principal=None, reglages=None):
            noms.append(nom)
            os.makedirs(os.path.join(self.reglages["root"], nom))
            return os.path.join(self.reglages["root"], nom)

        with mock.patch.object(wt, "create", creer):
            mb.run(self.argv("--worktree-name", "a"), execv=mock.Mock())
        self.assertEqual(noms, ["a_2"])

    def test_here_skips_the_checkout(self):
        execv = mock.Mock()
        with mock.patch.object(wt, "create") as creer:
            mb.run(self.argv("--here", "--auto"), execv=execv)
        creer.assert_not_called()
        self.assertNotIn("--auto", execv.call_args[0][1])
        self.assertEqual(os.getcwd(), os.path.realpath(self.principal))

    def test_a_failed_creation_returns_a_code(self):
        execv = mock.Mock()
        with mock.patch.object(wt, "create", side_effect=wt.Refused("non")):
            self.assertEqual(mb.run(self.argv(), execv=execv), 1)
        with mock.patch.object(
            wt,
            "create",
            side_effect=subprocess.CalledProcessError(1, ["git"]),
        ):
            self.assertEqual(mb.run(self.argv(), execv=execv), 2)
        execv.assert_not_called()


if __name__ == "__main__":
    unittest.main()
