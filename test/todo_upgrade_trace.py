#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La trace de la migration de base : une aide des tests.

Le lanceur unitaire ne collecte que `test/test_*.py` : sans ce préfixe, ce
module n'est qu'importé par `test_upgrade_run_trace.py`.

`run(nom)` joue `execute_odoo_upgrade` sur le scénario `nom` de SCENARIOS,
dans un répertoire jetable qui tient lieu de checkout : une sauvegarde
d'Odoo 16 inventée, la base DB, les modules MODULES. Il rend la trace, la
liste de ce que la migration a fait, dans l'ordre :

- `step` et `mark` : chaque `print_step` et `add_comment_progression` ;
- `call` : chaque appel d'un double — `todo_upgrade_execute`,
  `run_captured`, `run_tool`, `run_on_terminal`, `switch_odoo`,
  `install_OCA_*`, `snapshot_cow_views`, `diff_cow_views`,
  `check_addons_exist`, `get_rename_module`, `copy_to_image_db`, le TODO
  doublé (`todo`), l'audit des pièces jointes (`audit`) —, ses arguments,
  et `status` ou `raise` quand le scénario fait échouer la commande ;
- `port` : chaque question du port (genre, texte sans ses entrées,
  défaut, options, `timeout_s`, `back`), puis `answer` ; `notice` ;
- `ask` : chaque invite d'`auto_ask.ask` (celles de `self.ask`), son
  défaut, puis `answer` ; « <deadline> » quand le mode automatique
  prend le défaut ;
- `write` : à chaque `write_config`, les clés de la progression qui ont
  changé depuis l'écriture précédente, `drop` celles qui ont disparu ;
  `command_executed` n'y figure pas, ses marques sont les `mark` ;
- `log` : ce que la migration écrit par son `_logger` ;
- `out` : chaque ligne qu'elle imprime sur la sortie standard, fin de
  ligne comprise ;
- `return`, ou `raise` et le nom de l'exception, à la fin de chaque
  lancement ; `run` sépare deux lancements d'un même scénario.

Chaque question reçoit la réponse de la première paire (aiguille,
réponse) de `replies` qui reste à servir quand l'aiguille est dans son
texte, sinon Entrée ; une paire qui n'a servi à rien fait échouer le
scénario. En mode automatique, une invite d'`auto_ask.ask` rend son
défaut, comme l'échéance.

Rien ne s'échappe : `subprocess`, `os.system`, le navigateur de fichiers
et l'écran Textual de la reprise lèvent Escape, une BaseException
qu'aucun `except Exception` du code ne rattrape. Un scénario qui pose
plus de MAX_QUESTIONS questions lève AssertionError.

Reproductible : `datetime` de `todo_upgrade` est figé à NOW, `uuid4` rend
un compteur, le chemin du répertoire jetable devient « <CHECKOUT> »
dans chaque chaîne, `at` d'un événement de `lst_event` devient « <AT> »,
`date_create` et `date_update` deviennent « <DATE> ». La langue est
l'anglais (`use_lang`), l'environnement du mode automatique est rendu tel
qu'il était.

    python test/todo_upgrade_trace.py            # la trace, sur la sortie
    python test/todo_upgrade_trace.py --write    # réécrit GOLDEN

