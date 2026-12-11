#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import datetime
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import types
import zipfile
from uuid import uuid4

from script.todo import (
    auto_ask,
    migration_status,
    todo_file_browser,
    ui,
)
from script.todo.ui.port import NO, YES
from script.todo.version_manager import get_odoo_version

try:
    from script.todo.todo_couleur import retour
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - fallback when i18n is unavailable

    def t(key: str) -> str:
        return key

    def retour(libelle: str) -> str:
        return f"[0] {libelle}"


new_path = os.path.normpath(
    os.path.join(os.path.dirname(__file__), "..", "..")
)
sys.path.append(new_path)

from script.execute import execute
from script.git.git_tool import GitTool
from script.git.manifest_freeze import manifest_branch

_logger = logging.getLogger(__name__)

PYTHON_BIN = ".venv.erplibre/bin/python3"
UPGRADE_DATABASE_CONFIG_LOG = ".venv.erplibre/odoo_database_migration_log.json"
# UPGRADE_MODULE_CONFIG_LOG = ".venv.erplibre/odoo_module_migration_log.json"
VENV_NAME_MODULE_MIGRATOR = ".venv"
LST_PATH_OCA_ODOO_MODULE_MIGRATOR = ["script", "OCA_odoo-module-migrator"]
PATH_OCA_ODOO_MODULE_MIGRATOR = "./" + "/".join(
    LST_PATH_OCA_ODOO_MODULE_MIGRATOR
)
PATH_VENV_MODULE_MIGRATOR = os.path.join(
    PATH_OCA_ODOO_MODULE_MIGRATOR, VENV_NAME_MODULE_MIGRATOR
)
PATH_SOURCE_VENV_MODULE_MIGRATOR = os.path.join(
    PATH_VENV_MODULE_MIGRATOR, "bin", "activate"
)
FILENAME_ODOO_VERSION = ".odoo-version"
LOCAL_MANIFEST = os.path.join(
    ".repo", "local_manifests", "erplibre_manifest.xml"
)
# Module lists for a version bump. The shared, versioned defaults live under
# script/; the per-database lists live under private/ (mirroring script/, like
# script/todo/todo.json -> private/todo/todo_override.json). Which modules must
# be dropped depends on the database, so that choice is never versioned.
PATH_MIGRATION_GLOBAL = os.path.join("script", "odoo", "migration")
PATH_MIGRATION_PRIVATE = os.path.join("private", "odoo", "migration")
# Le journal permanent des échecs et des verdicts, hors du fichier de
# progression : celui-ci est remis à zéro quand on recommence.
STEP_LOG_DIR = "step_log"
# Les deux premières étapes tournent avant qu'on ait choisi le nom de
# la base : leurs journaux attendent ici, puis rejoignent la migration.
UNNAMED_MIGRATION = "sans-nom"
EVENT_FILE = "events.jsonl"
# Steps of the migration, in order. What each one owns is declared just below,
# by GLOBAL_PROGRESSION_KEY and STEP_OWNED_KEY — not by the prefix alone, which
# lies on some keys and is missing on others. Rewinding to a step drops
# everything it and the later steps own, so the run really replays from there.
# Labels go through t(): the key IS the English string, as everywhere else.
MIGRATION_STEP = [
    (0, "Prepare the environment"),
    (1, "Restore and neutralize the database"),
    (2, "Update all addons"),
    (3, "Clean up before data migration"),
    (4, "Upgrade version by version (OpenUpgrade)"),
]


# Ce que le journal garde quoi qu'il arrive : des décisions et de la
# métadonnée, jamais du progrès. Rembobiner ne doit pas faire oublier QUELLE
# base on migre ni vers quelle version — on repartirait sur autre chose.
GLOBAL_PROGRESSION_KEY = frozenset(
    {
        "command_executed",
        # Le registre des échecs et des verdicts d'outils, comme le journal
        # des commandes : un retour en arrière ne doit PAS l'effacer. C'est
        # justement ce qu'on vient consulter après être revenu.
        "lst_event",
        "config_database_name",
        # Vrai quand `config_database_name` porte le « _neutralize » que
        # l'étape 1 lui ajoute : il suit le nom, sinon une relance le
        # suffixerait une seconde fois.
        "config_database_suffixed",
        "config_migrate_repo",
        "date_create",
        "date_update",
        "migration_file",
        "target_odoo_version",
    }
)

# Clés que leur nom ne rattache à aucune étape, et l'étape qui les produit.
#
# Tout le reste s'auto-décrit : `state_<n>_` et `config_state_<n>_` nomment
# leur étape. Ces huit-là sont les sorties de la recherche de modules de
# l'étape 0 ; `dct_module_exist` est ensuite lu par l'étape 4.
#
# `state_1_update_all` est l'exception inverse : son nom dit 1, son travail
# est celui de l'étape 2 — c'est la mise à jour précoce, offerte avant la
# neutralisation quand la base vient d'une vieille version.
STEP_OWNED_KEY = {
    0: (
        "dct_module_exist",
        "dct_module_per_version",
        "len_dct_module_exist",
        "len_lst_module_duplicate",
        "len_lst_module_missing",
        "lst_module_duplicate",
        "lst_module_missing",
        "lst_module_per_version_origin",
    ),
    2: ("state_1_update_all",),
}

# Réponses de l'étape 4 indexées par bump de version, une entrée par palier —
# exactement comme les drapeaux `state_4_*_odoo_lst`. Leur nom ne le dit pas,
# d'où cette liste : rejouer un palier sans les vider réutilisait en silence
# les modules choisis au passage précédent.
STEP_4_PER_BUMP_KEY = (
    "config_state_4_install_module",
    "config_state_4_module_to_migrate_code",
    "config_state_4_uninstall_module",
)

STEP_PREFIX_RE = re.compile(r"^(?:config_)?state_(\d+)_")


def flag_step(key):
    """Étape dont relève une clé du journal, ou None si elle est globale.

    Le préfixe ne suffit pas : une clé peut le porter à tort
    (`state_1_update_all`) ou ne rien porter du tout (les listes de modules).
    La table tranche d'abord, le nom ensuite.
    """
    for step, lst_key in STEP_OWNED_KEY.items():
        if key in lst_key:
            return step
    match = STEP_PREFIX_RE.match(key)
    return int(match.group(1)) if match else None


class MigrationRewind(Exception):
    """L'utilisateur a demandé de revenir à une étape antérieure.

    Une exception, et non un code de retour : la demande peut venir de
    n'importe laquelle des invites, à n'importe quelle profondeur d'une
    méthode de mille lignes. La faire remonter par des valeurs de retour
    obligerait chaque appelant intermédiaire à la reconnaître et à la
    propager — autant d'endroits où l'oublier.
    """


class MigrationStop(Exception):
    """Une question de la migration a reçu [0], ou Ctrl+D hors compte à
    rebours : la migration s'arrête là. La progression déjà écrite reste ;
    relancer la migration reprend où elle s'est arrêtée. Une exception,
    comme MigrationRewind, parce que la question peut être posée à
    n'importe quelle profondeur.
    """


# Le pilote suffixe le nom choisi : « _neutralize » à l'étape 1, puis
# « _upgrade_<version> » à chaque palier. PostgreSQL tronque un
# identifiant à 63 octets — deux paliers finiraient alors sur le MÊME
# nom, et le second écraserait le premier sans rien dire.
SUFFIXE_MAX = len("_neutralize_upgrade_18")
NOM_BASE_MAX = 63 - SUFFIXE_MAX


def database_name_from_file(chemin, defaut="test", limite=NOM_BASE_MAX):
    """Le nom de base que suggère le fichier de sauvegarde.

    Un nom fixe comme « test » ne dit rien de ce qu'on migre : des
    migrations successives portent le même nom, et retrouver celle qui a
    échoué oblige à relire le journal. Le fichier, lui, porte déjà le nom
    du client — c'est la seule information qu'on ait à ce moment-là.

    Le nom est ASSAINI, car il finit dans un `createdb` et dans des noms
    de fichiers : minuscules, et tout ce qui n'est ni lettre ni chiffre
    devient un « _ ». Un nom qui commence par un chiffre reçoit un
    préfixe — PostgreSQL refuse un identifiant nu qui en commence un.
    """
    nom = os.path.basename(chemin or "")
    if nom.lower().endswith(".zip"):
        nom = nom[: -len(".zip")]
    nom = re.sub(r"[^a-z0-9]+", "_", nom.lower())
    nom = re.sub(r"_{2,}", "_", nom).strip("_")
    if not nom:
        return defaut
    if nom[0].isdigit():
        nom = "db_" + nom
    return nom[:limite].rstrip("_") or defaut


