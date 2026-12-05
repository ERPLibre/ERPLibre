#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le docteur d'ERPLibre Home : son catalogue, ses sondes, sa sortie JSON
et la liste blanche de ses réparations au terminal.

Les sondes tournent sur des faits écrits à la main (ceux des tests
d'erplibre_home_status), une fonction `run` qui rend des sorties
enregistrées, un HOME et un /proc jetables, et un `which` qui ne trouve
que ce qu'on lui donne. Rien n'est lancé sur le poste.

Ce que ces tests gardent :

- chaque identifiant est unique, de la forme qu'accepte l'extension, et
  chaque problème que rend erplibre_home_status.diagnosis() est au
  catalogue ;
- chaque réparation nommée existe, avec un kind connu, et chaque titre
  et libellé a ses deux langues ;
- la sortie JSON garde sa forme : tout le catalogue, probe_ok vrai, faux
  ou None (non sondé, ou vu par le deck seul) ;
- les sondes du tracker, de l'interface D-Bus, des outils des plugins,
  du checkout du service et des JSON du deck ;
- la sonde des hooks git des clones du deck et de l'extension, sur des
  dépôts git jetables, et sa réparation, qui écrit core.hooksPath dans
  la configuration locale de chaque clone présent et nulle part ailleurs ;
- --repair-command et --run-repair n'acceptent qu'une réparation
  « terminal » du catalogue, et --run-repair ne lance rien sans « oui » ;
- le lot d'extensions suggérées est la commande même que lance TODO.
"""

import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_erplibre_home_status import deck, faits  # noqa: E402

from script.todo import erplibre_home_doctor as docteur  # noqa: E402
from script.todo import erplibre_home_service as service  # noqa: E402
from script.todo import erplibre_home_status as statut  # noqa: E402
from script.todo import gnome_suggested_extensions as suggested  # noqa: E402
from script.todo import todo_i18n  # noqa: E402

KINDS = {
    "dbus_install_extension",
    "gnome_extension_enable",
    "extension_hot_exit",
    "extension_reload",
    "systemctl_user",
    "terminal",
    "manual",
}
INFO_TRACKER_ACTIF = "({'uuid': <'x'>, 'state': <1.0>, 'error': <''>},)"
INFO_TRACKER_INACTIF = "({'uuid': <'x'>, 'state': <2.0>, 'error': <''>},)"
INFO_TRACKER_INITIALISE = "({'uuid': <'x'>, 'state': <6.0>, 'error': <''>},)"
INFO_TRACKER_ERREUR = "({'uuid': <'x'>, 'state': <3.0>, 'error': <'exemple cassé'>},)"
INFO_ABSENTE = "(@a{sv} {},)"
INTROSPECTION = (
    "node /org/gnome/Shell/Extensions/ERPLibreHome {\n"
    "  interface org.gnome.Shell.Extensions.ERPLibreHome {\n"
    "    methods:\n"
    "      TileWindow(in  i x,\n"
    "                 out b ok);\n"
    "      HotExit(out b success);\n"
    "  };\n"
    "  interface org.freedesktop.DBus.Introspectable {\n"
    "    methods:\n"
    "      Introspect(out s xml);\n"
    "  };\n"
    "};\n"
)
CONTRAT = (
    "3. **D-Bus.** Les méthodes :\n\n"
    "   | Method | In | Out |\n"
    "   |---|---|---|\n"
    "   | `TileWindow` | `iiiiii` | `b` |\n"
    "   | `HotExit` | | `b` |\n"
    "   | `ShowProbeLog` | `ss` | `b` |\n\n"
    "   The interface's other methods may change.\n\n"
    "   | `PasUneMethode` | | |\n"
)
# Les plugins du deck que lisent les sondes d'outils.
PLUGINS = ["bluetooth", "sound", "timers", "todo_terminals"]


def qui_trouve(*binaires):
    return lambda nom: "/usr/bin/" + nom if nom in binaires else None


class Base(unittest.TestCase):
    def setUp(self):
        todo_i18n._current_lang = "en"
        self.addCleanup(setattr, todo_i18n, "_current_lang", None)
        dossier = tempfile.TemporaryDirectory()
        self.addCleanup(dossier.cleanup)
        self.tmp = Path(dossier.name)
        self.home = self.tmp / "home"
        self.home.mkdir()
        self.proc = self.tmp / "proc"
        self.proc.mkdir()
        self.depot = self.tmp / "depot"
        (self.depot / "script/gnome-extension/erplibre_home").mkdir(parents=True)
        (self.depot / docteur.EXTENSION_CONTRACT).write_text(CONTRAT)
        self.sorties = {
            docteur.CMD_TRACKER_INFO: (0, INFO_TRACKER_ACTIF),
            docteur.CMD_INTROSPECT: (
                0,
                INTROSPECTION.replace(
                    "HotExit(", "ShowProbeLog(in s a, in s b);\n      HotExit("
                ),
            ),
        }

    def run_enregistre(self, argv):
        return self.sorties.get(tuple(argv), (1, ""))

    def diagnostiquer(self, which=None, **changes):
        changes.setdefault("plugin_ids", PLUGINS)
        return docteur.diagnose(
            self.run_enregistre,
            str(self.depot),
            environ={"HOME": str(self.home)},
            which=which or qui_trouve("ptyxis", "zenity", "wpctl", "bluetoothctl"),
            proc=str(self.proc),
            facts=faits(**changes),
        )

    def etats(self, rapport):
        return {p["id"]: p["probe_ok"] for p in rapport["problems"]}

    def ouverts(self, rapport):
        return [p["id"] for p in docteur.open_problems(rapport)]


class LeCatalogue(Base):
    def test_ids_are_unique_and_accepted_by_the_extension(self):
        ids = list(docteur.PROBLEM_IDS) + list(docteur.repair_ids())
        self.assertEqual(len(set(docteur.PROBLEM_IDS)), len(docteur.PROBLEM_IDS))
        for ident in ids:
            with self.subTest(ident=ident):
                self.assertRegex(ident, r"^[a-z][a-z0-9_.-]{0,63}$")

    def test_every_repair_exists_with_a_known_kind(self):
        reparations = docteur._repairs(qui_trouve("apt-get"))
        for p in docteur.problems():
            self.assertIn(p["severity"], (docteur.BROKEN, docteur.DEGRADED))
            self.assertTrue(p["repairs"], p["id"])
            for rid in p["repairs"]:
                with self.subTest(probleme=p["id"], reparation=rid):
                    self.assertIn(rid, reparations)
                    self.assertIn(reparations[rid]["kind"], KINDS)
        for rid, r in reparations.items():
            with self.subTest(reparation=rid):
                if r["kind"] == "terminal":
                    self.assertTrue(r["command"])
                if r["kind"] in (
                    "gnome_extension_enable",
                    "dbus_install_extension",
                ):
                    self.assertTrue(r["uuid"])
                if r["kind"] == "systemctl_user":
                    self.assertTrue(r["argv"])

    def test_every_status_problem_is_in_the_catalogue(self):
        """Chaque identifiant que diagnosis() peut rendre, provoqué
        cas par cas."""
        cas = [
            {"extension_linked": False},
            {"extension": {"state": None, "error": ""}},
            {"extension": {"state": 2.0, "error": ""}},
            {
                "extension": {"state": 2.0, "error": ""},
                "reload_copies": ["erplibre-home-reload-1@technolibre.ca"],
            },
            {"extension": {"state": 3.0, "error": "x"}},
            {"journal": {"read": False, "failed": [], "visible": False}},
            {"journal": {"read": True, "failed": ["x"], "visible": True}},
            {"venv": False},
            {"udev_rule": False},
            {"deck_program": False},
            {"unit_file": False},
            {
                "settings": {
                    "DECK_PROGRAM": "x",
                    "GAMES": "x",
                    "RESTART_AFTER_GAME": "x",
                    "DECK_PLUGINS_OFF": "x",
                    "DECK_SESSION_REFRESH_SEC": "x",
                }
            },
            {"decks": []},
            {"unit_active": "failed", "lock": ("1", "game")},
            {
                "unit_active": "failed",
                "lock": None,
                "unit_result": "start-limit-hit",
            },
            {"unit_active": "inactive", "lock": None},
            {"unit_enabled": "", "unit_active": ""},
            {"manager_config_home": "/ailleurs", "config_home": "/maison/.config"},
        ]
        vus = set()
        for changes in cas:
            for ident, _p, _f in statut.diagnosis(faits(**changes)):
                vus.add(ident)
        self.assertEqual(set(), vus - set(docteur.PROBLEM_IDS))
        self.assertGreaterEqual(len(vus), 20)

    def test_every_label_has_fr_and_en(self):
        source = Path(docteur.__file__).read_text(encoding="utf-8")
        cles = {
            "".join(re.findall(r'"([^"]*)"', m))
            for m in re.findall(r'(?<![\w.])t\(\s*((?:"[^"]*"\s*)+)\)', source)
        }
        self.assertGreater(len(cles), 50)
        for cle in sorted(cles):
            with self.subTest(cle=cle):
                entree = todo_i18n.TRANSLATIONS.get(cle)
                self.assertIsNotNone(entree, cle)
                self.assertTrue(entree.get("fr") and entree.get("en"))


class LaSortieJson(Base):
    def test_a_sound_workstation_has_everything_probed_and_ok(self):
        rapport = self.diagnostiquer(lock=None)
        json.loads(json.dumps(rapport))
        self.assertEqual(docteur.JSON_VERSION, rapport["version"])
        self.assertEqual(str(self.depot), rapport["root"])
        self.assertEqual(
            list(docteur.PROBLEM_IDS), [p["id"] for p in rapport["problems"]]
        )
        for p in rapport["problems"]:
            with self.subTest(probleme=p["id"]):
                self.assertEqual(
                    {
                        "id",
                        "group",
                        "severity",
                        "source",
                        "title",
                        "detail",
                        "probe_ok",
                        "repairs",
                    },
                    set(p),
                )
                for r in p["repairs"]:
                    self.assertTrue(
                        {"id", "kind", "label", "command", "sudo"} <= set(r)
                    )
        self.assertEqual([], self.ouverts(rapport))
        etats = self.etats(rapport)
        self.assertIsNone(etats["tracker_api_changed"])
        self.assertIsNone(etats["claude_hook_missing"])
        self.assertTrue(etats["no_terminal"])
        self.assertTrue(etats["extension_contract_old"])
        self.assertEqual([], docteur.report_lines(rapport))

    def test_what_is_not_reached_is_not_probed(self):
        """Sans le niveau Stream Deck, le service et les outils ne sont pas
        sondés : None, ni sain ni ouvert."""
        etats = self.etats(self.diagnostiquer(venv=False))
        self.assertFalse(etats["streamdeck_level_missing"])
        for ident in ("unit_stopped", "no_terminal", "settings_json_invalid"):
            self.assertIsNone(etats[ident], ident)

    def test_status_details_and_dynamic_commands(self):
        rapport = self.diagnostiquer(unit_active="failed", lock=("777", "controller"))
        (p,) = docteur.open_problems(rapport)
        self.assertEqual("deck_lock_held", p["id"])
        self.assertEqual("The deck is held by controller (PID 777)", p["detail"])
        self.assertEqual("close it, or: kill 777", p["repairs"][0]["command"])
        self.assertEqual(
            [
                "❌ The deck is held by controller (PID 777)",
                "   → close it, or: kill 777",
            ],
            docteur.report_lines(rapport),
        )

    def test_a_start_limit_is_named_with_its_reset(self):
        rapport = self.diagnostiquer(
            unit_active="failed", lock=None, unit_result="start-limit-hit"
        )
        (p,) = docteur.open_problems(rapport)
        self.assertEqual("unit_start_limit", p["id"])
        self.assertEqual(
            [
                ["reset-failed", statut.service.UNIT_NAME],
                ["start", statut.service.UNIT_NAME],
            ],
            p["repairs"][0]["argv"],
        )

    def test_a_long_command_shows_its_label(self):
        del self.sorties[docteur.CMD_TRACKER_INFO]
        self.sorties[docteur.CMD_TRACKER_INFO] = (0, INFO_ABSENTE)
        lignes = docteur.report_lines(self.diagnostiquer(lock=None))
        self.assertIn(
            "❌ The tracker extension is not installed (tracker@aliakseiz.github.com)",
            lignes,
        )
        self.assertIn("   → Install the suggested GNOME extensions", lignes)


class LeTracker(Base):
    def test_each_state_opens_its_problem(self):
        cas = (
            (INFO_ABSENTE, "tracker_absent"),
            (INFO_TRACKER_INACTIF, "tracker_disabled"),
            (INFO_TRACKER_INITIALISE, "tracker_disabled"),
            (INFO_TRACKER_ERREUR, "tracker_error"),
        )
        for sortie, attendu in cas:
            with self.subTest(sortie=sortie):
                self.sorties[docteur.CMD_TRACKER_INFO] = (0, sortie)
                self.assertEqual([attendu], self.ouverts(self.diagnostiquer(lock=None)))
        self.assertIn(
            "exemple cassé",
            docteur.open_problems(self.diagnostiquer(lock=None))[0]["detail"],
        )

    def test_absent_offers_gnome_dialog_then_the_whole_set(self):
        self.sorties[docteur.CMD_TRACKER_INFO] = (0, INFO_ABSENTE)
        tout = qui_trouve("apt-get", "ptyxis", "zenity", "wpctl", "bluetoothctl")
        (p,) = docteur.open_problems(self.diagnostiquer(lock=None, which=tout))
        installe, lot = p["repairs"]
        self.assertEqual(
            ("dbus_install_extension", suggested.TRACKER_UUID, False),
            (installe["kind"], installe["uuid"], installe["sudo"]),
        )
        self.assertIn("InstallRemoteExtension", installe["command"])
        self.assertEqual(("terminal", True), (lot["kind"], lot["sudo"]))

    def test_no_shell_answer_probes_nothing(self):
        self.sorties[docteur.CMD_TRACKER_INFO] = (1, "")
        etats = self.etats(self.diagnostiquer(lock=None))
        self.assertIsNone(etats["tracker_absent"])
        self.assertEqual([], self.ouverts(self.diagnostiquer(lock=None)))


class LInterfaceDBus(Base):
    def test_missing_interface_is_broken(self):
        self.sorties[docteur.CMD_INTROSPECT] = (1, "")
        rapport = self.diagnostiquer(lock=None)
        self.assertEqual(["extension_dbus_missing"], self.ouverts(rapport))
        self.assertIsNone(self.etats(rapport)["extension_contract_old"])

    def test_no_repair_calls_the_interface_it_misses(self):
        """Une extension sans interface, ou en erreur, ne se répare pas
        par HotReload : la méthode est sur l'interface absente."""
        catalogue = {p["id"]: p for p in docteur.problems()}
        for ident in ("extension_dbus_missing", "extension_error"):
            with self.subTest(ident=ident):
                self.assertNotIn("extension_reload", catalogue[ident]["repairs"])

    def test_the_hot_reload_copy_closes_without_dbus(self):
        """La copie se referme au terminal par la cible make, qui retombe
        sur gnome-extensions quand HotExit ne répond pas."""
        self.assertEqual(
            statut.HOT_EXIT, docteur.terminal_command("extension_hot_exit")
        )
        (copie,) = [
            p for p in docteur.problems() if p["id"] == "extension_hot_reload_copy"
        ]
        self.assertEqual(["extension_hot_exit"], copie["repairs"])

    def test_a_method_of_the_contract_missing_means_an_old_extension(self):
        self.sorties[docteur.CMD_INTROSPECT] = (0, INTROSPECTION)
        (p,) = docteur.open_problems(self.diagnostiquer(lock=None))
        self.assertEqual("extension_contract_old", p["id"])
        self.assertIn("ShowProbeLog", p["detail"])

    def test_the_contract_table_ends_with_its_section(self):
        self.assertEqual(
            ["TileWindow", "HotExit", "ShowProbeLog"],
            docteur.contract_methods(CONTRAT),
        )
        self.assertEqual(
            {"TileWindow", "HotExit"},
            docteur.introspected_methods(INTROSPECTION),
        )

    def test_not_probed_while_the_extension_is_not_loaded(self):
        etats = self.etats(self.diagnostiquer(extension={"state": None, "error": ""}))
        self.assertIsNone(etats["extension_dbus_missing"])


class LesOutilsDesPlugins(Base):
    def test_a_missing_tool_of_an_active_plugin(self):
        rapport = self.diagnostiquer(lock=None, which=qui_trouve("apt-get"))
        self.assertEqual(
            [
                "no_terminal",
                "zenity_missing",
                "wpctl_missing",
                "bluetoothctl_missing",
            ],
            self.ouverts(rapport),
        )
        zenity = [p for p in rapport["problems"] if p["id"] == "zenity_missing"]
        self.assertEqual(
            "sudo apt-get install zenity", zenity[0]["repairs"][0]["command"]
        )

    def test_a_plugin_turned_off_is_not_probed(self):
        f = faits(lock=None, plugin_ids=PLUGINS)
        f["settings"] = dict(f["settings"], DECK_PLUGINS_OFF="sound")
        rapport = docteur.diagnose(
            self.run_enregistre,
            str(self.depot),
            environ={"HOME": str(self.home)},
            which=qui_trouve(),
            facts=f,
        )
        self.assertIsNone(self.etats(rapport)["wpctl_missing"])

    def test_without_package_manager_the_repair_is_manual(self):
        r = docteur._repairs(qui_trouve())["install_zenity"]
        self.assertEqual("manual", r["kind"])
        self.assertIsNone(docteur.terminal_command("install_zenity", qui_trouve()))


class LeServiceEtLesFichiers(Base):
    def cmdline(self, pid, *argv):
        (self.proc / pid).mkdir()
        (self.proc / pid / "cmdline").write_bytes(
            b"\0".join(a.encode() for a in argv) + b"\0"
        )
        self.sorties[statut.cmd_unit_property("MainPID")] = (0, pid + "\n")

    def test_a_service_from_another_checkout(self):
        autre = "/srv/essai/autre_depot"
        self.cmdline(
            "4321",
            autre + "/.venv.streamdeck/bin/python",
            autre + "/script/stream_deck/deck/erplibre_streamdeck",
        )
        (p,) = docteur.open_problems(self.diagnostiquer(lock=None))
        self.assertEqual("service_other_checkout", p["id"])
        self.assertIn(autre, p["detail"])
        self.assertEqual("unit_restart", p["repairs"][0]["id"])

    def test_the_same_checkout_is_fine(self):
        self.cmdline(
            "4321", str(self.depot) + "/.venv.streamdeck/bin/python", "-m", "x"
        )
        self.assertTrue(
            self.etats(self.diagnostiquer(lock=None))["service_other_checkout"]
        )

    def test_an_unknown_program_is_not_probed(self):
        self.cmdline("4321", "/usr/bin/autre-programme")
        self.assertIsNone(
            self.etats(self.diagnostiquer(lock=None))["service_other_checkout"]
        )

    def test_an_invalid_deck_json_is_named_with_its_move_aside(self):
        dossier = self.home / ".config/erplibre-home"
        dossier.mkdir(parents=True)
        (dossier / "settings.json").write_text("{}")
        (dossier / "keymap.json").write_text("{pas du json")
        (p,) = docteur.open_problems(self.diagnostiquer(lock=None))
        self.assertEqual("settings_json_invalid", p["id"])
        self.assertIn("keymap.json", p["detail"])
        self.assertNotIn("settings.json", p["detail"])
        self.assertIn("keymap.json.bak", p["repairs"][0]["command"])

    def test_valid_json_that_is_not_an_object_is_invalid(self):
        """Le deck lit chaque fichier comme un dictionnaire : une liste,
        du JSON pourtant valide, l'empêche de démarrer."""
        dossier = self.home / ".config/erplibre-home"
        dossier.mkdir(parents=True)
        (dossier / "settings.json").write_text("[]")
        (dossier / "layouts.json").write_text('{"slots": {}}')
        (p,) = docteur.open_problems(self.diagnostiquer(lock=None))
        self.assertEqual("settings_json_invalid", p["id"])
        self.assertIn("settings.json", p["detail"])
        self.assertNotIn("layouts.json", p["detail"])


class LesHooksDesClones(Base):
    """Des dépôts git jetables aux chemins des clones, sous une
    configuration globale vide : ni les vrais clones ni la configuration
    du poste ne sont lus ou écrits."""

    DECK = "script/stream_deck/deck"
    EXTENSION = "script/gnome-extension/erplibre_home"

    def setUp(self):
        super().setUp()
        self.globale = self.tmp / "gitconfig"
        self.globale.write_text("")
        env = mock.patch.dict(
            os.environ,
            {
                "GIT_CONFIG_GLOBAL": str(self.globale),
                "GIT_CONFIG_NOSYSTEM": "1",
                "HOME": str(self.home),
            },
        )
        env.start()
        self.addCleanup(env.stop)
        (self.depot / "script/git/hooks").mkdir(parents=True)

    def git(self, *argv):
        return subprocess.run(
            ["git", *argv], capture_output=True, text=True, check=False
        )

    def clone(self, relatif, hooks_path=None):
        chemin = self.depot / relatif
        chemin.mkdir(parents=True, exist_ok=True)
        self.git("init", "-q", str(chemin))
        if hooks_path is not None:
            self.git("-C", str(chemin), "config", "core.hooksPath", hooks_path)
        return chemin

    def sonde(self):
        return docteur.probe_git_hooks(service.run_command, str(self.depot))

    def test_no_clone_is_not_probed(self):
        self.assertIsNone(self.sonde())
        self.assertIsNone(self.etats(self.diagnostiquer(lock=None))["git_hooks_unset"])

    def test_a_clone_without_hooks_path_is_named(self):
        self.clone(self.DECK)
        en_defaut, detail = self.sonde()
        self.assertTrue(en_defaut)
        self.assertEqual(self.DECK, detail)

    def test_hooks_path_absolute_or_relative_to_the_clone_is_fine(self):
        self.clone(self.DECK, str(self.depot / "script/git/hooks"))
        self.clone(self.EXTENSION, "../../../script/git/hooks")
        self.assertEqual((False, ""), self.sonde())

    def test_a_relative_path_is_read_from_the_clone_not_the_checkout(self):
        self.clone(self.DECK, str(self.depot / "script/git/hooks"))
        self.clone(self.EXTENSION, "script/git/hooks")
        en_defaut, detail = self.sonde()
        self.assertTrue(en_defaut)
        self.assertEqual("%s → script/git/hooks" % self.EXTENSION, detail)

    def test_the_problem_opens_with_its_terminal_repair(self):
        self.clone(self.EXTENSION)
        rapport = docteur.diagnose(
            service.run_command,
            str(self.depot),
            environ={"HOME": str(self.home)},
            which=qui_trouve("ptyxis", "zenity", "wpctl", "bluetoothctl"),
            proc=str(self.proc),
            facts=faits(plugin_ids=PLUGINS, extension_linked=False),
        )
        (p,) = [q for q in docteur.open_problems(rapport) if q["group"] == "hooks"]
        self.assertEqual("git_hooks_unset", p["id"])
        self.assertIn(self.EXTENSION, p["detail"])
        self.assertEqual(["git_hooks_path"], [r["id"] for r in p["repairs"]])
        self.assertEqual("terminal", p["repairs"][0]["kind"])
        self.assertFalse(p["repairs"][0]["sudo"])

    def test_git_unavailable_is_not_probed(self):
        self.clone(self.DECK)
        self.assertIsNone(
            docteur.probe_git_hooks(lambda argv: (None, ""), str(self.depot))
        )

    def test_the_repair_writes_each_present_clone_locally_only(self):
        deck_ = self.clone(self.DECK, "ailleurs")
        commande = docteur.terminal_command("git_hooks_path")
        fini = subprocess.run(
            ["bash", "-c", commande], cwd=str(self.depot), capture_output=True
        )
        self.assertEqual(0, fini.returncode, fini.stderr)
        locale = self.git("-C", str(deck_), "config", "--local", "core.hooksPath")
        self.assertEqual(docteur.HOOKS_DIR, locale.stdout.strip())
        self.assertFalse((self.depot / self.EXTENSION / ".git").exists())
        self.assertEqual("", self.globale.read_text())
        self.assertTrue(
            docteur.hooks_path_ok(str(deck_), locale.stdout.strip(), docteur.RACINE)
        )


class LaListeBlanche(Base):
    def test_only_terminal_repairs_have_a_command(self):
        for rid in ("unit_start", "tracker_install", "nope", "relogin"):
            with self.subTest(rid=rid):
                self.assertIsNone(docteur.terminal_command(rid))
        self.assertEqual(
            statut.STREAMDECK_INSTALL,
            docteur.terminal_command("streamdeck_install"),
        )

    def test_the_suggested_set_is_the_command_todo_runs(self):
        which = qui_trouve("dnf")
        self.assertEqual(
            "sudo -v && { %s}" % suggested.remote_cmd(todo_i18n.t),
            docteur.terminal_command("suggested_extensions", which),
        )
        self.assertFalse(
            docteur.terminal_command("suggested_extensions", qui_trouve()).startswith(
                "sudo"
            )
        )

    def test_cli_repair_command(self):
        sortie, erreur = io.StringIO(), io.StringIO()
        with (
            contextlib.redirect_stdout(sortie),
            contextlib.redirect_stderr(erreur),
        ):
            self.assertEqual(0, docteur.main(["--repair-command", "translator_doctor"]))
            self.assertEqual(2, docteur.main(["--repair-command", "unit_start"]))
        self.assertEqual("make streamdeck_translator_doctor\n", sortie.getvalue())
        self.assertIn("unit_start", erreur.getvalue())

    def test_run_repair_asks_before_running(self):
        with mock.patch.object(docteur.subprocess, "run") as lance:
            with contextlib.redirect_stdout(io.StringIO()):
                code = docteur.run_repair(
                    "translator_doctor", root="/depot", ask=lambda q: ""
                )
            self.assertEqual(1, code)
            lance.assert_not_called()
            lance.return_value.returncode = 0
            with contextlib.redirect_stdout(io.StringIO()):
                code = docteur.run_repair(
                    "translator_doctor", root="/depot", ask=lambda q: "y"
                )
        self.assertEqual(0, code)
        lance.assert_called_once_with(
            ["bash", "-c", "make streamdeck_translator_doctor"], cwd="/depot"
        )

    def test_run_repair_refuses_what_is_not_a_terminal_repair(self):
        with mock.patch.object(docteur.subprocess, "run") as lance:
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(2, docteur.run_repair("unit_start", ask=lambda q: "y"))
        lance.assert_not_called()


class LeDeckAuRepos(Base):
    def test_a_deck_in_a_vm_stays_quiet(self):
        rapport = self.diagnostiquer(
            unit_active="inactive",
            lock=None,
            decks=[deck(vm="vm-essai", driver="usbfs")],
        )
        self.assertEqual([], self.ouverts(rapport))


if __name__ == "__main__":
    unittest.main()