GOLDEN est ce que `test_upgrade_run_trace.py` compare au code courant.
Il épingle les sorties par `return`, pas les arrêts par MigrationStop :
`test_upgrade_run_trace.py` joue ceux des pauses et du choix de la
désinstallation sur ce harnais, et vérifie que rien ne s'écrit après
eux ; ceux du chemin de la sauvegarde, du nom de la base, de la
neutralisation et des modules manquants sont testés à l'unité dans
`test_todo_upgrade_steps.py`, ceux de la version cible dans
`test_target_version_default.py`, ceux du menu d'erreur dans
`test_error_retry_loop.py`.
"""

import copy
import datetime
import io
import itertools
import json
import os
import subprocess
import sys
import tempfile
import types
import zipfile
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parent.parent
GOLDEN = Path(__file__).resolve().parent / "todo_upgrade_trace_golden.json"
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

DB = "forged_pause_db"
MODULE = "forged_choice_module"
MODULES = (MODULE, f"{MODULE}_web")
BACKUP = f"{DB}.zip"
NOW = datetime.datetime(2001, 2, 3, 4, 5, 6)
CHECKOUT = "<CHECKOUT>"
MAX_QUESTIONS = 200
ALL_VERSIONS = (16, 17, 18)
# La liste de désinstallation et le correctif SQL du palier 16 → 17.
MIGRATION = "script/odoo/migration"
UNINSTALL_16_TO_17 = (
    f"{MIGRATION}/uninstall_module_list_odoo160_to_odoo170.txt"
)
FIX_16_TO_17 = f"{MIGRATION}/fix_migration_odoo160_to_odoo170.sql"

# Les premières réponses d'une migration neuve, au terminal : sans mode
# automatique, questions ligne à ligne, la sauvegarde du répertoire.
FRESH = (
    ("Auto-run", ""),
    ("Interface", "2"),
    ("Give the path of the file", BACKUP),
)
# Une reprise : sans mode automatique, questions ligne à ligne.
RESUMED = (("Auto-run", ""), ("Interface", "2"))
# Ce que la migration complète rencontre : des copies COW annoncées à
# l'étape 2, un module de la liste de désinstallation sans code, un
# doublon au palier 18.
RICH = {
    "status": (("check_cow_views.py", 1),),
    "files": {
        UNINSTALL_16_TO_17: f"{MODULE}_gone  # forged reason\n",
    },
    "missing": {16: (f"{MODULE}_gone",)},
    "duplicate": {18: (MODULE,)},
}
# Une progression arrêtée au palier d'index 1 (Odoo 18), ses étapes A à
# E faites : la liste des modules, le clone, la désinstallation,
# l'installation et la bascule du checkout.
SAVED_AT_BUMP_1 = {
    "migration_file": BACKUP,
    "target_odoo_version": "18.0",
    "config_database_name": f"{DB}_neutralize",
    "state_0_install_odoo": True,
    "state_0_search_missing_module": True,
    "state_1_neutralize_database": True,
    "state_1_restore_database": True,
    "state_1_theme_uninstalled": True,
    "config_state_1_uninstall_module": None,
    "config_state_1_install_module": None,
    "state_2_update_all": True,
    "state_3_install_clean_database": True,
    "state_3_clean_database": True,
    "state_4_reach_open_upgrade": True,
    "state_4_clone_odoo_lst": [True, True],
    "state_4_uninstall_module": [False, False],
    "state_4_install_module": [False, False],
    "state_4_switch_odoo_lst": [True, True],
    "state_4_search_missing_module": [True, False],
    "state_4_module_migrate_odoo_lst": [True, False],
    "state_4_fix_migration_odoo_lst": [[], []],
    "state_4_upgrade_odoo_lst": [f"forged OpenUpgrade run {DB}", []],
    "config_state_4_uninstall_module": [False, False],
    "config_state_4_install_module": [False, False],
    "config_state_4_module_to_migrate_code": [[], []],
    "config_migrate_repo": False,
}

# Chaque scénario : `replies` (aiguille, réponse) ; `progression`, celle
# de l'objet au départ ; `saved`, le fichier de progression au départ ;
# `installed`, les versions d'Odoo installées ; `missing` et `duplicate`,
# {version du checkout: modules} pour `check_addons_exist` ; `status`,
# (aiguille, code ou exception) pour les commandes ; `files`, {chemin:
# texte} créés dans le checkout ; `copy`, ce que rend `copy_to_image_db` ;
# `remote`, ce que rend le téléchargement ; `runs`, le nombre de
# lancements.
SCENARIOS = {
    "01_full_run_enter": {
        "replies": (("Auto-run", ""), ("Give the path", BACKUP)),
        **RICH,
    },
    "02_full_run_auto": {
        "replies": (("Auto-run", "y"),),
        "progression": {"migration_file": BACKUP},
        **RICH,
    },
    "03_resume_at_bump_1": {
        "replies": (*RESUMED, ("Your choice", "")),
        "saved": SAVED_AT_BUMP_1,
    },
    "04_exit_interface_cancelled": {
        "replies": (("Auto-run", ""), ("Interface", "0")),
    },
    "05_exit_resume_abandoned": {
        "replies": (*RESUMED, ("Your choice", "0")),
        "saved": SAVED_AT_BUMP_1,
    },
    "06_exit_download_failed": {
        "replies": (*FRESH[:2], ("Give the path", "remote")),
        "remote": (1, None, "test"),
    },
    "07_exit_odoo_install_refused": {
        "replies": FRESH,
        "installed": (16, 18),
    },
    "08_exit_odoo_install_failed": {
        "replies": (*FRESH, ("install 'odoo17.0'", "y")),
        "installed": (16, 18),
    },
    "09_exit_missing_module_at_start": {
        "replies": FRESH,
        "missing": {16: (MODULE,)},
    },
    "10_exit_image_not_copied": {"replies": FRESH, "copy": False},
    "11_exit_clone_failed": {
        "replies": FRESH,
        "status": (("db duplicate", 1),),
    },
    "12_exit_migration_fix_failed": {
        "replies": FRESH,
        "files": {
            FIX_16_TO_17: "SELECT 1;\n",
        },
        "status": (("ON_ERROR_STOP", 1),),
    },
    # Au palier d'index 0, le clone, la désinstallation, l'installation et
    # le correctif SQL ont agi avant qu'OpenUpgrade échoue : leurs quatre
    # drapeaux sont debout, et leur remise se lit dans l'écriture d'échec.
    "13_exit_openupgrade_failed": {
        "replies": FRESH,
        "progression": {
            "config_state_4_install_module": [[f"{MODULE}_extra"], False],
        },
        "files": {
            UNINSTALL_16_TO_17: f"{MODULE}_web  # forged reason\n",
            FIX_16_TO_17: "SELECT 1;\n",
        },
        "status": (("openupgrade_scripts", 1),),
    },
    "14_missing_at_bump_enter": {
        "replies": FRESH,
        "missing": {17: MODULES},
    },
    "15_missing_at_bump_migrate_their_code": {
        "replies": (*FRESH, ("What to do with the missing modules", "3")),
        "missing": {17: MODULES},
    },
    "16_missing_at_bump_one_and_extra": {
        "replies": (
            *FRESH,
            ("What to do with the missing modules", "2"),
            ("Which missing modules", "2"),
            ("Add other module names", "y"),
            ("Module names", f"{MODULE}_extra, {MODULE}_other"),
            ("Delete these modules", "y"),
        ),
        "missing": {17: MODULES},
    },
    # Entouré d'espaces, « n » garde le nom de la base sans la neutraliser.
    "17_neutralization_skipped": {
        "replies": (*FRESH, ("Neutralize the database", " n ")),
    },
    # « x » n'est pas une réponse de la pause : dite invalide, elle revient.
    "18_pause_before_openupgrade_asks_again_on_x": {
        "replies": (*FRESH, ("OpenUpgrade runs once", "x")),
    },
    "19_restore_interrupted_then_relaunched": {
        "replies": (*FRESH, *RESUMED, ("Your choice", "")),
        "status": (("db_restore.py --database", KeyboardInterrupt),),
        "runs": 2,
    },
}


class Escape(BaseException):
    """Ce qui sortirait du répertoire jetable : un processus, une fenêtre."""


class Frozen(datetime.datetime):
    """`datetime.datetime` dont `now` rend toujours NOW."""

    @classmethod
    def now(cls, tz=None):
        return NOW


class Script:
    """Les réponses d'un scénario, et la trace où chaque question se note."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.trace = []
        self.asked = 0

    def answer(self, event, text):
        """La réponse à la question `event` de texte `text`, notée dans
        `event` : la première paire qui reste dont l'aiguille est dans
        `text`, sinon Entrée. Une réponse qui est une exception, EOFError()
        pour Ctrl+D, est levée."""
        self.asked += 1
        if self.asked > MAX_QUESTIONS:
            raise AssertionError("the questions keep coming")
        found = [i for i, pair in enumerate(self.replies) if pair[0] in text]
        reply = self.replies.pop(found[0])[1] if found else ""
        if isinstance(reply, BaseException):
            event["answer"] = f"<{type(reply).__name__}>"
            raise reply
        event["answer"] = reply
        return reply