class TodoUpgrade:
    def __init__(self, todo):
        self.file_path = None
        self.dir_path = None
        self.todo = todo
        self.dct_progression = {}
        self.lst_command_executed = []
        self.dct_module_per_version = {}
        self.dct_module_per_dct_version_path = {}
        self.execute = execute.Execute()

    def write_config(self):
        if "date_create" not in self.dct_progression.keys():
            self.dct_progression["date_create"] = str(datetime.datetime.now())
        self.dct_progression["date_update"] = str(datetime.datetime.now())
        # Always put command_executed at the end
        if "command_executed" in self.dct_progression.keys():
            value = self.dct_progression["command_executed"]
            del self.dct_progression["command_executed"]
            self.dct_progression["command_executed"] = value
        with open(UPGRADE_DATABASE_CONFIG_LOG, "w") as f:
            json.dump(self.dct_progression, f, indent=4)

    @staticmethod
    def read_progression():
        """Return the saved progression, or an empty dict if unreadable."""
        try:
            with open(UPGRADE_DATABASE_CONFIG_LOG, "r") as f:
                return json.load(f)
        except (json.decoder.JSONDecodeError, OSError):
            print(
                f"⚠️ {t('The progression file is invalid, ignoring it')}:"
                f" {UPGRADE_DATABASE_CONFIG_LOG}"
            )
            return {}

    @staticmethod
    def needs_update_all(dct_progression, already_done_early=False):
        """Faut-il encore mettre à jour tous les modules ?

        Trois façons de l'avoir déjà fait, et il faut les trois. Le drapeau de
        l'étape ; celui de la mise à jour précoce, posée avant la
        neutralisation quand la base vient d'une vieille version ; et la
        variable de la session en cours.

        Le second est ce qui manquait. Il n'est vrai que dans la session qui
        l'a posé, alors qu'à la reprise seule la trace écrite subsiste : sans
        le lire ici, reprendre une migration relançait `update_addons_all` sur
        une base déjà à jour — des heures, pour rien.
        """
        return not (
            dct_progression.get("state_2_update_all")
            or dct_progression.get("state_1_update_all")
            or already_done_early
        )

    @staticmethod
    def step_status(dct_progression, step):
        """Return (icon, detail) telling how far a migration step went.

        Steps 0 to 3 are plain booleans. Step 4 keeps one list per version, so
        its detail reports which version bumps are already migrated.
        """
        prefix = f"state_{step}_"
        dct_flag = {
            key: value
            for key, value in dct_progression.items()
            if key.startswith(prefix)
        }
        # Un journal écrit avant que l'étape 2 n'enregistre son propre drapeau
        # ne porte que state_1_update_all. Le travail a bien eu lieu ; le lire
        # ici évite de dire « non démarrée » d'une étape terminée.
        if (
            step == 2
            and not dct_flag
            and dct_progression.get("state_1_update_all")
        ):
            return "✅", t("done early, before the neutralization")
        if not dct_flag:
            return "⬜", t("not started")

        if step == 4:
            lst_done = dct_progression.get("state_4_upgrade_odoo_lst") or []
            # The data migration list only appears once a bump succeeds, so the
            # number of bumps comes from any per-version list (« *_odoo_lst »).
            total = max(
                [
                    len(value)
                    for key, value in dct_progression.items()
                    if key.startswith("state_4_")
                    and key.endswith("_odoo_lst")
                    and isinstance(value, list)
                ]
                or [0]
            )
            done = sum(1 for item in lst_done if item)
            detail = f"{done}/{total} " + t("version bumps migrated")
            # Name the versions when the target is known: the list ends on the
            # target, so the first bump is target - total + 1.
            try:
                last = int(float(dct_progression["target_odoo_version"]))
                detail += "  ·  " + " ".join(
                    f"{last - total + 1 + i}"
                    f"{'✓' if i < len(lst_done) and lst_done[i] else ''}"
                    for i in range(total)
                )
            except (KeyError, TypeError, ValueError):
                pass
            return ("✅" if total and done == total else "⏳"), detail

        if all(dct_flag.values()):
            if step == 2 and dct_progression.get("state_2_done_early"):
                # Le doute vient du moment, pas du résultat : le dire évite de
                # relancer une mise à jour qui a déjà eu lieu.
                return "✅", t("done early, before the neutralization")
            return "✅", t("done")
        return "⏳", t("partially done")

    def resume_context(self, old_dct_progression):
        """Everything the resume screen shows, as plain data.

        No I/O: the line-by-line prompt and the TUI both render THIS, so the
        two can never describe the migration differently.
        """
        migration_file = old_dct_progression.get("migration_file") or "?"
        steps = []
        for step, label in MIGRATION_STEP:
            icon, detail = self.step_status(old_dct_progression, step)
            steps.append(
                {
                    "step": step,
                    "icon": icon,
                    "label": t(label),
                    "detail": detail,
                }
            )
        lst_version = self.version_bumps(old_dct_progression)
        done = old_dct_progression.get("state_4_upgrade_odoo_lst") or []
        return {
            "file": os.path.basename(migration_file),
            "database": old_dct_progression.get("config_database_name") or "?",
            "target": old_dct_progression.get("target_odoo_version") or "?",
            "started": old_dct_progression.get("date_create") or "?",
            "steps": steps,
            "versions": [
                {
                    "version": version,
                    "done": bool(i < len(done) and done[i]),
                }
                for i, version in enumerate(lst_version)
            ],
        }

    @staticmethod
    def resume_text(ctx):
        """La question de la reprise : où en est la migration de `ctx`, ce
        qu'efface rejouer une étape ou un palier, puis « Votre choix »."""
        # Pad in code, not in the translations: the labels differ in length
        # between languages and a hardcoded padding misaligns the colons.
        lines = [
            f"📍 {t('Migration in progress')}",
            f"   {t('File'):<9}: {ctx['file']}",
            f"   {t('Database'):<9}: {ctx['database']}"
            f"   ·   {t('Target')} : {ctx['target']}",
            f"   {t('Started'):<9}: {ctx['started']}",
            f"   {t('Step')} N : {t('Replay from that step')}"
            f" ({t('erases the progression of that step and the next ones')})",
        ]
        if ctx["versions"]:
            lines.append(
                f"   {t('Step')} 4.N :"
                f" {t('Replay the upgrade from version N')}"
                f" — {t('rebuilds the intermediate database')}"
            )
        lines.append(f"💬 {t('Your choice')}")
        return "\n".join(lines)

    @staticmethod
    def step_choices(ctx, bumps=False):
        """Les étapes de `ctx` en options d'un choix : (options, libellés,
        noms). Une étape est la chaîne de son numéro, « 0 » à « 4 », sous
        le libellé « Étape N · icône libellé détail » et le nom « Étape
        N » ; avec `bumps`, chaque palier de l'étape 4 suit, « 4.V », nommé
        « Étape 4.V ». La liste affiche l'étape N sous [N+1], [0] restant
        le Retour du port : une étape se choisit par ce numéro ou par son
        nom."""
        step = t("Step")
        options, labels = [], []
        for item in ctx["steps"]:
            options.append(str(item["step"]))
            labels.append(
                f"{step} {item['step']} · {item['icon']} "
                f"{item['label']:<44} {item['detail']}"
            )
        rebuilds = t("rebuilds the intermediate database")
        for item in ctx["versions"] if bumps else ():
            version = item["version"]
            options.append(f"4.{version}")
            # Une marque blanche plutôt qu'absente : « Odoo V.0 » reste
            # aligné d'un palier fait à un palier à faire.
            mark = "✓" if item["done"] else " "
            labels.append(
                f"{step} 4.{version} · {mark} Odoo {version}.0 — {rebuilds}"
            )
        return options, labels, {f"{step} {key}": key for key in options}

    @staticmethod
    def archive_progression(old_dct_progression, reason):
        """Mettre le journal de côté avant qu'une nouvelle migration l'écrase.

        Le journal ne vit qu'à un seul endroit et la migration suivante écrit
        par-dessus : sans archive, recommencer efface tout ce qu'on sait de la
        précédente — les paliers passés, les modules manquants, la durée de
        chacun. Autant d'éléments qu'on ne cherche justement qu'APRÈS avoir dû
        recommencer.

        Le nom porte la base d'origine et l'horodatage de la copie, pour que
        deux tentatives sur la même base ne se recouvrent pas et qu'un fichier
        déplacé se décrive encore lui-même. Renvoie le chemin, ou None s'il n'y
        a rien qui vaille d'être gardé.

        L'archive vit sous `private/`, pas dans le venv : une réinstallation
        efface `.venv.erplibre/`, et avec elle l'historique qu'on vient de
        sauver.
        """
        if not old_dct_progression:
            return None
        # Un journal qui ne porte aucun état n'apprend rien à personne.
        if not any(k.startswith("state_") for k in old_dct_progression):
            return None

        database_name = (
            old_dct_progression.get("config_database_name")
            or os.path.splitext(
                os.path.basename(
                    old_dct_progression.get("migration_file") or ""
                )
            )[0]
            or "unknown"
        )
        stamp = datetime.datetime.now().strftime("%Y-%m-%d_%Hh%Mm%Ss")
        directory = os.path.join(
            PATH_MIGRATION_PRIVATE, database_name, "migration_log"
        )
        path = os.path.join(directory, f"{database_name}_{stamp}.json")
        # Deux copies dans la même seconde portent le même horodatage. Écraser
        # la première annulerait exactement la perte qu'on cherche à éviter,
        # et sans rien dire.
        suffix = 2
        while os.path.exists(path):
            path = os.path.join(
                directory, f"{database_name}_{stamp}_{suffix}.json"
            )
            suffix += 1
        payload = dict(old_dct_progression)
        payload["archived_at"] = str(datetime.datetime.now())
        payload["archived_reason"] = reason
        payload["archived_database"] = database_name
        try:
            os.makedirs(directory, exist_ok=True)
            with open(path, "w") as handle:
                json.dump(payload, handle, indent=4)
        except OSError as exc:
            # Ne jamais empêcher une migration de repartir pour une histoire
            # de copie : on le dit, et on continue.
            print(f"⚠️ {t('Could not archive the previous log')} : {exc}")
            return None
        print(f"📦 {t('Previous migration log kept in')} : {path}")
        return path

    def apply_resume_answer(self, old_dct_progression, answer, ctx):
        """(progression, changée) pour `answer`, l'une des chaînes que
        rendent les deux écrans de la reprise : « c » continue, « n » et
        « r » repartent de zéro, « r » en gardant le zip, après avoir
        archivé le journal (`archive_progression`) ; « 0 » à « 4 »
        rembobinent jusqu'à cette étape, « 4.V » jusqu'au palier vers la
        version V de `ctx`. None pour toute autre réponse, dont « q » de
        l'écran Textual : rien ne change.

        LE point de décision, partagé par les deux écrans : l'écran Textual
        rend les chaînes du choix du port, plus « q », et cette logique ne
        s'écrit qu'une fois.
        """
        answer = (answer or "").strip().lower()
        if answer == "c":
            return old_dct_progression, False
        # « n » et « r » repartent de zéro : dans les deux cas la progression
        # enregistrée disparaît, donc dans les deux cas on la garde d'abord.
        if answer == "n":
            self.archive_progression(old_dct_progression, "restart_from_zero")
            return {}, True
        if answer == "r":
            self.archive_progression(
                old_dct_progression, "restart_same_backup"
            )
            return {
                "migration_file": old_dct_progression.get("migration_file"),
                "date_create": old_dct_progression.get("date_create"),
            }, True
        bumps = [f"4.{item['version']}" for item in ctx["versions"]]
        if answer in bumps:
            return (
                self.rewind_version_bump(
                    old_dct_progression, bumps.index(answer)
                ),
                True,
            )
        if answer in [str(step) for step, _label in MIGRATION_STEP]:
            return (
                self.rewind_progression(old_dct_progression, int(answer)),
                True,
            )
        return None

    def prompt_resume(self, old_dct_progression, use_tui=False):
        """Où en est la migration, et par où elle reprend : l'écran Textual
        avec `use_tui`, sinon le choix du port (`resume_choice`), qui prend
        aussi le relais quand Textual manque ou que l'écran se ferme sans
        réponse. Rend (progression, changée), ou None pour quitter sans
        rien changer : [0] au choix du port, ou Ctrl+D hors compte à
        rebours (en mode automatique, il prend [c]), « q » ou toute
        chaîne qu'`apply_resume_answer` ne connaît pas venue de l'écran
        Textual. Le choix du port demande un oui avant d'effacer
        (`confirm_rewind`) ; l'écran Textual efface sans confirmation.
        """
        ctx = self.resume_context(old_dct_progression)
        answer = self.resume_tui(ctx) if use_tui else None
        if answer is None:
            answer = self.resume_choice(ctx)
        if answer is None:
            return None
        return self.apply_resume_answer(old_dct_progression, answer, ctx)

    def resume_choice(self, ctx):
        """La réponse du port à la reprise de `ctx`, ou None sur [0] et
        Ctrl+D. [c] continue, le défaut marqué : une réponse vide le prend,
        sans autre question. [1] à [5] sont les étapes 0 à 4, puis viennent
        les paliers de l'étape 4, chacun aussi par son nom
        (`step_choices`) ; [n] et [r] sont des actions à lettre. Une étape,
        un palier, « n » ou « r » ne sont rendus que confirmés
        (`confirm_rewind`) : sinon, comme après une faute, la question
        revient. Posée par la porte (`choose`) : en mode automatique, elle
        compte à rebours, et l'échéance comme Ctrl+D prennent [c]."""
        options, labels, names = self.step_choices(ctx, bumps=True)
        letters = {
            "c": t("Continue where it stopped"),
            "n": t("New migration, erase everything"),
            "r": t("Keep the zip only, ask every question again"),
        }
        while True:
            print()
            answer = self.choose(
                self.resume_text(ctx),
                options,
                default="c",
                labels=labels,
                letters=letters,
                names=names,
            )
            if answer in (None, "c") or self.confirm_rewind(answer):
                return answer

    def confirm_rewind(self, answer):
        """Vrai si l'utilisateur confirme `answer`, ce qui efface la
        progression : une étape, « 0 » à « 4 », que la question nomme en
        disant que la progression reprend depuis là ; un palier, « 4.V »,
        nommé comme la liste l'affiche, qui recrée la base intermédiaire ;
        « n » ou « r », sous leur libellé. Une question oui/non
        (`confirm`), non par défaut."""
        if answer in ("n", "r"):
            what = {
                "n": t("New migration, erase everything"),
                "r": t("Keep the zip only, ask every question again"),
            }[answer]
        elif answer.startswith("4."):
            what = (
                f"{t('Step')} {answer} : Odoo {answer[2:]}.0"
                f" — {t('rebuilds the intermediate database')}"
            )
        else:
            what = (
                f"{t('Step')} {answer} : {t('Replay from that step')}"
                f" ({t('erases the progression of that step and the next ones')})"
            )
        return self.confirm(f"💬 {what}. {t('Confirm?')}", default=False)

    @staticmethod
    def ask_ui():
        """L'interface de la migration : « tui », le formulaire, « cli »,
        les questions ligne à ligne, ou « stats », l'écran de statistiques
        en lecture seule ; None pour [0], et pour Ctrl+D hors compte à
        rebours : la migration s'arrête avant d'écrire quoi que ce soit.

        La préférence peut trancher d'avance (TODO > Configuration) ;
        « ask » pose la question (`ui.choose`), la TUI sur une réponse
        vide. Même contrat que le déploiement QEMU, sauf « stats », jamais
        un défaut enregistré : l'écran ne fait rien, y arriver à chaque
        fois ne ferait que gêner. Posée juste après la question du mode
        automatique, elle y compte à rebours (`auto_ask.seconds`), et
        l'échéance prend la TUI ; méthode statique, d'où ce `timeout`
        plutôt que la porte de `choose`.
        """
        try:
            from script.todo import todo_prefs

            pref = todo_prefs.get("migration_ui")
        except Exception:
            pref = "ask"
        if pref in ("tui", "cli"):
            return pref
        return ui.choose(
            f"{t('Interface:')}\n"
            f"  {t('(change the default in TODO > Configuration)')}",
            ["tui", "cli", "stats"],
            default="tui",
            labels=[
                t("TUI form"),
                t("Classic questions (line by line)"),
                t("Migration statistics (read-only)"),
            ],
            timeout=auto_ask.seconds(),
        )

    @staticmethod
    def database_from_command(cmd):
        """Nom de base visé par une commande, ou "" si indécelable.

        Sert à proposer le bon outil au bon moment quand une commande échoue.
        On reconnaît les trois formes du dépôt : « -d <base> », « --database
        <base> », et l'argument positionnel des scripts addons
        (`update_addons_all.sh <base>`, `install_addons*.sh <base> <modules>`).
        """
        if not cmd:
            return ""
        match = re.search(r"(?:^|\s)(?:-d|--database)[=\s]+([\w.-]+)", cmd)
        if match:
            return match.group(1)
        match = re.search(
            r"\./script/addons/\w+\.sh\s+([\w.-]+)",
            cmd,
        )
        return match.group(1) if match else ""

    def check_stale_cow_views(self, database_name):
        """Lance le détecteur de copies COW en retard sur leur vue module.

        Purement consultatif : il n'écrit rien sans « --reset … --apply », que
        l'on propose seulement après avoir montré le diff — réinitialiser une
        copie peut effacer une personnalisation réelle."""
        script_path = os.path.join(
            PATH_MIGRATION_GLOBAL, "reset_stale_cow_views.py"
        )
        if not os.path.exists(script_path):
            print(f"⚠️ {t('Tool not found')}: {script_path}")
            return
        status, _cmd = self.todo_upgrade_execute(
            f"{PYTHON_BIN} ./{script_path} -d {database_name}",
            wait_at_error=False,
        )
        if status:
            # Sortie 1 = des écarts ont été trouvés (le script les a listés).
            warn = t("Read the diff first: a copy can hold a customisation.")
            print(f"\n💡 {t('To reset one of them onto its module view:')}")
            print(
                f"   {PYTHON_BIN} ./{script_path} -d {database_name}"
                f" --reset <key> --apply"
            )
            print(f"   {warn}")

    def show_stats(self):
        """Écran de statistiques, en lecture seule : rien n'est écrit, ni
        dans la base ni dans le journal de migration. Après le tableau de
        bord, un choix de la porte (`choose`), sans défaut, ouvre l'une des
        cinq vues, puis le tableau revient ; « t » montre l'état plein
        écran et repose la même question. Une réponse vide, [0], Ctrl+D et,
        en mode automatique, l'échéance quittent l'écran."""
        from script.todo import migration_stats as ms

        if not os.path.exists(UPGRADE_DATABASE_CONFIG_LOG):
            print(f"\nℹ️  {t('No migration in progress to resume.')}")
            return
        dct = self.read_progression()
        if not dct:
            print(f"\nℹ️  {t('No migration in progress to resume.')}")
            return
        ctx = self.resume_context(dct)
        database_name = dct.get("config_database_name") or ""
        stats = ms.compute(
            dct,
            ctx,
            database_name,
            self.read_uninstall_module_list,
            PATH_MIGRATION_PRIVATE,
            PATH_MIGRATION_GLOBAL,
        )
        views = {
            "reasons": t("Removed modules, with their reason"),
            "flat": t("Removed modules, comma-separated (copy)"),
            "cow": t("COW views: snapshots and differences"),
            "journal": t("Recorded decisions (journal)"),
            "commands": t("Executed commands (last 30)"),
        }

        while True:
            self.print_stats(ctx, stats)
            print()
            # La MÊME lettre que les portes de la migration : une lettre
            # qui change de sens d'un écran à l'autre ne s'apprend pas.
            answer = self.choose(
                f"💬 {t('Details to show:')}",
                list(views),
                labels=list(views.values()),
                letters={"t": self.gate_letters()["t"]},
            )
            if answer is None:
                return
            if answer == "reasons":
                for version, detail in sorted(stats["uninstall"].items()):
                    print(f"\n── {version - 1}.0 → {version}.0 ──")
                    self.print_uninstall_reason(detail)
            elif answer == "flat":
                flat = ms.flat_module_list(stats["uninstall"])
                print(f"\n{len(flat)} {t('modules')} :\n")
                print(",".join(flat))
            elif answer == "cow":
                self.stats_cow(stats, database_name)
            elif answer == "journal":
                for line in stats["journal"]["comments"]:
                    print(f"   · {line}")
                if not stats["journal"]["comments"]:
                    print(f"   {t('nothing recorded')}")
            else:
                for line in stats["journal"]["commands"][-30:]:
                    print(f"   $ {line}")

    @staticmethod
    def print_stats(ctx, stats):
        """Rend le tableau de bord de la migration."""
        print(f"\n📊 {t('Migration statistics')}")
        print(f"   {t('File'):<11}: {ctx['file']}")
        print(
            f"   {t('Database'):<11}: {ctx['database']}"
            f"   ·   {t('Target')} : {ctx['target']}"
        )
        print(
            f"   {t('Started'):<11}: {ctx['started']}"
            f"   ·   {t('elapsed')} {stats['delay']}"
        )

        print(f"\n── {t('Level reached')} ──")
        done = sum(1 for v in ctx["versions"] if v["done"])
        total = len(ctx["versions"]) or 1
        line = "   "
        for item in ctx["versions"]:
            mark = "✅" if item["done"] else "⬜"
            line += f"{item['version'] - 1}.0→{item['version']}.0 {mark}   "
        print(line)
        print(
            f"   {done}/{len(ctx['versions'])} "
            f"{t('version bumps migrated')}  ({done * 100 // total} %)"
        )
        print(
            "   "
            + "  ".join(f"[{s['step']}]{s['icon']}" for s in ctx["steps"])
        )

        print(f"\n── {t('Modules')} ──")
        if stats["origin_count"]:
            print(f"   {t('At the start'):<24}: {stats['origin_count']}")
        for version, count, delta in stats["evolution"]:
            change = "" if delta is None else f"   ({delta:+d})"
            print(f"   {f'{version}.0':<24}: {count}{change}")
        print(f"   {t('Removed in total'):<24}: {stats['removed_total']}")
        if stats["missing"]:
            print(f"   {t('Reported missing'):<24}: {len(stats['missing'])}")
        if stats["duplicate"]:
            print(f"   {t('Duplicated'):<24}: {len(stats['duplicate'])}")

        if stats["fixes"]:
            print(f"\n── {t('Migration fixes')} ──")
            for fix in stats["fixes"]:
                mark = "✅" if fix["applied"] else "⬜"
                print(f"   {mark} {fix['version']}.0   {fix['file']}")

        print(f"\n── {t('COW views')} ──")
        if stats["cow"]:
            for snap in stats["cow"]:
                print(
                    f"   {snap['label']:<18} {str(snap['count']):>4} "
                    f"{t('views')}   {snap['taken_at']}"
                )
        else:
            print(f"   {t('no snapshot')}")

        print(f"\n── {t('Journal')} ──")
        print(
            f"   {len(stats['journal']['commands'])} {t('commands')}, "
            f"{len(stats['journal']['comments'])} {t('recorded decisions')}"
        )

    def stats_cow(self, stats, database_name):
        """Instantanés COW, et différence entre deux d'entre eux, choisis
        l'un puis l'autre, chacun par son numéro ou par son nom, le second
        parmi ceux qui restent ; [0], une réponse vide ou Ctrl+D à l'un des
        deux ne comparent rien."""
        snaps = stats["cow"]
        if len(snaps) < 2:
            print(f"   {t('Need two snapshots to diff.')}")
            return
        labels = [
            f"{snap['label']:<18} {str(snap['count']):>4} {t('views')}"
            f"   {snap['taken_at']}"
            for snap in snaps
        ]
        noms = [snap["label"] for snap in snaps]
        names = {
            nom: rang for rang, nom in enumerate(noms) if noms.count(nom) == 1
        }
        choisis = []
        for question in (
            t("Diff from which snapshot?"),
            t("To which snapshot?"),
        ):
            offerts = [r for r in range(len(snaps)) if r not in choisis]
            rang = ui.choose(
                f"💬 {question}",
                offerts,
                labels=[labels[r] for r in offerts],
                names={nom: r for nom, r in names.items() if r in offerts},
            )
            if rang is None:
                return
            choisis.append(rang)
        self.diff_cow_views(
            database_name, *(snaps[r]["label"] for r in choisis)
        )

    @staticmethod
    def resume_tui(ctx):
        """L'écran de reprise en TUI : « c », « n », « r », « q », « 0 » à
        « 4 » ou « 4.V », les chaînes du choix du port plus « q », sans
        confirmation ; None quand Textual manque ou que l'écran se ferme
        sans réponse, et le choix du port prend le relais."""
        from script.todo import textual_setup

        if not textual_setup.ensure():
            return None
        try:
            from script.todo.migration_form import run_resume_tui

            return run_resume_tui(ctx)
        except ImportError:
            return None

    @staticmethod
    def version_bumps(dct_progression):
        """Odoo versions the step 4 loop walks through, e.g. [13, 14, ..., 18].

        The per-version lists all end on the target, so the first bump is
        « target - len + 1 ». Returns [] when step 4 has not started.
        """
        total = max(
            [
                len(value)
                for key, value in dct_progression.items()
                if key.startswith("state_4_")
                and key.endswith("_odoo_lst")
                and isinstance(value, list)
            ]
            or [0]
        )
        if not total:
            return []
        try:
            last = int(float(dct_progression["target_odoo_version"]))
        except (KeyError, TypeError, ValueError):
            return []
        return list(range(last - total + 1, last + 1))

    @staticmethod
    def rewind_version_bump(old_dct_progression, index):
        """Replay the step 4 loop from one version bump onwards.

        Only the per-version lists are trimmed from `index`: earlier bumps stay
        migrated and steps 0 to 3 are untouched. Resetting the clone entry is
        the point — the intermediate database of a failed bump is half
        migrated, so it must be dropped and rebuilt from the previous version
        rather than upgraded again.

        The answers given for a bump — STEP_4_PER_BUMP_KEY, indexed exactly
        like the flags — are trimmed too. Kept, they would make the replayed
        bump reuse the modules chosen the previous time and ask nothing.
        So is `state_4_after_upgrade_lst`: kept done, it would make a stop
        in the replayed suite skip the rest of it on the next run.
        """
        dct_kept = dict(old_dct_progression)
        for key, value in old_dct_progression.items():
            if not isinstance(value, list):
                continue
            per_bump = (
                key.startswith("state_4_")
                and key.endswith(("_odoo_lst", "_module"))
            ) or key in STEP_4_PER_BUMP_KEY + ("state_4_after_upgrade_lst",)
            if not per_bump:
                continue
            # Vider en gardant le type : `config_state_4_module_to_migrate_code`
            # porte des listes, sur lesquelles le code fait .append() sans les
            # avoir revues. Un False à leur place plante le palier rejoué.
            dct_kept[key] = [
                (
                    item
                    if i < index
                    else ([] if isinstance(item, list) else False)
                )
                for i, item in enumerate(value)
            ]
        return dct_kept

    AUTO_DELAY = 5
    MAX_ERROR_RETRY = 3
    MAX_ERROR_TURNS = 8
    # Les modules que le passage à une version supprime toujours, avec les
    # modules manquants choisis au palier F (`_bump_missing_choice`).
    ALWAYS_REMOVED = {
        15: (
            "users_default_groups",
            "web_editor_backend_context",
            "website_google_analytics_fixed",
        ),
        17: ("export_delete_login_log",),
        18: ("base_attachment_object_storage", "user_password_strength"),
    }

    def prompt_auto_execute(self):
        """Proposer que les invites prennent leur défaut après un délai.

        Une migration pose des dizaines de questions dont la réponse est
        presque toujours celle proposée. Les enchaîner à la main immobilise
        quelqu'un pendant des heures pour taper Entrée.

        Posée AVANT le choix de version, donc avant la première décision :
        activée, elle vaut pour toutes les suivantes, celle-là comprise.
        """
        # L'auto-exécution ne s'active JAMAIS d'elle-même : on efface le
        # drapeau avant de poser la question, sans compte à rebours
        # (`ui.confirm` plutôt que `self.confirm`), sinon une variable
        # héritée du shell ferait répondre à la place de quelqu'un — et
        # cette réponse-là engage toutes les suivantes.
        auto_ask.export(False)
        self.auto_execute = ui.confirm(
            f"💬 {t('Auto-run: take the default answer after')}"
            f" {self.AUTO_DELAY} {t('seconds?')}",
            default=False,
        )
        # Dans l'ENVIRONNEMENT, car c'est le seul canal qu'un sous-processus
        # partage avec nous : la moitié des invites d'une migration sont
        # posées par des outils lancés à part — désinstalleur de thème,
        # détecteur de SCSS figé — et sans cela elles attendraient une
        # frappe qui ne vient jamais.
        auto_ask.export(self.auto_execute, self.AUTO_DELAY)
        if self.auto_execute:
            print(
                f"⏱ {t('Auto-run on: each prompt waits')}"
                f" {self.AUTO_DELAY} {t('seconds, then takes its default.')}"
            )

    def ask(self, prompt, default=""):
        """Lire une réponse ; rendre le défaut si rien n'arrive.

        Le compte à rebours vit dans `auto_ask`, pas ici : les outils lancés
        en sous-processus posent EUX AUSSI des questions, et une deuxième
        implémentation aurait dérivé de celle-ci sans que rien ne le dise.

        L'export à chaque appel n'est pas de la précaution : l'environnement
        est le SEUL canal qui traverse un `fork`. Sans lui, un outil lancé
        plus bas attendrait indéfiniment une frappe qui ne vient pas.
        """
        auto_ask.export(getattr(self, "auto_execute", False), self.AUTO_DELAY)
        return auto_ask.ask(prompt, default=default, seconds=self.AUTO_DELAY)

    def _gated(self, question, *args, **kwargs):
        """Ce que rend `question(*args, **kwargs)`, une question du port
        (`ui.confirm`, `ui.choose`, `ui.pause`), posée par la porte de la
        migration. Le mode automatique est exporté comme par `ask`, et la
        question y compte à rebours AUTO_DELAY secondes (`timeout`). Une
        lettre de `letters` revient seule : « t » montre l'état de la
        migration puis repose la même question ; « b » rembobine
        (`rewind_to_chosen_step`) puis lève MigrationRewind, ou, si l'on y
        renonce, repose la question. Toute autre réponse est rendue, dont
        une option qui s'écrit « t » ou « b »."""
        auto = getattr(self, "auto_execute", False)
        auto_ask.export(auto, self.AUTO_DELAY)
        letters = kwargs.get("letters") or {}
        timeout = self.AUTO_DELAY if auto else None
        while True:
            answer = question(*args, timeout=timeout, **kwargs)
            if answer not in ("b", "t") or answer not in letters:
                return answer
            if answer == "t":
                self.show_migration_status()
            elif self.rewind_to_chosen_step():
                raise MigrationRewind()

    def confirm(self, text, default, letters=None, back=False):
        """La réponse à la question oui/non `text` (`ui.confirm`), de
        défaut `default` : True, False, ou la lettre d'une action de
        `letters` ({lettre: libellé}), par la porte (`_gated`). En mode
        automatique, Ctrl+D prend le défaut, comme l'échéance ; hors de
        lui, Ctrl+D vaut non, ou None avec `back`, que l'appelant lit
        comme l'arrêt de la migration."""
        return self._gated(
            ui.confirm, text, default=default, back=back, letters=letters
        )

    def choose(self, text, options, **rules):
        """L'option choisie parmi `options` (`ui.choose`, mêmes `rules`),
        ou la lettre d'une action de `letters` autre que « b » et « t »,
        par la porte (`_gated`). None pour [0], pour une réponse vide sans
        défaut et, hors compte à rebours, pour Ctrl+D ; en mode
        automatique, l'échéance et Ctrl+D prennent le défaut, None sans
        lui."""
        return self._gated(ui.choose, text, options, **rules)

    def pause(self, text, letters=None):
        """Une pause (`ui.pause`) par la porte (`_gated`) : rend "" pour
        continuer — Entrée, « c », l'échéance et Ctrl+D en mode
        automatique — ou la lettre d'une action de `letters` autre que
        « b » et « t ». MigrationStop sur [0], et sur Ctrl+D hors compte à
        rebours."""
        answer = self._gated(ui.pause, text, letters=letters, back=True)
        if answer is None:
            raise MigrationStop()
        return answer

    @staticmethod
    def gate_letters():
        """Les actions d'une porte de la migration, à côté de oui et non :
        « b » revient à une étape, « t » montre l'état (`confirm`)."""
        return {
            "b": t("Go back to a step"),
            "t": t("Migration state (full screen)"),
        }

    @staticmethod
    def backup_command(answer, template, default_cmd):
        """La commande de sauvegarde à lancer, ou « » pour ne rien faire.

        Trois réponses, trois sens, et le troisième est celui qui piège :
        un mot de NO du port refuse, un mot de YES ou Entrée prend le nom
        horodaté, sans casse, et TOUT LE RESTE est un nom de fichier. Une
        réponse comme « non.zip » est donc un fichier, pas un refus — d'où
        la comparaison exacte plutôt qu'un début de mot.

        Entrée sauvegarde : au bout d'une migration de plusieurs heures,
        l'archive est ce qu'on voulait de toute façon. Mais refuser doit
        rester possible, et avoir un mot pour le dire.
        """
        reponse = (answer or "").strip()
        if reponse.lower() in ("", *NO):
            return ""
        if reponse.lower() in YES:
            return default_cmd
        return f"{template} {reponse}"

    def copy_to_image_db(self, image_db_file_path):
        """Copier la sauvegarde de la migration en `image_db_file_path`,
        d'où `db_restore.py` la restaure. Une image déjà là n'est remplacée
        que sur un oui (`confirm`, non par défaut) : un non la garde, et
        c'est elle qui se restaure. Rend False quand Ctrl+D, hors compte à
        rebours, arrête la migration avant toute restauration ; True
        sinon."""
        print(
            f"🤖 {t('will copy')} '{self.file_path}'"
            f" {t('to')} '{image_db_file_path}'"
        )
        if os.path.exists(image_db_file_path):
            replace = self.confirm(
                "💬 " + t("A file already exists, do you want to continue?"),
                default=False,
                back=True,
            )
            if replace is None:
                return False
            if not replace:
                return True
            os.remove(image_db_file_path)
        shutil.copy(self.file_path, image_db_file_path)
        return True

    def show_migration_status(self):
        """Ouvrir l'état de la migration, en plein écran.

        On ÉCRIT avant de lire : l'écran lit le fichier de progression, et
        ce qui vient de se passer n'y serait pas encore.

        Pas par `run_on_terminal` : celui-ci consigne ce qu'il lance dans
        le journal, et le journal est justement ce que cet écran montre.
        Regarder l'état polluerait alors l'état.
        """
        # Écrire seulement si l'on a quelque chose EN MÉMOIRE : l'écran
        # de statistiques est ouvert avant que la progression ne soit
        # chargée, et `write_config` y échouerait sur un attribut absent.
        # Sans rien en mémoire, le fichier sur disque est déjà la vérité.
        if getattr(self, "dct_progression", None):
            self.write_config()
        subprocess.call(
            f"{PYTHON_BIN} ./script/todo/migration_status.py",
            shell=True,
            executable="/bin/bash",
        )

    def rewind_to_chosen_step(self):
        """L'étape à rejouer, choisie par le numéro que la liste affiche,
        [1] à [5], ou par son nom (« Étape 0 »…, `step_choices`), puis
        confirmée (`confirm_rewind`) : la progression est rembobinée
        jusqu'à elle et écrite, et rend vrai. Faux sans rien écrire sur [0],
        une réponse vide ou Ctrl+D, à la liste ou à la confirmation ; une
        faute, à l'une ou à l'autre, est dite et la question revient."""
        ctx = self.resume_context(self.dct_progression)
        options, labels, names = self.step_choices(ctx)
        print()
        step = ui.choose(
            f"📍 {t('Migration in progress')}\n"
            f"💬 {t('Replay from which step? (empty to cancel)')}",
            options,
            labels=labels,
            names=names,
        )
        if step is None or not self.confirm_rewind(step):
            return False
        self.dct_progression = self.rewind_progression(
            self.dct_progression, int(step)
        )
        self.write_config()
        return True

    @staticmethod
    def rewind_progression(old_dct_progression, step):
        """Drop everything `step` and the later steps own, not just their flags.

        Dropping the « state_* » keys alone is not enough. The chosen step
        replays, then the ones after it run on the previous course's
        leftovers: the per-bump answers of step 4 — `config_state_4_*`, one
        entry per version bump — are still there, so the questions are not
        asked again and the work is taken for decided.

        So ownership is declared rather than guessed: GLOBAL_PROGRESSION_KEY
        survives everything, STEP_OWNED_KEY and the « state_<n>_ » prefixes
        say the rest. A key belonging to no one is progress by default and
        goes: a replay that keeps an unknown leftover is the very defect
        above, and `test_todo_upgrade_steps` fails on any unclassified key.
        """
        dct_kept = {}
        for key, value in old_dct_progression.items():
            if key in GLOBAL_PROGRESSION_KEY:
                dct_kept[key] = value
                continue
            index = flag_step(key)
            if index is not None and index < step:
                dct_kept[key] = value
        # The module search fills an in-memory dict the later steps rely on;
        # it must run again even when step 0 itself is kept.
        dct_kept["state_0_search_missing_module"] = False
        print(
            f"⏪ {t('Replaying from step')} {step} —"
            f" {t(dict(MIGRATION_STEP)[step])}"
        )
        return dct_kept

    def on_file_selected(self, file_path):
        self.file_path = file_path
        todo_file_browser.exit_program()

    def on_dir_selected(self, dir_path):
        self.dir_path = dir_path
        todo_file_browser.exit_program()

    def execute_module_upgrade(self):
        """Execute › Code › Upgrade Module : migrer le code d'un module, des
        modules d'un dépôt ou d'un répertoire pris au navigateur, d'une
        version d'Odoo à une autre, palier par palier. Chaque choix suit
        les règles d'un sélecteur ; [0], Ctrl+D, ou une réponse vide d'un
        choix sans défaut reviennent avant que le checkout change de
        version d'Odoo ou que rien ne soit migré, comme un nom de module
        vide, et Ctrl+D au nom du module ou au chemin. Une pause suit chaque
        palier, le dernier compris (`pause`) ; MigrationStop levée dans un
        palier, après `switch_odoo`, arrête la migration en disant sur
        quelle version le checkout est resté. Levée au menu d'erreur de
        `switch_odoo`, elle remonte sans version : `switch_odoo` ne dit pas
        laquelle de ses deux commandes a échoué, ni donc si la bascule a eu
        lieu."""
        print(t("Welcome to the Odoo module upgrade with ERPLibre") + " 🤖")

        if os.path.exists(UPGRADE_DATABASE_CONFIG_LOG):
            with open(UPGRADE_DATABASE_CONFIG_LOG, "r") as f:
                try:
                    old_dct_progression = json.load(f)
                    self.dct_progression = old_dct_progression
                    self.lst_command_executed = old_dct_progression.get(
                        "command_executed"
                    )
                except json.decoder.JSONDecodeError:
                    print(
                        f'⚠️ The config file "{UPGRADE_DATABASE_CONFIG_LOG}" is invalid, ignore it.'
                    )

        choisi = self._module_upgrade_what()
        if choisi is None:
            return
        lst_dir_path, from_version, to_version = choisi

        # TODO ask option direct migration
        for actual_version in range(from_version, to_version):
            next_version = actual_version + 1
            if not lst_dir_path:
                lst_dir_path = self._module_upgrade_dirs(self.dir_path)
            lst_module_to_migrate_all = [
                dct_module
                for dir_path in lst_dir_path
                if (
                    dct_module := self._module_upgrade_paths(
                        dir_path, from_version, actual_version
                    )
                )
            ]
            set_path_migrate_addons = {
                dct_module["target_addons_path"]
                for dct_module in lst_module_to_migrate_all
            }
            # TODO auto detect version from
            # TODO if detect from directory, check from repo list
            # TODO detect from manifest version

            self.switch_odoo(next_version)
            try:
                self.install_OCA_odoo_module_migrator()

                self.internal_module_upgrade(
                    next_version, lst_module_to_migrate_all, []
                )

                for commit_path in set_path_migrate_addons:
                    cmd = f"./script/code/git_commit_migration_addons_path.py --path {commit_path} --odoo_version {next_version}.0"
                    self.todo_upgrade_execute(cmd)
                print(set_path_migrate_addons)
                self.pause(
                    f"💬 {t('Validate the git commits on the repositories')}"
                )
            except MigrationStop:
                arret = t("Stopped. The checkout is on odoo%s.0.")
                print(f"\n⏹ {arret % next_version}")
                return

    def _module_upgrade_what(self):
        """Ce qu'Upgrade Module migre : (modules, version de départ,
        version d'arrivée), les modules une liste de [nom, chemin], vide
        quand ils se lisent palier par palier sous `self.dir_path`. None
        quand on y renonce : [0], Ctrl+D ou une réponse vide sans défaut à
        un choix, Ctrl+D au chemin, un navigateur quitté sans répertoire,
        un chemin qui n'existe pas ou qui nomme un fichier, ou None de
        `_module_upgrade_by_name`.
        Le navigateur s'ouvre pour le défaut, pour un « Path » vide et pour
        un module trouvé par son nom sans chemin.
        """
        status = ui.choose(
            f"💬 {t('What do you migrate?')}",
            ["module", "repo", "browse"],
            default="browse",
            labels=[t("One module"), t("One repo"), t("Directory browser")],
        )
        if status == "module":
            status = ui.choose(
                f"💬 {t('Find the module by:')}",
                ["path", "name"],
                default="path",
                labels=[t("Path"), t("Name")],
            )
        lst_dir_path, versions = [], None
        if status == "name":
            # Une instance réutilisée garde le répertoire de son appel
            # précédent, qui ne vaut pas pour un module trouvé par son nom :
            # présent sans chemin, il passe par le navigateur.
            self.dir_path = None
            choisi = self._module_upgrade_by_name()
            if choisi is None:
                return None
            lst_dir_path, versions = choisi
        elif status in ("path", "repo"):
            try:
                self.dir_path = ui.ask(f"💬 {t('Path')} : ").strip()
            except EOFError:
                return None
        elif status == "browse":
            self.dir_path = None
        else:
            return None

        if not self.dir_path and not lst_dir_path:
            initial_dir = os.getcwd()

            file_browser = todo_file_browser.FileBrowser(
                initial_dir, self.on_dir_selected, open_dir=True
            )
            file_browser.run_main_frame()
            # Le navigateur quitté sans choix laisse `dir_path` vide ou à
            # None ; None ferait lever TypeError à `os.path.exists`.
            if not self.dir_path:
                return None

        if not lst_dir_path and not os.path.exists(self.dir_path):
            _logger.error(f"Path '{self.dir_path}' not exists.")
            return None
        if not lst_dir_path and not os.path.isdir(self.dir_path):
            print(t("Not a directory: ") + self.dir_path)
            return None

        if versions is None:
            versions = self._module_upgrade_versions()
            if versions is None:
                return None
        return lst_dir_path, *versions

    def _module_upgrade_by_name(self):
        """Le module d'Upgrade Module choisi par son nom : (modules,
        (version de départ, version d'arrivée)), après avoir basculé le
        checkout sur la version de départ pour y chercher le module. None,
        avant toute bascule, sur Ctrl+D ou un nom vide, puis sur [0],
        Ctrl+D ou une réponse vide aux versions ; None aussi, une fois la
        bascule faite, quand le module manque, est en double ou en erreur,
        ce qui se dit.
        """
        try:
            module_name = ui.ask(f"💬 {t('Module name')} : ").strip().lower()
        except EOFError:
            return None
        # Un nom vide ne désigne aucun module : rien à basculer.
        if not module_name:
            return None
        versions = self._module_upgrade_versions()
        if versions is None:
            return None
        self.switch_odoo(versions[0])
        # TODO detect path
        (
            lst_module_missing,
            lst_module_duplicate,
            lst_module_exist,
            lst_module_error,
        ) = self.check_addons_exist([module_name], get_all_info=True)
        if lst_module_missing or lst_module_duplicate or lst_module_error:
            if lst_module_missing:
                print(f"Missing list : {lst_module_missing}")
            if lst_module_duplicate:
                print(f"Duplicate list : {lst_module_duplicate}")
            if lst_module_error:
                print(f"Error list : {lst_module_error}")
            return None
        return list(lst_module_exist), versions

    @staticmethod
    def _module_upgrade_dirs(dir_path):
        """Les modules de `dir_path`, une liste de [nom, chemin] : lui-même
        s'il porte un manifeste, sinon chacun de ses sous-répertoires qui
        en porte un."""
        if os.path.exists(os.path.join(dir_path, "__manifest__.py")):
            return [[os.path.basename(dir_path), dir_path]]
        return [
            [a, os.path.join(dir_path, a)]
            for a in os.listdir(dir_path)
            if os.path.exists(os.path.join(dir_path, a, "__manifest__.py"))
        ]

    @staticmethod
    def _module_upgrade_paths(dir_path, from_version, actual_version):
        """Les chemins d'un module, `dir_path` ([nom, chemin], le chemin
        sous odoo<from_version>.0), pour le palier qui part
        d'`actual_version` : les sources sous odoo<actual_version>.0, les
        cibles sous la version suivante. None quand la source n'a pas de
        manifeste."""
        next_version = actual_version + 1
        source_manifest_path = os.path.join(
            dir_path[1], "__manifest__.py"
        ).replace(f"odoo{from_version}.0", f"odoo{actual_version}.0")
        if not os.path.exists(source_manifest_path):
            return None
        source_module_path = dir_path[1].replace(
            f"odoo{from_version}.0", f"odoo{actual_version}.0"
        )
        source_addons_path = os.path.dirname(dir_path[1]).replace(
            f"odoo{from_version}.0", f"odoo{actual_version}.0"
        )
        return {
            "source_module_path": source_module_path,
            "source_manifest_path": source_manifest_path,
            "source_addons_path": source_addons_path,
            "target_module_path": source_module_path.replace(
                f"odoo{actual_version}.0", f"odoo{next_version}.0"
            ),
            "target_manifest_path": source_manifest_path.replace(
                f"odoo{actual_version}.0", f"odoo{next_version}.0"
            ),
            "target_addons_path": source_addons_path.replace(
                f"odoo{actual_version}.0", f"odoo{next_version}.0"
            ),
            "module_name": dir_path[0],
            "source_version_odoo": actual_version,
            "target_version_odoo": next_version,
        }

    @staticmethod
    def _module_upgrade_versions():
        """(version de départ, version d'arrivée) d'Upgrade Module, deux
        entiers de 12 à 18, l'arrivée offerte parmi les versions qui
        suivent le départ ; chacune se choisit par son numéro ou par la
        version affichée. None sur [0], une réponse vide ou Ctrl+D à l'une
        des deux questions."""
        versions = [str(version) for version in range(12, 19)]
        depart = ui.choose(f"💬 {t('From odoo version')} :", versions[:-1])
        if depart is None:
            return None
        suivantes = versions[versions.index(depart) + 1 :]
        arrivee = ui.choose(f"💬 {t('To odoo version')} :", suivantes)
        if arrivee is None:
            return None
        return int(depart), int(arrivee)

    def internal_module_upgrade(
        self,
        next_version,
        lst_module_to_migrate_all,
        lst_path_git_clone_migrate,
    ):
        """Migre le code de `lst_module_to_migrate_all` vers `next_version`
        (odoo_module_migrate), puis, vers 17 et 18, ses vues. Une pause
        (`pause`) suit chaque lot de commandes et précède celui des vues :
        MigrationStop sur [0], et sur Ctrl+D hors compte à rebours, avant
        la commande suivante. Appelée par Upgrade Module et par le palier G
        de la migration de base."""
        # Chaque lancement recopie le code des modules par-dessus la cible :
        # un arrêt à l'une des pauses qui suivent la copie perd les
        # corrections qui n'ont pas eu leur commit.
        again = (
            ". "
            + t(
                "Stopping here copies the module code again on the next"
                " run: commit your fixes first."
            )
            if lst_module_to_migrate_all
            else ""
        )
        has_cmd = False
        cmd_parallel = "parallel :::"
        for dct_module in lst_module_to_migrate_all:
            target_addons_path = dct_module.get("target_addons_path")
            source_addons_path = dct_module.get("source_addons_path")
            module_name = dct_module.get("module_name")
            source_version_odoo = f"{dct_module.get('source_version_odoo')}.0"
            target_version_odoo = f"{dct_module.get('target_version_odoo')}.0"
            source_module_path_to_copy = dct_module.get("source_module_path")
            # Prepare git environment for target
            if target_addons_path not in lst_path_git_clone_migrate:
                lst_path_git_clone_migrate.append(target_addons_path)
                self.check_and_clone_source_to_target_migration_code(
                    next_version,
                    source_addons_path,
                    target_addons_path,
                )

            cmd_migration = (
                f"echo 'odoo_module_migrate {module_name}' && "
                f"cp -r {source_module_path_to_copy} {target_addons_path} && "
                f"cd {PATH_OCA_ODOO_MODULE_MIGRATOR} && "
                f"source {VENV_NAME_MODULE_MIGRATOR}/bin/activate && "
                f"python -m odoo_module_migrate --directory {target_addons_path} --modules {module_name} "
                f"--init-version-name {source_version_odoo} --target-version-name {target_version_odoo} "
                f"--no-commit && "
                f"cd ~- "
                # f"cp -r {source_module_path_to_copy} {target_module_path_to_copy} && "
                # f"cd {target_module_path_to_copy} && git commit -am '[MIG] {module_name}: Migration to {target_version_odoo}' && cd ~-"
            )
            cmd_parallel += f' "{cmd_migration}"'
            has_cmd = True

        if lst_module_to_migrate_all:
            if has_cmd:
                self.todo_upgrade_execute(cmd_parallel)
                print("List of path with migrate code :")
                print(lst_path_git_clone_migrate)
                print("ℹ To show repo status :\nmake repo_show_status")
                self.pause(f"💬 {t('Check the migrated code')}{again}")

            # source_module_path = dct_module_result.get(
            #     "source_module_path"
            # )
            # if not source_module_path:
            #     _logger.error(
            #         f"Missing source module path '{source_module_path}'"
            #     )
            # else:
            #     if os.path.exists(
            #         os.path.join(source_module_path, ".git")
            #     ):
            #         self.todo_upgrade_execute(
            #             f"cd '{source_module_path}' && git stash && cd ~-",
            #         )
            #
            # target_module_path = dct_module_result.get(
            #     "target_module_path"
            # )
            # if not target_module_path:
            #     _logger.error(
            #         f"Missing target module path '{target_module_path}'"
            #     )
            # else:
            #     # TODO check if has file to commit
            #     self.todo_upgrade_execute(
            #         f"cd '{target_module_path}' && git commit -am '[MIG] {len(lst_module_to_migrate_all)} modules: Migration to {next_version}' && cd ~-",
            #     )

        # TODO copie to next odoo version
        #  do commit and continue
        #  continue migration to loop

        if next_version in [18]:
            # TODO need odoo 18, validate python version without switch
            self.pause(
                f"💬 {t('Validate that the repo is ready to run')}"
                f" views_migration_18{again}"
            )
            # Apply modification with views_migration_18
            has_cmd = False
            # cmd_serial = ""
            cmd_parallel = "parallel :::"
            for path_git_clone_migrate in lst_path_git_clone_migrate:
                cmd_migration = (
                    f"echo 'views_migration_18 {path_git_clone_migrate}' && "
                    f"./.venv.odoo18.0_python3.12.16/bin/python ./script/code/odoo_upgrade_code_with_dir_module.py --path {path_git_clone_migrate}"
                )
                cmd_parallel += f' "{cmd_migration}"'
                # cmd_serial += f"{cmd_migration};"
                has_cmd = True

            if has_cmd:
                # self.todo_upgrade_execute(
                #     cmd_serial
                # )
                self.todo_upgrade_execute(cmd_parallel)
                print("List of module with migration 18 :")
                print(lst_module_to_migrate_all)
                print("ℹ To show repo status :\nmake repo_show_status")
                self.pause(f"💬 {t('Check the migrated code')} (18){again}")

        if next_version == 17:
            self.pause(
                f"💬 {t('Validate that the repo is ready to run')}"
                f" views_migration_17{again}"
            )
            # Apply modification with views_migration_17
            has_cmd = False
            cmd_serial = ""
            cmd_parallel = "parallel :::"
            for dct_module in lst_module_to_migrate_all:
                database_migration_17_name = (
                    f"migration_odoo_{next_version}_{str(uuid4())[:6]}"
                )
                module_name = dct_module.get("module_name")
                cmd_migration = (
                    f"echo 'views_migration_17 {module_name}' && "
                    f"./run.sh -d {database_migration_17_name} -i {module_name} --load=base,web,views_migration_17 --dev upgrade --no-http --stop-after-init"
                )
                cmd_parallel += f' "{cmd_migration}"'
                cmd_serial += f"{cmd_migration};"
                has_cmd = True

            if has_cmd:
                # self.todo_upgrade_execute(
                #     cmd_serial
                # )
                self.todo_upgrade_execute(cmd_parallel)
                print("List of module with migration 17 :")
                print(lst_module_to_migrate_all)
                print("ℹ To show repo status :\nmake repo_show_status")
                self.pause(f"💬 {t('Check the migrated code')} (17){again}")

    def execute_odoo_upgrade(self):
        # TODO update dev environment for git project
        # TODO Redeploy new production after upgrade
        # 2 upgrades version = 5 environnement. 0-prod init, 1-dev init, 2-dev01, 3-dev02, 4-prod final
        print(t("Welcome to the Odoo database upgrade with ERPLibre") + " 🤖")
        self.prompt_auto_execute()
        self.lst_command_executed = []
        self.dct_module_per_version = {}
        self.dct_module_per_dct_version_path = {}
        run = types.SimpleNamespace()
        use_tui = self._upgrade_interface()
        if use_tui is None:
            return
        if not self._upgrade_resume(use_tui):
            return
        if not self._upgrade_backup_file(run):
            return
        self._upgrade_target(run)
        self._upgrade_bounds(run)

        # ⚠️ ℹ 💬 ❗ 🔷 ✨ 🟦 🔹 🔵 ⟳ ⧖ ⚙ ✔ ✅ ❌ ⏵ ⏸ ⏹ ◆ ◇ … ➤ ⚑ ★ ☆ ☰ ⬍ ⍟ ⊗ ⌘ ⏻ ⍰
        if not self._upgrade_step0(run):
            return

        self._begin_step("1 - Import database from zip")

        self._step1_database_name(run)
        self._step1_neutralize_gate(run)
        if not self._step1_restore(run):
            return

        self._step1_update_before(run)
        self._step1_neutralize(run)
        self._step1_modules(run)
        self._upgrade_step2(run)
        self._upgrade_step3()
        bump = self._upgrade_step4(run)
        if bump is None:
            return
        self._upgrade_finish(bump.database_name_upgrade)

    def _upgrade_interface(self):
        """Le choix d'interface de la migration (`ask_ui`), l'écran de
        statistiques rouvert autant de fois qu'on le choisit. Rend
        `use_tui`, vrai pour l'interface Textual, ou None quand le choix
        est annulé : la migration s'arrête ici."""
        # L'écran de statistiques ne fait rien : on y revient autant de fois
        # qu'on veut, et on repose ensuite le choix d'interface.
        while True:
            interface = self.ask_ui()
            if interface is None:
                return None
            if interface != "stats":
                return interface == "tui"
            self.show_stats()

    def _upgrade_resume(self, use_tui):
        """La reprise d'une migration en cours, quand le fichier de
        progression en porte une : `prompt_resume` rend la progression qui
        remplace `dct_progression`, réécrite quand la reprise l'a changée.
        Rend False quand la reprise est abandonnée : la migration s'arrête
        ici ; True sinon."""
        if os.path.exists(UPGRADE_DATABASE_CONFIG_LOG):
            old_dct_progression = self.read_progression()
            if old_dct_progression:
                resumed = self.prompt_resume(old_dct_progression, use_tui)
                if resumed is None:
                    return False
                self.dct_progression, changed = resumed
                if changed:
                    self.write_config()
            elif use_tui:
                print(f"ℹ️  {t('No migration in progress to resume.')}")
        elif use_tui:
            print(f"ℹ️  {t('No migration in progress to resume.')}")
        return True

    def _upgrade_backup_file(self, run):
        """La sauvegarde à migrer : `migration_file` de `dct_progression`
        quand il y est, sinon un chemin tapé, le navigateur de fichiers ou
        un téléchargement de la production, écrit ensuite dans
        `migration_file` ; un `migration_file` vide se traite comme absent.
        Pose `self.file_path`, et sur `run` le nom de base proposé
        (`default_database_name`), le manifeste du zip
        (`json_manifest_file_1`) et sa version d'Odoo
        (`odoo_actual_version`). Rend False quand le téléchargement
        échoue : la migration s'arrête ici ; True sinon. MigrationStop sur
        Ctrl+D au chemin et sur le navigateur quitté sans fichier, avant
        d'écrire `migration_file`."""
        default_database_name = "test"
        self.file_path = self.dct_progression.get("migration_file")
        if not self.file_path:
            print("")
            print(t("Select the zip file of your database backup."))

            try:
                self.file_path = self.ask(
                    f"💬 {t('Give the path of the file, or empty to use a file')}"
                    f" {t('browser, or type')} 'remote'"
                    f" {t('to download from production')} : "
                )
            except EOFError:
                raise MigrationStop() from None
            if not self.file_path.strip():
                self.file_path = None
            if not self.file_path:
                initial_dir = os.path.join(os.getcwd(), "image_db")
                file_browser = todo_file_browser.FileBrowser(
                    initial_dir, self.on_file_selected
                )
                file_browser.run_main_frame()
            elif self.file_path == "remote":
                status, self.file_path, default_database_name = (
                    self.todo.db_manager.download_database_backup_cli()
                )
                if status:
                    _logger.error(
                        t(
                            "Cannot retrieve the database from remote, please"
                            " retry the migration."
                        )
                    )
                    return False

            if not self.file_path:
                raise MigrationStop()
            self.dct_progression["migration_file"] = self.file_path
            self.write_config()

        # Le téléchargement distant a déjà nommé la base — le serveur sait
        # mieux que le nom du fichier. Sinon, c'est le fichier qui parle.
        if default_database_name == "test" and self.file_path:
            default_database_name = database_name_from_file(
                self.file_path, default_database_name
            )

        print(f"✅ {t('Open file')} {self.file_path}")
        with zipfile.ZipFile(self.file_path, "r") as zip_ref:
            manifest_file_1 = zip_ref.open("manifest.json")
        json_manifest_file_1 = json.load(manifest_file_1)
        odoo_actual_version = json_manifest_file_1.get("version")
        print(f"✅ {t('Detected Odoo CE version')} '{odoo_actual_version}'.")
        run.default_database_name = default_database_name
        run.json_manifest_file_1 = json_manifest_file_1
        run.odoo_actual_version = odoo_actual_version
        return True

    def _upgrade_target(self, run):
        """La version d'Odoo visée : `target_odoo_version` de
        `dct_progression` quand il y est, sinon choisie (`self.choose`)
        parmi les versions du catalogue plus hautes que
        `run.odoo_actual_version`, la plus haute par défaut, puis écrite
        dans `target_odoo_version`. MigrationStop sur [0], sur Ctrl+D hors
        compte à rebours et, quand aucune version n'est plus haute, sur
        Entrée ou l'échéance : rien n'est alors écrit. Pose sur `run`
        `odoo_target_version` et `lst_version_installed`, les
        environnements Odoo déjà installés."""
        lst_version, lst_version_installed, _installed = get_odoo_version()
        if "target_odoo_version" in self.dct_progression:
            odoo_target_version = self.dct_progression["target_odoo_version"]
        else:
            lst_odoo_version = [
                a.get("odoo_version")
                for a in lst_version
                if float(a.get("odoo_version"))
                > float(run.odoo_actual_version)
            ]
            # La plus haute se COMPARE, elle ne se lit pas au bout de la
            # liste : l'ordre du catalogue n'est pas une garantie, et
            # « 9.0 » se trie après « 18.0 » en chaînes.
            odoo_target_version = self.choose(
                f"💬 {t('Which version do you want to upgrade to?')}",
                lst_odoo_version,
                default=max(lst_odoo_version, key=float, default=None),
            )
            if odoo_target_version is None:
                raise MigrationStop()
            self.dct_progression["target_odoo_version"] = odoo_target_version
            self.write_config()
        run.odoo_target_version = odoo_target_version
        run.lst_version_installed = lst_version_installed

    def _upgrade_bounds(self, run):
        """Les paliers, de `run.odoo_actual_version` à
        `run.odoo_target_version` : pose sur `run` `start_version`,
        `end_version` et `range_version`, la version de départ de chaque
        palier. Range les modules de la sauvegarde dans
        `dct_progression` (`dct_module_per_version`,
        `lst_module_per_version_origin`) sans l'écrire sur disque, et
        affiche la documentation d'OpenUpgrade de chaque palier."""
        # Search nb diff to use range
        start_version = int(float(run.odoo_actual_version))
        end_version = int(float(run.odoo_target_version))
        range_version = range(start_version, end_version)
        lst_module = sorted(
            list(set(run.json_manifest_file_1.get("modules").keys()))
        )
        self.dct_module_per_version[start_version] = lst_module
        self.dct_progression["dct_module_per_version"] = (
            self.dct_module_per_version
        )
        self.dct_progression["lst_module_per_version_origin"] = lst_module
        # TODO need support minor version, example 18.2, the .2 (no need for OCE OCB)

        print(f"✨ {t('Documentation for this version')} :")
        # TODO Generate it locally and show it if asked

        for next_version in range_version:
            print(
                f"https://oca.github.io/OpenUpgrade/coverage_analysis/modules{next_version * 10}-{(next_version + 1) * 10}.html"
            )
        run.start_version = start_version
        run.end_version = end_version
        run.range_version = range_version

    def _upgrade_step0(self, run):
        """Étape 0, l'environnement. Installe, chacun sur un oui
        (`make install_odoo_<version>`), les environnements Odoo des
        paliers (`run.range_version`) absents de
        `run.lst_version_installed`, écrit `state_0_install_odoo`, puis
        bascule le checkout sur `run.odoo_actual_version` ; y cherche
        ensuite les modules de la sauvegarde (`run.json_manifest_file_1`,
        `check_addons_exist`), écrit dans `dct_progression` les manquants,
        les présents et les doublons avec leurs comptes, puis
        `state_0_search_missing_module`. L'installation est sautée quand
        `dct_progression` porte `state_0_install_odoo`, la recherche quand
        il porte `state_0_search_missing_module` ; l'installation et la
        bascule le sont aussi quand l'étape 4 a été atteinte
        (`state_4_reach_open_upgrade`), ce que `run` garde dans
        `is_state_4_reach_open_upgrade`. Rend False quand une installation
        est refusée ou ne laisse pas de version active
        (`FILENAME_ODOO_VERSION`), ou quand la suite est refusée malgré
        des modules manquants ou en double : la migration s'arrête ici ;
        True sinon."""
        self._begin_step("0 - Inspect zip")
        print(f"✅ -> {t('Search the Odoo version')}")
        print(f"✅ -> {t('Find the right environment, read the .zip file')}")

        is_state_4_reach_open_upgrade = self.dct_progression.get(
            "state_4_reach_open_upgrade"
        )

        if not is_state_4_reach_open_upgrade and not self.dct_progression.get(
            "state_0_install_odoo"
        ):
            lst_diff_version = sorted(
                list(
                    set([f"odoo{a}.0" for a in run.range_version]).difference(
                        set(run.lst_version_installed)
                    )
                )
            )
            for odoo_version_to_install in lst_diff_version:
                iter_range_version = odoo_version_to_install.replace(
                    "odoo", ""
                ).replace(".0", "")
                if not self.confirm(
                    "💬 "
                    + t("Would you like to install '%s'?")
                    % odoo_version_to_install,
                    default=False,
                ):
                    return False
                self.todo_upgrade_execute(
                    f"make install_odoo_{iter_range_version}"
                )

                if not os.path.isfile(FILENAME_ODOO_VERSION):
                    print(
                        f"⚠️ {t('You need an installed system before')}"
                        f" {t('continuing, check your Odoo installation.')}"
                    )
                    return False

        self.dct_progression["state_0_install_odoo"] = True
        self.write_config()
        # not self.dct_progression.get("state_0_switch_odoo")
        if not is_state_4_reach_open_upgrade:
            self.switch_odoo(run.odoo_actual_version)
        # self.dct_progression["state_0_switch_odoo"] = True
        # self.write_config()

        print(f"✅ -> {t('Install the environment if missing')}")

        if not self.dct_progression.get("state_0_search_missing_module"):
            self.switch_odoo(run.odoo_actual_version)
            dct_bd_modules = run.json_manifest_file_1.get("modules")
            lst_module_to_check = [a for a in dct_bd_modules.keys()]
            (
                lst_module_missing,
                lst_module_duplicate,
                lst_module_exist,
                lst_module_error,
            ) = self.check_addons_exist(lst_module_to_check, get_all_info=True)
            if not lst_module_missing:
                lst_module_missing = []
            dct_module_exist = {}
            if not lst_module_exist:
                lst_module_exist = []
            else:
                for item_lst_module_exist in lst_module_exist:
                    dct_module_exist[item_lst_module_exist[0]] = (
                        item_lst_module_exist[1].replace(os.getcwd(), ".")
                    )
            if not lst_module_duplicate:
                lst_module_duplicate = []

            lst_module_missing = sorted(list(set(lst_module_missing)))
            self.dct_progression["len_lst_module_missing"] = len(
                lst_module_missing
            )
            self.dct_progression["lst_module_missing"] = lst_module_missing
            self.dct_progression["len_dct_module_exist"] = len(
                lst_module_exist
            )
            self.dct_progression["dct_module_exist"] = dct_module_exist
            self.dct_progression["len_lst_module_duplicate"] = len(
                lst_module_duplicate
            )

            self.dct_progression["lst_module_duplicate"] = lst_module_duplicate
            self.write_config()
            if lst_module_missing or lst_module_duplicate:
                print(t("Cannot set up the environment to begin."))
                if lst_module_missing:
                    print(f"{t('Missing module')} :")
                    print(lst_module_missing)
                if lst_module_duplicate:
                    print(f"{t('Duplicate module')} :")
                    print(lst_module_duplicate)
                if not self.confirm(
                    "💬 "
                    + t(
                        "Missing or duplicate module detected at init,"
                        " do you want to continue?"
                    ),
                    default=False,
                ):
                    return False

            self.dct_progression["state_0_search_missing_module"] = True
            self.write_config()
        else:
            # TODO fill from config
            lst_module_missing = []

        print(f"✅ -> {t('Search missing modules')}")

        print(
            f"❌ -> {t('Install the missing modules, search for them or')}"
            f" {t('ask to uninstall them (can break data)')}"
        )
        run.is_state_4_reach_open_upgrade = is_state_4_reach_open_upgrade
        return True

    def _step1_database_name(self, run):
        """Le nom de la base de travail : `config_database_name` de
        `dct_progression` quand il y est, sinon tapé, ou
        `run.default_database_name` sur une réponse vide, puis écrit dans
        `config_database_name`. Pose `run.database_name`. MigrationStop
        sur Ctrl+D, avant d'écrire."""
        database_name = self.dct_progression.get("config_database_name")
        if not database_name:
            try:
                typed = self.ask(
                    f"💬 {t('Which database name do you want to work with?')}"
                    f" {t('Default')} ({run.default_database_name}) : "
                )
            except EOFError:
                raise MigrationStop() from None
            database_name = typed.strip() or run.default_database_name
            self.dct_progression["config_database_name"] = database_name
            self.write_config()
        run.database_name = database_name

    def _step1_neutralize_gate(self, run):
        """La porte de la neutralisation, tant que `dct_progression` ne porte
        pas `state_1_neutralize_database`. La réponse est celle de
        `config_state_1_neutralize` quand il y est ; sinon « Neutraliser la
        base ? », oui par défaut (`self.confirm`, lettres b et t), dont la
        réponse s'y écrit : une relance ne la repose pas, et la base reste
        celle que la restauration a créée. Sur une base déjà restaurée, le
        défaut suit son nom : oui s'il finit par « _neutralize », que seul un
        oui ajoute, non sinon. Oui ajoute « _neutralize » à `run.database_name`
        et l'écrit avec la réponse, sauf quand `config_database_suffixed` dit
        que c'est fait ou que `state_1_restore_database` dit la base déjà
        restaurée sous ce nom ; non garde le nom. MigrationStop sur Ctrl+D hors
        compte à rebours, avant d'écrire. Un nom qui finit déjà par
        « _neutralize » au premier passage est suffixé : restaurer sous lui
        supprimerait la base qui le porte. Pose `run.do_neutralize`, vrai
        quand la neutralisation est demandée."""
        progression = self.dct_progression
        do_neutralize = False
        if not progression.get("state_1_neutralize_database"):
            do_neutralize = progression.get("config_state_1_neutralize")
        if do_neutralize is None:
            # Seul un oui ajoute « _neutralize » : une base restaurée sous
            # le nom nu l'a été après un non.
            if progression.get(
                "state_1_restore_database"
            ) and not run.database_name.endswith("_neutralize"):
                do_neutralize = self.confirm(
                    f"💬 {t('Neutralize the database?')}",
                    default=False,
                    letters=self.gate_letters(),
                    back=True,
                )
            else:
                do_neutralize = self.confirm(
                    f"💬 {t('Neutralize the database?')}",
                    default=True,
                    letters=self.gate_letters(),
                    back=True,
                )
            if do_neutralize is None:
                raise MigrationStop()
            if (
                do_neutralize
                and not progression.get("config_database_suffixed")
                and not progression.get("state_1_restore_database")
            ):
                run.database_name += "_neutralize"
                progression["config_database_name"] = run.database_name
                progression["config_database_suffixed"] = True
            progression["config_state_1_neutralize"] = do_neutralize
            self.write_config()
        run.do_neutralize = do_neutralize

    def _step1_restore(self, run):
        """La restauration de la sauvegarde sous `run.database_name`
        (`db_restore.py`), neutralisée par l'outil à partir de 16.0 quand
        `run.do_neutralize` est vrai, sauf quand `dct_progression` porte
        `state_1_restore_database`, que seule une restauration réussie
        écrit. La sauvegarde est d'abord copiée dans `image_db/` quand
        elle n'y est pas (`copy_to_image_db`). Rend False quand cette
        copie arrête la migration avant toute restauration : la migration
        s'arrête ici ; True sinon, restauration en échec comprise."""
        print(f"★ {t('Working with database')} '{run.database_name}'")

        if not self.dct_progression.get("state_1_restore_database"):
            file_name = os.path.basename(self.file_path)
            image_db_file_path = os.path.join("image_db", file_name)
            if not shutil._samefile(self.file_path, image_db_file_path):
                if not self.copy_to_image_db(image_db_file_path):
                    return False

            neutralize_arg = ""
            if run.start_version >= 16 and run.do_neutralize:
                neutralize_arg = " --neutralize"

            status, cmd_executed = self.todo_upgrade_execute(
                f"./script/database/db_restore.py --database {run.database_name} --image {file_name} --ignore_cache{neutralize_arg}",
                single_source_odoo=True,
            )
            if not status:
                self.dct_progression["state_1_restore_database"] = True
                self.write_config()

        print(f"✅ -> {t('Restore the database')}")
        return True

    def _step1_update_before(self, run):
        """La mise à jour de tous les modules de `run.database_name` avant
        la neutralisation, proposée tant que `dct_progression` ne porte
        pas `state_1_update_all` (`self.confirm`, non par défaut, et pour
        Ctrl+D) : seul oui la lance. Une mise à jour réussie écrit
        `state_1_update_all`, et aussi `state_2_update_all` et
        `state_2_done_early` : elle tient lieu de celle de l'étape 2. Pose
        `run.already_update_state_1`, vrai quand elle vient de réussir."""
        already_update_state_1 = False

        if not self.dct_progression.get("state_1_update_all"):
            if self.confirm(
                "💬 "
                + t(
                    "Update all addons before neutralizing (already"
                    " neutralized by Odoo if supported)?"
                ),
                default=False,
            ):
                status, cmd_executed = self.todo_upgrade_execute(
                    f"./script/addons/update_addons_all.sh {run.database_name}",
                    single_source_odoo=True,
                )

                if not status:
                    already_update_state_1 = True
                    self.dct_progression["state_1_update_all"] = True
                    # La mise à jour de tous les modules EST l'étape 2, même
                    # faite plus tôt. Ne l'enregistrer que sous state_1 la
                    # laisserait « non démarrée » à l'écran alors qu'elle vient
                    # de tourner, et la ferait refaire entièrement à la
                    # reprise suivante — sur une grosse base, des heures.
                    self.dct_progression["state_2_update_all"] = True
                    self.dct_progression["state_2_done_early"] = True
                    self.write_config()

            print(
                f"✅ -> {t('Update the database before neutralizing, by module')}"
            )
        run.already_update_state_1 = already_update_state_1

    def _step1_neutralize(self, run):
        """La neutralisation de `run.database_name` quand
        `run.do_neutralize` est vrai : seule une neutralisation réussie
        écrit `state_1_neutralize_database`. Quand elle n'est pas
        demandée, `state_1_neutralize_database` s'écrit d'emblée."""
        print(f"✅ -> {t('Neutralize the database')}")
        if run.do_neutralize:
            status, cmd_executed = self.todo_upgrade_execute(
                f"./script/addons/update_prod_to_dev.sh {run.database_name}",
                single_source_odoo=True,
            )

            # TODO exécuter next line si status != 0 et log contient
            # psycopg2.errors.UndefinedTable: relation "discuss_channel" does not exist
            # LIGNE 1 : SELECT "discuss_channel"."id" FROM "discuss_channel" WHERE (...
            # source ./.venv.odoo18.0_python3.12.10/bin/activate && cat script/postgresql/migration/fix_migration_postgresql_17_to_postgresql_18_module_mail_nov_2025.py | ./odoo18.0/odoo/odoo-bin shell -d <base>
            # psycopg2.errors.ForeignKeyViolation: insert or update on table "discuss_channel_member" violates foreign key constraint "discuss_channel_member_channel_id_fkey"
            # DÉTAIL : Key (channel_id)=(20) is not present in table "discuss_channel".
            # ./script/database/migrate/process_backup_file.py --path_backup_zip image_db/db.zip --path_output_zip image_db/dbFIX.zip --word_to_delete discuss_channel_channel_type_not_null
            # Puis faire un retry de la commande, sinon rien

            # Only record the step when it actually succeeded. Recorded
            # unconditionally, a failed neutralization would be remembered as
            # done and skipped on resume.
            if not status:
                self.dct_progression["state_1_neutralize_database"] = True
                self.write_config()
        else:
            self.dct_progression["state_1_neutralize_database"] = True
            self.write_config()

    def _step1_modules(self, run):
        """Les modules de `run.database_name` avant la migration. Propose
        la désinstallation des thèmes tant que `dct_progression` ne porte
        pas `state_1_theme_uninstalled`, puis l'écrit. Tant que l'étape 4
        n'a pas été atteinte (`run.is_state_4_reach_open_upgrade`),
        désinstalle les modules que la version de départ
        (`run.start_version`) fait retirer et ceux de
        `config_state_1_uninstall_module`, puis installe ceux de
        `config_state_1_install_module` ; une liste non vide écrit
        `state_1_uninstall_module` ou `state_1_install_module`. Réécrit
        les deux listes de configuration dans `dct_progression`."""
        if not self.dct_progression.get("state_1_theme_uninstalled"):
            self.prompt_uninstall_theme(run.database_name)
            self.dct_progression["state_1_theme_uninstalled"] = True
            self.write_config()

        config_state_1_uninstall_module = self.dct_progression.get(
            "config_state_1_uninstall_module"
        )
        config_state_1_install_module = self.dct_progression.get(
            "config_state_1_install_module"
        )

        if not run.is_state_4_reach_open_upgrade:
            lst_module_to_uninstall, lst_uninstall_reason = (
                self.read_uninstall_module_list(
                    run.start_version, run.database_name
                )
            )
            if lst_uninstall_reason:
                print(f"✨ {t('Modules to uninstall before the migration')} :")
                self.print_uninstall_reason(lst_uninstall_reason)

            if config_state_1_uninstall_module:
                lst_module_to_uninstall = (
                    lst_module_to_uninstall + config_state_1_uninstall_module
                )

            if lst_module_to_uninstall:
                self.uninstall_from_database(
                    lst_module_to_uninstall,
                    run.database_name,
                    run.start_version,
                )
                self.dct_progression["state_1_uninstall_module"] = True
                self.write_config()

        self.dct_progression["config_state_1_uninstall_module"] = (
            config_state_1_uninstall_module
        )

        self.write_config()

        print(f"✅ -> {t('Uninstall modules')}")

        print(f"✅ -> {t('Install modules')}")
        if not run.is_state_4_reach_open_upgrade:
            lst_module_to_install = []
            if config_state_1_install_module:
                lst_module_to_install = (
                    lst_module_to_install + config_state_1_install_module
                )
            if lst_module_to_install:
                self.install_from_database(
                    lst_module_to_install, run.database_name, run.start_version
                )
                self.dct_progression["state_1_install_module"] = True
                self.write_config()
        self.dct_progression["config_state_1_install_module"] = (
            config_state_1_install_module
        )
        self.write_config()

    def _upgrade_step2(self, run):
        """Étape 2. Met à jour tous les modules de `run.database_name`
        tant qu'aucune mise à jour complète n'est faite, celle de
        `run.already_update_state_1` comprise, et écrit
        `state_2_update_all` après une mise à jour réussie. Prédit
        ensuite ce que le palier suivant (`run.start_version` + 1)
        casse : les vues COW, dont une casse annoncée ouvre une question,
        et le SCSS personnalisé, en rapport seul. Propose enfin le
        nettoyage de la base, puis la mesure des pages publiques de
        départ."""
        self._begin_step("2 - Succeed update all addons")

        if self.needs_update_all(
            self.dct_progression, run.already_update_state_1
        ):
            status, cmd_executed = self.todo_upgrade_execute(
                f"./script/addons/update_addons_all.sh {run.database_name}",
                single_source_odoo=True,
            )
            if not status:
                self.dct_progression["state_2_update_all"] = True
                self.write_config()

        # Predict the website COW views that the NEXT version bump will break.
        # A copy-on-write view freezes the structure of the module view it was
        # copied from; when that module view changes mode between two versions,
        # the copy keeps an arch written for the old mode and the upgrade dies
        # on « Element ... cannot be located in parent view ». Reporting it here
        # -- before hours of migration -- leaves time to arbitrate.
        # Only the next bump can be predicted: the modes in database describe
        # the current version.
        # Sur le terminal, sans capturer : rien ne relit cette sortie — la
        # décision se prend sur le code de retour — et la capture ferait
        # annoncer « Command returned error code: 1 » sur un rapport qui va
        # bien. 1 veut dire « des copies casseront », pas « l'outil a raté ».
        status = self.run_captured(
            f"{PYTHON_BIN} ./script/odoo/migration/check_cow_views.py"
            f" -d {run.database_name} -t odoo{run.start_version + 1}.0"
        )
        # Un avertissement qui annonce un problème et invite à arbitrer
        # appelle une question : dire « la question viendra au palier » ne
        # remplace pas la possibilité de regarder maintenant. Les copies
        # sont visibles ici, et les neutraliser ici vaut pour tous les paliers
        # — chaque base de palier est un clone de celle-ci.
        # Le code de sortie, pas le texte : 1 = des copies casseront.
        # Chercher une phrase anglaise dans la sortie rendrait cette invite
        # muette dès que l'outil parle français.
        if status == 1:
            self.prompt_cow_prediction(
                run.database_name, run.start_version + 1
            )

        # Même prédiction, autre matière : un SCSS personnalisé est lui aussi
        # une copie figée, et un palier renomme aussi des variables. Celle-ci
        # ne se voit qu'à l'écran d'une page — « Style error », sans dire quel
        # fichier ni depuis quand — et seulement une fois le palier passé.
        # Ici on PRÉDIT, on ne corrige pas : le checkout est encore sur la
        # version d'avant, et reset_asset n'existe qu'à partir de 13.0.
        # Appliquer depuis là lève « KeyError: 'web_editor.assets' » — c'est
        # arrivé sur une vraie migration, et l'échec est passé pour un
        # succès. La correction est proposée après le palier, plus bas.
        # « --report-only » éteint l'invite de l'outil : rien ici
        # n'attend de réponse, tout est bon à garder.
        self.run_captured(
            f"{PYTHON_BIN} ./script/odoo/migration/check_stale_scss.py"
            f" -d {run.database_name} -t odoo{run.start_version + 1}.0 --report-only"
        )

        # La mesure de DÉPART. Sans elle, une page qui rendait déjà 500 avant
        # la migration se lit comme un dégât de la migration, et l'on cherche
        # des heures du côté du palier.
        # Le nettoyage AVANT la mesure : interroger les pages sur une base
        # encombrée fait chercher des pannes dans des restes, et le nettoyage
        # en répare une partie de lui-même.
        self.prompt_database_cleanup(run.database_name)
        self.prompt_smoke_public_url(run.database_name, baseline=True)

    def _upgrade_step3(self):
        """Étape 3. Écrit `state_3_install_clean_database` et
        `state_3_clean_database` tant que `dct_progression` ne porte pas
        le second (le nettoyage se fait à l'étape 2), puis installe
        l'outil de migration du code de l'OCA quand il manque."""
        self._begin_step("3 - Clean up database before data migration")

        # Le nettoyage est fait à l'étape 2, par l'outil, et il pose lui-même
        # le module s'il manque. Redemander ici « avez-vous fini de nettoyer
        # dans l'interface ? » ferait faire à la main ce qui vient d'être
        # fait — et l'installation qui suivait arrivait APRÈS l'usage.
        if not self.dct_progression.get("state_3_clean_database"):
            self.dct_progression["state_3_install_clean_database"] = True
            self.dct_progression["state_3_clean_database"] = True
            self.write_config()

        self.install_OCA_odoo_module_migrator()

    def _upgrade_step4(self, run):
        """Étape 4, un palier par version de `bump.lst_next_version`,
        de A à I. Prépare l'état des paliers (`_bump_state`), puis
        enchaîne leurs méthodes ; seule la marque F s'écrit ici. Rend
        `bump`, ou None quand un palier arrête la migration : le clone
        (B), le correctif (H) ou OpenUpgrade (I) échoue. MigrationStop
        remonte, le checkout rendu à la version du palier quand l'arrêt
        vient de la suppression des modules manquants (F)."""
        self._begin_step("4 - Upgrade version with OpenUpgrade")

        bump = self._bump_state(run)
        for index, next_version in enumerate(bump.lst_next_version):
            self._bump_analyse(run, bump, index, next_version)
            if not self._bump_clone(run, bump, index, next_version):
                return None
            self._bump_uninstall(run, bump, index, next_version)
            self._bump_install(bump, index, next_version)
            self._bump_switch(bump, index, next_version)

            # A à E et G à I se marquent dans leurs méthodes, F ici : sa
            # marque s'écrit même quand la reprise saute la suite du palier.
            self.add_comment_progression(
                f"4.{index}.F - Search missing module"
            )

            if not bump.lst_module_search_missing_module[index]:
                self._bump_search_missing(bump, next_version)
                # if lst_module_missing_next_version and not lst_module_to_migrate:
                if bump.lst_module_missing_next_version:
                    self._bump_missing_choice(bump, next_version)
                    try:
                        self._bump_delete_missing(
                            run, bump, index, next_version
                        )
                        self._bump_code_to_migrate(bump, index, next_version)
                    except MigrationStop:
                        # Ces deux méthodes travaillent sur la version
                        # précédente. La progression tient la bascule E pour
                        # faite : sans ce retour, la relance chercherait les
                        # modules manquants dans le code de la précédente.
                        self.switch_odoo(next_version)
                        raise

                bump.lst_module_search_missing_module[index] = True
                self.dct_progression["state_4_search_missing_module"] = (
                    bump.lst_module_search_missing_module
                )
                self.write_config()
            self._bump_migrate_code(bump, index, next_version)

            if not self._bump_fix_code(bump, index, next_version):
                return None
            if not self._bump_migrate_database(bump, index, next_version):
                return None

        #
        # waiting_input = self.ask("💬 Press any keyboard key to continue...")
        print("")
        return bump

    def _bump_state(self, run):
        """Prépare l'étape 4 : écrit `state_4_reach_open_upgrade` dans
        `dct_progression`, l'enregistre, et rend `bump`, l'état que les
        paliers se passent. `bump.lst_next_version` porte les versions de
        `run.start_version + 1` à `run.end_version`, et
        `bump.lst_database_name_upgrade` le nom de la base de chacune.
        Les neuf listes d'état des paliers sont celles de
        `dct_progression` quand une reprise les y trouve, SANS copie :
        cocher une case du palier la coche aussi là. Sinon elles ont une
        case par version ; celle de la suite du palier I, posée aussitôt
        dans `dct_progression`, est alors cochée là où la migration du
        palier est consignée : une progression qui n'a pas cette liste a
        fini la suite de ses paliers migrés. Celles des bascules, des
        migrations et de la suite du palier I s'allongent de l'écart
        entre leur longueur et le nombre de versions.
        `bump.database_name_upgrade` vaut None, et trois listes de modules
        partent vides ; les paliers les remplissent."""
        bump = types.SimpleNamespace()
        self.dct_progression["state_4_reach_open_upgrade"] = True
        self.write_config()
        bump.lst_next_version = [
            a for a in range(run.start_version + 1, run.end_version + 1)
        ]
        bump.lst_database_name_upgrade = [
            f"{run.database_name}_upgrade_{str(a)}"
            for a in bump.lst_next_version
        ]
        # Les cases cochées des paliers, une par version.
        bump.lst_clone_odoo = self.dct_progression.get(
            "state_4_clone_odoo_lst", [False] * len(bump.lst_next_version)
        )
        bump.lst_switch_odoo = self.dct_progression.get(
            "state_4_switch_odoo_lst", [False] * len(bump.lst_next_version)
        )
        bump.lst_module_migrate_odoo = self.dct_progression.get(
            "state_4_module_migrate_odoo_lst",
            [False] * len(bump.lst_next_version),
        )
        bump.lst_module_uninstall_module = self.dct_progression.get(
            "state_4_uninstall_module", [False] * len(bump.lst_next_version)
        )
        bump.lst_module_install_module = self.dct_progression.get(
            "state_4_install_module", [False] * len(bump.lst_next_version)
        )
        bump.lst_module_search_missing_module = self.dct_progression.get(
            "state_4_search_missing_module",
            [False] * len(bump.lst_next_version),
        )

        nb_missing_value_switch_odoo = abs(
            len(bump.lst_switch_odoo) - len(bump.lst_next_version)
        )
        if nb_missing_value_switch_odoo:
            bump.lst_switch_odoo += [False] * nb_missing_value_switch_odoo

        # Une case par version, `[]` tant que son palier n'a rien
        # consigné : la commande d'OpenUpgrade (I), le fichier de
        # correction (H).
        bump.lst_upgrade_odoo = self.dct_progression.get(
            "state_4_upgrade_odoo_lst", [[]] * len(bump.lst_next_version)
        )
        bump.lst_fix_migration_odoo = self.dct_progression.get(
            "state_4_fix_migration_odoo_lst", [[]] * len(bump.lst_next_version)
        )
        nb_missing_value_upgrade_odoo = abs(
            len(bump.lst_upgrade_odoo) - len(bump.lst_next_version)
        )
        if nb_missing_value_upgrade_odoo:
            bump.lst_upgrade_odoo += [[]] * nb_missing_value_upgrade_odoo
        bump.lst_after_upgrade = self.dct_progression.setdefault(
            "state_4_after_upgrade_lst",
            [bool(done) for done in bump.lst_upgrade_odoo],
        )
        bump.lst_after_upgrade += [False] * (
            len(bump.lst_next_version) - len(bump.lst_after_upgrade)
        )

        bump.database_name_upgrade = None
        bump.lst_module_missing_next_version = []
        bump.lst_module_to_delete = []
        bump.lst_module_to_delete_last_version = []
        return bump

    def _bump_analyse(self, run, bump, index, next_version):
        """Ouvre le palier `index`, vers `next_version`. Reporte les
        modules à supprimer du palier précédent dans
        `bump.lst_module_to_delete_last_version`, vide
        `bump.lst_module_to_delete`, puis marque le palier et son étape A
        au journal. La base de départ, `bump.last_database_name`, est
        `run.database_name` au premier palier, la base du palier
        précédent ensuite ; `bump.database_name_upgrade` devient celle de
        ce palier. Vide les modules à désinstaller et à installer, pose
        dans `bump.lst_module_to_analyse` les modules de la version
        précédente sous leur nom de `next_version`, et écrit leur liste
        triée sous `dct_module_per_version` de `dct_progression`, sans
        l'enregistrer."""
        # Reinit the list
        bump.lst_module_to_delete_last_version.extend(
            bump.lst_module_to_delete
        )
        bump.lst_module_to_delete = []

        self.add_comment_progression(
            f"4.{index} - Ready to work with version {next_version}"
        )
        self.add_comment_progression(
            f"4.{index}.A - Search updated module list to next version"
        )

        if not bump.database_name_upgrade:
            bump.last_database_name = run.database_name
        else:
            bump.last_database_name = bump.database_name_upgrade
        bump.database_name_upgrade = bump.lst_database_name_upgrade[index]
        bump.lst_module_to_uninstall = []
        bump.lst_module_to_install = []
        bump.lst_module_to_analyse = self.get_rename_module(
            self.dct_module_per_version[next_version - 1],
            next_version,
        )
        self.dct_module_per_version[next_version] = sorted(
            list(set(bump.lst_module_to_analyse))
        )
        self.dct_progression["dct_module_per_version"] = (
            self.dct_module_per_version
        )

    def _bump_clone(self, run, bump, index, next_version):
        """Palier B : la base de `next_version`. Marque son étape B au
        journal. Crée le dossier des addons de la version s'il manque. Tant que
        `bump.lst_clone_odoo[index]` n'est pas cochée, active la version
        précédente, supprime `bump.database_name_upgrade` si elle existe
        et la recrée en copie de `bump.last_database_name` ; une copie
        réussie coche la case, écrit `state_4_clone_odoo_lst` dans
        `dct_progression` et l'enregistre. Rend False quand la copie
        échoue : la migration s'arrête ici, la case reste vide et une
        relance refait la copie. Rend True sinon."""
        self.add_comment_progression(f"4.{index}.B - Clone Odoo")

        if not os.path.exists(f"odoo{next_version}.0/addons/addons"):
            os.makedirs(f"odoo{next_version}.0/addons/addons")

        if not bump.lst_clone_odoo[index]:
            self.switch_odoo(next_version - 1)

            print(
                f"⧖ -> {t('Cloning to Odoo')}{next_version},"
                f" {t('from')} '{run.database_name}'"
                f" {t('to')} '{bump.database_name_upgrade}'."
            )
            # Delete if exist database
            self.todo_upgrade_execute(
                f"./script/database/db_restore.py -d {bump.database_name_upgrade} --only_drop",
            )

            # Duplicate database
            cmd_clone_database = f"./odoo_bin.sh db duplicate {bump.last_database_name} {bump.database_name_upgrade}"
            status, cmd_executed = self.todo_upgrade_execute(
                cmd_clone_database
            )

            # Everything downstream runs against this clone: if it failed,
            # do not mark it done (a rerun would skip the clone and migrate
            # a missing or truncated database).
            if status:
                print(
                    f"❌ -> {t('Clone to Odoo')}{next_version}"
                    f" {t('FAILED (status')} {status})."
                    f" {t('Stopping:')} '{bump.database_name_upgrade}'"
                    f" {t('is not usable.')}"
                )
                return False

            bump.lst_clone_odoo[index] = True
            self.dct_progression["state_4_clone_odoo_lst"] = (
                bump.lst_clone_odoo
            )
            self.write_config()
            print(f"✅ -> {t('Clone done for Odoo')}{next_version}")
        else:
            print(f"✅ -> {t('Clone already done for Odoo')}{next_version}")
        return True

    def _bump_uninstall(self, run, bump, index, next_version):
        """Palier C. Marque son étape C au journal. Tant que
        `bump.lst_module_uninstall_module[index]`
        n'est pas cochée, pose dans `bump.lst_module_to_uninstall` les
        modules de `config_state_4_uninstall_module` pour ce palier et
        ceux des listes du passage à `next_version`, la liste propre à
        `run.database_name` puis la commune ; une liste non vide se
        désinstalle de `bump.database_name_upgrade` sous la version
        précédente et coche la case. Écrit ensuite
        `config_state_4_uninstall_module` et `state_4_uninstall_module`
        dans `dct_progression`, et l'enregistre."""
        self.add_comment_progression(f"4.{index}.C - Uninstall module")

        config_state_4_uninstall_module = self.dct_progression.get(
            "config_state_4_uninstall_module",
            [False] * len(bump.lst_next_version),
        )

        if not bump.lst_module_uninstall_module[index]:
            bump.lst_module_to_uninstall = (
                config_state_4_uninstall_module[index] or []
            )
            # Same file convention as step 1, one file per version bump:
            # uninstall_module_list_odoo130_to_odoo140.txt is read HERE,
            # right before the 13 -> 14 data migration. Without this the
            # per-bump files would exist in name only and never be read.
            bump.lst_module_to_uninstall = self.uninstall_list_for(
                next_version,
                run.database_name,
                bump.lst_module_to_uninstall,
            )

            if bump.lst_module_to_uninstall:
                self.uninstall_from_database(
                    bump.lst_module_to_uninstall,
                    bump.database_name_upgrade,
                    next_version - 1,
                )
                bump.lst_module_uninstall_module[index] = True
                self.write_config()

        self.dct_progression["config_state_4_uninstall_module"] = (
            config_state_4_uninstall_module
        )
        self.dct_progression["state_4_uninstall_module"] = (
            bump.lst_module_uninstall_module
        )
        self.write_config()

    def _bump_install(self, bump, index, next_version):
        """Palier D. Marque son étape D au journal. Vers 13, ajoute `dms` aux
        modules à installer quand `bump.lst_module_to_analyse` le porte et que
        `dct_module_exist` ne porte pas `muk_dms`. Tant que
        `bump.lst_module_install_module[index]` n'est pas cochée, pose
        dans `bump.lst_module_to_install` les modules de
        `config_state_4_install_module` pour ce palier ; une liste non
        vide s'installe dans `bump.database_name_upgrade` sous la version
        précédente et coche la case. Écrit ensuite
        `config_state_4_install_module` et `state_4_install_module` dans
        `dct_progression`, et l'enregistre."""
        self.add_comment_progression(f"4.{index}.D - Install module")

        config_state_4_install_module = self.dct_progression.get(
            "config_state_4_install_module",
            [False] * len(bump.lst_next_version),
        )

        # Special case to install module to fix migration
        if (
            next_version == 13
            and "dms" in bump.lst_module_to_analyse
            and "muk_dms"
            not in self.dct_progression.get("dct_module_exist", {}).keys()
        ):
            # Force install dms into odoo 12
            if not config_state_4_install_module[index]:
                config_state_4_install_module[index] = ["dms"]
            elif "dms" not in config_state_4_install_module[index]:
                config_state_4_install_module[index].append("dms")

        if not bump.lst_module_install_module[index]:
            bump.lst_module_to_install = config_state_4_install_module[index]
            if not bump.lst_module_to_install:
                bump.lst_module_to_install = []

            if bump.lst_module_to_install:
                self.install_from_database(
                    bump.lst_module_to_install,
                    bump.database_name_upgrade,
                    next_version - 1,
                )
                bump.lst_module_install_module[index] = True
                self.write_config()

        self.dct_progression["config_state_4_install_module"] = (
            config_state_4_install_module
        )
        self.dct_progression["state_4_install_module"] = (
            bump.lst_module_install_module
        )
        self.write_config()

    def _bump_switch(self, bump, index, next_version):
        """Palier E. Marque son étape E au journal. Tant que
        `bump.lst_switch_odoo[index]` n'est pas cochée, active
        `next_version`, coche la case, écrit
        `state_4_switch_odoo_lst` dans `dct_progression` et l'enregistre.
        Pose ensuite `config_state_4_module_to_migrate_code` dans
        `dct_progression` quand il n'y est pas, une liste vide par
        version, sans l'enregistrer ; `bump.lst_module_to_migrate` devient
        la liste de ce palier."""
        self.add_comment_progression(f"4.{index}.E - Switch Odoo")

        if not bump.lst_switch_odoo[index]:
            self.switch_odoo(next_version)
            bump.lst_switch_odoo[index] = True
            self.dct_progression["state_4_switch_odoo_lst"] = (
                bump.lst_switch_odoo
            )
            self.write_config()
            print(
                f"✅ -> {t('Switch done with update for Odoo')}{next_version}"
            )
        else:
            print(f"✅ -> {t('Switch already done for Odoo')}{next_version}")

        lst_state_4_module_migrate_code = self.dct_progression.get(
            "config_state_4_module_to_migrate_code",
            [[]] * len(bump.lst_next_version),
        )
        if (
            "config_state_4_module_to_migrate_code"
            not in self.dct_progression.keys()
        ):
            self.dct_progression["config_state_4_module_to_migrate_code"] = (
                lst_state_4_module_migrate_code
            )
        bump.lst_module_to_migrate = lst_state_4_module_migrate_code[index]

    def _bump_search_missing(self, bump, next_version):
        """Palier F, la recherche. Parmi `bump.lst_module_to_analyse`,
        hors de `bump.lst_module_to_uninstall` et des modules que les
        paliers précédents ont supprimés
        (`bump.lst_module_to_delete_last_version`), cherche dans les
        addons de la version active ceux qui manquent et ceux qui sont en
        double. Pose les manquants, triés et sans doublon, dans
        `bump.lst_module_missing_next_version`, et écrit le nombre et la
        liste des manquants, puis des doublons, dans `dct_progression`,
        sans l'enregistrer. Des doublons s'affichent, puis une pause
        (`pause`) attend qu'on les règle à la main : MigrationStop sur [0],
        et sur Ctrl+D hors compte à rebours."""
        lst_module_to_analyse_updated = []
        for bd_module in bump.lst_module_to_analyse:
            if (
                bump.lst_module_to_uninstall
                and bd_module in bump.lst_module_to_uninstall
            ):
                # Ignore check if uninstall before
                continue
            lst_module_to_analyse_updated.append(bd_module)

        # TODO remove from list past module deleted
        lst_module_to_check = [
            a
            for a in lst_module_to_analyse_updated
            if a not in bump.lst_module_to_delete_last_version
        ]
        (
            bump.lst_module_missing_next_version,
            lst_module_duplicate_next_version,
        ) = self.check_addons_exist(lst_module_to_check)

        bump.lst_module_missing_next_version = sorted(
            list(set(bump.lst_module_missing_next_version))
        )

        self.dct_progression["state_4_len_lst_module_missing"] = len(
            bump.lst_module_missing_next_version
        )
        self.dct_progression["state_4_lst_module_missing"] = (
            bump.lst_module_missing_next_version
        )

        lst_module_duplicate = sorted(
            list(set(lst_module_duplicate_next_version))
        )

        self.dct_progression["state_4_len_lst_module_duplicate"] = len(
            lst_module_duplicate
        )
        self.dct_progression["state_4_lst_module_duplicate"] = (
            lst_module_duplicate
        )

        if lst_module_duplicate:
            print(f"{t('Duplicate module in Odoo')}{next_version} : ")
            print(lst_module_duplicate)
            self.pause(
                f"💬 {t('Handle the duplicate modules by hand, then continue.')}"
            )

    def _bump_missing_choice(self, bump, next_version):
        """Palier F, le choix, quand `bump.lst_module_missing_next_version`
        n'est pas vide. Vide `bump.lst_module_to_migrate`, liste chaque
        module manquant avec son ancien chemin, puis demande quoi en faire
        (`choose`) : tous les supprimer, le défaut, que prend aussi
        l'échéance du mode automatique ; en choisir (`_bump_pick_missing`),
        d'où un renoncement ramène ici ; n'en supprimer aucun et migrer
        leur code. Une suppression reçoit aussi les modules que le passage
        à `next_version` retire toujours (ALWAYS_REMOVED), puis les noms
        tapés. Pose `bump.lst_module_to_delete`, et `bump.is_delete_all`,
        vrai quand tous les manquants partent. MigrationStop sur [0], et
        sur Ctrl+D hors compte à rebours."""
        # TODO support when lst_module_to_migrate is fill
        bump.lst_module_to_migrate = []
        missing = bump.lst_module_missing_next_version
        known = self.dct_progression.get("dct_module_exist", {})
        labels = [f"{module} - {known.get(module)}" for module in missing]
        print(
            f"👹 {t('Missing module error detected, missing in')}"
            f" Odoo{next_version} :"
        )
        for label in labels:
            print(f"  - {label}")
        while True:
            how = self.choose(
                f"💬 {t('What to do with the missing modules?')}",
                ["all", "pick", "migrate"],
                default="all",
                labels=[
                    t("Delete them all (and those this bump always removes)"),
                    t("Choose which ones to delete"),
                    t(
                        "Delete none: migrate their code (not implemented,"
                        " writes in the addons repositories)"
                    ),
                ],
            )
            if how is None:
                raise MigrationStop()
            if how == "migrate":
                bump.is_delete_all, bump.lst_module_to_delete = False, []
                return
            picked = (
                ([*missing], [])
                if how == "all"
                else self._bump_pick_missing(bump, next_version, labels)
            )
            if picked is not None:
                break
        chosen, extra = picked
        bump.is_delete_all = len(chosen) == len(missing)
        bump.lst_module_to_delete = [
            *chosen,
            *self.ALWAYS_REMOVED.get(next_version, ()),
            *extra,
        ]

    def _bump_pick_missing(self, bump, next_version, labels):
        """Palier F, « en choisir » : les modules manquants à supprimer,
        cochés dans une liste numérotée dès 1 sous leurs `labels` (`choose`
        multiple, `tout` compris), puis, sur un oui, des noms tapés en
        plus, séparés par des virgules. Rend (cochés, tapés) une fois oui
        répondu à la question qui nomme tout ce qui part, ceux que le
        passage à `next_version` retire toujours compris, et les
        manquants qui restent, dont le code sera migré ; None sur [0] ou
        Ctrl+D à la liste, sur non ou Ctrl+D à cette question, et quand
        rien ne partirait. Ctrl+D aux noms n'en ajoute aucun."""
        missing = bump.lst_module_missing_next_version
        chosen = self.choose(
            f"💬 {t('Which missing modules to delete?')}",
            missing,
            multi=True,
            labels=labels,
            names={module: module for module in missing},
        )
        if chosen is None:
            return None
        extra = []
        if self.confirm(
            f"💬 {t('Add other module names to delete?')}", default=False
        ):
            try:
                typed = self.ask(
                    f"💬 {t('Module names, separated by commas:')} "
                )
            except EOFError:
                typed = ""
            extra = [n.strip().lower() for n in typed.split(",") if n.strip()]
        doomed = [*chosen, *self.ALWAYS_REMOVED.get(next_version, ()), *extra]
        # Les manquants qui restent vont à `_bump_code_to_migrate`.
        kept = [module for module in missing if module not in doomed]
        others = (
            " "
            + t(
                "The others have their code migrated, which writes in the"
                " addons repositories: %s."
            )
            % ", ".join(kept)
            if kept
            else ""
        )
        if doomed and self.confirm(
            "💬 "
            + t("Delete these modules from the bump database: %s?")
            % ", ".join(doomed)
            + others,
            default=False,
        ):
            return chosen, extra
        return None

    def _bump_delete_missing(self, run, bump, index, next_version):
        """Palier F, la suppression. Quand `bump.lst_module_to_delete`
        n'est pas vide, marque son option F au journal. Active la version
        précédente dans tous les cas. Une liste non vide supprime ensuite
        `bump.database_name_upgrade` si elle existe, la recrée en copie de
        `bump.last_database_name`, y désinstalle les modules choisis et
        ceux des listes du passage à `next_version`, la liste propre à
        `run.database_name` puis la commune, et y réinstalle
        `bump.lst_module_to_install` sous la version précédente."""
        if bump.lst_module_to_delete:
            self.add_comment_progression(
                f"4.{index}.F.option - Choose delete missing module"
            )

        self.switch_odoo(next_version - 1)

        if bump.lst_module_to_delete:
            # Delete if exist database
            self.todo_upgrade_execute(
                f"./script/database/db_restore.py -d {bump.database_name_upgrade} --only_drop",
            )
            # Duplicate database
            cmd_clone_database = f"./odoo_bin.sh db duplicate {bump.last_database_name} {bump.database_name_upgrade}"
            self.todo_upgrade_execute(cmd_clone_database)
            # Le clone est NEUF : ce qu'on a retiré du précédent
            # revient avec lui. La liste du palier
            # se rejoue donc ici, avec les modules choisis.
            self.uninstall_from_database(
                self.uninstall_list_for(
                    next_version,
                    run.database_name,
                    bump.lst_module_to_delete,
                ),
                bump.database_name_upgrade,
                next_version,
            )
            self.install_from_database(
                bump.lst_module_to_install,
                bump.database_name_upgrade,
                next_version - 1,
            )

    def _bump_code_to_migrate(self, bump, index, next_version):
        """Palier F, le code à migrer. Quand `bump.is_delete_all` est faux,
        marque son option F au journal, cherche dans les addons de la
        version active les manquants que `bump.lst_module_to_delete` ne
        prend pas. S'appelle après `_bump_delete_missing`, qui active la
        version précédente : c'est là qu'elle cherche. Imprime ceux qui
        manquent, sont en double ou en erreur, et ajoute à
        `bump.lst_module_to_migrate` un dictionnaire de chemins source et
        cible par module trouvé. Écrit cette liste sous
        `config_state_4_module_to_migrate_code` de `dct_progression` pour
        ce palier, l'enregistre, puis active `next_version`."""
        if not bump.is_delete_all:
            self.add_comment_progression(
                f"4.{index}.F.option - Choose auto-fix (not implemented yet)"
            )

            lst_module_to_migrate_code = set(
                bump.lst_module_missing_next_version
            ) - set(bump.lst_module_to_delete)
            (
                lst_module_missing_last,
                lst_module_duplicate_last,
                lst_module_exist_last,
                lst_module_error_last,
            ) = self.check_addons_exist(
                lst_module_to_migrate_code, get_all_info=True
            )

            if lst_module_missing_last:
                print(
                    f"{t('Missing module error')} : {lst_module_missing_last}"
                )
            if lst_module_duplicate_last:
                print(
                    f"{t('Duplicate module error')} :"
                    f" {lst_module_duplicate_last}"
                )
            if lst_module_error_last:
                print(f"{t('Module error')} : {lst_module_error_last}")

            if lst_module_exist_last:
                odoo_name_last_version = f"odoo{next_version - 1}.0"
                odoo_name_actual_version = f"odoo{next_version}.0"
                for (
                    module_name,
                    module_path,
                ) in lst_module_exist_last:
                    module_dir_path = os.path.dirname(module_path)
                    module_dir_path_new_version = module_dir_path.replace(
                        odoo_name_last_version,
                        odoo_name_actual_version,
                    )
                    module_dir_path_manifest = os.path.join(
                        module_path, "__manifest__.py"
                    )
                    module_dir_new_version = os.path.join(
                        module_dir_path_new_version, module_name
                    )
                    module_dir_new_version_manifest = os.path.join(
                        module_dir_new_version, "__manifest__.py"
                    )
                    dct_module_to_migrate_module = {
                        "source_module_path": module_path,
                        "source_manifest_path": module_dir_path_manifest,
                        "source_addons_path": module_dir_path,
                        "target_module_path": module_dir_new_version,
                        "target_manifest_path": module_dir_new_version_manifest,
                        "target_addons_path": module_dir_path_new_version,
                        "module_name": module_name,
                        "source_version_odoo": next_version - 1,
                        "target_version_odoo": next_version,
                    }
                    # TODO move this into config
                    bump.lst_module_to_migrate.append(
                        dct_module_to_migrate_module
                    )

        self.dct_progression["config_state_4_module_to_migrate_code"][
            index
        ] = bump.lst_module_to_migrate
        self.write_config()

        self.switch_odoo(next_version)
        # TODO auto-fix
        # TODO try to migrate module, find in previous version, application la migration vers une nouvelle version
        # TODO ajouté menu todo qui permet de faire une migration d'un module et migrer le générateur de code.
        # TODO when check module, reminder provenance
        # TODO implement asyncio instead of parallel
        # TODO detect when duplicate path module ou module manquant, prendre décision qui ont efface si dupliqué
        # TODO pourquoi web_ir_actions_act_multi est doublé dans odoo 13

    def _bump_migrate_code(self, bump, index, next_version):
        """Palier G. Marque son étape G au journal et vide
        `bump.lst_path_git_clone_migrate`. Tant que
        `bump.lst_module_migrate_odoo[index]` n'est pas cochée : quand
        `config_migrate_repo` de `dct_progression` est vrai (posé faux
        quand il manque), cherche les modules à déplacer vers
        `next_version` et met de côté (`git stash`) les changements de
        leurs dépôts source et cible ; migre ensuite le code de ces
        modules et de `bump.lst_module_to_migrate` vers `next_version`, ce
        qui remplit `bump.lst_path_git_clone_migrate`, puis coche la case,
        écrit `state_4_module_migrate_odoo_lst` dans `dct_progression` et
        l'enregistre."""
        self.add_comment_progression(f"4.{index}.G - Migrate module")
        bump.lst_path_git_clone_migrate = []

        if not bump.lst_module_migrate_odoo[index]:
            # TODO Searching module
            #  search addons/addons
            #  search read manifest and detect branch difference, manifest into private?
            #  Extract module name and run migration to another list
            #  Maybe check if already exist and show list or continue with overwrite
            #  Expliquer pourquoi on ne fait pas le oca-port, c'est

            config_migrate_repo = self.dct_progression.get(
                "config_migrate_repo", False
            )
            self.dct_progression["config_migrate_repo"] = config_migrate_repo

            if config_migrate_repo:
                dct_module_result = self.search_module_to_move(
                    next_version - 1, next_version
                )

                # TODO code migration
                #  git stash
                #  call odoo-module-migrate, without commit

                source_module_path = dct_module_result.get(
                    "source_module_path"
                )
                if not source_module_path:
                    _logger.error(
                        f"Missing source module path '{source_module_path}'"
                    )
                else:
                    if os.path.exists(
                        os.path.join(source_module_path, ".git")
                    ):
                        self.todo_upgrade_execute(
                            f"cd '{source_module_path}' && git stash && cd ~-"
                        )

                target_module_path = dct_module_result.get(
                    "target_module_path"
                )
                if not target_module_path:
                    _logger.error(
                        f"Missing target module path '{target_module_path}'"
                    )
                else:
                    if os.path.exists(
                        os.path.join(target_module_path, ".git")
                    ):
                        self.todo_upgrade_execute(
                            f"cd '{target_module_path}' && git stash && cd ~-"
                        )

                lst_module_to_migrate_all = dct_module_result.get(
                    "lst_module", []
                )
            else:
                lst_module_to_migrate_all = []

            # TODO remove duplicate au lieu d'extend
            lst_module_to_migrate_all.extend(bump.lst_module_to_migrate)

            self.internal_module_upgrade(
                next_version,
                lst_module_to_migrate_all,
                bump.lst_path_git_clone_migrate,
            )

            bump.lst_module_migrate_odoo[index] = True
            self.dct_progression["state_4_module_migrate_odoo_lst"] = (
                bump.lst_module_migrate_odoo
            )
            self.write_config()

            print(f"✅ -> {t('Module upgrade done for Odoo')}{next_version}")
        else:
            print(
                f"✅ -> {t('Module upgrade already done for Odoo')}"
                f"{next_version}"
            )

    def _bump_fix_code(self, bump, index, next_version):
        """Palier H. Marque son étape H au journal. Tant que
        `bump.lst_fix_migration_odoo[index]` est vide, lance sur
        `bump.database_name_upgrade` le correctif de `next_version - 1` à
        `next_version` que porte `PATH_MIGRATION_GLOBAL`, s'il en porte
        un : le `.sql` par psql, sinon le `.py` dans le shell Odoo de
        `next_version`. Réussi, son chemin remplit la case, écrite sous
        `state_4_fix_migration_odoo_lst` de `dct_progression` et
        enregistrée. Commite ensuite le code migré de chaque dépôt de
        `bump.lst_path_git_clone_migrate`. Rend False quand le correctif
        échoue, la case restant vide : la migration s'arrête ici."""
        self.add_comment_progression(f"4.{index}.H - Fix migrate code")

        if not bump.lst_fix_migration_odoo[index]:
            print("")
            stem = os.path.join(
                PATH_MIGRATION_GLOBAL,
                f"fix_migration_odoo{(next_version - 1) * 10}"
                f"_to_odoo{next_version * 10}",
            )
            # Two flavours. « .sql » runs through psql: no Odoo registry,
            # so it works on a database not yet migrated -- exactly when
            # loading it with the TARGET version's code would fail. « .py »
            # is piped into the Odoo shell when the ORM is really needed.
            file_path_fix_migration = ""
            cmd_fix_migration = ""
            if os.path.exists(f"{stem}.sql"):
                file_path_fix_migration = f"{stem}.sql"
                cmd_fix_migration = (
                    f"psql -v ON_ERROR_STOP=1 -d {bump.database_name_upgrade}"
                    f" -f ./{file_path_fix_migration}"
                )
            elif os.path.exists(f"{stem}.py"):
                file_path_fix_migration = f"{stem}.py"
                cmd_fix_migration = (
                    f"cat ./{file_path_fix_migration} |"
                    f" ./odoo{next_version}.0/odoo/odoo-bin shell"
                    f" -d {bump.database_name_upgrade}"
                )
            if file_path_fix_migration:
                status, cmd_executed = self.todo_upgrade_execute(
                    cmd_fix_migration,
                    single_source_odoo=True,
                )

                # A fix that did not run must not be recorded as applied,
                # otherwise the rerun skips it and OpenUpgrade hits the very
                # problem the fix exists to prevent.
                if status:
                    print(
                        f"❌ -> {t('Migration fix for Odoo')}{next_version}"
                        f" {t('FAILED (status')} {status}) :"
                        f" {file_path_fix_migration}"
                    )
                    return False

                bump.lst_fix_migration_odoo[index] = file_path_fix_migration
                self.dct_progression["state_4_fix_migration_odoo_lst"] = (
                    bump.lst_fix_migration_odoo
                )
                self.write_config()
                print(
                    f"✅ -> {t('Migration fix done for Odoo')}{next_version}"
                )
            else:
                print(
                    f"✅ -> {t('No migration fix to run for Odoo')}"
                    f"{next_version}"
                )
        else:
            print(
                f"✅ -> {t('Migration fix already done for Odoo')}"
                f"{next_version}"
            )

        for path_git_clone_migrate in bump.lst_path_git_clone_migrate:
            cmd = f"./script/code/git_commit_migration_addons_path.py --path {path_git_clone_migrate} --odoo_version {next_version}.0"
            self.todo_upgrade_execute(cmd)
        return True

    def _bump_migrate_database(self, bump, index, next_version):
        """Palier I, le lancement d'OpenUpgrade. Marque son étape I au
        journal. Quand `bump.lst_upgrade_odoo[index]` est remplie, rend
        True : le palier est déjà migré ; sa suite (`_bump_after_upgrade`)
        tourne alors si `bump.lst_after_upgrade[index]` ne la dit pas
        finie, et sinon il le dit.
        Sinon, ajoute OCA_OpenUpgrade de `next_version` à la
        configuration, attend la pause (`pause`, avec b et t ;
        MigrationStop sur [0], et sur Ctrl+D hors compte à rebours), relève
        les vues COW et écarte celles qui ne passent pas le palier, puis lance
        OpenUpgrade sur `bump.database_name_upgrade`. Un échec remet à
        zéro les cases du clone, du correctif, de la désinstallation, de
        l'installation, de la bascule, des manquants et de la suite du
        palier, les enregistre et rend False : la migration s'arrête ici.
        Une réussite relève les vues COW après la migration, les compare
        au relevé d'avant, répare leur rendu, écrit la commande dans la
        case (`state_4_upgrade_odoo_lst`), l'enregistre, enchaîne la suite
        du palier I (`_bump_after_upgrade`) et rend True."""
        msg = f"4.{index}.I - Migrate database"
        self.add_comment_progression(msg)

        if bump.lst_upgrade_odoo[index]:
            if bump.lst_after_upgrade[index]:
                print(
                    f"✅ -> {t('Database upgrade already done for Odoo')}"
                    f"{next_version}"
                )
            else:
                self._bump_after_upgrade(bump, index, next_version)
            return True

        path_addons_openupgrade = os.path.join(
            os.getcwd(), f"odoo{next_version}.0", "OCA_OpenUpgrade"
        )

        # Update config with OCA_OpenUpgrade
        ignore_path = "--ignore-odoo-path " if next_version <= 13 else ""
        extra_addons_path_extra = (
            f",{path_addons_openupgrade}/addons,{path_addons_openupgrade}/odoo/addons"
            if next_version <= 13
            else ""
        )
        cmd_update_config = (
            f"./script/git/git_repo_update_group.py {ignore_path}"
            f"--extra-addons-path {path_addons_openupgrade}{extra_addons_path_extra} "
            f"&& ./script/generate_config.sh"
        )
        self.todo_upgrade_execute(cmd_update_config)

        print(
            f"🚸 {t('Please validate the commits after the code')}"
            f" {t('migration.')}"
        )
        print(f"ℹ {t('To show the repo status')} :\nmake repo_show_status")
        print(
            f"🚸 {t('Please validate this path in config.conf')} :"
            f" '{path_addons_openupgrade}'."
        )
        self.pause(
            f"💬 {msg} : {t('OpenUpgrade runs once you continue.')}",
            letters=self.gate_letters(),
        )
        # The technique change at version 14
        if next_version <= 13:
            erplibre_version = self.install_OCA_openupgrade(next_version)
            cmd_upgrade = f".venv.{erplibre_version}/bin/python ./odoo{next_version}.0/OCA_OpenUpgrade/odoo-bin -c ./config.conf --update all --no-http --stop-after-init -d {bump.database_name_upgrade}"
        else:
            cmd_upgrade = f"./run.sh --upgrade-path=./odoo{next_version}.0/OCA_OpenUpgrade/openupgrade_scripts/scripts --update all -c config.conf --stop-after-init --no-http --load=base,web,openupgrade_framework -d {bump.database_name_upgrade}"
        # NE PAS enregistrer la commande ici. `bump.lst_upgrade_odoo`
        # EST la liste de `dct_progression` — `_bump_state` l'en
        # tire par `.get`, qui rend l'objet, pas une copie — donc la
        # muter maintenant la fait persister au premier
        # write_config() venu, y compris celui du chemin d'échec
        # juste en dessous. L'étape passerait alors pour faite et la
        # reprise SAUTERAIT OpenUpgrade : la base reste en 17.0.1.3
        # avec sa commande 18 déjà consignée. On l'enregistre après
        # la réussite, où le commentaire dit déjà qu'elle appartient.

        # Record the website COW views before the data migration. The
        # upgrade silently deletes and recreates copies (measured on
        # 12->13: 16 copies dropped, 13 created, children re-parented),
        # and rewrites the arch of many others. Without a before/after
        # record, "the site looks wrong" cannot be investigated.
        self.snapshot_cow_views(
            bump.database_name_upgrade, f"before_{next_version}"
        )

        # Take the copies that cannot survive this bump out of the way,
        # otherwise the data migration dies on them. Offered, not
        # forced: their arch is a real customization.
        self.neutralize_cow_views(bump.database_name_upgrade, next_version)

        # wait_at_error=False on purpose: the generic « [1] to redo the
        # command » would replay OpenUpgrade on a database it has just
        # half migrated, which never recovers. The failure is handled
        # below by dropping the clone flag so the replay REBUILDS the
        # intermediate database from the previous version.
        status, cmd_executed = self.todo_upgrade_execute(
            cmd_upgrade,
            new_env={"OPENUPGRADE_TARGET_VERSION": f"{next_version}.0"},
            wait_at_error=False,
        )

        # This is THE data migration. Recording it as done when it
        # fails would send the loop to the next version on top of a
        # half-migrated database. Stop here instead: the state stays
        # unset, so a rerun replays this version.
        if status:
            # The intermediate database is now half migrated and must
            # not be reused: drop the clone flag so the rerun rebuilds
            # it from the pristine source. Without this the replay
            # would restart OpenUpgrade on top of the broken clone.
            bump.lst_clone_odoo[index] = False
            self.dct_progression["state_4_clone_odoo_lst"] = (
                bump.lst_clone_odoo
            )
            # Tout ce qui a été fait À ce clone meurt avec lui : la
            # base reconstruite est une copie neuve de la version
            # précédente et réclame la même préparation. Laisser ces
            # drapeaux debout sauterait le SQL de pré-migration sur
            # le clone neuf, et OpenUpgrade retomberait sur le
            # problème même que ce SQL existe pour écarter.
            bump.lst_fix_migration_odoo[index] = []
            self.dct_progression["state_4_fix_migration_odoo_lst"] = (
                bump.lst_fix_migration_odoo
            )
            bump.lst_module_uninstall_module[index] = False
            self.dct_progression["state_4_uninstall_module"] = (
                bump.lst_module_uninstall_module
            )
            bump.lst_module_install_module[index] = False
            self.dct_progression["state_4_install_module"] = (
                bump.lst_module_install_module
            )
            # Le clone repart de la version précédente, que B active : la
            # bascule E, la recherche des manquants F et la suite du
            # palier sont à refaire sur lui.
            bump.lst_switch_odoo[index] = False
            self.dct_progression["state_4_switch_odoo_lst"] = (
                bump.lst_switch_odoo
            )
            bump.lst_module_search_missing_module[index] = False
            self.dct_progression["state_4_search_missing_module"] = (
                bump.lst_module_search_missing_module
            )
            bump.lst_after_upgrade[index] = False
            self.write_config()
            print(
                f"\n❌ -> {t('Database migration to Odoo')}"
                f"{next_version} {t('FAILED (status')} {status}).\n"
                f"   '{bump.database_name_upgrade}'"
                f" {t('is now half migrated: replaying the command on')}"
                f" {t('it would never recover, so it is NOT offered.')}"
                f"\n   {t('The clone step has been reset. Fix the')}"
                f" {t('cause, then relaunch the migration and answer')}"
                f" [c] ({t('continue')}) :"
                f" '{bump.database_name_upgrade}'"
                f" {t('will be dropped and rebuilt from the previous')}"
                f" {t('version before retrying.')}"
            )
            return False

        self.snapshot_cow_views(
            bump.database_name_upgrade, f"after_{next_version}"
        )
        self.diff_cow_views(
            bump.database_name_upgrade,
            f"before_{next_version}",
            f"after_{next_version}",
        )
        # ICI et pas avant : la réparation prend l'ancrage manquant
        # dans la vue MODULE, qui ne porte l'arch de la cible
        # qu'une fois la migration passée.
        self.repair_cow_render(bump.database_name_upgrade)

        bump.lst_upgrade_odoo[index] = cmd_upgrade
        self.dct_progression["state_4_upgrade_odoo_lst"] = (
            bump.lst_upgrade_odoo
        )
        self.write_config()
        self._bump_after_upgrade(bump, index, next_version)
        return True

    def _bump_after_upgrade(self, bump, index, next_version):
        """Palier I, la suite d'une migration faite à l'instant, ou que la
        relance trouve inachevée, sur `bump.database_name_upgrade` : le SCSS
        figé, la mise à jour de tous les modules proposée, la réparation de DMS
        au palier 13, la configuration sans OCA_OpenUpgrade, le nettoyage, les
        index en double, la configuration par défaut, le test de fumée des
        pages publiques, les modèles masqués, puis le test par Selenium
        proposé, suivi d'une pause (`pause`) une fois le serveur ouvert. Avant
        le test, la case du palier dans `state_4_after_upgrade_lst` dit la
        suite finie, enregistrée aussitôt : une relance après un arrêt plus tôt
        la rejoue. La réponse « a », Selenium à chaque palier, se retient dans
        `dct_progression`, enregistré aussitôt. MigrationStop sur [0] à la
        pause, et sur Ctrl+D hors compte à rebours."""
        # ICI seulement la correction est possible : le checkout est
        # passé à la version cible, donc le shell sait faire
        # reset_asset. Et c'est le dernier moment utile — la mise à
        # jour des modules qui suit est ce qui compile les bundles,
        # donc ce qui échoue si un SCSS figé reste en place.
        self.run_on_terminal(
            f"{PYTHON_BIN}"
            " ./script/odoo/migration/check_stale_scss.py"
            f" -d {bump.database_name_upgrade} -t odoo{next_version}.0"
        )

        str_wait_next_version = (
            f" ({t('or wait next version')} 🤖)"
            if next_version != bump.lst_next_version[-1]
            else ""
        )

        if self.confirm(
            "💬 "
            + t("Do you want to upgrade all addons of the database?")
            + str_wait_next_version,
            default=True,
        ):
            self.todo_upgrade_execute(
                f"./script/addons/update_addons_all.sh {bump.database_name_upgrade}",
            )

        # Au palier 13 SEULEMENT, et après la mise à jour des
        # modules : c'est là que MuK DMS devient OCA DMS, et donc
        # là que le modèle de sécurité change. OCA pose des règles
        # GLOBALES sur `permission_read`, accordé par une
        # `dms.access.group` — que la conversion ne crée pas,
        # puisque MuK n'en avait aucune. Les documents restent en
        # base, intacts, et plus personne ne les voit.
        #
        # L'outil ne fait rien s'il n'y a pas de DMS, et rien non
        # plus s'il a déjà réparé : le rejouer est sans effet.
        if next_version == 13:
            self.run_captured(
                f"{PYTHON_BIN}"
                " ./script/odoo/migration/dms_access_repair.py"
                f" -d {bump.database_name_upgrade} --apply"
            )

        print(f"✅ -> {t('Database upgrade done for Odoo')}{next_version}")

        # Update config without OCA_OpenUpgrade
        cmd_update_config = f"./script/git/git_repo_update_group.py && ./script/generate_config.sh"
        self.todo_upgrade_execute(cmd_update_config)

        # Une migration peut charger tous ses modules et servir
        # quand même un 500 sur une page que personne n'ouvre, sans
        # que le journal de migration le signale.
        self.prompt_database_cleanup(bump.database_name_upgrade)
        # APRÈS le nettoyage : il supprime des colonnes et des
        # tables, donc leurs index avec. Avant lui, on travaillerait
        # sur des index qui vont disparaître.
        self.drop_duplicate_index(bump.database_name_upgrade, next_version)
        self.restore_config_defaults(
            bump.database_name_upgrade,
            index == len(bump.lst_next_version) - 1,
        )
        self.prompt_smoke_public_url(bump.database_name_upgrade)

        # Le trou que ni les comptages ni le test de fumée ne
        # voient : des données PRÉSENTES qu'une règle globale
        # masque intégralement. Les comptages disent « tout est
        # là » — et c'est vrai. Les pages publiques répondent — et
        # c'est vrai aussi. Pourtant plus personne n'atteint les
        # données : intactes, elles ne sont visibles d'aucun
        # utilisateur.
        self.run_tool(
            "check_hidden_models",
            f"{PYTHON_BIN}"
            " ./script/odoo/migration/check_hidden_models.py"
            f" -d {bump.database_name_upgrade}",
        )

        bump.lst_after_upgrade[index] = True
        self.dct_progression["state_4_after_upgrade_lst"] = (
            bump.lst_after_upgrade
        )
        self.write_config()

        # Une migration traverse jusqu'à six paliers. Répondre oui à
        # chacun oblige à rester devant ; « a » est la réponse
        # qu'on donnait de toute façon six fois de suite, dite une
        # seule fois — et retenue, donc valable après une reprise.
        if self.dct_progression.get("state_4_selenium_every_bump"):
            status = True
            print(f"ℹ -> {t('Testing every bump, as chosen earlier.')}")
        else:
            every = t("Open it at EVERY version bump, stop asking")
            status = self.confirm(
                "💬 "
                + t("Open the server with Selenium to test this upgrade?"),
                default=False,
                letters={"a": every},
            )
            if status == "a":
                self.dct_progression["state_4_selenium_every_bump"] = True
                self.write_config()
        "make repo_show_status"
        if status:
            self.todo.prompt_execute_selenium_and_run_db(
                bump.database_name_upgrade
            )
            done = t("The migration continues once the Selenium test is done.")
            self.pause(f"💬 4.{index} : {done}")

    def _upgrade_finish(self, database_name_upgrade):
        """Étapes 5 et 6, sur `database_name_upgrade`, la base du dernier
        palier : purge des pièces jointes mortes, puis la sauvegarde
        proposée (oui, non, ou le nom du .zip ; Ctrl+D n'en fait aucune) et
        le test de la migration proposé."""
        self._begin_step("5 - Cleaning up database after upgrade")

        print(
            f"✨ {t('Re-update i18n, purge the data and the tables')}"
            f" ({t('except mail_test and mail_test_full')})"
        )
        self.prompt_purge_dead_attachments(database_name_upgrade)
        # waiting_input = self.ask("💬print Press any keyboard key to continue...")
        self._begin_step("6 - Migration finished")

        cmd_backup_template = (
            f"./odoo_bin.sh db dump {database_name_upgrade} --image"
        )
        cmd_backup = f"{cmd_backup_template} {database_name_upgrade}_finish_{datetime.datetime.now().strftime('%Y%m%d%H%M%S')}"
        print(f"✨ {t('A backup can be created')} :\n{cmd_backup}")
        hint = t("[Y/n]: ").replace("]", f", {t('or type filename.zip')}]", 1)
        try:
            answer = self.ask(
                f"💬 {t('Export a backup?')} {hint}", default="y"
            )
        except EOFError:
            # Ctrl+D : « » ne demande aucune sauvegarde (`backup_command`).
            answer = ""
        cmd_backup = self.backup_command(
            answer, cmd_backup_template, cmd_backup
        )
        if cmd_backup:
            self.todo_upgrade_execute(cmd_backup)

        if self.confirm(f"💬 {t('Test the migration?')}", default=False):
            self.todo.prompt_execute_selenium_and_run_db(database_name_upgrade)

    def _begin_step(self, label):
        """Ouvre l'étape `label` du déroulé : son en-tête à l'écran
        (`print_step`), puis sa marque dans le journal
        (`add_comment_progression`), que `journal_by_step` et la reprise
        relisent. `label` est le texte anglais du journal, à l'octet."""
        self.print_step(label)
        self.add_comment_progression(label)

    def _prompt_on_error(self, database_name):
        """Le menu d'une commande qui a échoué sur `database_name` (« »
        quand elle n'en nomme aucune). Rend (choix, réparé) : choix vaut
        "1" pour rejouer la commande, "" pour continuer après l'échec ;
        réparé, vrai quand une réparation a changé quelque chose, autorise
        le rejeu automatique, que `todo_upgrade_execute` borne.

        Une question du port (`self.choose`) : rejouer, puis, avec une
        base, regarder les copies COW qui ont dérivé, en remettre, les
        parcourir en plein écran, corriger les vues au type faux et, s'il
        y en a, désinstaller les thèmes que l'erreur nomme ; [c] continue
        sans réparer. Le défaut est la remise des copies COW avec une base,
        [c] sans elle, et [c] après une réparation sans effet, qu'il ne
        repropose pas. Regarder repose la question. MigrationStop sur [0],
        et sur Ctrl+D hors compte à rebours. Au plus MAX_ERROR_TURNS
        questions, puis la migration continue : une borne structurelle,
        qui tient même si la bascule du défaut se casse.
        """
        # Une fois, avant la boucle : la détection lit un journal et
        # interroge la base.
        themes = self.theme_blamed_by_the_error(database_name)
        labels = {"redo": t("to redo the command")}
        if database_name:
            labels["drift"] = (
                f"{t('Check the COW views that drifted')} ({database_name})"
            )
            labels["reset"] = t("Reset one of them onto its module view")
            labels["browse"] = t("Browse the differences full screen")
            labels["fix_type"] = (
                f"{t('Fix views whose type contradicts their')}"
                f" {t('inheritance')}"
            )
        if themes:
            labels["theme"] = (
                f"{t('Uninstall the theme(s) the error names')}"
                f" : {', '.join(themes)}"
            )
        # La remise par défaut : le motif d'échec le plus fréquent ici est
        # « Element <xpath …> cannot be located in parent view », une copie
        # COW en retard sur sa vue module.
        defaut = "reset" if database_name else "c"
        for _turn in range(self.MAX_ERROR_TURNS):
            choice = self.choose(
                f"💬 {t('Error detected: what to do?')}",
                list(labels),
                default=defaut,
                labels=list(labels.values()),
                letters={"c": t("Continue without repairing")},
            )
            if choice is None:
                raise MigrationStop()
            if choice in ("redo", "c"):
                return ("1" if choice == "redo" else ""), False
            if choice == "drift":
                self.check_stale_cow_views(database_name)
            elif choice == "browse":
                # Sur le VRAI terminal : un plein écran refuse de s'ouvrir
                # sur un stdout capturé, et retomberait sur le rapport texte
                # sans que rien ne distingue les deux.
                self.run_on_terminal(
                    f"{PYTHON_BIN} ./"
                    + os.path.join(
                        PATH_MIGRATION_GLOBAL, "reset_stale_cow_views.py"
                    )
                    + f" -d {database_name} --tui"
                )
            elif self._repair_after_error(choice, database_name, themes):
                return "1", True
            else:
                defaut = "c"
        print(f"🛑 {t('Too many turns on this prompt: moving on.')}")
        return "", False

    def _repair_after_error(self, choice, database_name, themes):
        """La réparation `choice` du menu d'erreur sur `database_name` :
        « reset » remet des copies COW (`prompt_reset_stale_cow_views`),
        « fix_type » corrige les vues au type faux (`prompt_fix_view_type`),
        « theme » désinstalle `themes`. Rend True quand elle a changé
        quelque chose, ce qui autorise le rejeu de la commande. Tout autre
        choix lève ValueError : une option du menu sans sa branche ici ne
        se lit jamais comme une réparation, qui relancerait la commande."""
        if choice == "reset":
            return self.prompt_reset_stale_cow_views(database_name)
        if choice == "fix_type":
            # Ici la vue n'est PAS une copie : c'est son `type` stocké qui
            # ment. Odoo le pose à la création et ne le recalcule jamais.
            return self.prompt_fix_view_type(database_name)
        if choice != "theme":
            raise ValueError(f"no repair for the choice {choice!r}")
        # `run_captured` : `uninstall_addons_theme.sh` pose une question,
        # qu'un pseudo-terminal montre comme sur un vrai.
        for theme in themes:
            self.run_captured(
                f"./script/addons/uninstall_addons_theme.sh"
                f" {database_name} {theme}"
            )
        return bool(themes)

    def prompt_fix_view_type(self, database):
        """Corriger les vues dont le `type` contredit leur héritage.

        Rend True si quelque chose a changé — c'est ce qui autorise le
        rejeu automatique de la commande.

        En SQL, sans l'ORM : le registre ne charge plus, et c'est
        précisément ce qu'on répare. Un outil qui aurait besoin d'Odoo
        pour réparer ce qui empêche Odoo de démarrer ne servirait à rien.
        """
        outil = os.path.join(PATH_MIGRATION_GLOBAL, "fix_view_type.py")
        # `wait_at_error=False` est OBLIGATOIRE : pour cet outil, 1 veut
        # dire « des trouvailles », pas « échec ». Sans ce drapeau,
        # `todo_upgrade_execute` y lit une panne et rouvre SON menu
        # d'erreur par-dessus le nôtre : la question « Les corriger ? »
        # n'est jamais posée et le menu tourne en rond.
        status, _cmd = self.todo_upgrade_execute(
            f"{PYTHON_BIN} ./{outil} -d {database}",
            wait_at_error=False,
        )
        if status != 1:
            # 0 : rien à corriger. 2 : l'outil a échoué. Ni l'un ni
            # l'autre ne justifie de rejouer la commande.
            return False
        if not self.confirm(f"💬 {t('Correct them?')}", default=True):
            return False
        status, _cmd = self.todo_upgrade_execute(
            f"{PYTHON_BIN} ./{outil} -d {database} --apply",
            wait_at_error=False,
        )
        return status == 0

    def prompt_purge_dead_attachments(self, database):
        """Effacer les pièces jointes dont le champ n'existe plus.

        ICI et pas entre les paliers. Entre deux versions, des champs
        disparaissent puis REVIENNENT — `hr.employee.phone`,
        `account.move.statement_id`. « Le champ n'existe plus » est donc
        un état transitoire tant que la migration court, et purger
        dessus, c'est trancher sur ce qui va se rétablir.

        Une passe finale prend toutes les pièces jointes orphelines, celles
        de chaque palier comprises : un nettoyage par palier n'y ajoute
        rien.

        Après la sauvegarde ? Non, AVANT : celle qui suit capturera
        l'état nettoyé, et qui veut garder l'état d'avant n'a qu'à
        refuser ici puis relancer l'outil depuis le menu Analyse.
        """
        from script.analyse import check_filestore as filestore

        try:
            rapport = filestore.audit(database)
        except Exception as exc:
            print(f"⚠ {t('Could not inspect the attachments: ')}{exc}")
            return
        if rapport.get("unavailable"):
            return
        sql = filestore.purge_dead_sql(rapport)
        combien = len(rapport.get("dead_ids") or [])
        if not sql:
            print(f"✅ {t('No attachment points at a field that is gone.')}")
            return
        poids = rapport.get("dead_kept_size", 0) // 1024
        print()
        print(
            f"🕳 {combien}"
            f" {t('attachment(s) point at a field that no longer exists')}"
            f" ({poids} ko)"
        )
        for texte in filestore.summarise(
            rapport["groups"]["dead_field"] + (rapport.get("dead_kept") or [])
        )[:6]:
            print(f"   {texte}")
        if not self.confirm(f"💬 {t('Delete them?')}", default=False):
            print(f"ℹ️  {t('Nothing was deleted.')}")
            return
        status, _cmd, sortie = self.todo_upgrade_execute(
            f'psql -d {database} -c "{sql}"', get_output=True
        )
        if status:
            print(f"❌ {t('The purge failed.')}")
            return
        efface = filestore.rows_deleted(sortie)
        if efface is None:
            print(f"⚠ {t('The purge ran but said nothing.')}")
            return
        print(f"✅ {efface} {t('attachment row(s) deleted.')}")

    def get_rename_module(self, lst_module, next_version):
        path_search = f"odoo{next_version}.0/OCA_OpenUpgrade/"
        status, cmd_executed, lst_output = self.todo_upgrade_execute(
            f"find {path_search} -name apriori.py",
            get_output=True,
        )

        if not lst_output:
            _logger.error(
                f"Cannot find renamed module script apriori.py into path '{path_search}'"
            )
            return lst_module
        apriory_py = lst_output[0].strip()

        with open(apriory_py, "r") as f:
            file_content = f.read()

        data_vars = {}
        exec(file_content, data_vars)
        renamed_modules = data_vars.get("renamed_modules", {})
        merged_modules = data_vars.get("merged_modules", {})
        deleted_modules = data_vars.get("deleted_modules", [])

        lst_index_to_delete = []
        for index, module in enumerate(lst_module):
            renamed_module = renamed_modules.get(module)
            merged_module = merged_modules.get(module)
            if renamed_module:
                lst_module[index] = renamed_module
            if merged_module:
                lst_module[index] = merged_module
            if module in deleted_modules:
                lst_index_to_delete.append(index)
        for index_to_delete in lst_index_to_delete[::-1]:
            lst_module.pop(index_to_delete)
        return list(set(lst_module))

    def search_module_to_move(self, source_version_odoo, target_version_odoo):
        lst_module = []
        # lst_path_to_check = [
        #     os.path.join(f"odoo{actual_version_odoo}", "addons"),
        #     os.path.join(f"odoo{target_version_odoo}", "addons"),
        #     os.path.join(f"private", "addons"),
        # ]
        source_path_to_check = os.path.join(
            f"odoo{source_version_odoo}.0", "addons", "addons"
        )
        target_path_to_check = os.path.join(
            f"odoo{target_version_odoo}.0", "addons", "addons"
        )

        # Search
        is_moving_git = False
        if os.path.exists(source_path_to_check):
            if os.path.exists(os.path.join(source_path_to_check, ".git")):
                is_moving_git = True
            if not os.path.exists(target_path_to_check):
                shutil.copytree(source_path_to_check, target_path_to_check)
                # if not is_moving_git:
                #     os.mkdir(path_to_check_target)
                # else:
                #     # TODO clone
                #     pass

            if not is_moving_git:
                # TODO do something
                # Time to compare
                os.listdir(source_path_to_check)

        if os.path.exists(target_path_to_check):
            for dir_name in os.listdir(target_path_to_check):
                source_module_path = os.path.join(
                    source_path_to_check, dir_name
                )
                source_manifest_path = os.path.join(
                    source_module_path, "__manifest__.py"
                )

                target_module_path = os.path.join(
                    target_path_to_check, dir_name
                )
                target_manifest_path = os.path.join(
                    target_module_path, "__manifest__.py"
                )
                if os.path.exists(target_manifest_path):
                    # TODO remove from list when module already exist in version 15
                    dct_module = {
                        "source_module_path": source_module_path,
                        "source_manifest_path": source_manifest_path,
                        "source_addons_path": source_path_to_check,
                        "target_module_path": target_module_path,
                        "target_manifest_path": target_manifest_path,
                        "target_addons_path": target_path_to_check,
                        "module_name": dir_name,
                        "source_version_odoo": source_version_odoo,
                        "target_version_odoo": target_version_odoo,
                    }
                    lst_module.append(dct_module)

        dct_module = {
            "lst_module": lst_module,
            "source_module_path": source_path_to_check,
            "target_module_path": target_path_to_check,
        }
        return dct_module

    def snapshot_cow_views(self, database_name, label):
        """Record the website COW views of a database under private/.

        Never blocks the migration: a snapshot is forensic material, its
        absence must not stop an upgrade.
        """
        self.todo_upgrade_execute(
            f"{PYTHON_BIN} ./script/odoo/migration/snapshot_cow_views.py"
            f" -d {database_name} -l {label}",
            wait_at_error=False,
        )

    def print_step(self, msg):
        """Affiche un en-tête d'étape en traduisant son seul libellé.

        `msg` reste anglais : il part aussi dans le journal, que l'écran de
        reprise relit. Traduire ce qui est ÉCRIT rendrait un journal
        illisible pour l'autre langue, et l'étape 4 numérote ses en-têtes
        (« 4.2.C - Install module ») — seule la partie après le tiret est
        une phrase.
        """
        prefix, sep, label = msg.partition(" - ")
        # Retenu pour l'écran d'état : un événement sans étape oblige à
        # relire tout le journal pour savoir OÙ il s'est produit.
        self.current_step = msg
        self.open_step_log(msg)
        print(f"🔷 {prefix}{sep}{t(label)}" if sep else f"🔷 {t(msg)}")

    def still_installed(self, database_name, lst_module):
        """Parmi ces modules, lesquels la base tient-elle ENCORE ?

        Odoo ne signale rien quand il ne retire rien : « module uninstall »
        ne cherche que l'état « installed » et laisse filer en silence un
        module resté en « to remove » d'une tentative précédente. Le code de
        sortie vaut donc 0 pour une désinstallation qui n'a pas eu lieu, et
        le module traverse les paliers suivants en étant réputé retiré.

        Rendre None, et non la liste vide, quand la base ne répond pas :
        « je ne sais pas » et « rien ne reste » appellent des suites
        différentes, et les confondre recrée le défaut qu'on corrige.
        """
        if not lst_module:
            return []
        noms = ", ".join(f"'{nom}'" for nom in sorted(set(lst_module)))
        status, _cmd, output = self.todo_upgrade_execute(
            f'psql -X -w -d {database_name} -tAc "SELECT name FROM'
            f" ir_module_module WHERE name IN ({noms})"
            " AND state <> 'uninstalled' ORDER BY name;\"",
            get_output=True,
            wait_at_error=False,
            quiet=True,
        )
        if status:
            return None
        return [line.strip() for line in (output or []) if line.strip()]

    def installed_theme(self, database_name):
        """Thèmes installés, hors theme_default qui EST l'absence de thème."""
        status, _cmd, output = self.todo_upgrade_execute(
            f'psql -X -w -d {database_name} -tAc "SELECT name FROM'
            " ir_module_module WHERE name LIKE 'theme%' AND"
            " state = 'installed' AND name <> 'theme_default'"
            ' ORDER BY name;"',
            get_output=True,
            wait_at_error=False,
            quiet=True,
        )
        if status:
            return []
        return [line.strip() for line in (output or []) if line.strip()]

    def step_log_tail(self, octets=65536):
        """La fin du journal de l'étape en cours, ou "".

        Bornée, et lue depuis la FIN : une mise à jour de modules écrit
        des dizaines de milliers de lignes, et charger tout le fichier
        pour en regarder vingt coûterait plus que l'erreur qu'on cherche.
        """
        chemin = self.log_dir()
        etape = getattr(self, "current_step", "")
        if not chemin or not etape:
            return ""
        fichier = os.path.join(chemin, f"{self.step_slug(etape)}.log")
        try:
            with open(fichier, "rb") as handle:
                handle.seek(0, os.SEEK_END)
                depart = max(0, handle.tell() - octets)
                handle.seek(depart)
                return handle.read().decode("utf-8", errors="replace")
        except OSError:
            return ""

    def theme_blamed_by_the_error(self, database_name):
        """Les thèmes installés que la sortie récente MET EN CAUSE.

        Deux conditions, pas une. Un thème doit être installé — sinon il
        n'y a rien à retirer — ET son nom doit figurer dans ce que la
        commande vient d'écrire. Proposer la désinstallation à chaque
        échec reviendrait à offrir de casser le design du site pour une
        panne qui n'a rien à voir.
        """
        if not database_name:
            return []
        installes = self.installed_theme(database_name)
        if not installes:
            return []
        journal = self.step_log_tail()
        if not journal:
            return []
        return [nom for nom in installes if nom in journal]

    def prompt_uninstall_theme(self, database_name):
        """Proposer de retirer les thèmes AVANT de monter de version.

        Un thème installé traverse la migration : ses copies de vues et ses
        SCSS suivent chaque palier, et chaque palier peut renommer ce dont
        ils dépendent. Le retirer d'abord enlève d'un coup une famille
        entière de pannes, et se refait après.

        « non » par défaut : retirer un thème change l'apparence du site, et
        ce n'est pas à une migration de le décider à la place de quelqu'un.
        La question n'est posée que s'il y a un thème à retirer.
        """
        lst_theme = self.installed_theme(database_name)
        if not lst_theme:
            return
        print(
            f"\n✨ {t('Installed theme(s) on')} '{database_name}' :"
            f" {', '.join(lst_theme)}"
        )
        print(
            f"   {t('A theme carries view copies and SCSS through every')}"
            f" {t('version bump, and a bump can rename what they rely on.')}"
        )
        if not self.confirm(
            f"💬 {t('Uninstall them properly before migrating?')}",
            default=False,
            letters=self.gate_letters(),
        ):
            print(f"ℹ -> {t('Kept. Nothing was uninstalled.')}")
            return
        for theme in lst_theme:
            # Ce script finit par theme_leftover.py, qui pose une
            # question. Un TUBE la rendrait invisible — Python met alors
            # sa sortie en tampon par blocs — et l'on taperait Entrée à
            # l'aveugle, les frappes en trop allant à la question
            # suivante. Le pseudo-terminal de `run_captured` n'a pas ce
            # défaut : l'invite s'affiche comme sur un terminal, et l'on
            # garde tout de même le journal de la désinstallation.
            self.run_captured(
                f"./script/addons/uninstall_addons_theme.sh"
                f" {database_name} {theme}"
            )

    def stale_cow_keys(self, database_name):
        """Les clés des copies COW en retard, sans décor."""
        script_path = os.path.join(
            PATH_MIGRATION_GLOBAL, "reset_stale_cow_views.py"
        )
        if not os.path.exists(script_path):
            return []
        status, _cmd, output = self.todo_upgrade_execute(
            f"{PYTHON_BIN} ./{script_path} -d {database_name} --list-keys",
            get_output=True,
            wait_at_error=False,
            quiet=True,
        )
        if status == 2:
            return []
        return [line.strip() for line in (output or []) if line.strip()]

    def prompt_reset_stale_cow_views(self, database_name):
        """Remettre sur leur vue module des copies COW de `database_name`
        qui ont dérivé (`stale_cow_keys`), choisies dans une LISTE
        (`self.choose`, choix multiple) plutôt que recopiées : une clé mal
        recopiée ne correspond à rien, et l'outil n'en dit rien. Des
        numéros, des plages, ou `tout` pour toutes, lancent
        `reset_stale_cow_views.py --reset <clé>… --apply` (`--reset all`
        pour toutes) ; une réponse vide, l'échéance du compte à rebours,
        [0] et Ctrl+D n'en remettent aucune. « b » et « t » sont ceux de
        la porte (`gate_letters`).

        Rend True seulement si une remise a eu lieu et a réussi : c'est ce
        qui permet de rejouer la commande derrière, qui sans changement
        échouerait de même, indéfiniment.
        """
        lst_key = self.stale_cow_keys(database_name)
        if not lst_key:
            print(
                f"✅ -> {t('No COW copy has drifted from its module view.')}"
            )
            return False
        lst_chosen = self.choose(
            f"✨ {t('Drifted COW copies')} :"
            f" {t('Which one(s) to reset onto the module view?')}",
            lst_key,
            multi=True,
            labels=lst_key,
            letters=self.gate_letters(),
        )
        if not lst_chosen:
            print(f"ℹ -> {t('Kept. Nothing was reset.')}")
            return False
        if len(lst_chosen) == len(lst_key):
            lst_chosen = ["all"]
        args = " ".join(f"--reset {key}" for key in lst_chosen)
        status = self.run_tool(
            "reset_stale_cow_views",
            f"{PYTHON_BIN} ./{os.path.join(PATH_MIGRATION_GLOBAL, 'reset_stale_cow_views.py')}"
            f" -d {database_name} {args} --apply",
        )
        return status == 0

    def prompt_database_cleanup(self, database_name):
        """Proposer le nettoyage OCA avant d'interroger les pages.

        Une migration laisse derrière elle des modèles, colonnes, tables,
        données et menus obsolètes. Les interroger ensuite fait chercher des
        pannes dans des restes qui n'auraient pas dû survivre — et le
        nettoyage lui-même en répare une partie.

        « non » par défaut : cela écrit en base, et c'est à vous d'en
        décider.
        """
        if not self.confirm(
            f"💬 {t('Clean the database before testing the pages?')}",
            default=False,
            letters=self.gate_letters(),
        ):
            return
        self.run_tool(
            "database_cleanup",
            f"{PYTHON_BIN}"
            " ./script/odoo/migration/database_cleanup.py"
            f" -d {database_name}",
        )

    def prompt_smoke_public_url(self, database_name, baseline=False):
        """Proposer d'interroger toutes les pages publiques de la base.

        La liste vient du sitemap — celle qu'Odoo publie pour les moteurs de
        recherche. Une page qui y figure et ne répond pas est une page que
        les visiteurs n'atteignent pas non plus.

        `baseline` marque la mesure d'AVANT le premier palier. Elle ne sert
        pas à réparer — elle sert à savoir ce qui cassait déjà. Sans ce point
        de départ, les mêmes 500 après le palier passent pour un dégât de la
        migration, et l'on cherche du mauvais côté.

        Le serveur ainsi démarré sert AUSSI au back-office : si la base a
        été neutralisée, l'outil se connecte avec l'utilisateur `test` que
        la neutralisation y a posé et ouvre la première page de chaque
        application. Un deuxième outil avec son propre serveur doublerait
        l'attente — le démarrage d'Odoo est ce qui coûte, pas les requêtes.
        """
        if baseline:
            print(
                f"\n✨ {t('Before starting: what already answers, and what')}"
                f" {t('does not. A page broken now will still be broken')}"
                f" {t('after — and that is not the migration.')}"
            )
        if not self.confirm(
            f"💬 {t('Request every public URL of this database now?')}",
            default=True,
            letters=self.gate_letters(),
        ):
            return
        # DIRE ce qui sera parcouru, et le dire AVANT. « si la base a été
        # neutralisée » laisserait la question ouverte pendant tout le
        # parcours, et un saut annoncé en une ligne à la fin d'un long
        # rapport ne se voit pas : on croit alors le back-office testé.
        neutralise = "_neutralize" in database_name
        if neutralise:
            print(
                f"   {t('Public pages, then the back office and /my as the')}"
                f" {t('test user (neutralized database).')}"
            )
        else:
            print(
                f"   {t('Public pages only:')} '{database_name}'"
                f" {t('was not neutralized, so there is no test user to')}"
                f" {t('sign in with.')}"
            )
        self.run_tool(
            "smoke_public_url",
            f"{PYTHON_BIN}"
            " ./script/odoo/migration/smoke_public_url.py"
            f" -d {database_name}"
            + (" --internal-required" if neutralise else ""),
        )

    def show_cow_drift(self, database_name, next_version, mode="diff"):
        """Montre les copies COW à risque. Ne touche à rien.

        Un seul endroit construit la commande : les deux invites — celle de
        l'étape 2 et celle du palier — montraient sinon des choses qui
        pouvaient diverger sans que rien ne le signale.
        """
        cmd = (
            f"{PYTHON_BIN} ./script/odoo/migration/cow_drift.py"
            f" -d {database_name} -t odoo{next_version}.0"
        )
        if mode == "shape":
            cmd += " --shape"
        elif mode == "tui":
            cmd += " --tui"
        self.run_on_terminal(cmd)

    # Les séquences ANSI d'un outil qui se croit — à juste titre — sur un
    # terminal. Elles n'ont aucun sens dans un fichier qu'on relira, et
    # une seule d'entre elles suffit à rendre l'extrait illisible.
    RE_ANSI = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]|\x1b\][^\x07]*\x07")

    def run_captured(self, cmd):
        """Lancer en gardant la sortie, SANS que la commande s'en aperçoive.

        Un tube aurait suffi à capturer — et aurait changé le programme.
        `smoke_public_url` demande `can_ask()`, qui exige stdin ET stdout
        sur un terminal (smoke_public_url.py:63-72) : derrière un tube il
        cesse d'offrir la réparation des vues COW, en silence. C'est
        exactement la classe de régression que `run_on_terminal` évitait
        en ne capturant rien du tout.

        Un pseudo-terminal lève le dilemme : l'enfant voit un vrai
        terminal — `isatty()` y rend True des deux côtés — la
        réponse tapée lui parvient, son code de sortie est intact, et la
        sortie passe tout de même entre nos mains avant d'aller à l'écran.

        Ce qui est écrit dans le journal est nettoyé : les séquences ANSI
        retirées, les secrets caviardés par le MÊME filtre que
        `exec_command_live`, et les fins de ligne du terminal ramenées à
        « \n ». Le terminal, lui, reçoit les octets tels quels.
        """
        import pty

        self.lst_command_executed.append(cmd)
        self.dct_progression["command_executed"] = self.lst_command_executed
        self.write_config()
        print(f"\n🏠 ⬇ {t('Execute command')} :\n")
        print(cmd)
        self.note_step_log(f"$ {cmd}")

        handle = getattr(self, "step_log", None)
        if not handle:
            # Sans journal ouvert il n'y a rien à gagner et un pty à
            # payer : on retombe sur le chemin ordinaire.
            status = subprocess.call(cmd, shell=True, executable="/bin/bash")
            self.note_step_log(f"  -> {status}")
            return status

        reste = bytearray()

        def ecrire(morceau, dernier=False):
            """Journaliser par LIGNES ENTIÈRES.

            Une séquence ANSI coupée entre deux lectures laisserait ses
            débris dans le fichier ; on n'écrit donc qu'une fois la ligne
            complète, et le reliquat part à la fermeture.
            """
            reste.extend(morceau)
            *lignes, tail = bytes(reste).split(b"\n")
            del reste[:]
            if dernier and tail:
                lignes.append(tail)
            else:
                reste.extend(tail)
            for ligne in lignes:
                texte = ligne.decode("utf-8", "replace").replace("\r", "")
                try:
                    handle.write(
                        execute.redact_secrets(self.RE_ANSI.sub("", texte))
                        + "\n"
                    )
                except Exception:
                    return

        def lire(fd):
            morceau = os.read(fd, 4096)
            if morceau:
                ecrire(morceau)
            return morceau

        try:
            brut = pty.spawn(["/bin/bash", "-c", cmd], lire)
            status = os.waitstatus_to_exitcode(brut)
        except Exception as exc:  # noqa: BLE001 - un pty peut manquer
            # Jamais au prix de l'exécution : mieux vaut la commande sans
            # son journal que pas de commande du tout.
            print(f"⚠ {t('capture unavailable')} : {exc}")
            status = subprocess.call(cmd, shell=True, executable="/bin/bash")
        else:
            ecrire(b"", dernier=True)
        self.note_step_log(f"  -> {status}")
        return status

    def run_on_terminal(self, cmd):
        """Le terminal, tel quel, sans rien garder — pour les PLEINS ÉCRANS.

        C'est l'exception : `run_captured` garde la sortie sans que
        la commande s'en aperçoive, et presque tout passe par lui. Deux
        appels restent ici, pour une raison précise.

        `pty.spawn` crée son terminal en 0×0, et l'enfant lit sa taille
        AVANT que le premier octet ne nous parvienne — donc avant qu'on
        puisse la corriger : un programme lancé ainsi voit
        « columns=0, lines=0 ». Sans conséquence pour un outil qui écrit
        des lignes — aucun de ceux qu'on capture ne lit la largeur — mais
        une application Textual s'y disposerait sur rien.

        Rien ne relit cette sortie — elle est REGARDÉE. Et le code de retour
        d'un afficheur ne veut pas dire « erreur » : 1 signifie « il y a des
        copies », ce qui est la raison même de l'avoir ouvert. L'annoncer
        comme un échec inquiétait pour rien.
        """
        self.lst_command_executed.append(cmd)
        self.dct_progression["command_executed"] = self.lst_command_executed
        self.write_config()
        print(f"\n🏠 ⬇ {t('Execute command')} :\n")
        print(cmd)
        self.note_step_log(f"$ {cmd}")
        status = subprocess.call(cmd, shell=True, executable="/bin/bash")
        self.note_step_log(f"  -> {status}")
        return status

    def prompt_cow_prediction(self, database_name, next_version):
        """Que faire des copies COW annoncées, dès l'étape 2 : une question
        oui/non de la porte (`confirm`), oui par défaut. Oui, Entrée et
        l'échéance du mode automatique les neutralisent sur
        `database_name` (réversible : l'arch est gardée), et la commande
        d'annulation s'imprime ; non et Ctrl+D hors compte à rebours ne
        décident rien, la migration redemande au palier. « v », « s » et
        « w » montrent les copies (`show_cow_drift`), puis la même question
        revient ; une faute est dite et la question revient.

        La neutralisation officielle a lieu au palier, sur la base de palier.
        Mais celle-ci en est la source : ce qu'on neutralise ici vaut pour
        tous les paliers, et la lecture n'écrit rien de toute façon. Attendre
        des dizaines de minutes pour seulement REGARDER n'a pas de raison
        d'être.
        """
        neutralize = (
            f"{PYTHON_BIN} ./script/odoo/migration/neutralize_cow_views.py"
            f" -d {database_name} -t odoo{next_version}.0"
        )
        views = {"v": "diff", "s": "shape", "w": "tui"}
        letters = {
            "v": t("what each copy holds"),
            "s": t("why it breaks"),
            "w": t("full screen"),
        }
        while True:
            answer = self.confirm(
                f"💬 {t('Neutralize these COW copies now? (reversible)')}",
                default=True,
                letters=letters,
            )
            if answer not in views:
                break
            self.show_cow_drift(database_name, next_version, views[answer])
        if answer:
            self.todo_upgrade_execute(
                f"{neutralize} --apply", wait_at_error=False
            )
            print(
                f"ℹ -> {t('Undo with')} :"
                f" {neutralize.rsplit(' -t', 1)[0]} --restore"
            )
            return
        print(
            f"ℹ -> {t('Nothing decided')} :"
            f" {t('the migration will ask again at the version bump.')}"
        )

    def neutralize_cow_views(self, database_name, next_version):
        """Offer to neutralize the COW views that would break this bump.

        Renaming their key unpairs them from the module view, so the upgrade
        stops choking on them. Nothing is deleted and the operation is
        reversible (neutralize_cow_views.py --restore), but the choice belongs
        to the user: those copies carry real customizations.
        """
        cmd = (
            f"{PYTHON_BIN} ./script/odoo/migration/neutralize_cow_views.py"
            f" -d {database_name} -t odoo{next_version}.0"
        )
        status, cmd_executed, output = self.todo_upgrade_execute(
            cmd, get_output=True, wait_at_error=False
        )
        # 0 = rien à neutraliser. Lire une phrase anglaise dans la sortie
        # ferait poser la question dès que l'outil parle français.
        if status == 0:
            return

        # « v » et « w » avant de répondre : la question demande de renoncer à
        # une personnalisation sans avoir montré laquelle. Souvent trois lignes
        # — un id, une largeur de conteneur — mais parfois une page entière, et
        # rien dans l'avertissement ne permet de les distinguer.
        letters = {"v": t("View the differences"), "w": t("Full screen")}
        while True:
            answer = self.confirm(
                "💬 "
                + t(
                    "Neutralize these copies so the upgrade can proceed?"
                    " Their arch is kept and the change is reversible."
                ),
                default=True,
                letters=letters,
            )
            if answer == "v":
                self.show_cow_drift(database_name, next_version, "diff")
                self.show_cow_drift(database_name, next_version, "shape")
            elif answer == "w":
                self.show_cow_drift(database_name, next_version, "tui")
            else:
                break

        if not answer:
            print(
                "⚠️ -> Skipped. The data migration will very likely stop on"
                " these views."
            )
            return
        self.todo_upgrade_execute(f"{cmd} --apply", wait_at_error=False)
        print(
            "ℹ -> List them later with:"
            f" {PYTHON_BIN} ./script/odoo/migration/neutralize_cow_views.py"
            f" -d {database_name} --list"
        )

    def repair_cow_render(self, database_name):
        """Les copies de site qui passent le palier et rendent 500 après.

        Deux ruptures qu'aucune autre étape ne voit : un ancrage que la
        vue héritière de la CIBLE réclame et que la copie n'a jamais eu,
        et un `t-call` vers un gabarit que la cible ne livre plus. La page
        rend 500 dès le palier où la rupture apparaît, et rien ne le dit
        avant le test de fumée final.

        On ne neutralise pas : la copie porte une page écrite par
        quelqu'un. On répare, et le contenu reste.

        `wait_at_error=False` : le code 1 de cet outil veut dire « j'ai
        trouvé », pas « je suis tombé ». Sans cela le pilote ouvrirait son
        menu d'erreur sur une réparation qui s'est bien passée.
        """
        outil = os.path.join(PATH_MIGRATION_GLOBAL, "fix_cow_render.py")
        if not os.path.isfile(outil):
            return
        self.todo_upgrade_execute(
            f"{PYTHON_BIN} ./{outil} -d {database_name} --apply",
            wait_at_error=False,
        )

    def drop_duplicate_index(self, database_name, next_version):
        """Les index qu'Odoo 17 a rebaptisés sans supprimer les anciens.

        `make_index_name` a changé de convention en 17 — `table_col_index`
        est devenu `table__col_index` — et rien ne retire le premier. Les
        deux restent, et PostgreSQL les entretient TOUS LES DEUX à chaque
        écriture. Le doublon vient du chemin de migration lui-même, et non
        d'un accident d'exécution : toute base qui franchit le palier 17
        avec des index à l'ancien nom porte ces doublons, quel que soit le
        déroulé.

        À partir de 17 seulement : avant, la convention n'a pas changé et
        l'outil ne trouverait rien — le lancer six fois pour rien ferait
        du bruit dans un journal qu'on lit déjà mal.

        `wait_at_error=False` : avec `--apply`, le code 1 signifie « il en
        reste », pas « je suis tombé ». Un index redondant qui survit ne
        justifie pas d'arrêter une migration de six paliers ; l'outil
        l'écrit, et le journal le garde.
        """
        if next_version < 17:
            return
        outil = os.path.join(PATH_MIGRATION_GLOBAL, "fix_duplicate_index.py")
        if not os.path.isfile(outil):
            return
        self.todo_upgrade_execute(
            f"{PYTHON_BIN} ./{outil} -d {database_name} --apply",
            wait_at_error=False,
        )

    def restore_config_defaults(self, database_name, is_last_version):
        """Les réglages par défaut qu'aucune migration ne recrée.

        `product.list0` n'a été déclaré que jusqu'à Odoo 16 et
        `account.reconciliation_model_default_rule` seulement en 12 : ils
        naissent aujourd'hui d'un événement qu'une migration ne déclenche
        jamais. La base arrive donc en 18 sans liste de prix par défaut, et
        cela ne se découvre qu'au premier devis.

        AU DERNIER PALIER seulement. L'outil charge le registre Odoo — une
        quarantaine de secondes — et seul l'état final compte : recréer la
        liste au palier 13 pour la voir disparaître au 16 ne servirait qu'à
        allonger six fois la migration.

        `wait_at_error=False` : même raison que pour les index. Le code 1
        veut dire « il en manque encore après la réparation », ce que
        l'outil écrit lui-même.
        """
        if not is_last_version:
            return
        outil = os.path.join(
            PATH_MIGRATION_GLOBAL, "restore_config_defaults.py"
        )
        if not os.path.isfile(outil):
            return
        self.todo_upgrade_execute(
            f"{PYTHON_BIN} ./{outil} -d {database_name} --apply",
            wait_at_error=False,
        )

    def diff_cow_views(self, database_name, label_before, label_after):
        """Print what the version bump did to the website COW views."""
        directory = os.path.join(
            PATH_MIGRATION_PRIVATE, database_name, "cow_snapshots"
        )
        path_before = os.path.join(directory, f"{label_before}.json")
        path_after = os.path.join(directory, f"{label_after}.json")
        if not (os.path.exists(path_before) and os.path.exists(path_after)):
            return
        self.todo_upgrade_execute(
            f"{PYTHON_BIN} ./script/odoo/migration/snapshot_cow_views.py"
            f" --diff {path_before} {path_after}",
            wait_at_error=False,
        )

    @staticmethod
    def parse_module_list_file(file_path):
        """Read a module list file, return [(module, reason), ...].

        Accepted syntax, one module per line with an optional justification:

            queue_job          # blocks 12->13, trigger queue_job_notify
            mgmtsystem_hazard  # not ported to 13.0

        Commas and several names per line are also accepted, so a list copied
        from a command line works as-is. Blank lines and full-line comments are
        ignored.

        Reading « f.readline().split() » would keep only the FIRST line: a
        multi-line list would be silently truncated, and a comma-separated
        list would collapse into one bogus module name.
        """
        lst_module = []
        with open(file_path, "r", encoding="utf-8") as f:
            for line in f:
                content, _, reason = line.partition("#")
                for module_name in content.replace(",", " ").split():
                    lst_module.append((module_name, reason.strip()))
        return lst_module

    @staticmethod
    def print_uninstall_reason(lst_detail):
        """Show WHY each module goes away.

        Which modules must be dropped depends on the database, and a removal
        without a stated reason is a decision nobody can review later.
        """
        for name, reason, origin in lst_detail:
            print(
                f"   - {name}"
                + (f" — {reason}" if reason else " — ⚠️ no reason given")
                + f"  [{origin}]"
            )

    def read_uninstall_module_list(self, start_version, database_name):
        """Modules to uninstall before migrating start_version -> next.

        Reads the per-database private list first, then the shared versioned
        defaults; duplicates are dropped, keeping the first occurrence.

        Returns (lst_module, lst_detail) where lst_detail carries
        (module, reason, origin_file) so the caller can justify each removal.
        """
        file_name = (
            f"uninstall_module_list_odoo{start_version * 10}"
            f"_to_odoo{(start_version + 1) * 10}.txt"
        )
        lst_path = [
            os.path.join(PATH_MIGRATION_PRIVATE, database_name, file_name),
            os.path.join(PATH_MIGRATION_GLOBAL, file_name),
        ]

        lst_module = []
        lst_detail = []
        for file_path in lst_path:
            if not os.path.exists(file_path):
                continue
            for module_name, reason in self.parse_module_list_file(file_path):
                if module_name in lst_module:
                    continue
                lst_module.append(module_name)
                lst_detail.append((module_name, reason, file_path))
        return lst_module, lst_detail

    def split_present_missing(self, lst_module):
        """Split a module list into (present, missing) against the ACTIVE code.

        « Missing » means the addons path no longer holds the module — not
        that it is absent from the database. The distinction matters because
        check_addons_exist.py refuses the WHOLE uninstall for a single missing
        name, so the modules that ARE there never get uninstalled either.
        """
        lst_missing, _lst_duplicate = self.check_addons_exist(lst_module)
        set_missing = set(lst_missing or [])
        return (
            [name for name in lst_module if name not in set_missing],
            [name for name in lst_module if name in set_missing],
        )

    def prompt_uninstall_missing(self, lst_present, lst_missing):
        """La liste à désinstaller (vide pour rien) quand `lst_missing`, une
        partie de la liste, n'a plus de code : un choix de la porte
        (`choose`) entre `lst_present`, la liste entière, que la commande
        refusera, et rien. Les présents sont le défaut ; sans présent,
        « rien » vient en tête et devient le défaut, pour qu'un « 1 » tapé
        par habitude ne lance rien. MigrationStop sur [0], et sur Ctrl+D
        hors compte à rebours."""
        print()
        print(
            f"⚠️  {len(lst_missing)} "
            f"{t('modules of the list have no code in the active Odoo:')}"
        )
        for name in lst_missing:
            print(f"      {name}")
        print(f"    {t('Odoo cannot uninstall a module whose code is gone;')}")
        print(f"    {t('one of them fails the whole uninstall command.')}")
        print()
        if lst_present:
            print(
                f"    {len(lst_present)} "
                f"{t('are present and can be uninstalled:')}"
            )
            for name in lst_present:
                print(f"      {name}")
        else:
            print(f"    {t('No module of the list is present.')}")
        print()
        choices = {
            "present": (
                t("Uninstall the present ones, skip the missing"),
                lst_present,
            ),
            "all": (
                t("Try the whole list anyway (it will fail)"),
                lst_present + lst_missing,
            ),
            "none": (t("Uninstall nothing, continue"), []),
        }
        options = (
            ["present", "all", "none"] if lst_present else ["none", "all"]
        )
        answer = self.choose(
            f"💬 {t('What to uninstall?')}",
            options,
            default=options[0],
            labels=[choices[option][0] for option in options],
        )
        if answer is None:
            raise MigrationStop()
        return choices[answer][1]

    def uninstall_list_for(self, next_version, database_name, extra=()):
        """Ce qu'il faut retirer avant `next_version`, liste du palier comprise.

        DEUX endroits bâtissent le clone intermédiaire : l'étape
        « Uninstall module », et « Choose delete missing module » qui le
        jette et le refait depuis la version précédente. Le second, s'il ne
        rejoue que les modules choisis là, perd la liste du palier avec le
        clone : un module retiré par la première désinstallation revient,
        et la version suivante refuse de charger. Une seule fonction, pour
        que les deux ne puissent pas diverger.

        `dict.fromkeys` dédoublonne au passage : la liste choisie porte
        parfois deux fois le même nom.
        """
        lst_file, lst_detail = self.read_uninstall_module_list(
            next_version - 1, database_name
        )
        if lst_detail:
            print(
                f"✨ {t('Modules to uninstall before Odoo')}{next_version} :"
            )
            self.print_uninstall_reason(lst_detail)
        return list(dict.fromkeys(list(extra) + lst_file))

    def uninstall_from_database(
        self, lst_module_to_uninstall, database_name, actual_version
    ):
        if not lst_module_to_uninstall:
            return
        # Sort out what the active code still holds BEFORE calling the script:
        # it aborts on the first missing name and takes the rest down with it.
        lst_present, lst_missing = self.split_present_missing(
            lst_module_to_uninstall
        )
        if lst_missing:
            self.add_comment_progression(
                "uninstall - no code for: " + ", ".join(lst_missing)
            )
            lst_module_to_uninstall = self.prompt_uninstall_missing(
                lst_present, lst_missing
            )
            if not lst_module_to_uninstall:
                print(f"⏭  {t('Nothing uninstalled.')}")
                return
        uninstall_module = ",".join(lst_module_to_uninstall)
        self.todo_upgrade_execute(
            f"./script/addons/uninstall_addons.sh {database_name} {uninstall_module}",
            single_source_odoo=True,
        )

        lst_left = self.still_installed(database_name, lst_module_to_uninstall)
        # UN SEUL nom fautif emporte tout le lot : « module uninstall »
        # prend une liste, et Odoo annule la transaction entière au premier
        # échec. Un module qui échoue, par exemple sur une colonne absente,
        # fait tomber tous les autres avec lui, y compris ceux qui n'ont
        # plus de code au palier suivant et y montent « installed » sans
        # rien pour les charger.
        #
        # On reprend donc un par un : ce qui peut partir part, et l'on
        # nomme précisément ce qui résiste.
        if lst_left and len(lst_module_to_uninstall) > 1:
            lst_left = self.uninstall_one_by_one(database_name, lst_left)
        if lst_left is None:
            # Base illisible : on ne sait pas. Le dire, plutôt que de trancher.
            print(f"⚠️  {t('Could not verify the uninstall.')}")
            lst_left = []
        elif lst_left:
            self.add_comment_progression(
                "uninstall - still installed: " + ", ".join(lst_left)
            )
            print(
                f"❌ {t('The uninstall did not take:')} {', '.join(lst_left)}"
            )
            print(f"   {t('Odoo exits 0 even when it removes nothing.')}")

        # Update list installed module — only what was REALLY uninstalled, so
        # a module left in place stays counted as installed.
        self.dct_module_per_version[actual_version] = sorted(
            list(
                set(self.dct_module_per_version[actual_version])
                - (set(lst_module_to_uninstall) - set(lst_left))
            )
        )
        self.dct_progression["dct_module_per_version"] = (
            self.dct_module_per_version
        )
        self.write_config()

    def uninstall_one_by_one(self, database_name, lst_module):
        """Reprendre module par module, et rendre ce qui résiste encore.

        Appelée seulement quand le lot a échoué : une commande par nom
        coûte un démarrage d'Odoo chacune, ce qu'on ne paie pas pour
        rien. Ce qu'on y gagne est qu'un module fautif cesse de protéger
        les autres.
        """
        reste = []
        for nom in lst_module:
            print(f"⧖ {t('Retrying alone:')} {nom}")
            self.todo_upgrade_execute(
                f"./script/addons/uninstall_addons.sh {database_name} {nom}",
                single_source_odoo=True,
                wait_at_error=False,
            )
            encore = self.still_installed(database_name, [nom])
            if encore is None or encore:
                reste.append(nom)
        return reste

    def install_from_database(
        self, lst_module_to_install, database_name, actual_version
    ):
        if not lst_module_to_install:
            return
        install_module = ",".join(lst_module_to_install)
        self.todo_upgrade_execute(
            f"./script/addons/install_addons.sh {database_name} {install_module}",
            single_source_odoo=True,
        )

        # Update list installed module
        self.dct_module_per_version[actual_version] = sorted(
            list(
                set(
                    self.dct_module_per_version[actual_version]
                    + lst_module_to_install
                )
            )
        )
        self.dct_progression["dct_module_per_version"] = (
            self.dct_module_per_version
        )
        self.write_config()

    def check_addons_exist(
        self, lst_module_to_check, ignore_error=True, get_all_info=False
    ):
        str_module_to_check = ",".join(sorted(lst_module_to_check))
        status, cmd_executed, dct_output = self.todo_upgrade_execute(
            f"{PYTHON_BIN} ./script/addons/check_addons_exist.py --format_json --output_json -m {str_module_to_check}",
            get_output=True,
            output_is_json=True,
            wait_at_error=not ignore_error,
        )

        lst_module_missing = dct_output.get("missing")
        lst_module_duplicate = dct_output.get("duplicate")
        if get_all_info:
            lst_module_error = dct_output.get("error")
            lst_module_exist = dct_output.get("exist")
            return (
                lst_module_missing,
                lst_module_duplicate,
                lst_module_exist,
                lst_module_error,
            )

        return lst_module_missing, lst_module_duplicate

    def switch_odoo(self, odoo_version):
        int_odoo_version = int(float(odoo_version))

        # Expect odoo_version like 12.0
        lst_version, lst_version_installed, odoo_installed_version = (
            get_odoo_version()
        )
        if odoo_installed_version != f"odoo{int_odoo_version}.0":
            print(
                f"⧖ -> Was '{odoo_installed_version}', Switch to odoo{int_odoo_version}.0"
            )
            self.todo_upgrade_execute(f"make switch_odoo_{int_odoo_version}")
            self.todo_upgrade_execute("make config_gen_all")

    def install_OCA_odoo_module_migrator(self):
        if not os.path.exists(PATH_VENV_MODULE_MIGRATOR):
            self.todo_upgrade_execute(
                f"cd {PATH_OCA_ODOO_MODULE_MIGRATOR} && python -m venv {VENV_NAME_MODULE_MIGRATOR} && source {VENV_NAME_MODULE_MIGRATOR}/bin/activate && pip3 install -r requirements.txt"
            )

    def install_OCA_openupgrade(self, next_version):
        # TODO install odoorpc==0.7.0
        # openupgradelib
        # openupgrade_path = f"odoo{next_version}.0/OCA_OpenUpgrade"
        # venv_oca_path = f"{openupgrade_path}/.venv"
        # if os.path.exists(venv_oca_path):
        #     return
        lst_version, lst_version_installed, odoo_installed_version = (
            get_odoo_version()
        )
        extract_version = f"{next_version}.0"
        dct_erplibre_info = [
            a for a in lst_version if a.get("odoo_version") == extract_version
        ]
        if not dct_erplibre_info:
            raise Exception(f"Cannot extract {extract_version}")
        dct_erplibre_info = dct_erplibre_info[0]
        erplibre_version = dct_erplibre_info.get("erplibre_version")
        # self.todo_upgrade_execute(
        #     f".venv.{erplibre_version}/bin/python -m venv {venv_oca_path} && {venv_oca_path}/bin/pip3 install -r {openupgrade_path}/requirements.txt"
        # )
        self.todo_upgrade_execute(
            f".venv.{erplibre_version}/bin/pip install odoorpc==0.7.0"
        )
        self.todo_upgrade_execute(
            f".venv.{erplibre_version}/bin/pip install openupgradelib"
        )
        return erplibre_version

    def todo_upgrade_execute(
        self,
        cmd,
        single_source_odoo=False,
        new_env=None,
        quiet=False,
        get_output=False,
        output_is_json=False,
        wait_at_error=True,
        attempt=1,
    ):
        if output_is_json and not get_output:
            get_output = True
        output = None
        if get_output:
            status, cmd_executed, output = self.execute.exec_command_live(
                cmd,
                source_erplibre=False,
                single_source_odoo=single_source_odoo,
                new_env=new_env,
                return_status_and_output_and_command=True,
                quiet=quiet,
            )
        else:
            status, cmd_executed = self.execute.exec_command_live(
                cmd,
                source_erplibre=False,
                single_source_odoo=single_source_odoo,
                new_env=new_env,
                return_status_and_command=True,
                quiet=quiet,
            )
        self.lst_command_executed.append(cmd_executed)
        self.dct_progression["command_executed"] = self.lst_command_executed
        self.write_config()
        if execute.Execute.interrupted:
            # Ctrl+C n'est pas un échec à réparer : ni menu d'erreur ni
            # rejeu, la migration s'arrête comme avant, l'échec inscrit.
            self.record_event("command", cmd, status or 1)
            raise KeyboardInterrupt
        # None means « the command never reported a status » -> treat it as a
        # failure, never as a success (defence in depth: exec_command_live now
        # always sets one, but a silent None must not skip this prompt).
        if (status is None or status) and wait_at_error:
            # AVANT l'invite : si l'on répond ctrl+c, l'échec doit tout de
            # même figurer dans l'état — c'est précisément celui qu'on
            # cherchera en revenant.
            self.record_event("command", cmd, status if status else 1)
            wait_status, repare = self._prompt_on_error(
                self.database_from_command(cmd)
            )

            if wait_status == "1":
                # Le rejeu AUTOMATIQUE est borné ; celui qu'on demande à la
                # main ne l'est pas. Sans cette borne, une réparation qui
                # n'y suffit pas relancerait la commande indéfiniment — et
                # une migration lancée en auto-exécution tournerait toute
                # la nuit sur le même échec.
                if repare and attempt >= self.MAX_ERROR_RETRY:
                    print(
                        f"🛑 {t('Still failing after')}"
                        f" {self.MAX_ERROR_RETRY}"
                        f" {t('attempts: this one needs a developer.')}"
                    )
                else:
                    return self.todo_upgrade_execute(
                        cmd,
                        single_source_odoo=single_source_odoo,
                        new_env=new_env,
                        quiet=quiet,
                        get_output=get_output,
                        output_is_json=output_is_json,
                        wait_at_error=wait_at_error,
                        attempt=attempt + 1,
                    )

        if get_output:
            if output_is_json:
                str_output = json.loads("".join(output))
                return status, cmd_executed, str_output
            return status, cmd_executed, output
        return status, cmd_executed

    def check_and_clone_source_to_target_migration_code(
        self, next_version, source_addons_path, target_addons_path
    ):
        if not os.path.exists(os.path.join(source_addons_path, ".git")):
            return
        if os.path.exists(os.path.join(target_addons_path, ".git")):
            return
        # if not os.path.exists(target_addons_path):
        #     cmd_mkdir = f"mkdir -p {target_addons_path}"
        #     status, cmd_executed, lst_output = self.todo_upgrade_execute(
        #         cmd_mkdir,
        #         get_output=True,
        #     )
        #     return
        source_dir_name = os.path.basename(source_addons_path)
        # Clone a project for next version
        # Get actual branch
        cmd_git_clone_migrate_source = (
            f"cd {source_addons_path} && git branch --show-current && cd ~-"
        )
        status, cmd_executed, lst_output = self.todo_upgrade_execute(
            cmd_git_clone_migrate_source,
            get_output=True,
        )
        branch_source = lst_output[0].strip() if len(lst_output) else ""
        if not branch_source:
            # Get branch from repo
            branch_source = self.get_branch_name_from_local_manifest(
                source_addons_path, f"{next_version}.0"
            )
        branch_target = branch_source.replace(
            str(next_version - 1), str(next_version)
        )
        # Get remote branch for actual version
        cmd_git_clone_migrate_source_same_target = (
            f"cd {source_addons_path} "
            f"&& git fetch --all "
            f'&& git branch -vv | grep "{branch_source}" '
            f"&& cd ~-"
        )
        cmd_git_clone_migrate_source_same_target_remote_only = (
            f"cd {source_addons_path} && git remote && cd ~-"
        )
        status, cmd_executed, lst_output = self.todo_upgrade_execute(
            cmd_git_clone_migrate_source_same_target,
            get_output=True,
            wait_at_error=False,
        )
        if status == 1:
            status, cmd_executed, lst_output = self.todo_upgrade_execute(
                cmd_git_clone_migrate_source_same_target_remote_only,
                get_output=True,
            )
            if lst_output:
                remote = lst_output[0].strip()
                # TODO write this modification into repo manifest
            else:
                remote = self.ask_remote(
                    t("The branch is not pushed. Remote:")
                )
        else:
            local_branch, remote, remote_branch = (
                self.get_local_branch_remote_actual_branch_git(
                    lst_output,
                )
            )
        # Get remote branch for next version
        remote_branch_target = f"{remote}/{branch_target}"
        cmd_git_clone_migrate_source_same_target = (
            f"cd {source_addons_path} "
            f"&& git fetch --all "
            f'&& git branch --remotes -vv | grep "{remote_branch_target} " '
            f"&& cd ~-"
        )
        status, cmd_executed, lst_output = self.todo_upgrade_execute(
            cmd_git_clone_migrate_source_same_target,
            get_output=True,
            wait_at_error=False,
        )
        has_existing_target_branch = any([a.strip() for a in lst_output])

        # TODO check config if path is added
        # Get remote branch address
        cmd_remote_address = (
            f"cd {source_addons_path} && git remote get-url {remote} && cd ~-"
        )
        status, cmd_executed, lst_output = self.todo_upgrade_execute(
            cmd_remote_address,
            get_output=True,
        )

        remote_address = lst_output[0].strip()

        # TODO some time, the clone has error, need to repeat
        branch_to_clone = (
            branch_target if has_existing_target_branch else branch_source
        )

        cmd_git_clone = (
            f"cd {os.path.dirname(target_addons_path)} "
            f"&& git clone {remote_address} {source_dir_name} -b {branch_to_clone} && cd ~-"
        )
        status, cmd_executed, lst_output = self.todo_upgrade_execute(
            cmd_git_clone,
            get_output=True,
        )
        if not has_existing_target_branch:
            cmd_git_clone = (
                f"cd {target_addons_path} "
                f"&& if git rev-parse --verify --quiet refs/heads/{branch_target}; then "
                f"git checkout {branch_target}; else git checkout -b {branch_target}; fi "
                f"&& cd ~-"
            )
            status, cmd_executed, lst_output = self.todo_upgrade_execute(
                cmd_git_clone,
                get_output=True,
            )

    def get_branch_name_from_local_manifest(self, addons_path, default_branch):
        """La branche que suit le dépôt `addons_path` dans le manifeste local.

        Un manifeste fusionné avec --freeze porte un commit dans
        « revision » : la branche est alors lue dans « dest-branch » puis
        « upstream ». Rend `default_branch` pour un dépôt absent du
        manifeste, ou un commit sans branche connue.
        """
        relative_addons_path = addons_path.replace(os.getcwd() + "/", "")
        git_tool = GitTool()
        dct_remote, dct_project, default_remote = (
            git_tool.get_manifest_xml_info(filename=LOCAL_MANIFEST)
        )
        for dct_repo in dct_project.values():
            path = dct_repo.get("@path")
            if path == relative_addons_path:
                branch = manifest_branch(
                    dct_repo.get("@revision"),
                    dct_repo.get("@upstream"),
                    dct_repo.get("@dest-branch"),
                )
                return branch or default_branch
        return default_branch

    def get_local_branch_remote_actual_branch_git(self, lst_output):
        for line in lst_output:
            # The current branch is marked with an asterisk (*) at the start of the line
            if not line.strip().startswith("*"):
                continue
            # Split the line to isolate the remote and remote branch name
            parts = line.split()
            if len(parts) >= 4:
                # The remote and remote branch are in the 4th part, e.g., '[origin/main]'
                remote_info = parts[3].strip("[]")
                if "/" not in remote_info:
                    # TODO search remote and associate branch
                    remote_info = self.ask_remote(
                        t("The branch is not pushed. Remote/branch:"),
                        branch=True,
                    )
                # Split 'origin/main' into 'origin' and 'main'
                remote, remote_branch = remote_info.split("/", 1)
                return parts[1], remote, remote_branch
        return None, None, None

    def ask_remote(self, text, branch=False):
        """Le remote tapé à `text` (`ask`, à rebours en mode automatique),
        sans ses blancs ; avec `branch`, un « remote/branche », redemandé
        tant qu'il n'a pas de « / ». Vide, Ctrl+D et l'échéance disent de
        pousser la branche, puis lèvent MigrationStop."""
        while True:
            try:
                answer = self.ask(f"💬 {text} ").strip()
            except EOFError:
                answer = ""
            if not answer:
                print(t("Push the branch to its remote, then relaunch."))
                raise MigrationStop()
            if not branch or "/" in answer:
                return answer
            print(f"{t('Not a remote/branch: ')}{answer}")

    MAX_EVENT = 200

    # Le nom de fichier d'une étape est calculé PAR L'ÉCRAN D'ÉTAT, et
    # importé ici. Deux formules dériveraient, et l'écran chercherait alors
    # un fichier que personne n'écrit — sans rien signaler, puisqu'un
    # fichier absent se lit comme une étape sans journal.
    step_slug = staticmethod(migration_status.step_slug)

    def log_dir(self):
        """Où vivent les journaux de CETTE migration. Créé à la demande.

        Sous le nom de la base, comme les archives et les instantanés COW :
        deux migrations menées de front ne doivent pas écrire dans le même
        fichier, et l'on veut pouvoir tout emporter d'un seul répertoire.
        """
        database = (getattr(self, "dct_progression", None) or {}).get(
            "config_database_name"
        ) or "sans-nom"
        chemin = os.path.join(PATH_MIGRATION_PRIVATE, database, STEP_LOG_DIR)
        try:
            os.makedirs(chemin, exist_ok=True)
        except OSError:
            return None
        if database != UNNAMED_MIGRATION:
            self.adopt_unnamed_logs(chemin)
        return chemin

    def adopt_unnamed_logs(self, chemin):
        """Rapatrier les journaux écrits AVANT que la base ne soit nommée.

        Les deux premières étapes — inspecter l'archive, la restaurer —
        tournent avant qu'on ait choisi le nom de la base. Leurs journaux
        atterrissent donc sous « sans-nom », c'est-à-dire hors de la
        migration à laquelle ils appartiennent, et invisibles depuis
        l'écran d'état tant qu'ils ne la rejoignent pas.

        En AJOUT si le fichier existe déjà : une reprise peut avoir écrit
        des deux côtés, et écraser perdrait le premier passage.
        """
        if getattr(self, "_unnamed_adopted", False):
            return
        self._unnamed_adopted = True
        source = os.path.join(
            PATH_MIGRATION_PRIVATE, UNNAMED_MIGRATION, STEP_LOG_DIR
        )
        if not os.path.isdir(source) or os.path.abspath(
            source
        ) == os.path.abspath(chemin):
            return
        for nom in sorted(os.listdir(source)):
            depart = os.path.join(source, nom)
            arrivee = os.path.join(chemin, nom)
            if not os.path.isfile(depart):
                continue
            try:
                with open(
                    depart, "r", encoding="utf-8", errors="replace"
                ) as f:
                    contenu = f.read()
                with open(arrivee, "a", encoding="utf-8") as f:
                    f.write(contenu)
                os.remove(depart)
            except OSError:
                continue
        try:
            os.rmdir(source)
        except OSError:
            pass

    def open_step_log(self, msg):
        """Rediriger la sortie des commandes vers le journal de cette étape.

        En AJOUT, jamais en écrasement : une étape rejouée après un retour
        en arrière doit s'ajouter à ce qu'on savait d'elle, pas l'effacer.
        C'est précisément l'historique qu'on vient relire.
        """
        self.close_step_log()
        chemin = self.log_dir()
        if not chemin:
            return
        fichier = os.path.join(chemin, f"{self.step_slug(msg)}.log")
        try:
            handle = open(fichier, "a", encoding="utf-8", buffering=1)
        except OSError:
            return
        handle.write(f"\n===== {datetime.datetime.now()} — {msg} =====\n")
        self.step_log = handle
        if getattr(self, "execute", None) is not None:
            self.execute.log_sink = handle

    def close_step_log(self):
        handle = getattr(self, "step_log", None)
        if handle:
            try:
                handle.close()
            except Exception:
                pass
        self.step_log = None
        if getattr(self, "execute", None) is not None:
            self.execute.log_sink = None

    def note_step_log(self, texte):
        """Écrire une ligne dans le journal de l'étape en cours.

        Ce qui passe par `run_on_terminal` n'a PAS de sortie capturable —
        un tube y ferait renoncer les pleins écrans.
        On garde donc au moins la commande et son verdict.
        """
        handle = getattr(self, "step_log", None)
        if not handle:
            return
        try:
            handle.write(f"[{datetime.datetime.now()}] {texte}\n")
        except Exception:
            pass

    def record_event(self, kind, name, status, detail=""):
        """Garder ce qui s'est MAL passé, et ce que les outils ont conclu.

        Le journal existant (`command_executed`) dit ce qui a été LANCÉ,
        jamais ce que cela a donné. Après six paliers on lit deux cents
        lignes de commandes sans savoir laquelle a échoué, ni ce que le
        test de fumée a trouvé. C'est cette question-là que l'écran d'état
        doit pouvoir répondre.

        Borné : une migration lance des centaines de commandes, et un
        fichier de progression qui enfle sans limite finit par coûter plus
        cher à écrire qu'à lire.
        """
        lst = list(self.dct_progression.get("lst_event") or [])
        lst.append(
            {
                "at": str(datetime.datetime.now()),
                "step": getattr(self, "current_step", "") or "",
                "kind": kind,
                "name": name,
                "status": status,
                "detail": str(detail)[:500],
            }
        )
        self.dct_progression["lst_event"] = lst[-self.MAX_EVENT :]
        self.write_config()
        # ET sur disque, en AJOUT, hors du fichier de progression. Celui-ci
        # est archivé puis remis à zéro quand on recommence une migration :
        # tout ce qu'on y a mis disparaîtrait alors de l'écran d'état, au
        # moment précis où l'on cherche à comprendre pourquoi il a fallu
        # recommencer.
        self.append_event_file(lst[-1])
        self.note_step_log(f"[{kind}] {name} -> {status}")

    def append_event_file(self, event):
        """Ajouter l'événement au journal permanent, une ligne de JSON.

        JSONL et non JSON : un fichier qu'on complète ligne à ligne
        survit à une interruption au milieu d'une écriture, là où un
        tableau JSON réécrit en entier ne laisserait qu'un fichier
        tronqué — donc illisible, donc perdu en totalité.
        """
        chemin = self.log_dir()
        if not chemin:
            return
        try:
            with open(
                os.path.join(chemin, EVENT_FILE), "a", encoding="utf-8"
            ) as handle:
                handle.write(json.dumps(event, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def run_tool(self, name, cmd):
        """Lancer un outil de migration et RETENIR sa conclusion.

        Les outils partagent une convention de code de sortie — 0 rien à
        signaler, 1 des trouvailles, 2 l'outil a échoué — et c'est
        exactement ce qu'on veut relire plus tard. Sans cela, « le test de
        fumée est-il passé ? » n'a pas de réponse une heure après.
        """
        status = self.run_captured(cmd)
        self.record_event("test", name, status, cmd)
        return status

    def add_comment_progression(self, comment):
        """Marquer une étape dans le journal, et devenir CETTE étape.

        Vingt en-têtes d'étape passent par ici contre sept par
        `print_step` : toute la boucle des paliers n'utilise que celle-ci.
        Ne poser l'étape courante que dans l'autre laisserait chaque
        verdict d'outil estampillé d'une étape périmée — et le résumé des
        tests paraîtrait global au lieu de suivre les paliers.

        C'est le MÊME marqueur que `journal_by_step` découpe : une seule
        notion d'étape, posée à un seul endroit.
        """
        comment_to_add = f"# {comment}"
        self.lst_command_executed.append(comment_to_add)
        self.dct_progression["command_executed"] = self.lst_command_executed
        self.current_step = comment
        self.open_step_log(comment)
        self.write_config()