def port_class():
    from script.todo.ui.port import ScriptedPort

    class TracePort(ScriptedPort):
        """Un port scripté qui note chaque question et chaque `notice`
        dans la trace de `script`, et répond par lui."""

        def __init__(self, script):
            super().__init__()
            self.script = script

        def _answer(self, message):
            event = {
                "port": message.get("kind"),
                "text": message.get("prompt", message.get("text")),
                "default": message.get("default"),
            }
            if message.get("options"):
                event["options"] = [
                    f"[{option['key']}] {option['label']}"
                    for option in message["options"]
                ]
            for key in ("timeout_s", "back", "multi"):
                if message.get(key):
                    event[key] = message[key]
            self.script.trace.append(event)
            return self.script.answer(event, message.get("text", ""))

        def notice(self, text, level="info"):
            self.script.trace.append({"notice": text, "level": level})

    return TracePort


def escaping(what):
    def escape(*args, **_kwargs):
        raise Escape(f"{what}: {args[:1]}")

    return escape


def outcome(rules, cmd):
    """Le code de la commande `cmd` selon `rules` (aiguille, code ou
    exception), 0 sans règle qui la vise."""
    for needle, result in rules:
        if needle in cmd:
            return result
    return 0


class Doubles:
    """Les doubles d'un lancement, qui notent dans `script.trace`."""

    def __init__(self, script, spec):
        self.trace = script.trace
        self.spec = spec
        self.version = 16

    def note(self, name, *args, **kwargs):
        event = {"call": name, "args": list(args)}
        if kwargs:
            event["kwargs"] = kwargs
        self.trace.append(event)
        return event

    def plain(self, name, result=None):
        def double(*args, **kwargs):
            self.note(name, *args, **kwargs)
            return result

        return double

    def todo_upgrade_execute(self, cmd, **kwargs):
        event = self.note("todo_upgrade_execute", cmd, **kwargs)
        status = outcome(self.spec.get("status", ()), cmd)
        if isinstance(status, type):
            event["raise"] = status.__name__
            raise status()
        if status:
            event["status"] = status
        if kwargs.get("get_output") or kwargs.get("output_is_json"):
            return status, cmd, []
        return status, cmd

    def runner(self, name):
        def double(*args):
            event = self.note(name, *args)
            status = outcome(self.spec.get("status", ()), args[-1])
            if status:
                event["status"] = status
            return status

        return double

    def switch_odoo(self, odoo_version):
        self.note("switch_odoo", str(odoo_version))
        self.version = int(float(odoo_version))

    def check_addons_exist(
        self, lst_module, ignore_error=True, get_all_info=False
    ):
        modules = sorted(set(lst_module))
        self.note(
            "check_addons_exist",
            modules,
            **({"get_all_info": True} if get_all_info else {}),
        )
        missing = self.spec.get("missing", {}).get(self.version, ())
        duplicate = self.spec.get("duplicate", {}).get(self.version, ())
        lst_missing = [name for name in modules if name in missing]
        lst_duplicate = [name for name in modules if name in duplicate]
        if not get_all_info:
            return lst_missing, lst_duplicate
        addons = os.path.join(os.getcwd(), f"odoo{self.version}.0", "addons")
        lst_exist = [
            [name, os.path.join(addons, "OCA_forged", name)]
            for name in modules
            if name not in missing
        ]
        return lst_missing, lst_duplicate, lst_exist, []

    def get_rename_module(self, lst_module, next_version):
        self.note("get_rename_module", sorted(lst_module), next_version)
        return sorted(set(lst_module))


class ForgedTodo:
    """Le TODO de la migration : ce qu'elle lui demande se note."""

    def __init__(self, doubles, remote):
        self.doubles = doubles
        self.remote = remote
        self.db_manager = self

    def prompt_execute_selenium_and_run_db(self, database):
        self.doubles.note("todo.prompt_execute_selenium_and_run_db", database)

    def download_database_backup_cli(self):
        self.doubles.note("todo.download_database_backup_cli")
        return self.remote


class Logger:
    """Le `_logger` de la migration : chaque message se note."""

    def __init__(self, trace):
        self.trace = trace

    def __getattr__(self, level):
        return lambda text, *args: self.trace.append(
            {"log": level, "text": str(text) % args if args else str(text)}
        )


class Output(io.TextIOBase):
    """La sortie standard de la migration : chaque ligne imprimée devient
    un événement `out`, fin de ligne comprise, à sa place parmi les
    autres. Une ligne écrite en plusieurs fois se complète tant qu'aucun
    autre événement ne s'intercale ; un texte sans fin de ligne suivi
    d'une question reste un événement à lui seul."""

    def __init__(self, trace):
        super().__init__()
        self.trace = trace

    def writable(self):
        return True

    def write(self, text):
        for line in text.splitlines(keepends=True):
            last = self.trace[-1] if self.trace else {}
            if list(last) == ["out"] and not last["out"].endswith("\n"):
                last["out"] += line
            else:
                self.trace.append({"out": line})
        return len(text)


def progression_writer(script, upgrade, path):
    """Le double de `write_config` : note ce qui a changé depuis l'écriture
    précédente, puis écrit le fichier de progression, que relit une
    reprise."""
    state = {}

    def write_config():
        now = json.loads(json.dumps(upgrade.dct_progression, default=list))
        now.pop("command_executed", None)
        event = {
            "write": {k: v for k, v in now.items() if state.get(k, ...) != v}
        }
        dropped = sorted(set(state) - set(now))
        if dropped:
            event["drop"] = dropped
        script.trace.append(event)
        state.clear()
        state.update(copy.deepcopy(now))
        with open(path, "w") as handle:
            json.dump(upgrade.dct_progression, handle, default=list)

    def reset(start):
        state.clear()
        state.update(json.loads(json.dumps(start, default=list)))
        state.pop("command_executed", None)

    return write_config, reset


def checkout(spec):
    """Le répertoire courant devient un checkout : la sauvegarde, image_db/,
    le fichier de progression de `saved`, les fichiers de `files`."""
    from script.todo import todo_upgrade

    os.mkdir("image_db")
    os.makedirs(os.path.dirname(todo_upgrade.UPGRADE_DATABASE_CONFIG_LOG))
    manifest = {
        "version": "16.0",
        "modules": {name: {} for name in ("base", *MODULES)},
    }
    with zipfile.ZipFile(BACKUP, "w") as archive:
        archive.writestr("manifest.json", json.dumps(manifest))
    for path, text in spec.get("files", {}).items():
        os.makedirs(os.path.dirname(path), exist_ok=True)
        Path(path).write_text(text, encoding="utf-8")
    if "saved" in spec:
        with open(todo_upgrade.UPGRADE_DATABASE_CONFIG_LOG, "w") as handle:
            json.dump(spec["saved"], handle)


def launch(script, doubles, spec, path):
    """Un lancement de la migration, doublée, dont le fichier de
    progression est `path` ; sa fin va dans la trace. La première
    écriture se compare au fichier, s'il existe : c'est lui qu'une reprise
    relit."""
    from script.todo.todo_upgrade import TodoUpgrade

    upgrade = TodoUpgrade.__new__(TodoUpgrade)
    upgrade.file_path = None
    upgrade.dir_path = None
    upgrade.dct_progression = copy.deepcopy(spec.get("progression", {}))
    upgrade.lst_command_executed = []
    upgrade.dct_module_per_version = {}
    upgrade.dct_module_per_dct_version_path = {}
    upgrade.todo = ForgedTodo(doubles, spec.get("remote"))
    upgrade.todo_upgrade_execute = doubles.todo_upgrade_execute
    for name in ("run_captured", "run_on_terminal", "run_tool"):
        setattr(upgrade, name, doubles.runner(name))
    for name in (
        "install_OCA_odoo_module_migrator",
        "snapshot_cow_views",
        "diff_cow_views",
    ):
        setattr(upgrade, name, doubles.plain(name))
    upgrade.install_OCA_openupgrade = doubles.plain(
        "install_OCA_openupgrade", "odoo_forged"
    )
    upgrade.copy_to_image_db = doubles.plain(
        "copy_to_image_db", spec.get("copy", True)
    )
    upgrade.switch_odoo = doubles.switch_odoo
    upgrade.check_addons_exist = doubles.check_addons_exist
    upgrade.get_rename_module = doubles.get_rename_module
    upgrade.resume_tui = escaping("resume_tui")
    upgrade.print_step = lambda msg: (
        script.trace.append({"step": msg}),
        TodoUpgrade.print_step(upgrade, msg),
    )
    upgrade.add_comment_progression = lambda msg: (
        script.trace.append({"mark": msg}),
        TodoUpgrade.add_comment_progression(upgrade, msg),
    )
    write_config, reset = progression_writer(script, upgrade, path)
    upgrade.write_config = write_config
    if os.path.exists(path):
        with open(path) as handle:
            reset(json.load(handle))
    else:
        reset(upgrade.dct_progression)
    try:
        value = upgrade.execute_odoo_upgrade()
    except (Escape, AssertionError):
        raise
    except BaseException as exc:
        script.trace.append({"raise": type(exc).__name__})
    else:
        script.trace.append({"return": repr(value)})
    finally:
        upgrade.close_step_log()


def run(name):
    """La trace du scénario `name` de SCENARIOS."""
    from script.analyse import check_filestore
    from script.todo import auto_ask, todo_i18n, todo_prefs, todo_upgrade, ui

    spec = SCENARIOS[name]
    script = Script(spec.get("replies", ()))
    doubles = Doubles(script, spec)
    installed = spec.get("installed", ALL_VERSIONS)
    versions = (
        [{"odoo_version": f"{v}.0"} for v in ALL_VERSIONS],
        [f"odoo{v}.0" for v in installed],
        "odoo16.0",
    )
    counter = itertools.count(1)
    get_pref = todo_prefs.get

    def ask(prompt, default="", seconds=None):
        event = {"ask": prompt, "default": default}
        script.trace.append(event)
        if auto_ask.enabled():
            event["answer"] = "<deadline>"
            return default
        return script.answer(event, prompt) or default

    def audit(database, *args, **kwargs):
        doubles.note("audit", database)
        return {"unavailable": True, "database": database}

    saved_env = {
        key: os.environ.get(key)
        for key in (auto_ask.ENV_ENABLED, auto_ask.ENV_DELAY)
    }
    saved_lang = todo_i18n._current_lang
    with ExitStack() as stack:
        tmp = stack.enter_context(
            tempfile.TemporaryDirectory(prefix="upgrade_trace_")
        )
        stack.callback(os.chdir, os.getcwd())
        stack.callback(setattr, todo_i18n, "_current_lang", saved_lang)
        stack.callback(restore_env, saved_env)
        os.chdir(tmp)
        checkout(spec)
        auto_ask.export(False)
        todo_i18n.use_lang("en")
        patches = [
            mock.patch.object(
                todo_upgrade,
                "datetime",
                types.SimpleNamespace(datetime=Frozen),
            ),
            mock.patch.object(
                todo_upgrade, "uuid4", lambda: f"forged-{next(counter):06d}"
            ),
            mock.patch.object(
                todo_upgrade,
                "get_odoo_version",
                lambda: copy.deepcopy(versions),
            ),
            mock.patch.object(todo_upgrade, "_logger", Logger(script.trace)),
            mock.patch.object(
                todo_upgrade.todo_file_browser,
                "FileBrowser",
                escaping("file browser"),
            ),
            mock.patch.object(auto_ask, "ask", ask),
            mock.patch.object(check_filestore, "audit", audit),
            mock.patch.object(
                todo_prefs,
                "get",
                lambda key, default=None: (
                    "ask" if key == "migration_ui" else get_pref(key, default)
                ),
            ),
            mock.patch.object(os, "system", escaping("os.system")),
        ]
        for attr in ("run", "call", "Popen", "check_call", "check_output"):
            patches.append(
                mock.patch.object(
                    subprocess, attr, escaping(f"subprocess.{attr}")
                )
            )
        for patch in patches:
            stack.enter_context(patch)
        stack.enter_context(redirect_stdout(Output(script.trace)))
        stack.enter_context(ui.bind(port_class()(script)))
        path = os.path.abspath(todo_upgrade.UPGRADE_DATABASE_CONFIG_LOG)
        for number in range(1, spec.get("runs", 1) + 1):
            if number > 1:
                script.trace.append({"run": number})
            launch(script, doubles, spec, path)
        if script.replies:
            raise AssertionError(f"replies never asked: {script.replies}")
        return scrub(script.trace, (tmp, os.path.realpath(tmp)))


def restore_env(saved):
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value


def scrub(value, roots, key=None):
    """`value` sans rien qui dépende du lancement : le répertoire jetable,
    l'heure d'un événement ou d'une écriture."""
    if isinstance(value, dict):
        return {k: scrub(v, roots, k) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [scrub(item, roots) for item in value]
    if not isinstance(value, str):
        return value
    if key == "at":
        return "<AT>"
    if key in ("date_create", "date_update"):
        return "<DATE>"
    for root in sorted(roots, key=len, reverse=True):
        value = value.replace(root, CHECKOUT)
    return value


def capture():
    return {name: run(name) for name in SCENARIOS}


def dump(traces):
    """Le JSON de `traces`, {scénario: trace}, scénarios triés, un
    événement par ligne, ses clés triées : un écart se lit à l'événement
    près."""
    scenarios = []
    for name in sorted(traces):
        events = ",\n".join(
            "  " + json.dumps(event, ensure_ascii=False, sort_keys=True)
            for event in traces[name]
        )
        scenarios.append(f" {json.dumps(name)}: [\n{events}\n ]")
    return "{\n" + ",\n".join(scenarios) + "\n}\n"


if __name__ == "__main__":
    if sys.argv[1:] == ["--write"]:
        GOLDEN.write_text(dump(capture()), encoding="utf-8")
        print(GOLDEN)
    else:
        sys.stdout.write(dump(capture()))
