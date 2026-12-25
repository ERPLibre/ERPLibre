#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

import contextlib
import datetime
import fcntl
import functools
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import zipfile
from uuid import uuid4

from script.odoo.outbound_guard import netns
from script.todo import (
    auto_ask,
    migration_state,
    migration_status,
    todo_file_browser,
    todo_prefs,
)
from script.todo.version_manager import get_odoo_version

try:
    from script.todo.todo_couleur import bleu_poudre, retour
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - fallback when i18n is unavailable

    def t(key: str) -> str:
        return key

    def retour(libelle: str) -> str:
        return f"[0] {libelle}"

    def bleu_poudre(texte: str) -> str:
        return texte


new_path = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.append(new_path)

from script.database import migration_cluster, pg_connexion, pg_state
from script.execute import execute
from script.git.git_tool import GitTool
from script.git.manifest_freeze import manifest_branch
from script.todo.version_manager import odoo_tree_layout  # noqa: F401

_logger = logging.getLogger(__name__)

PYTHON_BIN = ".venv.erplibre/bin/python3"
# Où va la sauvegarde finale d'une migration, dans le checkout principal.
FINAL_BACKUP_DIR = os.path.join("private", "image_db")
# L'état d'une migration appartient au checkout (migration_state).
UPGRADE_DATABASE_CONFIG_LOG = migration_state.PROGRESSION
UPGRADE_LOCK = migration_state.LOCK
# UPGRADE_MODULE_CONFIG_LOG = ".venv.erplibre/odoo_module_migration_log.json"
VENV_NAME_MODULE_MIGRATOR = ".venv"
LST_PATH_OCA_ODOO_MODULE_MIGRATOR = ["script", "OCA_odoo-module-migrator"]
PATH_OCA_ODOO_MODULE_MIGRATOR = "./" + "/".join(LST_PATH_OCA_ODOO_MODULE_MIGRATOR)
PATH_VENV_MODULE_MIGRATOR = os.path.join(
    PATH_OCA_ODOO_MODULE_MIGRATOR, VENV_NAME_MODULE_MIGRATOR
)
PATH_SOURCE_VENV_MODULE_MIGRATOR = os.path.join(
    PATH_VENV_MODULE_MIGRATOR, "bin", "activate"
)
FILENAME_ODOO_VERSION = ".odoo-version"
LOCAL_MANIFEST = os.path.join(".repo", "local_manifests", "erplibre_manifest.xml")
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
# Le journal des réponses aux invites (auto_ask.ENV_ANSWERS_FILE), à côté
# de la progression : il appartient au checkout comme elle.
UPGRADE_ANSWERS_FILE = os.path.join(migration_state.STATE_DIR, "answers.jsonl")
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
        # Neutralisée ou production : décidé une fois, à l'étape 1, et
        # porté aussi par le nom de la base.
        "config_neutralize",
        "config_migrate_repo",
        "date_create",
        "date_update",
        "migration_file",
        "target_odoo_version",
        # Le cluster PostgreSQL de la migration, fixé à son début : une
        # reprise, même rembobinée, se rebranche sur le même.
        "config_pg_cluster",
    }
)

# Clés que leur nom ne rattache à aucune étape, et l'étape qui les produit.
#
# Tout le reste s'auto-décrit : `state_<n>_` et `config_state_<n>_` nomment
# leur étape. Ces huit-là sont les sorties de la recherche de modules de
# l'étape 0 ; `dct_module_exist` est ensuite lu par l'étape 4.
# `modules_reinstalled` et `module_renamed` notent les modules retirés faute
# de code, aux étapes 1 et 4, pour les réinstaller à la cible : un retour à
# l'étape 0 les efface, un retour plus loin les garde — les modules retirés
# avant ce point ne repassent pas par l'inscription.
#
# `state_1_update_all` est l'exception inverse : son nom dit 1, son travail
# est celui de l'étape 2 — c'est la mise à jour précoce, offerte avant la
# neutralisation quand la base vient d'une vieille version.
#
# `foreign_keys_repaired` naît à l'étape 1, juste après la restauration, et
# s'enrichit à chaque palier : rejouer l'étape 1 refait la base et l'efface,
# rejouer un palier écrase seulement l'entrée de la base qu'il clone.
# `code_ahead_updated` et `module_actions` suivent la même règle : nés à
# l'étape 1 sur la base restaurée, enrichis avant chaque palier, une
# entrée par module et par action. `restore_filestore`, le contrôle du
# filestore de la restauration, ne vit que par l'étape 1 qui restaure.
# `orphan_views` naît à l'étape 1, avant la mise à jour du code en avance,
# et s'enrichit à l'étape 2 et à chaque palier, une entrée par base.
# `obsolete_model_refs` naît à l'étape 4, avant la mise à jour qui suit
# chaque palier, une entrée par base de palier.
# `view_field_renames` aussi, par les réparations qui suivent la mise à
# jour de chaque palier.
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
        "module_renamed",
        "modules_reinstalled",
    ),
    1: (
        "outbound_baseline",
        "primary_keys_restored",
        "foreign_keys_repaired",
        "code_ahead_updated",
        "module_actions",
        "restore_filestore",
        "orphan_views",
    ),
    2: ("state_1_update_all",),
    4: (
        "obsolete_model_refs",
        "view_field_renames",
        "lang_code_repair",
        "company_dependent_columns",
        "unique_duplicates",
        "python_dependencies",
        "cow_block_grafts",
        # La sauvegarde finale de la migration terminée : rejouer un palier
        # la rend périmée.
        "final_backup",
    ),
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


def worktree_marker(racine="."):
    """Le marqueur d'un checkout de travail, ou None (worktree_checkout)."""
    try:
        with open(os.path.join(racine, ".erplibre-worktree.json")) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


class MigrationBusy(Exception):
    """Une autre migration tient le verrou du checkout ; args[0] dit qui."""


@contextlib.contextmanager
def migration_lock(path=UPGRADE_LOCK):
    """Le verrou d'un checkout pour une migration, non bloquant.

    Un checkout n'a qu'une version d'Odoo active (`.odoo-version`,
    `config.conf`), que chaque palier rebascule, et qu'un fichier de
    progression : deux migrations s'y changeraient l'Odoo l'une sous
    l'autre et s'écraseraient leur état. « fcntl.flock » : le noyau relâche
    le verrou à la fermeture du fichier, y compris quand le processus meurt,
    donc aucun verrou orphelin à nettoyer. Le descripteur n'est pas hérité
    par les commandes lancées (PEP 446). Le fichier porte le PID et l'heure
    du détenteur, pour le message de refus. Lève MigrationBusy si pris.
    """
    dossier = os.path.dirname(path)
    if dossier:
        os.makedirs(dossier, exist_ok=True)
    fh = open(path, "a+")
    try:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            fh.seek(0)
            raise MigrationBusy(fh.read().strip()) from None
        fh.seek(0)
        fh.truncate()
        fh.write(f"{os.getpid()} {datetime.datetime.now():%Y-%m-%d %H:%M:%S}")
        fh.flush()
        yield
    finally:
        fh.close()


def under_migration_lock(methode=None, *, offer_worktree=False):
    """Décore une méthode de TodoUpgrade : elle tourne sous migration_lock.

    Passe par self.run_locked, qui refuse en le disant quand une autre
    migration tient le checkout ; avec offer_worktree, il propose alors
    d'en lancer une dans un checkout de travail. S'emploie nu
    (`@under_migration_lock`) ou paramétré. functools.wraps garde le nom et
    le source de la méthode, que lisent inspect et les tests.
    """

    def decorer(fonction):
        @functools.wraps(fonction)
        def enveloppe(self, *args, **kwargs):
            return self.run_locked(
                lambda: fonction(self, *args, **kwargs),
                offer_worktree=offer_worktree,
            )

        return enveloppe

    return decorer(methode) if methode else decorer


# Le pilote suffixe le nom choisi : « _neutralize » à l'étape 1, puis
# « _upgrade_<version> » à chaque palier. PostgreSQL tronque un
# identifiant à 63 octets — deux paliers finiraient alors sur le MÊME
# nom, et le second écraserait le premier sans rien dire.
SUFFIXE_MAX = len("_neutralize_upgrade_18")
NOM_BASE_MAX = 63 - SUFFIXE_MAX

# Le correctif d'une base Odoo 17 ou plus passée de PostgreSQL 17 à 18, et
# ce qui le réclame dans la sortie de la mise à jour du module mail.
FIX_PG18_DISCUSS_CHANNEL = os.path.join(
    "script",
    "postgresql",
    "migration",
    "fix_postgresql_18_discuss_channel_type_not_null.sql",
)
CONTRAINTE_PG18 = "discuss_channel_channel_type_not_null"
SIGNATURES_PG18_DISCUSS_CHANNEL = (
    'relation "discuss_channel" does not exist',
    "discuss_channel_member_channel_id_fkey",
)


def http_off_option(version):
    """L'option qui éteint le serveur HTTP : --no-xmlrpc jusqu'à Odoo 10,
    --no-http depuis 11, qui garde l'ancienne forme en alias caché."""
    return "--no-xmlrpc" if version <= 10 else "--no-http"


# Correctifs chargés par --load pendant chaque montée OpenUpgrade, de 8 à
# 20 : voir script/odoo/openupgrade_addons/erplibre_openupgrade_compat.
OPENUPGRADE_COMPAT_MODULE = "erplibre_openupgrade_compat"

# Le fichier où ce module inscrit, une ligne JSON par module, chaque
# installation ou désinstallation qu'il a écartée pendant la montée
# (module_guard.py) ; la variable est passée à la commande de la montée.
MODULE_GUARD_JOURNAL_ENV = "ERPLIBRE_MODULE_GUARD_JOURNAL"
MODULE_GUARD_ACTION = {
    "install": "hop_install_skipped",
    "uninstall": "hop_uninstall_skipped",
}

# Les enregistrements des modèles transitoires (assistants, réglages) ne
# survivent pas d'une version à l'autre : purge_transient_records les
# retire avant chaque commande de l'outil qui met des modules à jour.
TRANSIENT_PURGE_PASSES = 5


def transient_purge_sql(colonne):
    """Le SQL qui vide les tables des modèles transitoires et retire leurs
    xmlids, lancé d'un bloc par psql.

    colonne est la colonne booléenne d'ir_model qui marque un modèle
    transitoire : `transient` depuis Odoo 10, `osv_memory` en 8 et 9. La
    table se déduit du modèle (`a.b` → `a_b`) ; un modèle sans table est
    ignoré. Chaque DELETE tourne dans sa sous-transaction : une table que
    retient une clé étrangère (« restrict » vers un autre assistant)
    l'est encore au passage suivant, une fois l'autre vidée, jusqu'à
    TRANSIENT_PURGE_PASSES passages ou un passage sans progrès. Les xmlids
    d'un modèle ne partent qu'une fois sa table vide.

    Une ligne « modèle|lignes|erreur » par table vidée ou gardée : erreur
    vide pour une table vidée, le message de PostgreSQL pour une table que
    le dernier passage n'a pas pu vider.
    """
    if colonne not in ("transient", "osv_memory"):
        raise ValueError(colonne)
    return f"""
CREATE TEMP TABLE erplibre_transient_purge (
    model text PRIMARY KEY, removed bigint NOT NULL DEFAULT 0, error text
);
DO $purge$
DECLARE
    r record;
    n bigint;
    progres boolean;
    passage int := 0;
BEGIN
    LOOP
        passage := passage + 1;
        progres := false;
        FOR r IN
            SELECT m.model, replace(m.model, '.', '_') AS tbl
            FROM ir_model m
            WHERE m.{colonne}
              AND to_regclass(quote_ident(replace(m.model, '.', '_')))
                  IS NOT NULL
            ORDER BY m.model
        LOOP
            BEGIN
                EXECUTE format('DELETE FROM %I', r.tbl);
                GET DIAGNOSTICS n = ROW_COUNT;
                DELETE FROM ir_model_data WHERE model = r.model;
                IF n > 0 THEN
                    progres := true;
                END IF;
                INSERT INTO erplibre_transient_purge AS p (model, removed)
                VALUES (r.model, n)
                ON CONFLICT (model) DO UPDATE
                    SET removed = p.removed + n, error = NULL;
            EXCEPTION WHEN OTHERS THEN
                INSERT INTO erplibre_transient_purge AS p (model, error)
                VALUES (r.model, SQLERRM)
                ON CONFLICT (model) DO UPDATE SET error = SQLERRM;
            END;
        END LOOP;
        EXIT WHEN passage >= {TRANSIENT_PURGE_PASSES} OR NOT progres
            OR NOT EXISTS (
                SELECT 1 FROM erplibre_transient_purge WHERE error IS NOT NULL
            );
    END LOOP;
END
$purge$;
SELECT model || '|' || removed || '|' || coalesce(error, '')
FROM erplibre_transient_purge
WHERE removed > 0 OR error IS NOT NULL
ORDER BY model;
"""


def parse_transient_purge(lignes):
    """[(modèle, lignes retirées, erreur)] des lignes « modèle|n|erreur »
    de transient_purge_sql ; une ligne d'une autre forme est ignorée."""
    lst = []
    for ligne in lignes or []:
        morceaux = ligne.split("|", 2)
        if len(morceaux) != 3 or not morceaux[1].isdigit():
            continue
        lst.append((morceaux[0], int(morceaux[1]), morceaux[2]))
    return lst


# run.sh, en production, laisse les limites à config.conf, sinon à celles
# d'Odoo : 2560 Mio d'espace d'adresses, posés même avec --stop-after-init
# depuis Odoo 12. Une mise à jour de toute une base peut les dépasser ; les
# appels de la migration à run.sh les lèvent donc, comme dev.sh. Ils visent
# tous Odoo 14 et plus, où « 0 » vaut « sans limite ».
RUN_SH_NO_LIMIT = (
    "--limit-memory-hard=0 --limit-memory-soft=0"
    " --limit-time-real 99999 --limit-time-cpu 99999"
)


def openupgrade_run_command(version, database):
    """La migration des données vers version, depuis 14 : run.sh avec les
    scripts d'OpenUpgrade de cette version et le module de compatibilité."""
    return (
        f"./run.sh --upgrade-path=./odoo{version}.0/OCA_OpenUpgrade/openupgrade_scripts/scripts"
        f" --update all -c config.conf --stop-after-init --no-http {RUN_SH_NO_LIMIT}"
        f" --load=base,web,openupgrade_framework,{OPENUPGRADE_COMPAT_MODULE} -d {database}"
    )


def openupgrade_full_tree_command(erplibre_version, version, database):
    """La migration des données vers version, jusqu'à 13 : le lanceur de
    l'Odoo complet qu'est OpenUpgrade, avec le module de compatibilité."""
    lanceur = odoo_tree_layout(f"./odoo{version}.0/OCA_OpenUpgrade")[0]
    # Ce lanceur ne passe pas par odoo_bin.sh : il entre lui-même dans
    # l'espace sans réseau quand la migration le demande.
    return (
        f"{netns.shell_prefix()}"
        f".venv.{erplibre_version}/bin/python {lanceur} -c ./config.conf"
        f" --update all {http_off_option(version)} --stop-after-init"
        f" --load=base,web,{OPENUPGRADE_COMPAT_MODULE} -d {database}"
    )


def openupgrade_addons(path_openupgrade, version, racine="."):
    """Les chemins d'addons à ajouter pour la montée vers version.

    Jusqu'à 13, OpenUpgrade est un Odoo complet : ses addons et son cœur.
    Depuis 14, ses scripts. Toujours, en dernier, le dossier du module de
    compatibilité.
    """
    compat = os.path.abspath(
        os.path.join(racine, "script", "odoo", "openupgrade_addons")
    )
    if version <= 13:
        return (
            f"{path_openupgrade},{path_openupgrade}/addons,"
            f"{odoo_tree_layout(path_openupgrade)[1]},{compat}"
        )
    return f"{path_openupgrade},{compat}"


def read_module_guard_journal(chemin):
    """Les opérations écartées par module_guard, lues du journal chemin.

    Rend [(opération, module, source)], une entrée par (opération, module)
    dans l'ordre d'arrivée ; une ligne illisible est ignorée, un journal
    absent rend [].
    """
    vus, lst = set(), []
    try:
        with open(chemin) as fichier:
            lignes = fichier.readlines()
    except OSError:
        return []
    for ligne in lignes:
        try:
            entree = json.loads(ligne)
        except ValueError:
            continue
        if not isinstance(entree, dict):
            continue
        operation = entree.get("operation")
        module = entree.get("module")
        if operation not in MODULE_GUARD_ACTION or not module:
            continue
        if (operation, module) in vus:
            continue
        vus.add((operation, module))
        lst.append((operation, module, entree.get("source") or ""))
    return lst


def split_removable(lst_missing, dct_dependents):
    """Départager les modules manquants dans la version suivante.

    dct_dependents donne, pour chacun, ses dépendants installés. Désinstaller
    un module emporte ses dépendants : si l'un d'eux existe encore dans la
    version suivante — il n'est pas lui-même manquant —, le module est
    GARDÉ, et OpenUpgrade le rend non installable sans rien détruire. Des
    dépendants inconnus (None : la base n'a pas répondu) gardent aussi le
    module : dans le doute, ne rien détruire.
    Un module de test d'Odoo (« test_* ») ne garde rien : il ne porte que
    des données d'essai, et le perdre avec le module manquant ne détruit
    rien — test_mail dépend en 18 de test_performance, absent de la 19.
    Rend (proposables, {gardé: [dépendants qui survivent], ou None}).
    """
    manquants = set(lst_missing)
    proposables, gardes = [], {}
    for module in lst_missing:
        dependants = dct_dependents.get(module)
        if dependants is None:
            gardes[module] = None
            continue
        survivants = sorted(
            d
            for d in dependants
            if d not in manquants and not d.startswith("test_")
        )
        if survivants:
            gardes[module] = survivants
        else:
            proposables.append(module)
    return proposables, gardes


def version_key(version):
    """Une clé de tri pour « 12.0.2.2.2 » : les parties numériques en
    entiers, les autres en texte, rangées après les nombres."""
    return tuple(
        (0, int(p)) if p.isdigit() else (1, p)
        for p in str(version or "").strip().split(".")
    )


def adapt_manifest_version(version, serie):
    """La version d'un manifeste telle qu'Odoo l'inscrit en base.

    Odoo préfixe la série (« 12.0 ») à une version qui ne la porte pas :
    « 2.2.2 » devient « 12.0.2.2.2 ». Sans clé version, « 1.0 ».
    """
    version = str(version or "1.0").strip()
    if version == serie or not version.startswith(serie + "."):
        version = f"{serie}.{version}"
    return version


def read_manifest(chemin_module):
    """Le manifeste de chemin_module en dict, ou None.

    __manifest__.py, ou __openerp__.py seul lu par 8 et 9 ; lu par
    ast.literal_eval, sans exécuter le fichier.
    """
    import ast

    for nom in ("__manifest__.py", "__openerp__.py"):
        chemin = os.path.join(chemin_module, nom)
        if not os.path.isfile(chemin):
            continue
        try:
            with open(chemin, encoding="utf-8") as fichier:
                manifeste = ast.literal_eval(fichier.read())
        except (OSError, ValueError, SyntaxError):
            return None
        return manifeste if isinstance(manifeste, dict) else None
    return None


def code_ahead_of_database(dct_database, dct_manifest, serie, lst_known):
    """Les modules dont le code source est en avance sur la base.

    dct_database : {module: latest_version} des modules installés ;
    dct_manifest : {module: manifeste du code source} ; lst_known : les
    modules que la base porte (installed, to upgrade, to install).
    Un module est en avance quand la version de son manifeste dépasse
    latest_version, ou quand son manifeste dépend d'un module que la base
    ne porte pas : Odoo refuse alors de le charger, et ses modèles
    sortent du registre. Rend {module: {"db_version", "code_version",
    "missing_depends"}}.
    """
    connus = set(lst_known)
    dct = {}
    for module, version_base in sorted(dct_database.items()):
        manifeste = dct_manifest.get(module)
        if not manifeste:
            continue
        version_code = adapt_manifest_version(manifeste.get("version"), serie)
        manquants = sorted(
            d for d in manifeste.get("depends") or [] if d not in connus
        )
        en_avance = bool(version_base) and version_key(
            version_code
        ) > version_key(version_base)
        if en_avance or manquants:
            dct[module] = {
                "db_version": version_base or "",
                "code_version": version_code,
                "missing_depends": manquants,
            }
    return dct


def merge_missing_columns(dct_ahead, dct_missing, dct_database):
    """dct_ahead complété des modules dont des colonnes manquent.

    dct_missing : {module: [« table.colonne »]} (schema_behind_code) ;
    dct_database : {module: latest_version} des modules installés. Un
    module déjà en avance garde son entrée et gagne `missing_columns` ;
    un module à jour par sa version entre avec la même version des deux
    côtés. Un module qui n'est pas installé est écarté : la mise à jour
    ne le toucherait pas.
    """
    dct = {m: dict(v) for m, v in dct_ahead.items()}
    for module, lst in sorted(dct_missing.items()):
        if module not in dct_database or not lst:
            continue
        version = dct_database[module] or ""
        entree = dct.setdefault(
            module,
            {
                "db_version": version,
                "code_version": version,
                "missing_depends": [],
            },
        )
        entree["missing_columns"] = list(lst)
    return dct


def classify_merges(
    dct_merged, set_installed, dct_before, dct_after, set_application
):
    """Les fusions d'OpenUpgrade vers un module que la base ne porte pas.

    dct_merged : {module fusionné: module cible} (apriori.merged_modules) ;
    set_installed : les modules que porte la base du palier ; dct_before et
    dct_after : {module: dépendants que porte la base} avant et après les
    désinstallations du palier, en attente compris (None : la base n'a pas
    répondu) ; set_application : les modules marqués application.

    La fusion copie l'état du module fusionné sur la cible : la cible
    passe « to upgrade » avec la version du fusionné, et ses scripts de
    migration tournent contre des tables qu'elle n'a jamais créées. Chaque
    module d'un groupe est rangé ainsi :
    - tête : une application — c'est ce que la base utilise, et la
      migration de la cible est écrite pour reprendre ses données ;
    - orphelin : aucun de ses dépendants ne reste hors des orphelins, tous
      groupes confondus, une fois les désinstallations du palier faites —
      il n'a plus rien à porter ;
    - auxiliaire : un dépendant que la base garde en a encore besoin.
    Un graphe d'avant illisible range le module en tête, un graphe d'après
    illisible en auxiliaire : dans le doute, rien n'est retiré. Rend
    [{"target", "heads", "orphans", "helpers"}] par cible.
    """
    groupes = {}
    for module in sorted(set_installed):
        cible = dct_merged.get(module)
        if cible and cible != module and cible not in set_installed:
            groupes.setdefault(cible, []).append(module)
    dct_tetes = {
        cible: [
            m
            for m in membres
            if m in set_application or dct_before.get(m) is None
        ]
        for cible, membres in groupes.items()
    }
    # Le point fixe porte sur tous les groupes à la fois : un dépendant
    # orphelin d'une autre cible ne retient pas un module.
    candidats = {
        m
        for cible, membres in groupes.items()
        for m in membres
        if m not in dct_tetes[cible]
    }
    orphelins = set(candidats)
    change = True
    while change:
        change = False
        for module in sorted(orphelins):
            apres = dct_after.get(module)
            if apres is None or set(apres) - orphelins:
                orphelins.discard(module)
                change = True
    lst = []
    for cible, membres in sorted(groupes.items()):
        tetes = dct_tetes[cible]
        reste = set(membres) - set(tetes)
        lst.append(
            {
                "target": cible,
                "heads": sorted(tetes),
                "orphans": sorted(reste & orphelins),
                "helpers": sorted(reste - orphelins),
            }
        )
    return lst


def migration_folder_applies(nom, version):
    """Vrai quand Odoo <version>.0 lit le dossier de migration nom.

    La règle de odoo/modules/migration.py : « 0.0.0 » vaut pour toute
    mise à jour depuis 10 (avant, c'est une version plus ancienne que
    toute autre, jamais lue) ; un nom sans série (moins de deux points
    jusqu'à 16, moins de trois depuis 17) reçoit celle du serveur ; un nom
    avec série ne vaut que s'il commence par « <version>. ».
    """
    version = int(float(version))
    if nom == "0.0.0":
        return version >= 10
    if nom.startswith(f"{version}."):
        return True
    return nom.count(".") < (2 if version < 17 else 3)


def merge_target_scripts(lst_target, next_version, racine="."):
    """{cible: [scripts de migration]} que Odoo <next_version>.0 exécuterait.

    Cherche dans les dossiers de modules de odoo<V>.0/OCA_OpenUpgrade
    (addons, odoo/addons, openerp/addons : OpenUpgrade 8 à 13, un Odoo
    complet), dans ceux de addons_dirs_of_version, sous
    <module>/migrations/<dossier>/ (et <module>/upgrades/<dossier>/,
    que lit Odoo depuis 13), et dans
    odoo<V>.0/OCA_OpenUpgrade/openupgrade_scripts/scripts/<module>/<dossier>/
    (OpenUpgrade 14 et plus). Un script est un fichier *.py dont le nom
    commence par « pre- », « post- » ou « end- », dans un dossier que
    migration_folder_applies retient. Une cible sans code à cette version
    (aucun manifeste dans ces dossiers de modules) vaut None : on ne sait
    pas ce qui tournerait. Les chemins rendus sont triés.
    """
    version = int(float(next_version))
    base_ou = os.path.join(racine, f"odoo{version}.0", "OCA_OpenUpgrade")
    lst_dir = [
        os.path.join(base_ou, "addons"),
        os.path.join(base_ou, "odoo", "addons"),
        os.path.join(base_ou, "openerp", "addons"),
    ] + addons_dirs_of_version(version, racine)
    dossier_scripts = os.path.join(base_ou, "openupgrade_scripts", "scripts")
    tup_sous = ("migrations", "upgrades") if version >= 13 else ("migrations",)
    dct = {}
    for cible in lst_target:
        lst_migration = [
            os.path.join(d, cible, sous) for d in lst_dir for sous in tup_sous
        ] + [os.path.join(dossier_scripts, cible)]
        a_du_code = any(
            os.path.isfile(os.path.join(d, cible, nom))
            for d in lst_dir
            for nom in ("__manifest__.py", "__openerp__.py")
        )
        lst_script = []
        for migrations in lst_migration:
            if not os.path.isdir(migrations):
                continue
            for dossier in sorted(os.listdir(migrations)):
                chemin = os.path.join(migrations, dossier)
                if not os.path.isdir(chemin) or not migration_folder_applies(
                    dossier, version
                ):
                    continue
                lst_script.extend(
                    os.path.join(chemin, nom)
                    for nom in sorted(os.listdir(chemin))
                    if nom.endswith(".py")
                    and nom.startswith(("pre-", "post-", "end-"))
                    and os.path.isfile(os.path.join(chemin, nom))
                )
        dct[cible] = (
            sorted(set(lst_script)) if a_du_code or lst_script else None
        )
    return dct


def blocking_merges(
    lst_group, set_target_with_models, set_target_with_scripts=None
):
    """Les fusions que le palier ne peut pas passer.

    set_target_with_models : les modules, cibles et têtes, qui possèdent au
    moins un modèle dans la base. Une fusion vers une cible sans modèle ne
    passe que si une tête en possède : la migration de la cible reprend
    alors les tables de la tête. Sinon les scripts de migration de la cible
    tournent contre des tables qui n'existent pas.

    set_target_with_scripts : les cibles qui ont des scripts de migration
    à la version suivante, ou dont le code y est introuvable
    (merge_target_scripts). Une cible hors de cet ensemble passe :
    update_module_names d'openupgradelib lui donne l'état, la version et
    les xmlids du module fusionné — un renommage de sa ligne quand la base
    n'en a pas pour la cible — et aucun script ne lit de table. None :
    toute cible compte comme en ayant.
    """
    return [
        g
        for g in lst_group
        if (g["heads"] or g["orphans"] or g["helpers"])
        and g["target"] not in set_target_with_models
        and not set(g["heads"]) & set(set_target_with_models)
        and (
            set_target_with_scripts is None
            or g["target"] in set_target_with_scripts
        )
    ]


PENDING_STATES = ("to upgrade", "to install")


def pending_to_restore(dct_before, dct_after):
    """Les modules qu'une commande a laissés en attente : {module: état}.

    dct_before et dct_after : {module: état} de ir_module_module avant et
    après la commande. Un module que la commande a passé « to upgrade » ou
    « to install » et qui y est resté retrouve son état d'avant (un module
    absent d'avant était « uninstalled »). Sans cela, la commande suivante
    le charge sans l'avoir demandé, et un module sans code reste en
    attente : aucune désinstallation ne le voit plus, il arrive ainsi au
    palier.
    """
    return {
        module: dct_before.get(module, "uninstalled")
        for module, etat in sorted(dct_after.items())
        if etat in PENDING_STATES
        and dct_before.get(module, "uninstalled") not in PENDING_STATES
    }


# Un module retiré faute de code, et son remplaçant quand le module ne
# revient sous aucune version : (remplaçant, modules que la base doit porter
# pour qu'il s'applique). erplibre_website_brand ne signe que le site, d'où
# website.
MODULE_REPLACEMENT = {
    "muk_branding": ("erplibre_website_brand", ("website",)),
}

# Les entrées de dct_progression["modules_reinstalled"] avant que l'étape de
# la cible ne les tranche ; ok, failed et no_code_at_target la suivent.
REINSTALL_PENDING = "pending"


def addons_dirs_of_version(version, racine="."):
    """Les dossiers où Odoo <version>.0 cherche ses modules, dans ce checkout.

    Le cœur (odoo/addons, odoo/odoo/addons, odoo/openerp/addons pour 8 et
    9) puis chaque dépôt de odoo<version>.0/addons/. C'est la forme de
    l'addons_path que génère config_gen_all, lue sur le disque : la version
    n'a pas besoin d'être active. Rend [] quand elle n'est pas installée.
    """
    base = os.path.join(racine, f"odoo{int(float(version))}.0")
    if not os.path.isdir(base):
        return []
    lst_dir = [
        os.path.join(base, "odoo", "addons"),
        os.path.join(base, "odoo", "odoo", "addons"),
        os.path.join(base, "odoo", "openerp", "addons"),
    ]
    racine_depots = os.path.join(base, "addons")
    if os.path.isdir(racine_depots):
        lst_dir.extend(
            os.path.join(racine_depots, nom)
            for nom in sorted(os.listdir(racine_depots))
        )
    return [d for d in lst_dir if os.path.isdir(d)]


def module_code_versions(lst_module, lst_version, racine="."):
    """{module: [versions qui portent son code]}, versions entières triées.

    Un module a du code dans une version quand l'un des dossiers de
    addons_dirs_of_version contient <module>/__manifest__.py (ou
    __openerp__.py, seul lu par 8 et 9). Une version absente du checkout ne
    porte rien. C'est une PRÉVISION : à la cible, check_addons_exist, qui
    lit la configuration active, tranche.
    """
    dct = {module: [] for module in lst_module}
    for version in sorted({int(float(v)) for v in lst_version}):
        lst_dir = addons_dirs_of_version(version, racine)
        for module in lst_module:
            for dossier in lst_dir:
                chemin = os.path.join(dossier, module)
                if any(
                    os.path.isfile(os.path.join(chemin, nom))
                    for nom in ("__manifest__.py", "__openerp__.py")
                ):
                    dct[module].append(version)
                    break
    return dct


def back_at_target(lst_module, start_version, end_version, racine="."):
    """Les modules sans code à un palier, mais avec du code à la cible.

    Rend {module: [versions sans code]} pour chaque module qui a son code
    dans end_version et qui en manque dans au moins une version de
    start_version à end_version - 1 : ceux-là sont retirés de la base à ce
    palier, faute de code, et réinstallés à la cible. Un module sans code à
    la cible n'y figure pas : rien ne le ramène.
    """
    debut, fin = int(float(start_version)), int(float(end_version))
    lst_version = list(range(debut, fin + 1))
    dct_code = module_code_versions(lst_module, lst_version, racine)
    dct = {}
    for module, versions in dct_code.items():
        if fin not in versions:
            continue
        trous = [v for v in lst_version[:-1] if v not in versions]
        if trous:
            dct[module] = trous
    return dct


def manifest_excludes(chemin_module):
    """La clé « excludes » du manifeste de chemin_module, [] sans elle.

    Lu par ast.literal_eval, sans exécuter le manifeste ; un manifeste
    illisible rend [].
    """
    import ast

    for nom in ("__manifest__.py", "__openerp__.py"):
        chemin = os.path.join(chemin_module, nom)
        if not os.path.isfile(chemin):
            continue
        try:
            with open(chemin, encoding="utf-8") as handle:
                manifeste = ast.literal_eval(handle.read())
        except (OSError, ValueError, SyntaxError):
            return []
        if isinstance(manifeste, dict):
            return [str(m) for m in manifeste.get("excludes") or []]
        return []
    return []


def unmet_conditions(dct_condition, lst_installed):
    """Les modules dont la condition « if_installed= » n'est pas remplie.

    dct_condition donne, pour chaque module d'une liste de paliers, les
    modules que la base doit porter pour que la ligne s'applique ; il en
    suffit d'un. lst_installed None (base muette) ne retire rien : la liste
    s'applique entière, comme avant les conditions. Rend {module: [requis]}.
    """
    if lst_installed is None:
        return {}
    installes = set(lst_installed)
    return {
        module: list(requis)
        for module, requis in dct_condition.items()
        if requis and not installes.intersection(requis)
    }


def openupgrade_declared(version, racine="."):
    """Vrai si le manifeste de développement d'Odoo <version>.0 déclare
    OpenUpgrade.

    La migration vers <version> exécute OpenUpgrade de cette même branche,
    cloné en odoo<version>.0/OCA_OpenUpgrade par ce manifeste. Une version
    qu'OCA n'a pas encore couverte n'y a pas d'entrée : l'étape n'aurait rien
    à lancer.
    """
    chemin = os.path.join(
        racine, "manifest", f"git_manifest_odoo{version}.0_dev.xml"
    )
    try:
        with open(chemin, encoding="utf-8") as fichier:
            return f"odoo{version}.0/OCA_OpenUpgrade" in fichier.read()
    except OSError:
        return False


def erplibre_default_version(
    chemin=os.path.join("conf", "supported_version_erplibre.json"),
):
    """La version d'Odoo par défaut d'ERPLibre (« default »: true), en
    entier, ou None si le fichier ne la déclare pas."""
    try:
        with open(chemin) as fichier:
            donnees = json.load(fichier)
    except (OSError, ValueError):
        return None
    for valeur in donnees.values():
        if valeur.get("default"):
            return int(float(valeur["odoo_version"]))
    return None


def default_target_index(lst_version, actuelle, declared=None, plafond=None):
    """Rang (base 1) de la cible proposée par défaut, ou None si vide.

    `lst_version` : les versions affichées, chaînes « 19.0 », dans l'ordre
    de l'écran. La cible est la plus haute que la migration ATTEINT : chaque
    saut depuis `actuelle` exige OpenUpgrade, et la montée s'arrête au
    premier qui n'en a pas. Proposer au-delà ferait viser, par l'auto-
    exécution qui prend le défaut, une version où l'on ne peut qu'échouer.
    Si aucun saut n'est possible, la plus haute reste proposée : l'écran
    avertit alors de l'arrêt. Les versions se COMPARENT en nombres, « 9.0 »
    se triant après « 18.0 » en chaînes.
    """
    if not lst_version:
        return None
    declared = declared or openupgrade_declared
    nombres = [int(float(v)) for v in lst_version]
    atteinte = None
    version = int(float(actuelle))
    # plafond : la version par défaut d'ERPLibre. Une base en dessous ne la
    # dépasse pas par défaut ; viser plus haut reste un choix à l'écran.
    while (
        version + 1 in nombres
        and declared(version + 1)
        and (
            plafond is None
            or int(float(actuelle)) >= plafond
            or version + 1 <= plafond
        )
    ):
        version += 1
        atteinte = version
    if atteinte is None:
        atteinte = max(nombres)
    return nombres.index(atteinte) + 1


# Les réponses de l'écran de reprise TUI qui quittent le formulaire pour la
# TUI du lot, et l'écran que chacune ouvre (pending_tui). Le formulaire les
# rend comme les autres choix ; aucune n'a d'équivalent en ligne de commande.
RESUME_TUI_SCREEN = {
    "tui_new": {"screen": "prepare"},
    "tui_continue": {"screen": "dashboard", "launch_here": True},
    "dashboard": {"screen": "dashboard"},
}


def parse_migration_args(argv):
    """Les préréglages de `./todo.sh migration`, en dict.

    `argv` : les arguments après « migration ». Ne rend que les clés
    données : `file`, `database`, `target` (« 18.0 »), `auto` (bool, de
    --auto / --no-auto), `ui` (« cli » ou « tui »), `resume` (une réponse
    de l'écran de reprise, « c » pour continuer), `dashboard` (True),
    `neutralize` (bool, de --neutralize / --production).
    Chaque clé présente remplace l'invite correspondante. Un argument
    inconnu termine par SystemExit(2), comme argparse.
    """
    import argparse

    parser = argparse.ArgumentParser(
        prog="./todo.sh migration",
        description=t("Migrate a database, with optional presets."),
    )
    parser.add_argument("--file", help=t("Zip backup to migrate."))
    parser.add_argument("--database", help=t("Name of the work database."))
    parser.add_argument("--target", help=t("Target Odoo version, e.g. 18.0."))
    auto = parser.add_mutually_exclusive_group()
    auto.add_argument(
        "--auto",
        dest="auto",
        action="store_const",
        const=True,
        help=t("Auto-answer: take each default after the delay."),
    )
    auto.add_argument(
        "--no-auto",
        dest="auto",
        action="store_const",
        const=False,
        help=t("No auto-answer: wait for each answer."),
    )
    neutraliser = parser.add_mutually_exclusive_group()
    neutraliser.add_argument(
        "--neutralize",
        dest="neutralize",
        action="store_const",
        const=True,
        help=t("Neutralize the copy (test user, outbound mail off)."),
    )
    neutraliser.add_argument(
        "--production",
        dest="neutralize",
        action="store_const",
        const=False,
        help=t("Production: no neutralization, the data stays as is."),
    )
    parser.add_argument(
        "--ui", choices=("cli", "tui"), help=t("Interface of the migration.")
    )
    parser.add_argument(
        "--resume", help=t("Answer of the resume screen, c = continue.")
    )
    parser.add_argument(
        "--dashboard",
        action="store_true",
        default=None,
        help=t("Open the migration dashboard, start nothing."),
    )
    ns = parser.parse_args(argv)
    return {cle: val for cle, val in vars(ns).items() if val is not None}


def target_from_preset(cible, lst_version):
    """La version de `lst_version` qui vaut `cible`, ou None.

    Comparaison en nombres : « 18 », « 18.0 » et « 18.00 » désignent la
    même version, et la valeur rendue est celle de la liste.
    """
    try:
        voulue = float(cible)
    except (TypeError, ValueError):
        return None
    for version in lst_version:
        try:
            if float(version) == voulue:
                return version
        except (TypeError, ValueError):
            continue
    return None


def migration_file_problem(chemin):
    """Ce qui empêche `chemin` de servir de sauvegarde, ou None s'il sert.

    Le chemin vient d'une saisie, du navigateur de fichiers (None quand on
    l'annule) ou d'une migration reprise. Vérifié AVANT d'être retenu : un
    chemin enregistré dans la progression revient à chaque reprise, et un
    fichier absent ou qui n'est pas une archive zip ferait tomber la
    migration sur une trace Python au lieu d'un message.
    """
    if not chemin:
        return t("No backup file chosen, the migration stops.")
    if not os.path.isfile(chemin):
        return f"{t('This backup file does not exist:')} {chemin}"
    if not zipfile.is_zipfile(chemin):
        return f"{t('This backup file is not a zip archive:')} {chemin}"
    return None


def names_written_by_migration(database_name, start_version, end_version):
    """Les bases que la migration de database_name crée, en les écrasant.

    L'étape 1 restaure database_name, ou database_name_neutralize quand on
    neutralise ; chaque palier N supprime puis recrée <base>_upgrade_N. Le
    choix de neutraliser vient APRÈS le nom : les deux branches sont
    rendues, dans l'ordre où la migration les écrit.
    """
    lst = []
    for base in (database_name, f"{database_name}_neutralize"):
        lst.append(base)
        lst += [
            f"{base}_upgrade_{v}"
            for v in range(start_version + 1, end_version + 1)
        ]
    return lst


def database_name_from_file(chemin, defaut="test", limite=NOM_BASE_MAX):
    """Le nom de base que suggère le fichier de sauvegarde.

    « test » ne disait rien de ce qu'on migrait : trois migrations de
    suite portaient le même nom, et retrouver laquelle avait échoué
    demandait de relire le journal. Le fichier, lui, porte déjà le nom du
    client — c'est la seule information qu'on ait à ce moment-là.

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


# Les deux phrases de remove_obsolete_model_refs, entières : une phrase
# coupée en morceaux ne se traduit pas.
MSG_OBSOLETE_REFS = (
    "automated or scheduled action(s) hold a removed model or belong to a"
    " module without code"
)
MSG_OBSOLETE_REFS_ASK = (
    "automated or scheduled action(s) would block the update. Remove them?"
    " (Y/n)"
)
# La question de repair_lang_codes, entière pour la traduction.
MSG_LANG_REPAIR_ASK = (
    "language code(s) the version renames or removes would stop the update."
    " Repair them before OpenUpgrade? (Y/n)"
)
# La question de set_aside_company_dependent_columns, entière pour la
# traduction.
MSG_COMPANY_DEPENDENT_ASK = (
    "column(s) left by a field that became company-dependent cannot be"
    " converted to jsonb. Set them aside before OpenUpgrade? (Y/n)"
)
# La question de dedupe_unique_constraints, entière pour la traduction.
MSG_UNIQUE_DUPLICATES_ASK = (
    "constraint(s) of the version would meet duplicate values and can stop"
    " the update. Repair the later rows of each group as shown above? (Y/n)"
)
# Le journal du verrou des envois (arm_outbound_guard), dans le checkout.
OUTBOUND_JOURNAL = os.path.join(
    migration_state.STATE_DIR, "outbound_guard.jsonl"
)
# La question de install_python_dependencies, entière pour la traduction.
MSG_PYTHON_DEPENDENCIES_ASK = (
    "Python package(s) declared by installed modules are missing from the"
    " venv of the target version: the update stops on importing them."
    " Install them with pip? (Y/n)"
)
# La question de restore_missing_primary_keys, entière pour la traduction.
MSG_PRIMARY_KEYS_ASK = (
    "model table(s) have lost their primary key: no foreign key to them can"
    " be created, and the next hop fails. Add PRIMARY KEY (id)? (Y/n)"
)
# La question de deactivate_orphan_views, entière pour la traduction.
MSG_ORPHAN_VIEWS_ASK = (
    "inherited view(s) are no longer declared by their module and can stop"
    " the update before Odoo removes them. Deactivate them first? (Y/n)"
)
# La question de rename_view_fields, entière pour la traduction.
MSG_VIEW_RENAMES_ASK = (
    "customized view(s) name a field the version renamed and render 500."
    " Rewrite them to the new name? (Y/n)"
)
# La question de graft_cow_blocks, entière pour la traduction.
MSG_COW_GRAFT_ASK = (
    "website copy(ies) call a method the version removed and render 500."
    " Graft the equivalent block from the module view, or archive the copy"
    " when no block can be grafted? (Y/n)"
)


class TodoUpgrade:
    def __init__(self, todo, preset=None):
        self.file_path = None
        # Réponses données d'avance (parse_migration_args) : chaque invite
        # concernée les prend sans demander.
        self.preset = dict(preset or {})
        # Écran de la TUI du lot à ouvrir APRÈS la libération du verrou ;
        # execute_odoo_upgrade le pose et rend la main.
        self.pending_tui = None
        # Vrai seulement quand execute_odoo_upgrade atteint l'étape finale :
        # chaque arrêt anticipé rend la main sans le poser, et le code de
        # sortie de `./todo.sh migration` en découle.
        self.finished = False
        # Le début de la session : il nomme son dossier dans l'archive des
        # rapports (archive_session). La version source, lue dans le zip,
        # y accompagne l'essai.
        self.session_started = datetime.datetime.now()
        self.source_odoo_version = None
        self.dir_path = None
        self.todo = todo
        migration_state.adopt_legacy()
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
        os.makedirs(
            os.path.dirname(UPGRADE_DATABASE_CONFIG_LOG), exist_ok=True
        )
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
        if step == 2 and not dct_flag and dct_progression.get("state_1_update_all"):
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
    def print_resume(ctx):
        """Render the resume screen on the terminal."""
        print()
        print(f"📍 {t('Migration in progress')}")
        # Pad in code, not in the translations: the labels differ in length
        # between languages and a hardcoded padding misaligns the colons.
        print(f"   {t('File'):<9}: {ctx['file']}")
        print(
            f"   {t('Database'):<9}: {ctx['database']}"
            f"   ·   {t('Target')} : {ctx['target']}"
        )
        print(f"   {t('Started'):<9}: {ctx['started']}")
        print()
        print(f"   {t('Steps')} :")
        for item in ctx["steps"]:
            print(
                f"     [{item['step']}] {item['icon']} "
                f"{item['label']:<44} {item['detail']}"
            )
        print()
        print(f"   [c] {t('Continue where it stopped')} *")
        print(
            f"   [0-4] {t('Replay from that step')}"
            f" ({t('erases the progression of that step and the next ones')})"
        )
        if ctx["versions"]:
            versions = "/".join(str(v["version"]) for v in ctx["versions"])
            print(
                f"   [4.N] {t('Replay the upgrade from version N')}"
                f" ({versions}) —"
                f" {t('rebuilds the intermediate database')}"
            )
        print(f"   [n] {t('New migration, erase everything')}")
        print(f"   [r] {t('Keep the zip only, ask every question again')}")
        print(f"   [q] {t('Quit without doing anything')}")

    @staticmethod
    def archive_progression(old_dct_progression, reason, answers_offset=None):
        """Mettre le journal de côté avant qu'une nouvelle migration l'écrase.

        Le journal ne vit qu'à un seul endroit et la migration suivante écrit
        par-dessus : recommencer effaçait donc tout ce qu'on savait de la
        précédente — quels paliers étaient passés, quels modules manquaient,
        combien de temps chacun avait pris. Autant d'éléments qu'on ne cherche
        justement qu'APRÈS avoir dû recommencer.

        Le nom porte la base d'origine et l'horodatage de la copie, pour que
        deux tentatives sur la même base ne se recouvrent pas et qu'un fichier
        déplacé se décrive encore lui-même. Renvoie le chemin, ou None s'il n'y
        avait rien qui vaille d'être gardé.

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
                os.path.basename(old_dct_progression.get("migration_file") or "")
            )[0]
            or "unknown"
        )
        stamp = datetime.datetime.now().strftime("%Y-%m-%d_%Hh%Mm%Ss")
        directory = os.path.join(PATH_MIGRATION_PRIVATE, database_name, "migration_log")
        path = os.path.join(directory, f"{database_name}_{stamp}.json")
        # Deux copies dans la même seconde portent le même horodatage. Écraser
        # la première annulerait exactement la perte qu'on cherche à éviter,
        # et sans rien dire.
        suffix = 2
        while os.path.exists(path):
            path = os.path.join(directory, f"{database_name}_{stamp}_{suffix}.json")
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
        TodoUpgrade.archive_answers(
            os.path.splitext(path)[0], offset=answers_offset
        )
        return path

    @staticmethod
    def answers_size(source=UPGRADE_ANSWERS_FILE):
        """La taille en octets du journal des réponses, 0 sans journal :
        ce qui s'y écrit au-delà appartient à la session ouverte."""
        try:
            return os.path.getsize(source)
        except OSError:
            return 0

    @staticmethod
    def archive_answers(prefixe, source=UPGRADE_ANSWERS_FILE, offset=None):
        """Déplace le journal des réponses à côté de la progression archivée.

        <prefixe>.answers.jsonl porte alors les réponses de la migration
        archivée. `offset` : la taille du journal à l'ouverture de la
        session (`answers_size`) ; les réponses écrites depuis — choix de
        l'exécution automatique, de l'interface, de la reprise — sont celles
        de la migration qui repart, et restent dans le journal. Sans
        `offset`, tout le journal part. Rend le chemin, ou None quand il
        n'y avait rien à archiver ou que l'écriture a échoué ; la migration
        repart dans tous les cas.
        """
        if not os.path.isfile(source):
            return None
        cible = f"{prefixe}.answers.jsonl"
        try:
            if offset is None or offset >= os.path.getsize(source):
                shutil.move(source, cible)
                return cible
            if offset <= 0:
                return None
            with open(source, "rb") as handle:
                contenu = handle.read()
            with open(cible, "wb") as handle:
                handle.write(contenu[:offset])
            with open(source, "wb") as handle:
                handle.write(contenu[offset:])
        except OSError as exc:
            print(f"⚠️ {t('Could not archive the previous log')} : {exc}")
            return None
        return cible

    def apply_resume_answer(self, old_dct_progression, answer, ctx):
        """Turn the answer into (progression, changed), or None to quit.

        THE decision point, shared by both interfaces: the TUI returns the
        same answer strings as the prompt, so this logic is written once.
        """
        answer = (answer or "").strip().lower()
        lst_version = [v["version"] for v in ctx["versions"]]

        if answer in ("", "c"):
            return old_dct_progression, False
        if answer == "q":
            return None
        # « n » et « r » repartent de zéro : dans les deux cas la progression
        # enregistrée disparaît, donc dans les deux cas on la garde d'abord.
        offset = getattr(self, "answers_offset", None)
        if answer == "n":
            self.archive_progression(
                old_dct_progression, "restart_from_zero", answers_offset=offset
            )
            return {}, True
        if answer == "r":
            self.archive_progression(
                old_dct_progression,
                "restart_same_backup",
                answers_offset=offset,
            )
            return {
                "migration_file": old_dct_progression.get("migration_file"),
                "date_create": old_dct_progression.get("date_create"),
            }, True
        if answer.startswith("4.") and lst_version:
            target = answer.split(".", 1)[1].strip()
            if target.isdigit() and int(target) in lst_version:
                return (
                    self.rewind_version_bump(
                        old_dct_progression, lst_version.index(int(target))
                    ),
                    True,
                )
            print(f"⚠️ {t('Unknown version')} : {target}")
            return old_dct_progression, False
        if answer.isdigit() and 0 <= int(answer) <= MIGRATION_STEP[-1][0]:
            return (
                self.rewind_progression(old_dct_progression, int(answer)),
                True,
            )

        print(f"⚠️ {t('Unknown choice, continuing where it stopped')}.")
        return old_dct_progression, False

    def prompt_resume(self, old_dct_progression, use_tui=False):
        """Show where the migration stands and ask what to do next.

        Returns (progression, changed), or None if the user quits. The old
        menu exposed internal key names (« Reuse database without state_4 »),
        which said nothing about what would happen; this shows the real state
        of every step and lets the user replay from any of them.
        """
        ctx = self.resume_context(old_dct_progression)
        answer = self.preset_value("resume")
        if answer is not None:
            # Réponse donnée d'avance : l'état s'affiche quand même, pour
            # que la sortie dise d'où la migration repart.
            self.print_resume(ctx)
            print(f"💬 {t('Your choice')} : {answer}")
        elif use_tui:
            answer = self.resume_tui(ctx)
            ecran = RESUME_TUI_SCREEN.get(answer)
            if ecran:
                # La TUI du lot s'ouvre après la libération du verrou :
                # rien n'est changé ici, la migration n'est pas reprise.
                # La réponse d'auto-exécution déjà donnée devient le défaut
                # des lignes de la TUI : la reposer serait redemander.
                self.pending_tui = dict(
                    ecran, auto=bool(getattr(self, "auto_execute", False))
                )
                return None
        if answer is None:
            self.print_resume(ctx)
            # `self.ask` et non input() : en auto-exécution, la reprise
            # attendait une frappe indéfiniment. Le défaut est de continuer.
            answer = self.ask(
                f"💬 {t('Your choice')} ({t('Enter = c')}) : ", default="c"
            )
        return self.apply_resume_answer(old_dct_progression, answer, ctx)

    @staticmethod
    def ask_ui(preset=None):
        """Interface of the migration: TUI, line-by-line prompts, or the
        read-only statistics screen. Returns None to leave the tool.

        The preference can settle it in advance (TODO > Configuration);
        « ask » asks. Same contract as the QEMU deployment — except for
        « stats », which is never a stored default: it does nothing, so
        landing there every time would only be in the way. A `preset`
        dict with « ui » decides before the preference.
        """
        if (preset or {}).get("ui") in ("tui", "cli"):
            return preset["ui"]
        try:
            from script.todo import todo_prefs

            pref = todo_prefs.get("migration_ui")
        except Exception:
            pref = "ask"
        if pref in ("tui", "cli"):
            return pref
        print(f"\n{t('Interface:')}")
        print(f"  [1] {t('TUI form')} *")
        print(f"  [2] {t('Classic questions (line by line)')}")
        print(f"  [3] {t('Migration statistics (read-only)')}")
        print(f"  [0] {t('Cancel')}")
        print(f"  {t('(change the default in TODO > Configuration)')}")
        # `auto_ask` et non `input` : c'est la PREMIÈRE question posée
        # après l'activation de l'auto-exécution, et un input() nu y
        # arrêtait la migration avant même qu'elle ne commence. Méthode
        # statique, d'où l'appel direct plutôt que `self.ask`.
        answer = auto_ask.ask(t("Choice (0-3, default 1): ")).strip()
        return {"0": None, "2": "cli", "3": "stats"}.get(answer, "tui")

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
        script_path = os.path.join(PATH_MIGRATION_GLOBAL, "reset_stale_cow_views.py")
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
        dans la base ni dans le journal de migration."""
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

        while True:
            self.print_stats(ctx, stats)
            print(f"\n   [1] {t('Removed modules, with their reason')}")
            print(f"   [2] {t('Removed modules, comma-separated (copy)')}")
            print(f"   [3] {t('COW views: snapshots and differences')}")
            print(f"   [4] {t('Recorded decisions (journal)')}")
            print(f"   [5] {t('Executed commands (last 30)')}")
            print(f"   [t] {t('Migration state (full screen)')}")
            print(f"   {retour(t('Back'))}")
            # `self.ask` : cet écran est atteint DEPUIS execute_odoo_upgrade,
            # donc après la question d'auto-exécution. Un input() nu y
            # arrêtait une migration automatique sans rien signaler.
            answer = self.ask(f"💬 {t('Your choice')} : ").strip().lower()
            if answer in ("", "0"):
                return
            if answer == "t":
                # La MÊME lettre que dans les invites : une lettre qui
                # change de sens d'un écran à l'autre ne s'apprend pas.
                self.show_migration_status()
                continue
            if answer == "1":
                for version, detail in sorted(stats["uninstall"].items()):
                    print(f"\n── {version - 1}.0 → {version}.0 ──")
                    self.print_uninstall_reason(detail)
            elif answer == "2":
                flat = ms.flat_module_list(stats["uninstall"])
                print(f"\n{len(flat)} {t('modules')} :\n")
                print(",".join(flat))
            elif answer == "3":
                self.stats_cow(stats, database_name)
            elif answer == "4":
                for line in stats["journal"]["comments"]:
                    print(f"   · {line}")
                if not stats["journal"]["comments"]:
                    print(f"   {t('nothing recorded')}")
            elif answer == "5":
                for line in stats["journal"]["commands"][-30:]:
                    print(f"   $ {line}")
            else:
                print(f"⚠️ {t('Unknown choice, continuing where it stopped')}.")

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
        print("   " + "  ".join(f"[{s['step']}]{s['icon']}" for s in ctx["steps"]))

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
        """Instantanés COW, et différence entre deux d'entre eux."""
        snaps = stats["cow"]
        if len(snaps) < 2:
            print(f"   {t('Need two snapshots to diff.')}")
            return
        for index, snap in enumerate(snaps, 1):
            print(
                f"   [{index}] {snap['label']:<18} "
                f"{str(snap['count']):>4} {t('views')}   {snap['taken_at']}"
            )
        raw = input(f"💬 {t('Diff which two? (e.g. 1,2 — blank to skip)')} : ").strip()
        parts = [p.strip() for p in raw.replace(",", " ").split()]
        if len(parts) != 2 or not all(p.isdigit() for p in parts):
            return
        first, second = (int(p) - 1 for p in parts)
        if not (0 <= first < len(snaps) and 0 <= second < len(snaps)):
            return
        self.diff_cow_views(
            database_name, snaps[first]["label"], snaps[second]["label"]
        )

    @staticmethod
    def resume_tui(ctx):
        """Resume screen as a TUI. Returns the SAME answer strings as the
        prompt, or None when textual is missing (fall back to the prompt)."""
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
        like the flags — are trimmed too. They were not, so replaying a bump
        reused the modules chosen the previous time and asked nothing.
        """
        dct_kept = dict(old_dct_progression)
        for key, value in old_dct_progression.items():
            if not isinstance(value, list):
                continue
            per_bump = (
                key.startswith("state_4_") and key.endswith(("_odoo_lst", "_module"))
            ) or key in STEP_4_PER_BUMP_KEY
            if not per_bump:
                continue
            # Vider en gardant le type : `config_state_4_module_to_migrate_code`
            # porte des listes, sur lesquelles le code fait .append() sans les
            # avoir revues. Un False à leur place plante le palier rejoué.
            dct_kept[key] = [
                (item if i < index else ([] if isinstance(item, list) else False))
                for i, item in enumerate(value)
            ]
        # La réinstallation à la cible suit le dernier palier : rejouer un
        # palier la rejoue aussi, sur la base reconstruite.
        dct_kept.pop("state_4_reinstall_modules_at_target", None)
        return dct_kept

    AUTO_DELAY = 10
    MAX_ERROR_RETRY = 3
    MAX_ERROR_TURNS = 8

    def preset_value(self, cle, defaut=None):
        """Le préréglage `cle`, ou `defaut`. getattr : les tests bâtissent
        l'objet par __new__, sans passer par __init__."""
        return (getattr(self, "preset", None) or {}).get(cle, defaut)

    def prompt_auto_execute(self):
        """Proposer que les invites prennent leur défaut après un délai.

        Une migration pose des dizaines de questions dont la réponse est
        presque toujours celle proposée. Les enchaîner à la main immobilise
        quelqu'un pendant des heures pour taper Entrée.

        Posée AVANT le choix de version, donc avant la première décision :
        activée, elle vaut pour toutes les suivantes, celle-là comprise.
        """
        # L'auto-exécution ne s'active JAMAIS d'elle-même : on efface le
        # drapeau avant de poser la question, sinon une variable héritée du
        # shell ferait répondre « oui » à la place de quelqu'un — et cette
        # réponse-là engage toutes les suivantes.
        auto_ask.export(False)
        drapeau = auto_ask.auto_file()
        preset = self.preset_value("auto")
        if drapeau and os.path.exists(drapeau):
            # Piloté de l'extérieur : la case de la TUI a déjà répondu, et
            # elle peut changer d'avis en cours de route. Le fichier prime
            # sur le préréglage, qui l'écraserait d'une valeur périmée.
            self.auto_execute = auto_ask.read_auto(drapeau)
        elif preset is not None:
            self.auto_execute = bool(preset)
            # Le drapeau fait autorité sur l'environnement : le préréglage
            # y est écrit, sinon il ne vaudrait pour aucune invite.
            if drapeau:
                auto_ask.set_auto(drapeau, self.auto_execute)
        elif drapeau:
            # Drapeau annoncé mais pas encore posé : il vaut non.
            self.auto_execute = auto_ask.read_auto(drapeau)
        else:
            answer = (
                auto_ask.ask(
                    f"💬 {t('Auto-run: take the default answer after')}"
                    f" {self.AUTO_DELAY} {t('seconds?')} (y/N) : ",
                    default="n",
                )
                .strip()
                .lower()
            )
            self.auto_execute = answer == "y"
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

    def ask_gate(self, prompt, default=""):
        """Une invite d'attente, avec une porte de sortie vers l'arrière.

        Ces invites ne demandent qu'à continuer. Quand on s'aperçoit à ce
        moment-là qu'une étape précédente méritait un autre choix, la seule
        issue était Ctrl+C — qui laisse la progression telle quelle et oblige
        à retrouver l'écran de reprise. « b » fait le travail proprement :
        il rembobine l'état, l'écrit, et s'arrête en disant quoi relancer.
        """
        while True:
            answer = self.ask(prompt, default=default)
            reponse = (answer or "").strip().lower()
            if reponse == "t":
                # Regarder n'est pas répondre : on repose la MÊME question
                # après. Sans cela, ouvrir l'état vaudrait « continuer », ce
                # qui est exactement ce qu'on ne voulait pas faire.
                self.show_migration_status()
                continue
            if reponse != "b":
                return answer
            if self.rewind_to_chosen_step():
                raise MigrationRewind()
            # Renoncer au retour en arrière ne doit pas arrêter la migration :
            # on revient à la même invite, exactement là où l'on était.

    @staticmethod
    def final_backup_path(answer, default_name, main_root):
        """Le chemin absolu du zip de la sauvegarde finale, ou None.

        Trois réponses, trois sens, et le troisième est celui qui piège :
        « n » refuse, « y » ou Entrée prend `default_name`, et TOUT LE
        RESTE est un nom de fichier. Une réponse comme « non.zip » est donc
        un fichier, pas un refus — d'où la comparaison exacte plutôt qu'un
        début de mot.

        Un nom nu va dans `<main_root>/private/image_db/` : le checkout
        principal, et non le checkout de travail où la migration tourne,
        que l'on supprime avec ce qu'il contient ; et private/, que la
        règle « image_db » du .gitignore garde hors de git, plutôt
        qu'image_db/, clone du dépôt public d'images. Un nom qui contient
        « / » est un chemin, pris tel quel. « .zip » est ajouté s'il
        manque.
        """
        reponse = (answer or "").strip()
        if reponse.lower() in ("", "n"):
            return None
        nom = default_name if reponse.lower() == "y" else reponse
        if not nom.endswith(".zip"):
            nom += ".zip"
        if "/" in nom:
            return os.path.abspath(os.path.expanduser(nom))
        return os.path.join(os.path.abspath(main_root), FINAL_BACKUP_DIR, nom)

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
        # chargée, et `write_config` y échouait sur un attribut absent.
        # Sans rien en mémoire, le fichier sur disque est déjà la vérité.
        if getattr(self, "dct_progression", None):
            self.write_config()
        subprocess.call(
            f"{PYTHON_BIN} ./script/todo/migration_status.py",
            shell=True,
            executable="/bin/bash",
        )

    def rewind_to_chosen_step(self):
        """Demander l'étape et rembobiner jusqu'à elle. Écrit la progression."""
        ctx = self.resume_context(self.dct_progression)
        print()
        print(f"📍 {t('Migration in progress')}")
        for item in ctx["steps"]:
            print(
                f"  [{item['step']}] {item['icon']}  {item['label']:<44}"
                f" {item['detail']}"
            )
        answer = input(f"💬 {t('Replay from which step? (empty to cancel)')} : ")
        answer = (answer or "").strip()
        if not answer.isdigit() or int(answer) > MIGRATION_STEP[-1][0]:
            print(f"⚠️ {t('Unknown choice, continuing where it stopped')}.")
            return False
        # La progression telle que la session l'a laissée : la session
        # suivante remplace command_executed et les drapeaux rembobinés,
        # archive_session(rewound=True) garde donc cette copie-ci.
        self.progression_before_rewind = json.loads(
            json.dumps(self.dct_progression, default=str)
        )
        self.dct_progression = self.rewind_progression(
            self.dct_progression, int(answer)
        )
        self.write_config()
        return True

    @staticmethod
    def rewind_progression(old_dct_progression, step):
        """Drop everything `step` and the later steps own, not just their flags.

        Rewinding used to keep every key that was not « state_* ». The chosen
        step replayed, then the ones after it ran on the previous course's
        leftovers: the per-bump answers of step 4 — `config_state_4_*`, one
        entry per version bump — were still there, so the questions were not
        asked again and the work was taken for decided.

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
        print(f"⏪ {t('Replaying from step')} {step} — {t(dict(MIGRATION_STEP)[step])}")
        return dct_kept

    def on_file_selected(self, file_path):
        self.file_path = file_path
        todo_file_browser.exit_program()

    def on_dir_selected(self, dir_path):
        self.dir_path = dir_path
        todo_file_browser.exit_program()

    # Partage le fichier de progression : même verrou que la base.
    @under_migration_lock
    def execute_module_upgrade(self):
        print("Welcome to Odoo module upgrade processus with ERPLibre 🤖")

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

        print(
            "Migrate a directory repo to migrate all module, or select a directory module."
        )
        print("[m] Migrate one module")
        print("[r] Migrate one repo")
        print("[]  Directory browser")

        lst_dir_path = []
        from_version = 0
        to_version = 0

        status = input("💬 What do you choose : ").strip().lower()
        if status == "m":
            print("[p] Path (default)")
            print("[n] Name")

            status = input("💬 What do you choose : ").strip().lower()
            if status == "n":
                module_name = input("💬 Module name : ").strip().lower()
                from_version = int(input("💬 From odoo version (12 to 18) : ").strip())
                to_version = int(input("💬 To odoo version (12 to 18) : ").strip())
                self.switch_odoo(from_version)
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
                    return
                lst_dir_path.extend(lst_module_exist)
            else:
                self.dir_path = input("💬 Path : ").strip()
        elif status == "r":
            self.dir_path = input("💬 Path : ").strip()
        else:
            self.dir_path = None

        if not self.dir_path and not lst_dir_path:
            initial_dir = os.getcwd()

            file_browser = todo_file_browser.FileBrowser(
                initial_dir, self.on_dir_selected, open_dir=True
            )
            file_browser.run_main_frame()

        if not lst_dir_path and not os.path.exists(self.dir_path):
            _logger.error(f"Path '{self.dir_path}' not exists.")
            return

        if not from_version:
            from_version = int(input("💬 From odoo version (12 to 18) : ").strip())
        if not to_version:
            to_version = int(input("💬 To odoo version (12 to 18) : ").strip())

        # TODO ask option direct migration

        lst_version_to_update = [(a, a + 1) for a in range(from_version, to_version)]
        # lst_version_to_update = [(from_version, to_version)]
        # for actual_version in range(from_version, to_version):
        #     next_version = actual_version + 1
        for actual_version, next_version in lst_version_to_update:
            set_path_migrate_addons = set()

            if not lst_dir_path:
                if os.path.exists(os.path.join(self.dir_path, "__manifest__.py")):
                    lst_dir_path = [[os.path.basename(self.dir_path), self.dir_path]]
                else:
                    lst_dir_path = [
                        [a, os.path.join(self.dir_path, a)]
                        for a in os.listdir(self.dir_path)
                        if os.path.exists(
                            os.path.join(self.dir_path, a, "__manifest__.py")
                        )
                    ]

            lst_path_git_clone_migrate = []
            lst_module_to_migrate_all = []
            for dir_path in lst_dir_path:
                source_manifest_path = os.path.join(
                    dir_path[1], "__manifest__.py"
                ).replace(f"odoo{from_version}.0", f"odoo{actual_version}.0")

                is_dir_module = os.path.exists(source_manifest_path)
                if not is_dir_module:
                    continue
                source_module_path = dir_path[1].replace(
                    f"odoo{from_version}.0", f"odoo{actual_version}.0"
                )
                source_addons_path = os.path.dirname(dir_path[1]).replace(
                    f"odoo{from_version}.0", f"odoo{actual_version}.0"
                )
                target_module_path = source_module_path.replace(
                    f"odoo{actual_version}.0", f"odoo{next_version}.0"
                )
                target_manifest_path = source_manifest_path.replace(
                    f"odoo{actual_version}.0", f"odoo{next_version}.0"
                )
                target_addons_path = source_addons_path.replace(
                    f"odoo{actual_version}.0", f"odoo{next_version}.0"
                )
                dct_module = {
                    "source_module_path": source_module_path,
                    "source_manifest_path": source_manifest_path,
                    "source_addons_path": source_addons_path,
                    "target_module_path": target_module_path,
                    "target_manifest_path": target_manifest_path,
                    "target_addons_path": target_addons_path,
                    "module_name": dir_path[0],
                    "source_version_odoo": actual_version,
                    "target_version_odoo": next_version,
                }
                lst_module_to_migrate_all.append(dct_module)
                set_path_migrate_addons.add(target_addons_path)
                # lst_path_git_clone_migrate.append(target_addons_path)
            # TODO auto detect version from
            # TODO if detect from directory, check from repo list
            # TODO detect from manifest version

            self.switch_odoo(next_version)
            self.install_OCA_odoo_module_migrator()

            self.internal_module_upgrade(
                next_version,
                lst_module_to_migrate_all,
                lst_path_git_clone_migrate,
            )

            for commit_path in set_path_migrate_addons:
                cmd = f"./script/code/git_commit_migration_addons_path.py --path {commit_path} --odoo_version {next_version}.0"
                self.todo_upgrade_execute(cmd)
            print(set_path_migrate_addons)
            status = self.ask(
                f"💬 {t('Please validate git commit on repos, press to')}"
                f" {t('continue')} : "
            ).strip()

    def internal_module_upgrade(
        self,
        next_version,
        lst_module_to_migrate_all,
        lst_path_git_clone_migrate,
    ):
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
                self.ask(f"💬 {t('Check the migrated code, press to continue')} : ")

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
            status = self.ask(
                f"💬 {t('Please validate the repo is ready to run')}"
                f" views_migration_18, {t('press to continue')} : "
            ).strip()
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
                self.ask(
                    f"💬 {t('Check the migrated code, press to continue')} (18) : "
                )

        if next_version == 17:
            status = self.ask(
                f"💬 {t('Please validate the repo is ready to run')}"
                f" views_migration_17, {t('press to continue')} : "
            ).strip()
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
                    f"./run.sh -d {database_migration_17_name} -i {module_name} --load=base,web,views_migration_17 --dev upgrade --no-http --stop-after-init {RUN_SH_NO_LIMIT}"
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
                self.ask(
                    f"💬 {t('Check the migrated code, press to continue')} (17) : "
                )

    def run_locked(self, fonction, offer_worktree=False):
        """Exécute fonction sous migration_lock ; Faux si le verrou est pris.

        Les exceptions de fonction, MigrationRewind comprise, remontent
        après la libération du verrou. Verrou pris et offer_worktree : la
        migration est proposée dans un checkout de travail (run_in_worktree).
        """
        try:
            with migration_lock():
                fonction()
        except MigrationBusy as exc:
            print(
                f"⛔ {t('Another migration is already running in this checkout')}"
                f" ({t('process and start')} : {exc.args[0] or '?'})."
            )
            print(
                f"   {t('One checkout runs one migration at a time: use another checkout to migrate in parallel.')}"
            )
            if offer_worktree:
                self.run_in_worktree()
            return False
        return True

    def run_in_worktree(self):
        """Lance la migration dans un checkout de travail, ce terminal-ci.

        Reprend un checkout de travail libre, ou en crée un (le défaut, que
        prend l'auto-exécution) : script/git/worktree_checkout.py. La
        migration y tourne par « ./todo.sh migration », avec son propre
        verrou et sa propre progression. Au retour, propose de retirer le
        checkout, Non par défaut : il garde de quoi relancer les tests et le
        rapport. Rend le chemin du checkout, ou None.
        """
        from script.git import worktree_checkout as wt

        try:
            lst_libre = [w for w in wt.list_worktrees() if not w["busy"]]
        except OSError:
            lst_libre = []
        print(f"\n💡 {t('Another migration can run in a working checkout.')}")
        for numero, wt_libre in enumerate(lst_libre, 1):
            print(
                f"  [{numero}] {t('Resume in')} {wt_libre['name']}"
                f" ({wt_libre['path']})"
                f" [{', '.join(wt_libre['versions']) or '-'}]"
            )
        print(f"  [c] {t('Create a working checkout')} *")
        print("  " + bleu_poudre("[q] " + t("Quit")))
        reponse = self.ask(f"💬 {t('Choice (Enter = create)')} : ").strip()
        if reponse.lower() == "q":
            return None
        if reponse.isdigit() and 1 <= int(reponse) <= len(lst_libre):
            chemin = lst_libre[int(reponse) - 1]["path"]
        else:
            defaut = f"migration_{datetime.datetime.now():%Y%m%d_%H%M%S}"
            nom = (
                self.ask(
                    f"💬 {t('Name of the working checkout')} ({defaut}) : "
                ).strip()
                or defaut
            )
            venv = (
                self.ask(
                    f"💬 {t('Odoo venvs: Enter = link those of the main checkout, c = create its own')} : "
                )
                .strip()
                .lower()
            )
            try:
                chemin = wt.create(
                    nom, venv="create" if venv == "c" else "link"
                )
            except wt.Refused as exc:
                print(f"⛔ {exc.args[0]}")
                return None
            except subprocess.CalledProcessError as exc:
                print(f"❌ {exc}")
                return None
        print(f"\n➤ {t('Migration in the working checkout')} {chemin}\n")
        subprocess.call(["./todo.sh", "migration"], cwd=chemin)
        reponse = (
            self.ask(
                f"💬 {t('Remove the working checkout')} {chemin} ?"
                f" {t('Its databases stay.')} (y/N) : ",
                default="n",
            )
            .strip()
            .lower()
        )
        if reponse in ("y", "o", "yes", "oui"):
            try:
                wt.remove(chemin)
            except (wt.Refused, subprocess.CalledProcessError) as exc:
                print(f"⛔ {exc}")
        return chemin

    @under_migration_lock(offer_worktree=True)
    def execute_odoo_upgrade(self):
        # TODO update dev environment for git project
        # TODO Redeploy new production after upgrade
        # 2 upgrades version = 5 environnement. 0-prod init, 1-dev init, 2-dev01, 3-dev02, 4-prod final
        print(t("Welcome to the Odoo database upgrade with ERPLibre") + " 🤖")
        # Toujours réécrit, jamais hérité : une session lancée depuis un
        # autre checkout journaliserait ses réponses dans le sien.
        os.environ[auto_ask.ENV_ANSWERS_FILE] = os.path.abspath(
            UPGRADE_ANSWERS_FILE
        )
        # Ce qui précède appartient à la migration d'avant : un redémarrage
        # n'archive que cette part (archive_answers).
        self.answers_offset = self.answers_size(UPGRADE_ANSWERS_FILE)
        self.prompt_auto_execute()
        self.lst_command_executed = []
        self.dct_module_per_version = {}
        self.dct_module_per_dct_version_path = {}
        default_database_name = "test"

        # L'écran de statistiques ne fait rien : on y revient autant de fois
        # qu'on veut, et on repose ensuite le choix d'interface.
        while True:
            ui = self.ask_ui(getattr(self, "preset", None))
            if ui is None:
                return
            if ui != "stats":
                break
            self.show_stats()
        use_tui = ui == "tui"

        old_dct_progression = (
            self.read_progression()
            if os.path.exists(UPGRADE_DATABASE_CONFIG_LOG)
            else {}
        )
        if old_dct_progression:
            resumed = self.prompt_resume(old_dct_progression, use_tui)
            if resumed is None:
                return
            self.dct_progression, changed = resumed
            if changed:
                self.write_config()
        elif use_tui and not self.preset_value("file"):
            # Rien à reprendre : la TUI ouvre l'écran de préparation d'un
            # lot, une base ou plusieurs, après la libération du verrou.
            print(f"ℹ️  {t('No migration in progress to resume.')}")
            self.pending_tui = {
                "screen": "prepare",
                "auto": bool(getattr(self, "auto_execute", False)),
            }
            return

        if "migration_file" in self.dct_progression:
            self.file_path = self.dct_progression["migration_file"]
        else:
            print("")
            print(t("Select the zip file of your database backup."))

            self.file_path = self.preset_value("file") or self.ask(
                f"💬 {t('Give the path of the file, or empty to use a file')}"
                f" {t('browser, or type')} 'remote'"
                f" {t('to download from production')} : "
            )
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
                    return

            probleme = migration_file_problem(self.file_path)
            if probleme:
                print(f"❌ {probleme}")
                return
            self.dct_progression["migration_file"] = self.file_path
            self.write_config()

        # Le téléchargement distant a déjà nommé la base — le serveur sait
        # mieux que le nom du fichier. Sinon, c'est le fichier qui parle.
        if default_database_name == "test" and self.file_path:
            default_database_name = database_name_from_file(
                self.file_path, default_database_name
            )

        # Une reprise relit le chemin retenu : le fichier a pu partir depuis.
        probleme = migration_file_problem(self.file_path)
        if probleme:
            print(f"❌ {probleme}")
            return
        print(f"✅ {t('Open file')} {self.file_path}")
        with zipfile.ZipFile(self.file_path, "r") as zip_ref:
            manifest_file_1 = zip_ref.open("manifest.json")
        json_manifest_file_1 = json.load(manifest_file_1)
        odoo_actual_version = json_manifest_file_1.get("version")
        self.source_odoo_version = odoo_actual_version
        print(f"✅ {t('Detected Odoo CE version')} '{odoo_actual_version}'.")

        # print("What is your actual Odoo version?")
        lst_version, lst_version_installed, odoo_installed_version = get_odoo_version()

        lst_odoo_version = [
            {"prompt_description": a.get("odoo_version")}
            for a in lst_version
            if float(a.get("odoo_version")) > float(odoo_actual_version)
        ]
        help_info = self.todo.fill_help_info(lst_odoo_version)

        if "target_odoo_version" in self.dct_progression:
            odoo_target_version = self.dct_progression["target_odoo_version"]
        elif self.preset_value("target"):
            odoo_target_version = target_from_preset(
                self.preset_value("target"),
                [v.get("prompt_description") for v in lst_odoo_version],
            )
            if not odoo_target_version:
                print(
                    f"❌ {t('Target version not offered for this database')}"
                    f" : {self.preset_value('target')}"
                )
                return
            print(f"✅ {t('Target version')} {odoo_target_version}")
            self.dct_progression["target_odoo_version"] = odoo_target_version
            self.write_config()
        else:
            # Le défaut est un NUMÉRO calculé sur la liste réellement
            # affichée : une version de plus dans le catalogue le déplace.
            default_index = default_target_index(
                [v.get("prompt_description") for v in lst_odoo_version],
                odoo_actual_version,
                plafond=erplibre_default_version(),
            )
            default_version = (
                lst_odoo_version[default_index - 1].get("prompt_description")
                if default_index
                else None
            )
            print(
                f"💬 {t('Which version do you want to upgrade to?')}"
                + (f" ({t('Enter =')} {default_version})" if default_version else "")
            )
            odoo_target_version = None
            cmd_no_found = True
            while cmd_no_found:
                # `self.ask` et non click.prompt : c'est lui qui porte le
                # mode auto, et click ne sait pas rendre la main après un
                # délai — l'auto se serait arrêté à la première question.
                # La marque « [6] » est donc posée à la main.
                marque = f" [{default_index}]" if default_index else ""
                status = self.ask(
                    f"{help_info}{marque}: ",
                    default=str(default_index) if default_index else "",
                )
                if not str(status).strip() and default_index:
                    status = str(default_index)
                try:
                    int_cmd = int(status)
                    if 0 < int_cmd <= len(lst_odoo_version):
                        cmd_no_found = False
                        odoo_target_version = lst_odoo_version[int_cmd - 1].get(
                            "prompt_description"
                        )
                except ValueError:
                    pass
                if cmd_no_found:
                    print(t("Command not found") + " 🤖!")

            self.dct_progression["target_odoo_version"] = odoo_target_version
            self.write_config()

        # Search nb diff to use range
        start_version = int(float(odoo_actual_version))
        end_version = int(float(odoo_target_version))
        range_version = range(start_version, end_version)
        lst_sans_openupgrade = [
            v
            for v in range(start_version + 1, end_version + 1)
            if not openupgrade_declared(v)
        ]
        if lst_sans_openupgrade:
            print(
                f"⚠️ {t('OpenUpgrade is not declared for')}"
                f" {', '.join(f'{v}.0' for v in lst_sans_openupgrade)} :"
                f" {t('the migration will stop before that step.')}"
            )
        lst_module = sorted(
            list(set(json_manifest_file_1.get("modules").keys()))
        )
        self.dct_module_per_version[start_version] = lst_module
        self.dct_progression["dct_module_per_version"] = self.dct_module_per_version
        self.dct_progression["lst_module_per_version_origin"] = lst_module
        # TODO need support minor version, example 18.2, the .2 (no need for OCE OCB)

        print(f"✨ {t('Documentation for this version')} :")
        # TODO Generate it locally and show it if asked

        for next_version in range_version:
            print(
                f"https://oca.github.io/OpenUpgrade/coverage_analysis/modules{next_version * 10}-{(next_version + 1) * 10}.html"
            )

        if not self.use_migration_cluster():
            return
        self.arm_outbound_guard()
        # Après le choix du serveur : use_migration_cluster exporte
        # PGHOST et PGPORT du cluster, que la vérification suit.
        if not self.verifier_postgresql(end_version):
            return

        # ⚠️ ℹ 💬 ❗ 🔷 ✨ 🟦 🔹 🔵 ⟳ ⧖ ⚙ ✔ ✅ ❌ ⏵ ⏸ ⏹ ◆ ◇ … ➤ ⚑ ★ ☆ ☰ ⬍ ⍟ ⊗ ⌘ ⏻ ⍰
        msg = "0 - Inspect zip"
        self.print_step(msg)
        self.add_comment_progression(msg)
        print(f"✅ -> {t('Search the Odoo version')}")
        print(f"✅ -> {t('Find the right environment, read the .zip file')}")

        is_state_4_reach_open_upgrade = self.dct_progression.get(
            "state_4_reach_open_upgrade"
        )

        if not is_state_4_reach_open_upgrade and not self.dct_progression.get(
            "state_0_install_odoo"
        ):
            # La cible comprise : la dernière étape bascule sur elle par
            # « make switch_odoo_<cible> », qui suppose son installation.
            # Dans l'ordre des sauts : trié comme du texte, « odoo10.0 »
            # passerait avant « odoo9.0 ».
            lst_diff_version = [
                f"odoo{a}.0"
                for a in range(start_version, end_version + 1)
                if f"odoo{a}.0" not in lst_version_installed
            ]
            for odoo_version_to_install in lst_diff_version:
                iter_range_version = odoo_version_to_install.replace(
                    "odoo", ""
                ).replace(".0", "")
                # Oui par défaut : sans cette version la migration ne peut
                # que s'arrêter, et l'auto-exécution, qui prend le défaut,
                # doit pouvoir aller au bout.
                want_continue = self.ask(
                    f"💬 {t('Would you like to install')}"
                    f" '{odoo_version_to_install}' (Y/n) : ",
                    default="y",
                )
                if want_continue.strip().lower() not in ("", "y"):
                    return
                # Un checkout de travail synchronise la version et lie
                # son venv ; l'installation complète referait les deux.
                if worktree_marker():
                    cmd_install = (
                        f"{PYTHON_BIN} ./script/git/worktree_checkout.py"
                        f" add-version {iter_range_version}"
                    )
                else:
                    cmd_install = f"make install_odoo_{iter_range_version}"
                self.todo_upgrade_execute(cmd_install)

                if not os.path.isfile(FILENAME_ODOO_VERSION):
                    print(
                        f"⚠️ {t('You need an installed system before')}"
                        f" {t('continuing, check your Odoo installation.')}"
                    )
                    return

        self.dct_progression["state_0_install_odoo"] = True
        self.write_config()
        # not self.dct_progression.get("state_0_switch_odoo")
        if not is_state_4_reach_open_upgrade:
            self.switch_odoo(odoo_actual_version)
        # self.dct_progression["state_0_switch_odoo"] = True
        # self.write_config()

        print(f"✅ -> {t('Install the environment if missing')}")

        if not self.dct_progression.get("state_0_search_missing_module"):
            self.switch_odoo(odoo_actual_version)
            dct_bd_modules = json_manifest_file_1.get("modules")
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
                    dct_module_exist[item_lst_module_exist[0]] = item_lst_module_exist[
                        1
                    ].replace(os.getcwd(), ".")
            if not lst_module_duplicate:
                lst_module_duplicate = []

            lst_module_missing = sorted(list(set(lst_module_missing)))
            self.dct_progression["len_lst_module_missing"] = len(lst_module_missing)
            self.dct_progression["lst_module_missing"] = lst_module_missing
            self.dct_progression["len_dct_module_exist"] = len(lst_module_exist)
            self.dct_progression["dct_module_exist"] = dct_module_exist
            self.dct_progression["len_lst_module_duplicate"] = len(lst_module_duplicate)

            self.dct_progression["lst_module_duplicate"] = lst_module_duplicate
            self.write_config()
            self.print_back_at_target(
                lst_module_to_check, start_version, end_version
            )
            if lst_module_missing or lst_module_duplicate:
                print(t("Cannot set up the environment to begin."))
                if lst_module_missing:
                    print(f"{t('Missing module')} :")
                    print(lst_module_missing)
                if lst_module_duplicate:
                    print(f"{t('Duplicate module')} :")
                    print(lst_module_duplicate)
                # Oui par défaut : un module sans code se retire de la base
                # à l'étape 1, et un doublon se signale ; l'auto-exécution
                # continue donc sans attendre de réponse.
                want_continue = self.ask(
                    f"💬 {t('Missing or duplicate module detected at init,')}"
                    f" {t('do you want to continue?')} (Y/n) : ",
                    default="y",
                )
                if want_continue.strip().lower() not in (
                    "y",
                    "o",
                    "yes",
                    "oui",
                ):
                    return

            self.dct_progression["state_0_search_missing_module"] = True
            self.write_config()
        else:
            # Reprise : la liste vient de la recherche déjà faite. Vide, elle
            # ferait sauter à l'étape 1 le retrait des modules sans code.
            lst_module_missing = (
                self.dct_progression.get("lst_module_missing") or []
            )

        print(f"✅ -> {t('Search missing modules')}")

        # Un module installé dans la sauvegarde sans code dans cette version
        # n'arrête rien : l'étape 1 propose de le retirer de la base, et la
        # cible le réinstalle si elle a son code. Une liste vide ne dit rien.
        if lst_module_missing:
            print(
                "⚠️ -> "
                + t(
                    "Modules without code in this version: step 1 offers to"
                    " remove them from the database, the target version"
                    " reinstalls those it has code for"
                )
                + f" : {', '.join(lst_module_missing)}"
            )

        msg = "1 - Import database from zip"
        self.print_step(msg)
        self.add_comment_progression(msg)

        database_name = self.dct_progression.get("config_database_name")
        if not database_name:
            database_name = self.ask_database_name(
                default_database_name, start_version, end_version
            )
            if not database_name:
                return
            self.dct_progression["config_database_name"] = database_name
            self.write_config()

        do_neutralize = False
        if not self.dct_progression.get("state_1_neutralize_database"):
            # Le préréglage (--neutralize / --production) répond sans
            # question : une migration de production lancée en lot ne doit
            # jamais être neutralisée par l'Entrée de l'auto-réponse.
            preset = self.preset.get("neutralize")
            if preset is not None:
                wait_continue = "y" if preset else "n"
            else:
                # « n » refuse ; « 1 » aussi, l'ancienne réponse, gardée.
                wait_continue = (
                    self.ask_gate(
                        "💬 "
                        + t("Neutralize the database? Enter = yes, n = no")
                        + f" {t('(b = go back a step, t = show the migration state)')} : "
                    )
                    .strip()
                    .lower()
                )
            self.dct_progression["config_neutralize"] = wait_continue not in (
                "n",
                "non",
                "no",
                "1",
            )
            self.write_config()
            if wait_continue not in ("n", "non", "no", "1"):
                do_neutralize = True
                # Une reprise relit le nom déjà suffixé, après une
                # restauration manquée comme après une neutralisation
                # échouée : le suffixer encore viserait une base que la
                # restauration n'a jamais créée.
                if not database_name.endswith("_neutralize"):
                    database_name += "_neutralize"
                self.dct_progression["config_database_name"] = database_name
                self.write_config()

        print(f"★ {t('Working with database')} '{database_name}'")

        if not self.dct_progression.get("state_1_restore_database"):
            neutralize = start_version >= 16 and do_neutralize
            filestore_json = self.restore_filestore_path(database_name)
            if os.path.exists(filestore_json):
                os.remove(filestore_json)
            status, cmd_executed = self.todo_upgrade_execute(
                self.restore_command(
                    database_name, self.file_path, filestore_json, neutralize
                ),
            )
            self.record_restore_filestore(database_name, filestore_json)
            if status:
                # Rien ne se poursuit sans la base : la commande suivante
                # lancerait Odoo sur un nom inexistant, qu'Odoo crée vide,
                # et la migration porterait sur cette base vide.
                print(f"❌ -> {t('Restore the database')}")
                print(
                    t(
                        "The restore failed: the migration stops, the next"
                        " steps would run on an empty database Odoo creates."
                    )
                )
                return
            self.dct_progression["state_1_restore_database"] = True
            self.write_config()

        print(f"✅ -> {t('Restore the database')}")
        # La référence du rapport de sûreté des envois : ce que la base
        # restaurée portait AVANT que la migration ne touche à rien.
        if self.dct_progression.get(
            "state_1_restore_database"
        ) and not self.dct_progression.get("outbound_baseline"):
            from script.odoo.migration import outbound_report

            self.dct_progression["outbound_baseline"] = outbound_report.baseline(
                database_name
            )
            self.write_config()
        # Avant toute mise à jour : une clé étrangère absente de la
        # sauvegarde laisse des orphelines qu'Odoo 17 refuse au chargement
        # du registre, plusieurs paliers plus loin.
        if self.dct_progression.get(
            "state_1_restore_database"
        ) and not self.dct_progression.get("state_1_foreign_keys"):
            # Un contrôle qui n'a pas pu lire la base n'est pas fait : il
            # sera relancé à la reprise plutôt que tenu pour acquis. La clé
            # primaire d'abord : sans elle, aucune clé étrangère vers la
            # table ne se crée.
            if self.restore_missing_primary_keys(database_name) is not False:
                if self.repair_missing_foreign_keys(database_name) is not False:
                    self.dct_progression["state_1_foreign_keys"] = True
                    self.write_config()
        # Avant la neutralisation et le nettoyage : un module dont le code
        # source devance la base ne se charge pas, et le nettoyage purgerait
        # ses tables. Obligatoire, sans question.
        if self.dct_progression.get(
            "state_1_restore_database"
        ) and not self.dct_progression.get("state_1_code_ahead"):
            if (
                self.update_code_ahead(database_name, start_version)
                is not None
            ):
                self.dct_progression["state_1_code_ahead"] = True
                self.write_config()
        already_update_state_1 = False

        if not self.dct_progression.get("state_1_update_all"):
            print(
                f"[1] {t('Update all addons before neutralizing (already')}"
                f" {t('neutralized by Odoo if supported)')}"
            )
            wait_continue = (
                self.ask(
                    f"💬 {t('Do you need to upgrade before neutralizing the')}"
                    f" {t('database? Press enter to ignore')} : "
                )
                .strip()
                .lower()
            )
            if wait_continue == "1":
                self.purge_transient_records(database_name)
                status, cmd_executed = self.update_all_addons(
                    database_name, single_source_odoo=True
                )

                if not status:
                    already_update_state_1 = True
                    self.dct_progression["state_1_update_all"] = True
                    # La mise à jour de tous les modules EST l'étape 2, même
                    # faite plus tôt. Ne l'enregistrer que sous state_1 la
                    # laissait « non démarrée » à l'écran alors qu'elle venait
                    # de tourner, et faisait la refaire entièrement à la
                    # reprise suivante — sur une grosse base, des heures.
                    self.dct_progression["state_2_update_all"] = True
                    self.dct_progression["state_2_done_early"] = True
                    self.write_config()

            print(f"✅ -> {t('Update the database before neutralizing, by module')}")

        print(f"✅ -> {t('Neutralize the database')}")
        if do_neutralize:
            # Une base passée de PostgreSQL 17 à 18 peut échouer ici sur le
            # module mail : la neutralisation la répare et se relance seule
            # (reparer_not_null_postgresql_18).
            status, cmd_executed = self.todo_upgrade_execute(
                f"./script/addons/update_prod_to_dev.sh {database_name}",
                single_source_odoo=True,
                on_error=lambda sortie: self.reparer_not_null_postgresql_18(
                    database_name, sortie
                ),
            )

            # Un échec ARRÊTE la migration, en mode auto comme à la main :
            # l'invite d'erreur de todo_upgrade_execute rend « continuer »
            # par défaut, et la suite migrerait une copie dont les serveurs
            # de courriel et les fournisseurs de paiement restent actifs.
            # L'étape n'est pas marquée faite : la reprise refait la
            # neutralisation. Un statut None compte comme un échec.
            if status is None or status:
                msg = t(
                    "The neutralization failed: the migration stops, it"
                    " would otherwise migrate a copy that is not neutralized."
                )
                print(f"🛑 {msg}")
                return
            self.dct_progression["state_1_neutralize_database"] = True
            self.write_config()
        else:
            self.dct_progression["state_1_neutralize_database"] = True
            self.write_config()

        # Le nom porte « _neutralize » dès qu'elle a été choisie : à la
        # reprise, `do_neutralize` est faux même pour une base neutralisée.
        # Une migration de production ne touche pas aux serveurs de courriel
        # ni aux paiements : la base migrée les garde pour la mise en ligne,
        # et les verrous des processus empêchent tout envoi pendant la
        # migration.
        if (
            "_neutralize" not in database_name
            and self.dct_progression.get("config_neutralize") is not False
            and not self.dct_progression.get("state_1_archive_outbound")
        ):
            self.prompt_archive_outbound(database_name)

        if not self.dct_progression.get("state_1_theme_uninstalled"):
            self.snapshot_source_report(database_name)
            self.prompt_uninstall_theme(database_name)
            self.dct_progression["state_1_theme_uninstalled"] = True
            self.write_config()

        config_state_1_uninstall_module = self.dct_progression.get(
            "config_state_1_uninstall_module"
        )
        config_state_1_install_module = self.dct_progression.get(
            "config_state_1_install_module"
        )

        if not is_state_4_reach_open_upgrade:
            lst_module_to_uninstall, lst_uninstall_reason = (
                self.read_uninstall_module_list(start_version, database_name)
            )
            if lst_module_to_uninstall:
                lst_module_to_uninstall = self.drop_unmet_conditions(
                    lst_module_to_uninstall,
                    start_version,
                    database_name,
                    database_name,
                )
                lst_uninstall_reason = [
                    d
                    for d in lst_uninstall_reason
                    if d[0] in lst_module_to_uninstall
                ]
            if lst_uninstall_reason:
                print(f"✨ {t('Modules to uninstall before the migration')} :")
                self.print_uninstall_reason(lst_uninstall_reason)

            if config_state_1_uninstall_module:
                lst_module_to_uninstall = (
                    lst_module_to_uninstall + config_state_1_uninstall_module
                )

            # Les modules installés dans la sauvegarde mais sans code dans
            # cette version : uninstall_from_database les retire de la base.
            # Seuls ceux que la base porte encore entrent dans la liste, pour
            # qu'une reprise ne relance pas Odoo sur des modules déjà partis.
            if lst_module_missing:
                lst_module_to_uninstall = list(
                    dict.fromkeys(
                        lst_module_to_uninstall
                        + self.missing_still_in_base(
                            database_name, lst_module_missing
                        )
                    )
                )
                # Inscrits AVANT le retrait, pendant que la base porte
                # encore leur configuration : la cible les réinstalle.
                self.note_removed_without_code(
                    database_name,
                    [
                        m
                        for m in lst_module_to_uninstall
                        if m in lst_module_missing
                    ],
                    start_version,
                    end_version,
                )

            if lst_module_to_uninstall:
                self.uninstall_from_database(
                    lst_module_to_uninstall, database_name, start_version
                )
                self.dct_progression["state_1_uninstall_module"] = True
                self.write_config()

        self.dct_progression["config_state_1_uninstall_module"] = (
            config_state_1_uninstall_module
        )

        self.write_config()

        print(f"✅ -> {t('Uninstall modules')}")

        print(f"✅ -> {t('Install modules')}")
        if not is_state_4_reach_open_upgrade:
            lst_module_to_install = []
            if config_state_1_install_module:
                lst_module_to_install = (
                    lst_module_to_install + config_state_1_install_module
                )
            if lst_module_to_install:
                self.install_from_database(
                    lst_module_to_install, database_name, start_version
                )
                self.dct_progression["state_1_install_module"] = True
                self.write_config()
        self.dct_progression["config_state_1_install_module"] = (
            config_state_1_install_module
        )
        self.write_config()

        msg = "2 - Succeed update all addons"
        self.print_step(msg)
        self.add_comment_progression(msg)
        # Les étapes 2 et 3 ouvrent la base d'origine. Une reprise après un
        # arrêt en plein palier trouve le checkout sur la version de ce
        # palier, et les outils refusent alors la base ; chaque palier
        # rebascule ensuite sur sa propre version.
        self.switch_odoo(odoo_actual_version)

        if self.needs_update_all(self.dct_progression, already_update_state_1):
            # Une vue retirée du code est validée avec son parent rechargé
            # avant qu'Odoo ne la supprime : elle fait tomber la mise à jour.
            self.deactivate_orphan_views(database_name, start_version)
            # La mise à jour crée les clés étrangères de chaque champ : une
            # table sans clé primaire les fait refuser, même quand l'étape 1
            # est passée sans la remettre.
            self.restore_missing_primary_keys(database_name)
            self.purge_transient_records(database_name)
            status, cmd_executed = self.update_all_addons(
                database_name, single_source_odoo=True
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
        # Sur le terminal, sans capturer : plus rien ne relit cette sortie —
        # la décision se prend sur le code de retour — et la capture faisait
        # annoncer « Command returned error code: 1 » sur un rapport qui va
        # bien. 1 veut dire « des copies casseront », pas « l'outil a raté ».
        status = self.run_captured(
            f"{PYTHON_BIN} ./script/odoo/migration/check_cow_views.py"
            f" -d {database_name} -t odoo{start_version + 1}.0"
        )
        # L'avertissement annonçait un problème, invitait à arbitrer, et
        # aucune question ne suivait : dire « la question viendra au palier »
        # ne remplace pas la possibilité de regarder maintenant. Les copies
        # sont visibles ici, et les neutraliser ici vaut pour tous les paliers
        # — chaque base de palier est un clone de celle-ci.
        # Le code de sortie, pas le texte : 1 = des copies casseront.
        # Chercher une phrase anglaise dans la sortie rendait cette invite
        # muette dès que l'outil parlait français.
        if status == 1:
            self.prompt_cow_prediction(database_name, start_version + 1)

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
            f" -d {database_name} -t odoo{start_version + 1}.0 --report-only"
        )

        # La mesure de DÉPART. Sans elle, une page qui rendait déjà 500 avant
        # la migration se lit comme un dégât de la migration, et l'on cherche
        # des heures du côté du palier.
        # Le nettoyage AVANT la mesure : interroger les pages sur une base
        # encombrée fait chercher des pannes dans des restes, et le nettoyage
        # en répare une partie de lui-même.
        self.prompt_database_cleanup(database_name)
        self.prompt_smoke_public_url(database_name, baseline=True)

        msg = "3 - Clean up database before data migration"
        self.print_step(msg)
        self.add_comment_progression(msg)

        # Le nettoyage est fait à l'étape 2, par l'outil, et il pose lui-même
        # le module s'il manque. Redemander ici « avez-vous fini de nettoyer
        # dans l'interface ? » ferait faire à la main ce qui vient d'être
        # fait — et l'installation qui suivait arrivait APRÈS l'usage.
        if not self.dct_progression.get("state_3_clean_database"):
            self.dct_progression["state_3_install_clean_database"] = True
            self.dct_progression["state_3_clean_database"] = True
            self.write_config()

        self.install_OCA_odoo_module_migrator()

        msg = "4 - Upgrade version with OpenUpgrade"
        self.print_step(msg)
        self.add_comment_progression(msg)

        self.dct_progression["state_4_reach_open_upgrade"] = True
        self.write_config()
        lst_next_version = [a for a in range(start_version + 1, end_version + 1)]
        lst_database_name_upgrade = [
            f"{database_name}_upgrade_{str(a)}" for a in lst_next_version
        ]
        # Setup lst_switch_odoo
        lst_clone_odoo = self.dct_progression.get(
            "state_4_clone_odoo_lst", [False] * len(lst_next_version)
        )
        lst_switch_odoo = self.dct_progression.get(
            "state_4_switch_odoo_lst", [False] * len(lst_next_version)
        )
        lst_module_migrate_odoo = self.dct_progression.get(
            "state_4_module_migrate_odoo_lst", [False] * len(lst_next_version)
        )
        lst_module_uninstall_module = self.dct_progression.get(
            "state_4_uninstall_module", [False] * len(lst_next_version)
        )
        lst_module_install_module = self.dct_progression.get(
            "state_4_install_module", [False] * len(lst_next_version)
        )
        lst_module_search_missing_module = self.dct_progression.get(
            "state_4_search_missing_module", [False] * len(lst_next_version)
        )

        nb_missing_value_switch_odoo = abs(len(lst_switch_odoo) - len(lst_next_version))
        if nb_missing_value_switch_odoo:
            lst_switch_odoo += [False] * nb_missing_value_switch_odoo

        # Setup lst_upgrade_odoo
        lst_upgrade_odoo = self.dct_progression.get(
            "state_4_upgrade_odoo_lst", [[]] * len(lst_next_version)
        )
        lst_fix_migration_odoo = self.dct_progression.get(
            "state_4_fix_migration_odoo_lst", [[]] * len(lst_next_version)
        )
        nb_missing_value_upgrade_odoo = abs(
            len(lst_upgrade_odoo) - len(lst_next_version)
        )
        if nb_missing_value_upgrade_odoo:
            lst_upgrade_odoo += [[]] * nb_missing_value_upgrade_odoo

        database_name_upgrade = None
        lst_module_missing_next_version = []
        lst_module_to_delete = []
        for index, next_version in enumerate(lst_next_version):
            # Reinit the list
            lst_module_missing_last_version = lst_module_missing_next_version[
                :
            ]
            lst_module_to_delete = []

            msg = f"4.{index} - Ready to work with version {next_version}"
            self.add_comment_progression(msg)

            option_comment = 0
            msg = f"4.{index}.{chr(option_comment + 65)} - Search updated module list to next version"
            self.add_comment_progression(msg)

            if not database_name_upgrade:
                last_database_name = database_name
            else:
                last_database_name = database_name_upgrade
            database_name_upgrade = lst_database_name_upgrade[index]
            lst_module_to_uninstall = []
            lst_module_to_install = []
            lst_module_to_analyse = self.modules_for_bump(
                last_database_name,
                self.dct_module_per_version[next_version - 1],
                next_version,
            )
            self.dct_module_per_version[next_version] = sorted(
                list(set(lst_module_to_analyse))
            )
            self.dct_progression["dct_module_per_version"] = self.dct_module_per_version

            option_comment += 1
            msg = f"4.{index}.{chr(option_comment + 65)} - Clone Odoo"
            self.add_comment_progression(msg)

            if not os.path.exists(f"odoo{next_version}.0/addons/addons"):
                os.makedirs(f"odoo{next_version}.0/addons/addons")

            if not lst_clone_odoo[index]:
                self.switch_odoo(next_version - 1)

                print(
                    f"⧖ -> {t('Cloning to Odoo')}{next_version},"
                    f" {t('from')} '{database_name}'"
                    f" {t('to')} '{database_name_upgrade}'."
                )
                # La base clonée doit porter toutes ses clés : un palier
                # précédent a pu en laisser une absente, et le registre de
                # la version suivante échouerait sur ses orphelines. La clé
                # primaire d'abord : sans elle, PostgreSQL refuse toute clé
                # étrangère vers la table, celles-ci comme celles du palier.
                self.restore_missing_primary_keys(last_database_name)
                self.repair_missing_foreign_keys(last_database_name)

                # Delete if exist database
                self.todo_upgrade_execute(
                    f"./script/database/db_restore.py -d {database_name_upgrade} --only_drop",
                )

                # Duplicate database
                cmd_clone_database = f"./odoo_bin.sh db duplicate {last_database_name} {database_name_upgrade}"
                status, cmd_executed = self.todo_upgrade_execute(cmd_clone_database)

                # Everything downstream runs against this clone: if it failed,
                # do not mark it done (a rerun would skip the clone and migrate
                # a missing or truncated database).
                if status:
                    print(
                        f"❌ -> {t('Clone to Odoo')}{next_version}"
                        f" {t('FAILED (status')} {status})."
                        f" {t('Stopping:')} '{database_name_upgrade}'"
                        f" {t('is not usable.')}"
                    )
                    return

                lst_clone_odoo[index] = True
                self.dct_progression["state_4_clone_odoo_lst"] = lst_clone_odoo
                self.write_config()
                print(f"✅ -> {t('Clone done for Odoo')}{next_version}")
            else:
                print(f"✅ -> {t('Clone already done for Odoo')}{next_version}")

            option_comment += 1
            msg = f"4.{index}.{chr(option_comment + 65)} - Uninstall module"
            self.add_comment_progression(msg)

            config_state_4_uninstall_module = self.dct_progression.get(
                "config_state_4_uninstall_module",
                [False] * len(lst_next_version),
            )

            if not lst_module_uninstall_module[index]:
                lst_module_to_uninstall = config_state_4_uninstall_module[index] or []
                # Same file convention as step 1, one file per version bump:
                # uninstall_module_list_odoo130_to_odoo140.txt is read HERE,
                # right before the 13 -> 14 data migration. Without this the
                # per-bump files existed in name only and were never read.
                lst_module_to_uninstall = self.uninstall_list_for(
                    next_version,
                    database_name,
                    lst_module_to_uninstall,
                    check_database=database_name_upgrade,
                )

                if lst_module_to_uninstall:
                    self.uninstall_from_database(
                        lst_module_to_uninstall,
                        database_name_upgrade,
                        next_version - 1,
                    )
                    lst_module_uninstall_module[index] = True
                    self.write_config()

            self.dct_progression["config_state_4_uninstall_module"] = (
                config_state_4_uninstall_module
            )
            self.dct_progression["state_4_uninstall_module"] = (
                lst_module_uninstall_module
            )
            self.write_config()

            option_comment += 1
            msg = f"4.{index}.{chr(option_comment + 65)} - Install module"
            self.add_comment_progression(msg)

            config_state_4_install_module = self.dct_progression.get(
                "config_state_4_install_module",
                [False] * len(lst_next_version),
            )

            # Les fusions d'OpenUpgrade vers un module que la base ne porte
            # pas sont traitées juste avant le palier, par
            # prepare_hop_modules : c'est là que les désinstallations du
            # palier sont faites et que le graphe réel se lit.
            if not lst_module_install_module[index]:
                lst_module_to_install = config_state_4_install_module[index]
                if not lst_module_to_install:
                    lst_module_to_install = []

                if lst_module_to_install:
                    self.install_from_database(
                        lst_module_to_install,
                        database_name_upgrade,
                        next_version - 1,
                    )
                    lst_module_install_module[index] = True
                    self.write_config()

            self.dct_progression["config_state_4_install_module"] = (
                config_state_4_install_module
            )
            self.dct_progression["state_4_install_module"] = lst_module_install_module
            self.write_config()

            option_comment += 1
            msg = f"4.{index}.{chr(option_comment + 65)} - Switch Odoo"
            self.add_comment_progression(msg)

            self.switch_odoo_for_bump(lst_switch_odoo, index, next_version)

            lst_state_4_module_migrate_code = self.dct_progression.get(
                "config_state_4_module_to_migrate_code",
                [[]] * len(lst_next_version),
            )
            if (
                "config_state_4_module_to_migrate_code"
                not in self.dct_progression.keys()
            ):
                self.dct_progression["config_state_4_module_to_migrate_code"] = (
                    lst_state_4_module_migrate_code
                )
            lst_module_to_migrate = lst_state_4_module_migrate_code[index]

            option_comment += 1
            msg = f"4.{index}.{chr(option_comment + 65)} - Search missing module"
            self.add_comment_progression(msg)

            if not lst_module_search_missing_module[index]:
                lst_module_to_analyse_updated = []
                for bd_module in lst_module_to_analyse:
                    if lst_module_to_uninstall and bd_module in lst_module_to_uninstall:
                        # Ignore check if uninstall before
                        continue
                    lst_module_to_analyse_updated.append(bd_module)

                # Pas de filtre sur les modules retirés aux paliers
                # précédents : la liste vient de la base, qui ne porte plus
                # ceux-là. Un module auto_install retiré à un palier y
                # revient quand un palier plus haut a de nouveau son code,
                # et doit être revu au suivant qui ne l'a plus.
                lst_module_to_check = lst_module_to_analyse_updated
                (
                    lst_module_missing_next_version,
                    lst_module_duplicate_next_version,
                ) = self.check_addons_exist(lst_module_to_check)

                lst_module_missing_next_version = sorted(
                    list(set(lst_module_missing_next_version))
                )
                lst_module_missing_next_version = self.missing_still_in_base(
                    last_database_name, lst_module_missing_next_version
                )

                self.dct_progression["state_4_len_lst_module_missing"] = len(
                    lst_module_missing_next_version
                )
                self.dct_progression["state_4_lst_module_missing"] = (
                    lst_module_missing_next_version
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
                    self.ask(
                        f"💬 {t('Duplicate module error detected, handle it')}"
                        f" {t('manually then press enter to continue.')}"
                    )
                # Désinstaller un module manquant emporte ses dépendants.
                # Un module dont un dépendant existe encore dans la version
                # suivante — en Odoo 8, account dépend d'edi, retiré en 9 —
                # n'est pas proposé : sa désinstallation détruirait des
                # données qu'OpenUpgrade sait migrer.
                if lst_module_missing_next_version:
                    dct_dependents = {
                        module: self.installed_dependents(
                            last_database_name, module
                        )
                        for module in lst_module_missing_next_version
                    }
                    lst_module_missing_next_version, dct_gardes = (
                        split_removable(
                            lst_module_missing_next_version, dct_dependents
                        )
                    )
                    for module, survivants in dct_gardes.items():
                        if survivants is None:
                            print(
                                f"🛡 {module} : {t('kept, its dependents could not be read.')}"
                            )
                            continue
                        print(
                            f"🛡 {module} : {t('kept, uninstalling it would remove')}"
                            f" {', '.join(survivants)},"
                            f" {t('still present in Odoo')}{next_version}."
                            f" {t('OpenUpgrade makes it uninstallable without deleting data.')}"
                        )
                # if lst_module_missing_next_version and not lst_module_to_migrate:
                if lst_module_missing_next_version:
                    # TODO support when lst_module_to_migrate is fill
                    lst_module_to_migrate = []
                    print(
                        f"👹 {t('Missing module error detected, missing in')}"
                        f" Odoo{next_version} :"
                    )
                    dct_code_cible = module_code_versions(
                        lst_module_missing_next_version, [end_version]
                    )
                    for index_missing_module, module_missing in enumerate(
                        lst_module_missing_next_version
                    ):
                        old_path = self.dct_progression.get(
                            "dct_module_exist", {}
                        ).get(module_missing)
                        retour_cible = (
                            f"  ↩ {t('reinstalled at')} Odoo{end_version}"
                            if dct_code_cible.get(module_missing)
                            else ""
                        )
                        print(
                            f"[{index_missing_module}] {module_missing} - {old_path}"
                            f"{retour_cible}"
                        )
                    print(f"[a] {t('All of the list above')}")
                    print(f"[e] {t('Add an extra custom one')}")

                    want_continue = (
                        self.ask(
                            f"💬 {t('List the missing modules to delete,')}"
                            f" {t('separated by commas. The others will be')}"
                            f" {t('migrated')}"
                            f" ({t('Enter = all, n = none')}) : ",
                            default="a",
                        )
                        .strip()
                        .lower()
                    )

                    is_delete_all = False

                    # « n » saute le bloc ENTIER, ajouts par version compris :
                    # Entrée valant « toutes », il faut un mot pour dire non,
                    # et il doit vraiment ne rien supprimer.
                    if want_continue == "n":
                        want_continue = ""
                    if want_continue:
                        lst_want_continue = [
                            a.strip() for a in want_continue.split(",")
                        ]
                        if "a" in lst_want_continue:
                            is_delete_all = True
                            lst_module_to_delete = [
                                lst_module_missing_next_version[a]
                                for a in range(len(lst_module_missing_next_version))
                            ]
                        else:
                            # TODO show error if the index is wrong
                            lst_want_continue_number = [
                                int(a) for a in lst_want_continue if a.isdigit()
                            ]
                            lst_module_to_delete = [
                                lst_module_missing_next_version[a]
                                for a in lst_want_continue_number
                                if 0 <= a < len(lst_module_missing_next_version)
                            ]
                            if len(lst_module_to_delete) == len(
                                lst_module_missing_next_version
                            ):
                                is_delete_all = True

                        if next_version == 15:
                            lst_module_to_delete.append("users_default_groups")
                            lst_module_to_delete.append("web_editor_backend_context")
                            lst_module_to_delete.append(
                                "website_google_analytics_fixed"
                            )
                        elif next_version == 17:
                            lst_module_to_delete.append("export_delete_login_log")
                        elif next_version == 18:
                            lst_module_to_delete.append(
                                "base_attachment_object_storage"
                            )
                            lst_module_to_delete.append("user_password_strength")

                        if "e" in lst_want_continue:
                            want_continue = (
                                self.ask(
                                    f"💬 {t('List the module names to delete,')}"
                                    f" {t('separated by commas')} : "
                                )
                                .strip()
                                .lower()
                            )
                            lst_to_extend = [
                                a.strip() for a in want_continue.split(",")
                            ]
                            lst_module_to_delete.extend(lst_to_extend)

                    # Ce que la réponse garde, pour que le retrait d'avant
                    # le palier dise qu'il passe outre.
                    dct_garde = dict(
                        self.dct_progression.get("state_4_missing_kept") or {}
                    )
                    dct_garde[str(next_version)] = sorted(
                        set(lst_module_missing_next_version)
                        - set(lst_module_to_delete)
                    )
                    self.dct_progression["state_4_missing_kept"] = dct_garde
                    if lst_module_to_delete:
                        msg = f"4.{index}.{chr(option_comment + 65)}.option - Choose delete missing module"
                        self.add_comment_progression(msg)
                        # Inscrits depuis la base du palier précédent, qui
                        # les porte encore : le clone refait plus bas les
                        # retire, la cible les réinstalle.
                        self.note_removed_without_code(
                            last_database_name,
                            [
                                m
                                for m in lst_module_to_delete
                                if m in lst_module_missing_next_version
                            ],
                            next_version,
                            end_version,
                        )

                    self.switch_odoo(next_version - 1)

                    if lst_module_to_delete:
                        # Delete if exist database
                        self.todo_upgrade_execute(
                            f"./script/database/db_restore.py -d {database_name_upgrade} --only_drop",
                        )
                        # Duplicate database
                        cmd_clone_database = f"./odoo_bin.sh db duplicate {last_database_name} {database_name_upgrade}"
                        self.todo_upgrade_execute(cmd_clone_database)
                        # Le clone est NEUF : ce qu'on avait retiré du
                        # précédent est revenu avec lui. La liste du palier
                        # se rejoue donc ici, avec les modules choisis.
                        self.uninstall_from_database(
                            self.uninstall_list_for(
                                next_version,
                                database_name,
                                lst_module_to_delete,
                                check_database=database_name_upgrade,
                            ),
                            database_name_upgrade,
                            next_version,
                        )
                        self.install_from_database(
                            lst_module_to_install,
                            database_name_upgrade,
                            next_version - 1,
                        )
                        self.forget_modules(
                            database_name_upgrade, lst_module_to_delete
                        )

                    if not is_delete_all:
                        msg = f"4.{index}.{chr(option_comment + 65)}.option - Choose auto-fix (not implemented yet)"
                        self.add_comment_progression(msg)

                        lst_module_to_migrate_code = set(
                            lst_module_missing_next_version
                        ) - set(lst_module_to_delete)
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
                                f"{t('Missing module error')} :"
                                f" {lst_module_missing_last}"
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
                                lst_module_to_migrate.append(
                                    dct_module_to_migrate_module
                                )

                    self.dct_progression["config_state_4_module_to_migrate_code"][
                        index
                    ] = lst_module_to_migrate
                    self.write_config()

                    self.switch_odoo(next_version)
                    # TODO auto-fix
                    # TODO try to migrate module, find in previous version, application la migration vers une nouvelle version
                    # TODO ajouté menu todo qui permet de faire une migration d'un module et migrer le générateur de code.
                    # TODO when check module, reminder provenance
                    # TODO implement asyncio instead of parallel
                    # TODO detect when duplicate path module ou module manquant, prendre décision qui ont efface si dupliqué
                    # TODO pourquoi web_ir_actions_act_multi est doublé dans odoo 13

                lst_module_search_missing_module[index] = True
                self.dct_progression["state_4_search_missing_module"] = (
                    lst_module_search_missing_module
                )
                self.write_config()
            option_comment += 1
            msg = f"4.{index}.{chr(option_comment + 65)} - Migrate module"
            self.add_comment_progression(msg)
            lst_path_git_clone_migrate = []

            if not lst_module_migrate_odoo[index]:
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

                    source_module_path = dct_module_result.get("source_module_path")
                    if not source_module_path:
                        _logger.error(
                            f"Missing source module path '{source_module_path}'"
                        )
                    else:
                        if os.path.exists(os.path.join(source_module_path, ".git")):
                            self.todo_upgrade_execute(
                                f"cd '{source_module_path}' && git stash && cd ~-"
                            )

                    target_module_path = dct_module_result.get("target_module_path")
                    if not target_module_path:
                        _logger.error(
                            f"Missing target module path '{target_module_path}'"
                        )
                    else:
                        if os.path.exists(os.path.join(target_module_path, ".git")):
                            self.todo_upgrade_execute(
                                f"cd '{target_module_path}' && git stash && cd ~-"
                            )

                    lst_module_to_migrate_all = dct_module_result.get("lst_module", [])
                else:
                    lst_module_to_migrate_all = []

                # TODO remove duplicate au lieu d'extend
                lst_module_to_migrate_all.extend(lst_module_to_migrate)

                self.internal_module_upgrade(
                    next_version,
                    lst_module_to_migrate_all,
                    lst_path_git_clone_migrate,
                )

                lst_module_migrate_odoo[index] = True
                self.dct_progression["state_4_module_migrate_odoo_lst"] = (
                    lst_module_migrate_odoo
                )
                self.write_config()

                print(f"✅ -> {t('Module upgrade done for Odoo')}{next_version}")
            else:
                print(
                    f"✅ -> {t('Module upgrade already done for Odoo')}{next_version}"
                )

            option_comment += 1
            msg = (
                f"4.{index}.{chr(option_comment + 65)} - Check the modules"
                " before the hop"
            )
            self.add_comment_progression(msg)
            # Sans drapeau : la vérification relit la base du palier et ne
            # trouve plus rien une fois faite. Une reprise, un clone refait
            # ou une réponse « n » à la question des modules sans code y
            # repassent donc tous.
            if not lst_upgrade_odoo[index] and not self.prepare_hop_modules(
                last_database_name,
                database_name_upgrade,
                next_version,
                end_version,
            ):
                return

            option_comment += 1
            msg = f"4.{index}.{chr(option_comment + 65)} - Fix migrate code"
            self.add_comment_progression(msg)

            if not lst_fix_migration_odoo[index]:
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
                        f"psql -v ON_ERROR_STOP=1 -d {database_name_upgrade}"
                        f" -f ./{file_path_fix_migration}"
                    )
                elif os.path.exists(f"{stem}.py"):
                    file_path_fix_migration = f"{stem}.py"
                    # odoo_bin.sh : le lanceur de la version, son shell, et
                    # le config.conf du dépôt.
                    cmd_fix_migration = (
                        f"cat ./{file_path_fix_migration} |"
                        f" ./odoo_bin.sh shell"
                        f" -d {database_name_upgrade}"
                    )
                if file_path_fix_migration:
                    # La sortie est lue : un serveur qui ne charge pas
                    # plpgsql.so y est reconnu et signalé avant l'invite.
                    status, cmd_executed, _sortie = self.todo_upgrade_execute(
                        cmd_fix_migration,
                        single_source_odoo=True,
                        get_output=True,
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
                        return

                    lst_fix_migration_odoo[index] = file_path_fix_migration
                    self.dct_progression["state_4_fix_migration_odoo_lst"] = (
                        lst_fix_migration_odoo
                    )
                    self.write_config()
                    print(f"✅ -> {t('Migration fix done for Odoo')}{next_version}")
                else:
                    print(
                        f"✅ -> {t('No migration fix to run for Odoo')}{next_version}"
                    )
            else:
                print(f"✅ -> {t('Migration fix already done for Odoo')}{next_version}")

            for path_git_clone_migrate in lst_path_git_clone_migrate:
                cmd = f"./script/code/git_commit_migration_addons_path.py --path {path_git_clone_migrate} --odoo_version {next_version}.0"
                self.todo_upgrade_execute(cmd)

            option_comment += 1
            msg = f"4.{index}.{chr(option_comment + 65)} - Migrate database"
            self.add_comment_progression(msg)

            if not lst_upgrade_odoo[index]:
                path_addons_openupgrade = os.path.join(
                    os.getcwd(), f"odoo{next_version}.0", "OCA_OpenUpgrade"
                )
                # Sans OpenUpgrade de cette branche, les commandes ci-dessous
                # lanceraient un chemin inexistant. L'étape n'est pas
                # consignée : relancer après l'ajout reprend ici.
                if not os.path.isdir(path_addons_openupgrade):
                    print(
                        f"❌ {t('OpenUpgrade is missing for Odoo')}"
                        f" {next_version}.0 : '{path_addons_openupgrade}'."
                    )
                    print(
                        f"ℹ {t('Declare its branch in')}"
                        f" manifest/git_manifest_odoo{next_version}.0_dev.xml"
                        f" {t('once OCA publishes it, sync, then rerun')}."
                    )
                    return

                # Update config with OCA_OpenUpgrade
                ignore_path = (
                    "--ignore-odoo-path " if next_version <= 13 else ""
                )
                cmd_update_config = (
                    f"./.venv.erplibre/bin/python ./script/git/git_repo_update_group.py {ignore_path}"
                    f"--extra-addons-path {openupgrade_addons(path_addons_openupgrade, next_version)} "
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
                status = self.ask_gate(
                    f"💬 {t('Press to continue')} {msg}"
                    f" {t('(b = go back a step, t = show the migration state)')} : "
                ).strip()
                # The technique change at version 14
                if next_version <= 13:
                    erplibre_version = self.install_OCA_openupgrade(
                        next_version
                    )
                    cmd_upgrade = openupgrade_full_tree_command(
                        erplibre_version, next_version, database_name_upgrade
                    )
                else:
                    cmd_upgrade = openupgrade_run_command(
                        next_version, database_name_upgrade
                    )
                # NE PAS enregistrer la commande ici. `lst_upgrade_odoo`
                # EST la liste de `dct_progression` — `.get` rend l'objet,
                # pas une copie — donc la muter maintenant la fait persister
                # au premier write_config() venu, y compris celui du chemin
                # d'échec juste en dessous. L'étape passerait alors pour
                # faite et la reprise SAUTERAIT OpenUpgrade : la base reste
                # en 17.0.1.3 avec sa commande 18 déjà consignée. On
                # l'enregistre après la réussite, où le commentaire dit déjà
                # qu'elle appartient.

                # Record the website COW views before the data migration. The
                # upgrade silently deletes and recreates copies (measured on
                # 12->13: 16 copies dropped, 13 created, children re-parented),
                # and rewrites the arch of many others. Without a before/after
                # record, "the site looks wrong" cannot be investigated.
                self.snapshot_cow_views(database_name_upgrade, f"before_{next_version}")

                # Take the copies that cannot survive this bump out of the way,
                # otherwise the data migration dies on them. Offered, not
                # forced: their arch is a real customization.
                self.neutralize_cow_views(database_name_upgrade, next_version)

                # La 15 retire l'extension qui met le formulaire dans la
                # page « Contactez-nous » du site : l'inscrire dans la page
                # tant que la base est en 14 (contactus_form_bake.py).
                if next_version == 15:
                    self.todo_upgrade_execute(
                        f"{PYTHON_BIN}"
                        " ./script/odoo/migration/contactus_form_bake.py"
                        f" -d {database_name_upgrade} --apply",
                        wait_at_error=False,
                    )

                # wait_at_error=False on purpose: the generic « [1] to redo the
                # command » would replay OpenUpgrade on a database it has just
                # half migrated, which never recovers. The failure is handled
                # below by dropping the clone flag so the replay REBUILDS the
                # intermediate database from the previous version.
                # Les codes de langue que la cible renomme ou retire : un
                # script de version qui ne change que res_lang.code tombe
                # sur la clé d'ir_translation, ou laisse les copies du
                # code pointer vers une langue disparue.
                self.repair_lang_codes(database_name_upgrade, next_version)
                # En 18, un champ company_dependent a une colonne jsonb :
                # la colonne integer d'un champ qui l'est devenu plus tôt
                # ne se convertit pas, et la mise à jour tombe.
                self.set_aside_company_dependent_columns(
                    database_name_upgrade, next_version
                )
                # Une contrainte UNIQUE que la cible ajoute échoue sur les
                # doublons ; si la colonne change aussi de type, la
                # reconstruction de l'index fait tomber le palier.
                self.dedupe_unique_constraints(
                    database_name_upgrade, next_version
                )
                # Un paquet Python qu'un module installé déclare et que le
                # venv de la cible n'a pas fait tomber la mise à jour à
                # l'import du module, la base à moitié migrée.
                self.install_python_dependencies(
                    database_name_upgrade, next_version
                )
                # OpenUpgrade retire aussi ces enregistrements, mais en 13
                # sa purge échoue sur chaque table et les laisse : les
                # retirer ici vaut pour chaque version.
                self.purge_transient_records(database_name_upgrade)
                journal_garde = self.module_guard_journal_path(
                    database_name_upgrade, next_version
                )
                status, cmd_executed = self.todo_upgrade_execute(
                    cmd_upgrade,
                    new_env={
                        "OPENUPGRADE_TARGET_VERSION": f"{next_version}.0",
                        MODULE_GUARD_JOURNAL_ENV: journal_garde,
                    },
                    wait_at_error=False,
                )
                # Avant le verdict : une montée qui échoue plus loin a pu
                # écarter des changements de modules, le rapport les montre.
                self.note_module_guard(next_version, journal_garde)

                # This is THE data migration. Recording it as done when it
                # failed used to send the loop to the next version on top of a
                # half-migrated database. Stop here instead: the state stays
                # unset, so a rerun replays this version.
                if status:
                    # The intermediate database is now half migrated and must
                    # not be reused: drop the clone flag so the rerun rebuilds
                    # it from the pristine source. Without this the replay
                    # would restart OpenUpgrade on top of the broken clone.
                    lst_clone_odoo[index] = False
                    self.dct_progression["state_4_clone_odoo_lst"] = lst_clone_odoo
                    # Tout ce qui a été fait À ce clone meurt avec lui : la
                    # base reconstruite est une copie neuve de la version
                    # précédente et réclame la même préparation. Laisser ces
                    # drapeaux debout sautait le SQL de pré-migration sur le
                    # clone neuf, et OpenUpgrade retombait sur le problème
                    # même que ce SQL existe pour écarter.
                    lst_fix_migration_odoo[index] = []
                    self.dct_progression["state_4_fix_migration_odoo_lst"] = (
                        lst_fix_migration_odoo
                    )
                    lst_module_uninstall_module[index] = False
                    self.dct_progression["state_4_uninstall_module"] = (
                        lst_module_uninstall_module
                    )
                    lst_module_install_module[index] = False
                    self.dct_progression["state_4_install_module"] = (
                        lst_module_install_module
                    )
                    # La recherche des modules sans code aussi : le clone
                    # neuf les porte de nouveau, et la sauter les ferait
                    # monter « to upgrade » sans code au palier.
                    lst_module_search_missing_module[index] = False
                    self.dct_progression["state_4_search_missing_module"] = (
                        lst_module_search_missing_module
                    )
                    self.write_config()
                    print(
                        f"\n❌ -> {t('Database migration to Odoo')}"
                        f"{next_version} {t('FAILED (status')} {status}).\n"
                        f"   '{database_name_upgrade}'"
                        f" {t('is now half migrated: replaying the command on')}"
                        f" {t('it would never recover, so it is NOT offered.')}"
                        f"\n   {t('The clone step has been reset. Fix the')}"
                        f" {t('cause, then relaunch the migration and answer')}"
                        f" [c] ({t('continue')}) :"
                        f" '{database_name_upgrade}'"
                        f" {t('will be dropped and rebuilt from the previous')}"
                        f" {t('version before retrying.')}"
                    )
                    return

                self.snapshot_cow_views(database_name_upgrade, f"after_{next_version}")
                self.diff_cow_views(
                    database_name_upgrade,
                    f"before_{next_version}",
                    f"after_{next_version}",
                )
                # ICI et pas avant : la réparation prend l'ancrage manquant
                # dans la vue MODULE, qui ne porte l'arch de la cible
                # qu'une fois la migration passée.
                self.repair_cow_render(database_name_upgrade)
                self.graft_cow_blocks(database_name_upgrade, next_version)

                lst_upgrade_odoo[index] = cmd_upgrade
                self.dct_progression["state_4_upgrade_odoo_lst"] = lst_upgrade_odoo
                self.write_config()

                # ICI seulement la correction est possible : le checkout est
                # passé à la version cible, donc le shell sait faire
                # reset_asset. Et c'est le dernier moment utile — la mise à
                # jour des modules qui suit est ce qui compile les bundles,
                # donc ce qui échoue si un SCSS figé reste en place.
                self.run_on_terminal(
                    f"{PYTHON_BIN}"
                    " ./script/odoo/migration/check_stale_scss.py"
                    f" -d {database_name_upgrade} -t odoo{next_version}.0"
                )

                # La configuration SANS OpenUpgrade avant tout lancement de
                # l'Odoo ordinaire : jusqu'à la 13, OpenUpgrade est un Odoo
                # complet, et son « base » dans l'addons_path ferait échouer
                # la mise à jour des modules sur « odoo.openupgrade ».
                cmd_update_config = f"./.venv.erplibre/bin/python ./script/git/git_repo_update_group.py && ./script/generate_config.sh"
                self.todo_upgrade_execute(cmd_update_config)

                str_wait_next_version = (
                    " (or wait next version 🤖)"
                    if next_version != lst_next_version[-1]
                    else ""
                )

                status = (
                    self.ask(
                        f"💬 {t('Do you want to upgrade all')}"
                        f"{str_wait_next_version} ?"
                        f" (Y/n, {t('Enter upgrades all addons of the')}"
                        f" {t('database')}) : ",
                        default="y",
                    )
                    .strip()
                    .lower()
                )

                if status == "y":
                    self.purge_transient_records(database_name_upgrade)
                    # Avant la mise à jour : elle supprime les modèles que
                    # la version ne déclare plus, et une règle automatique
                    # ou une tâche planifiée qui en vise un l'en empêche.
                    self.remove_obsolete_model_refs(
                        database_name_upgrade, f"{next_version}.0"
                    )
                    self.deactivate_orphan_views(
                        database_name_upgrade, next_version
                    )
                    self.update_all_addons(database_name_upgrade)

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
                        f" -d {database_name_upgrade} --apply"
                    )

                self.post_upgrade_repairs(
                    database_name,
                    database_name_upgrade,
                    next_version,
                    index,
                    len(lst_next_version),
                )

                print(
                    f"✅ -> {t('Database upgrade done for Odoo')}"
                    f"{next_version}"
                )

                # Une migration peut charger tous ses modules et servir
                # quand même un 500 sur une page que personne n'ouvre. Mesuré
                # ici : /blog/<blog>/post/<billet> et /contactus, alors que
                # le journal de migration n'avait rien signalé.
                self.prompt_database_cleanup(database_name_upgrade)
                # APRÈS le nettoyage : il supprime des colonnes et des
                # tables, donc leurs index avec. Avant lui, on travaillerait
                # sur des index qui vont disparaître.
                self.drop_duplicate_index(database_name_upgrade, next_version)
                self.restore_config_defaults(
                    database_name_upgrade,
                    index == len(lst_next_version) - 1,
                )
                self.prompt_smoke_public_url(database_name_upgrade)

                # Le trou que ni les comptages ni le test de fumée ne
                # voient : des données PRÉSENTES qu'une règle globale
                # masque intégralement. Les comptages disent « tout est
                # là » — et c'est vrai. Les pages publiques répondent — et
                # c'est vrai aussi. Pourtant plus personne n'atteint les
                # données : au palier 13, la règle globale d'OCA DMS exige
                # un groupe d'accès que la conversion depuis MuK ne crée pas.
                self.run_tool(
                    "check_hidden_models",
                    f"{PYTHON_BIN}"
                    " ./script/odoo/migration/check_hidden_models.py"
                    f" -d {database_name_upgrade}",
                )

                print(f"[y] {t('Open the server with Selenium')}")
                print(f"[a] {t('Open it at EVERY version bump, stop asking')}")
                # Une migration traverse jusqu'à six paliers. Répondre « y »
                # à chacun oblige à rester devant ; « a » est la réponse
                # qu'on donnait de toute façon six fois de suite, dite une
                # seule fois — et retenue, donc valable après une reprise.
                if self.dct_progression.get("state_4_selenium_every_bump"):
                    status = "y"
                    print(f"ℹ -> {t('Testing every bump, as chosen earlier.')}")
                else:
                    status = (
                        self.ask(
                            f"💬 {t('Do you want to test this upgrade? Choose')}"
                            f" {t('or press enter to ignore it')} : "
                        )
                        .strip()
                        .lower()
                    )
                    if status == "a":
                        self.dct_progression["state_4_selenium_every_bump"] = True
                        self.write_config()
                        status = "y"
                "make repo_show_status"
                if status == "y":
                    self.todo.prompt_execute_selenium_and_run_db(database_name_upgrade)
                    status = self.ask(
                        f"💬 {t('Press enter to continue')} 4.{index} : "
                    ).strip()
            else:
                print(
                    f"✅ -> {t('Database upgrade already done for Odoo')}{next_version}"
                )
                # Le palier est marqué fait AVANT la mise à jour des
                # modules : une coupure entre les deux laisse les
                # réparations à faire, et la reprise passe par ici.
                self.post_upgrade_repairs(
                    database_name,
                    database_name_upgrade,
                    next_version,
                    index,
                    len(lst_next_version),
                )

        #
        # waiting_input = self.ask("💬 Press any keyboard key to continue...")
        print("")

        msg = "5 - Cleaning up database after upgrade"
        self.print_step(msg)
        self.add_comment_progression(msg)

        if database_name_upgrade and not self.dct_progression.get(
            "state_4_reinstall_modules_at_target"
        ):
            msg = "5.A - Reinstall the modules removed without code"
            self.print_step(msg)
            self.add_comment_progression(msg)
            self.switch_odoo(end_version)
            self.reinstall_modules_at_target(
                database_name_upgrade, end_version
            )
            self.dct_progression["state_4_reinstall_modules_at_target"] = True
            self.write_config()

        print(
            f"✨ {t('Re-update i18n, purge the data and the tables')}"
            f" ({t('except mail_test and mail_test_full')})"
        )
        self.prompt_purge_dead_attachments(database_name_upgrade)
        # waiting_input = self.ask("💬print Press any keyboard key to continue...")
        msg = "6 - Migration finished"
        self.print_step(msg)
        self.add_comment_progression(msg)
        self.finished = True

        if database_name_upgrade:
            self.prompt_final_backup(database_name_upgrade)

        if database_name_upgrade:
            self.prompt_migration_report(database_name, database_name_upgrade)

        status = self.ask(f"💬 {t('Test the migration, press y/Y')} : ")
        if status.lower().strip() == "y":
            self.todo.prompt_execute_selenium_and_run_db(database_name_upgrade)

    def prompt_final_backup(self, database_name_upgrade):
        """Proposer la sauvegarde finale, et retenir où elle est écrite.

        Le chemin, absolu, va dans `final_backup` de la progression — que
        le rapport HTML affiche — seulement quand le dump a réussi et que
        le fichier existe : un nom tapé peut désigner un zip laissé par un
        essai précédent. Le chemin est affiché une dernière fois en fin de
        session par `print_final_backup`, après les lignes d'Odoo.
        """
        from script.odoo.migration import migration_archive

        horodatage = datetime.datetime.now().strftime("%Y%m%d%H%M%S")
        defaut = f"{database_name_upgrade}_finish_{horodatage}"
        principal = migration_archive.main_root(".")
        propose = self.final_backup_path("y", defaut, principal)
        print(f"✨ {t('A backup can be created')} :\n{propose}")
        answer = self.ask(
            f"💬 {t('Export a backup?')} (Y/n, {t('or type filename.zip')}) : ",
            default="y",
        ).strip()
        chemin = self.final_backup_path(answer, defaut, principal)
        if not chemin:
            return None
        avant = os.path.getmtime(chemin) if os.path.isfile(chemin) else None
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        status, _cmd = self.todo_upgrade_execute(
            f"./odoo_bin.sh db dump {shlex.quote(database_name_upgrade)}"
            f" {shlex.quote(chemin)}"
        )
        ecrit = os.path.isfile(chemin) and os.path.getmtime(chemin) != avant
        if status or not ecrit:
            print(f"❌ {t('The final backup was not written')} : {chemin}")
            return None
        self.dct_progression["final_backup"] = chemin
        self.write_config()
        self.mark_final_backup(chemin)
        print(f"💾 {t('Final backup')} : {chemin}")
        return chemin

    def mark_final_backup(self, chemin):
        """Inscrire dans le zip final si c'est la production migrée.

        `config_neutralize` vaut False pour une migration de production
        (--production, ou « n » à la neutralisation), True pour une copie
        neutralisée ; absent, rien n'est écrit. Le menu de restauration du
        conteneur propose alors « déplacée », qui garde database.uuid et
        database.secret (script/database/backup_marker.py).
        """
        neutralise = self.dct_progression.get("config_neutralize")
        if not isinstance(neutralise, bool):
            return
        from script.database import backup_marker

        try:
            backup_marker.mark(
                chemin,
                {
                    "production": not neutralise,
                    "target_version": self.dct_progression.get(
                        "target_odoo_version"
                    ),
                },
            )
        except (OSError, ValueError, zipfile.BadZipFile) as exc:
            print(f"⚠️ {t('The final backup was not marked')} : {exc}")

    def print_final_backup(self):
        """La dernière ligne d'une migration terminée : où est sa sauvegarde."""
        chemin = (self.dct_progression or {}).get("final_backup")
        if chemin and getattr(self, "finished", False):
            print(f"💾 {t('Final backup')} : {chemin}")

    def archive_session(self, rewound=False):
        """Copie l'essai de cette session dans l'archive commune des
        rapports (script/odoo/migration/migration_archive.py), qu'il ait
        abouti ou non. Rend le chemin de l'essai, ou None.

        `rewound` : la session s'est arrêtée sur un retour en arrière ;
        l'essai archivé est la progression d'avant le rembobinage
        (progression_before_rewind), marqué « rewound ».

        Rien n'est archivé quand la session n'a rien exécuté (reprise
        refusée, écran de préparation) ou que la base n'est pas encore
        nommée. Un échec de la copie est dit sans jamais remonter : la
        migration elle-même a déjà rendu son verdict.
        """
        if not self.lst_command_executed:
            return None
        dct = self.dct_progression
        if rewound:
            dct = getattr(self, "progression_before_rewind", None) or dct
        if not dct.get("config_database_name"):
            return None
        try:
            from script.odoo.migration import migration_archive

            chemin = migration_archive.archive_session(
                ".",
                dct,
                started=self.session_started,
                finished=False if rewound else bool(self.finished),
                source_version=self.source_odoo_version,
                rewound=rewound,
            )
        except Exception as exc:
            print(f"⚠️ {t('Could not archive the migration reports')} : {exc}")
            return None
        if chemin:
            print(f"🗂️ {t('Migration reports archived in')} : {chemin}")
        return chemin

    def prompt_archive_outbound(self, database_name):
        """Proposer, sans neutralisation, d'archiver ce qui sort de la copie.

        Une copie non neutralisée garde les serveurs de courriel, les
        sauvegardes planifiées et les fournisseurs de paiement de la
        production : démarrée pour la migration, elle écrirait aux clients.
        Archivés, ils restent en base et se réactivent d'un clic. Oui par
        défaut : l'auto-exécution prend alors le parti sûr.
        """
        answer = (
            self.ask(
                f"💬 {t('Without neutralization, archive the mail servers, backups and')}"
                f" {t('payment providers of the copy?')} (Y/n) : ",
                default="y",
            )
            .strip()
            .lower()
        )
        if answer in ("", "y"):
            status, _cmd = self.todo_upgrade_execute(
                f"{PYTHON_BIN} ./script/database/db_archive_outbound.py"
                f" -d {database_name} --apply",
            )
            if status:
                return
        self.dct_progression["state_1_archive_outbound"] = True
        self.write_config()

    def prompt_migration_report(self, source, target):
        """Proposer le rapport HTML du site, première et dernière version.

        Il s'adresse aux responsables du site : chaque page dans les deux
        versions, en captures pleine page, et ce qui a changé. Chaque base
        est servie par l'Odoo de sa version, la version active n'importe
        pas ; le rapport se relance seul par la commande affichée.
        """
        answer = (
            self.ask(
                f"💬 {t('Generate the HTML migration report of the website?')}"
                " (Y/n) : ",
                default="y",
            )
            .strip()
            .lower()
        )
        if answer not in ("", "y"):
            return
        cmd = (
            f"{PYTHON_BIN} ./script/odoo/migration/report_migration.py"
            f" -s {source} -t {target}"
        )
        status = self.run_captured(cmd)
        if status:
            # La migration a réussi, seul le rapport manque : une ligne
            # « ❌ » pour le détecteur de problèmes, un événement pour l'écran
            # d'état, et la commande qui le refait sans migrer de nouveau.
            print(
                f"❌ -> {t('The HTML migration report was not written')}"
                f" ({t('status')} {status}). {t('To write it again:')} {cmd}"
            )
            self.record_event(
                "command",
                "report_migration.py",
                status,
                "HTML report not written: " + cmd,
            )

    def _prompt_on_error(self, database_name, defaut, repare):
        """Le menu proposé quand une commande échoue. Rend (choix, réparé).

        Extrait de `todo_upgrade_execute` : à cinq entrées la méthode
        appelante passait le seuil de complexité, et une boucle d'invite
        se relit mieux seule que noyée dans l'exécution d'une commande.
        """
        # Une fois, avant la boucle : la détection lit un journal et
        # interroge la base, et la boucle peut tourner huit fois.
        themes = self.theme_blamed_by_the_error(database_name)
        tours = 0
        while True:
            # Une borne STRUCTURELLE, et non pas seulement la logique
            # ci-dessous qui bascule le défaut. Les deux protections
            # visent la même panne — une invite qui se repropose sans
            # fin — mais celle-ci tient même si l'autre est cassée un
            # jour par mégarde. Une boucle infinie dans une migration
            # lancée sans surveillance coûte une nuit.
            tours += 1
            if tours > self.MAX_ERROR_TURNS:
                print(f"🛑 {t('Too many turns on this prompt: moving on.')}")
                wait_status = ""
                break
            print(f"[1] {t('to redo the command')}")
            if database_name:
                print(f"[2] {t('Check the COW views that drifted')} ({database_name})")
                print(f"[3] {t('Reset one of them onto its module view')}")
                print(f"[4] {t('Browse the differences full screen')}")
                print(
                    f"[5] {t('Fix views whose type contradicts their')}"
                    f" {t('inheritance')}"
                )
                if themes:
                    print(
                        f"[6] {t('Uninstall the theme(s) the error names')}"
                        f" : {', '.join(themes)}"
                    )
            # `self.ask` : une migration automatique s'arrêtait ICI,
            # sur une invite qui ne demande qu'à continuer, et restait
            # bloquée sans que rien ne le signale.
            wait_status = (
                self.ask(
                    f"💬 {t('Error detected. Choose, or ctrl+c to')}"
                    f" {t('stop')}"
                    f" ({t('Enter')} = {defaut or t('continue')}) : ",
                    default=defaut,
                )
                .strip()
                .lower()
            )

            # psycopg2.errors.UndefinedTable: relation "discuss_channel" does not exist
            # LIGNE 1 : SELECT "discuss_channel"."id" FROM "discuss_channel" WHERE (...

            if wait_status == "2" and database_name:
                # Le motif d'échec le plus fréquent ici est « Element
                # <xpath …> cannot be located in parent view » : une copie
                # COW en retard sur sa vue module. On propose l'outil sur
                # place, puis on repose le choix pour rejouer.
                self.check_stale_cow_views(database_name)
                continue
            if wait_status == "3" and database_name:
                repare = self.prompt_reset_stale_cow_views(database_name)
                if repare:
                    # Quelque chose a changé : la commande mérite un
                    # nouvel essai, et c'est le seul cas où le rejeu
                    # est AUTOMATIQUE.
                    wait_status = "1"
                    break
                # Rien à réinitialiser. Reproposer « 3 » ferait tourner
                # en rond sur « Aucune copie COW n'a dérivé ».
                defaut = ""
                continue
            if wait_status == "6" and themes:
                # Le thème parti, la commande mérite un nouvel essai —
                # et `repare` autorise le rejeu automatique borné.
                for theme in themes:
                    self.run_captured(
                        f"./script/addons/uninstall_addons_theme.sh"
                        f" {database_name} {theme}"
                    )
                wait_status = "1"
                repare = True
                break
            if wait_status == "5" and database_name:
                # Rien à voir avec les COW : ici la vue n'est PAS une
                # copie, c'est son `type` stocké qui ment. Odoo ne le
                # recalcule jamais — il le pose à la création — donc
                # aucune mise à jour ne le réparera, et le chargement
                # échoue avant d'y arriver.
                repare = self.prompt_fix_view_type(database_name)
                if repare:
                    wait_status = "1"
                    break
                defaut = ""
                continue
            if wait_status == "4" and database_name:
                # Sur le VRAI terminal : un plein écran refuse de
                # s'ouvrir sur un stdout capturé, et retomberait sur le
                # rapport texte sans que rien ne distingue les deux.
                self.run_on_terminal(
                    f"{PYTHON_BIN} ./"
                    + os.path.join(PATH_MIGRATION_GLOBAL, "reset_stale_cow_views.py")
                    + f" -d {database_name} --tui"
                )
                continue
            break

        return wait_status, repare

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
        reponse = (
            self.ask(f"💬 {t('Correct them?')} (Y/n) : ", default="y").strip().lower()
        )
        if reponse not in ("y", "yes", "o"):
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

        Le gain d'un nettoyage par palier serait nul de toute façon :
        mesuré, 1881 lignes apparaissent au palier 13 et le compte ne
        bouge plus ensuite. Une passe finale les prend toutes.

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
        reponse = (
            self.ask(f"💬 {t('Delete them?')} (Y/n) : ", default="y").strip().lower()
        )
        if reponse not in ("y", "yes", "o"):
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

    def read_apriori(self, next_version):
        """Les renommages, fusions et suppressions d'OpenUpgrade vers
        next_version : {"renamed", "merged", "deleted"}, ou None quand
        apriori.py est introuvable. Lu une fois par version."""
        cache = self.__dict__.setdefault("_apriori", {})
        if next_version in cache:
            return cache[next_version]
        path_search = f"odoo{next_version}.0/OCA_OpenUpgrade/"
        status, cmd_executed, lst_output = self.todo_upgrade_execute(
            f"find {path_search} -name apriori.py",
            get_output=True,
        )

        if not lst_output:
            _logger.error(
                f"Cannot find renamed module script apriori.py into path '{path_search}'"
            )
            return None
        apriory_py = lst_output[0].strip()

        with open(apriory_py, "r") as f:
            file_content = f.read()

        data_vars = {}
        exec(file_content, data_vars)
        # Jusqu'à OpenUpgrade 10.0, merged_modules est une liste de couples
        # (ancien, nouveau) ; un dictionnaire depuis 11.0. dict() lit les deux.
        cache[next_version] = {
            "renamed": dict(data_vars.get("renamed_modules", {})),
            "merged": dict(data_vars.get("merged_modules", {})),
            "deleted": list(data_vars.get("deleted_modules", [])),
        }
        return cache[next_version]

    def get_rename_module(self, lst_module, next_version):
        apriori = self.read_apriori(next_version)
        if apriori is None:
            return lst_module
        renamed_modules = apriori["renamed"]
        merged_modules = apriori["merged"]
        deleted_modules = apriori["deleted"]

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
                source_module_path = os.path.join(source_path_to_check, dir_name)
                source_manifest_path = os.path.join(
                    source_module_path, "__manifest__.py"
                )

                target_module_path = os.path.join(target_path_to_check, dir_name)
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

    def modules_for_bump(self, database_name, lst_previous, next_version):
        """Les modules à porter vers next_version, renommages compris.

        La liste part de la base qu'on s'apprête à monter, et non de celle
        du palier précédent : un module auto_install qu'une version a
        installé d'office n'y figurerait pas, et arriverait sans code au
        palier suivant. Sans réponse de la base, lst_previous sert.
        """
        lst_base = self.modules_of_database(database_name)
        if lst_base is None:
            lst_base = lst_previous
        return self.get_rename_module(lst_base, next_version)

    def modules_of_database(self, database_name):
        """Les modules que porte la base : installés ou en cours de l'être.

        Rend None quand la base ne répond pas.
        """
        status, _cmd, output = self.todo_upgrade_execute(
            f'psql -X -w -d {database_name} -tAc "SELECT name FROM'
            " ir_module_module WHERE state IN"
            " ('installed', 'to upgrade', 'to install') ORDER BY name;\"",
            get_output=True,
            wait_at_error=False,
            quiet=True,
        )
        if status:
            return None
        return [line.strip() for line in (output or []) if line.strip()]

    def missing_still_in_base(self, database_name, lst_missing):
        """Parmi les modules sans code au palier suivant, ceux que la base porte.

        La liste d'un palier vient de celle du précédent, renommages compris,
        et non de la base : un module qu'un palier a retiré — edi, purgé
        après le saut vers 9 — y reste, et serait proposé à la
        désinstallation sans être là. Rend la liste entière quand la base
        ne répond pas : mieux vaut une question de trop qu'un module oublié.
        """
        lst_present = self.still_installed(database_name, lst_missing)
        if lst_present is None:
            return list(lst_missing)
        return [module for module in lst_missing if module in lst_present]

    def installed_dependents(self, database_name, module, with_pending=False):
        """Les modules installés qui dépendent, directement ou non, de module.

        with_pending compte aussi les modules « to upgrade » et « to
        install » : la désinstallation d'Odoo les emporte comme les autres.
        Rend None quand la base ne répond pas, ou pour un nom qui n'est pas
        un identifiant de module : il entre tel quel dans la requête.
        """
        if not re.fullmatch(r"[A-Za-z0-9_]+", module or ""):
            return None
        etats = (
            "m.state IN ('installed', 'to upgrade', 'to install')"
            if with_pending
            else "m.state = 'installed'"
        )
        status, _cmd, output = self.todo_upgrade_execute(
            f'psql -X -w -d {database_name} -tAc "WITH RECURSIVE dep(name) AS ('
            " SELECT m.name FROM ir_module_module m JOIN"
            " ir_module_module_dependency d ON d.module_id = m.id"
            f" WHERE d.name = '{module}' AND {etats}"
            " UNION SELECT m.name FROM ir_module_module m JOIN"
            " ir_module_module_dependency d ON d.module_id = m.id"
            f" JOIN dep ON d.name = dep.name WHERE {etats})"
            ' SELECT name FROM dep ORDER BY name;"',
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

    def snapshot_source_report(self, database_name):
        """Photographier le site source pour le rapport de migration.

        Prise AVANT la question du retrait du thème, et seulement quand un
        thème est installé : le rapport final relit cette photographie, à
        défaut de quoi il compare la cible à une source déjà privée de son
        thème. Un échec ne bloque pas la migration ; le rapport parcourt
        alors la source telle qu'elle est.
        """
        if not self.installed_theme(database_name):
            return
        print(
            f"📷 {t('Photographing the website before the theme is removed')}"
        )
        self.run_captured(
            f"{PYTHON_BIN} ./script/odoo/migration/report_migration.py"
            f" --snapshot-source {database_name}"
        )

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
        answer = (
            self.ask_gate(
                f"💬 {t('Uninstall them properly before migrating?')}"
                f" (Y/n, {t('(b = go back a step, t = show the migration state)')}) : ",
                default="y",
            )
            .strip()
            .lower()
        )
        if answer != "y":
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
                f"./script/addons/uninstall_addons_theme.sh {database_name} {theme}"
            )

    def stale_cow_keys(self, database_name):
        """Les clés des copies COW en retard, sans décor."""
        script_path = os.path.join(PATH_MIGRATION_GLOBAL, "reset_stale_cow_views.py")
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
        # Seules les lignes qui ont la forme d'une clé de vue : une sortie
        # inattendue — une trace, un avertissement — ne devient pas une
        # liste de copies à réinitialiser.
        return [
            line.strip()
            for line in (output or [])
            if re.fullmatch(r"[A-Za-z0-9_]+(\.[A-Za-z0-9_]+)+", line.strip())
        ]

    def prompt_reset_stale_cow_views(self, database_name):
        """Choisir quoi réinitialiser dans une LISTE, pas de mémoire.

        L'aide disait « --reset <key> --apply » et laissait retrouver la clé
        dans un diff de mille lignes. On la recopie, on se trompe d'un
        caractère, et la commande ne fait rien sans le dire — une clé qui ne
        correspond à rien n'est pas une erreur pour l'outil.

        Rend True si quelque chose a VRAIMENT été réinitialisé. C'est ce qui
        permet de rejouer la commande derrière : rejouer alors qu'on n'a
        rien changé donnerait le même échec, indéfiniment.
        """
        lst_key = self.stale_cow_keys(database_name)
        if not lst_key:
            print(f"✅ -> {t('No COW copy has drifted from its module view.')}")
            return False
        print(f"\n✨ {t('Drifted COW copies')} :")
        for index, key in enumerate(lst_key, start=1):
            print(f"   [{index}] {key}")
        print(f"   [a] {t('All of the list above')}")
        answer = (
            self.ask_gate(
                f"💬 {t('Which one(s) to reset onto the module view?')}"
                f" ({t('numbers separated by commas, Enter = all, n =')}"
                f" {t('nothing')}) : ",
                default="a",
            )
            .strip()
            .lower()
        )
        # « n », et non plus le vide : Entrée vaut « toutes » maintenant, et
        # une sortie sans mot pour dire non serait une sortie sans issue.
        if not answer or answer == "n":
            print(f"ℹ -> {t('Kept. Nothing was reset.')}")
            return False
        if answer == "a":
            lst_chosen = ["all"]
        else:
            lst_chosen = []
            for part in answer.replace(" ", "").split(","):
                if part.isdigit() and 1 <= int(part) <= len(lst_key):
                    lst_chosen.append(lst_key[int(part) - 1])
            if not lst_chosen:
                print(f"⚠️ {t('Unknown choice, nothing was reset.')}")
                return False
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
        answer = (
            self.ask_gate(
                f"💬 {t('Clean the database before testing the pages?')}"
                f" (Y/n, {t('(b = go back a step, t = show the migration state)')}) : ",
                default="y",
            )
            .strip()
            .lower()
        )
        if answer != "y":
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
        answer = (
            self.ask_gate(
                f"💬 {t('Request every public URL of this database now?')}"
                f" (Y/n, {t('(b = go back a step, t = show the migration state)')}) : ",
                default="y",
            )
            .strip()
            .lower()
        )
        if answer != "y":
            return
        # DIRE ce qui sera parcouru, et le dire AVANT. « si la base a été
        # neutralisée » laissait la question ouverte pendant tout le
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
            f" -d {database_name}" + (" --internal-required" if neutralise else ""),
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
        terminal — mesuré, `isatty()` rend True des deux côtés — la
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
            status = subprocess.call(
                netns.wrap_command(cmd), shell=True, executable="/bin/bash"
            )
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
                        execute.redact_secrets(self.RE_ANSI.sub("", texte)) + "\n"
                    )
                except Exception:
                    return

        def lire(fd):
            morceau = os.read(fd, 4096)
            if morceau:
                ecrire(morceau)
            return morceau

        try:
            brut = pty.spawn(["/bin/bash", "-c", netns.wrap_command(cmd)], lire)
            status = os.waitstatus_to_exitcode(brut)
        except Exception as exc:  # noqa: BLE001 - un pty peut manquer
            # Jamais au prix de l'exécution : mieux vaut la commande sans
            # son journal que pas de commande du tout.
            print(f"⚠ {t('capture unavailable')} : {exc}")
            status = subprocess.call(
                netns.wrap_command(cmd), shell=True, executable="/bin/bash"
            )
        else:
            ecrire(b"", dernier=True)
        self.note_step_log(f"  -> {status}")
        return status

    def run_on_terminal(self, cmd):
        """Le terminal, tel quel, sans rien garder — pour les PLEINS ÉCRANS.

        C'est devenu l'exception : `run_captured` garde la sortie sans que
        la commande s'en aperçoive, et presque tout passe par lui. Deux
        appels restent ici, et pour une raison mesurée.

        `pty.spawn` crée son terminal en 0×0, et l'enfant lit sa taille
        AVANT que le premier octet ne nous parvienne — donc avant qu'on
        puisse la corriger. Vérifié : un programme lancé ainsi voit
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
        status = subprocess.call(
            netns.wrap_command(cmd), shell=True, executable="/bin/bash"
        )
        self.note_step_log(f"  -> {status}")
        return status

    def prompt_cow_prediction(self, database_name, next_version):
        """Que faire des copies COW annoncées, dès l'étape 2.

        La neutralisation officielle a lieu au palier, sur la base de palier.
        Mais celle-ci en est la source : ce qu'on neutralise ici vaut pour
        tous les paliers, et la lecture n'écrit rien de toute façon. Attendre
        des dizaines de minutes pour seulement REGARDER n'avait pas de raison
        d'être.
        """
        neutralize = (
            f"{PYTHON_BIN} ./script/odoo/migration/neutralize_cow_views.py"
            f" -d {database_name} -t odoo{next_version}.0"
        )
        while True:
            # `self.ask`, pas `input` : cette invite boucle, et un `input`
            # nu ici arrêtait net une migration automatique — sans rien
            # afficher, puisque la question attendait déjà.
            answer = (
                self.ask(
                    f"💬 {t('What do you want to do with these COW copies?')}"
                    f" ({t('Enter = neutralize now, reversible')},"
                    f" v = {t('what each copy holds')},"
                    f" s = {t('why it breaks')},"
                    f" w = {t('full screen')},"
                    f" n = {t('decide at the version bump')}) : ",
                    default="a",
                )
                .strip()
                .lower()
            )
            if answer in ("v", "s", "w"):
                self.show_cow_drift(
                    database_name,
                    next_version,
                    {"v": "diff", "s": "shape", "w": "tui"}[answer],
                )
                continue
            if answer == "a":
                self.todo_upgrade_execute(f"{neutralize} --apply", wait_at_error=False)
                print(
                    f"ℹ -> {t('Undo with')} :"
                    f" {neutralize.rsplit(' -t', 1)[0]} --restore"
                )
                return
            break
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
        # Sans question : la page de site dont la vue de module disparaît
        # serait supprimée avec elle. Lui donner une clé à elle la garde
        # active, à son URL — rien n'est désactivé ni réécrit.
        self.todo_upgrade_execute(
            f"{cmd} --detach --apply", wait_at_error=False
        )
        status, cmd_executed, output = self.todo_upgrade_execute(
            cmd, get_output=True, wait_at_error=False
        )
        # 0 = rien à neutraliser. Lire une phrase anglaise dans la sortie
        # faisait poser la question dès que l'outil parlait français.
        if status == 0:
            return

        # « v » et « w » avant de répondre : la question demande de renoncer à
        # une personnalisation sans avoir montré laquelle. Souvent trois lignes
        # — un id, une largeur de conteneur — mais parfois une page entière, et
        # rien dans l'avertissement ne permet de les distinguer.
        while True:
            answer = (
                self.ask(
                    "💬 Neutralize these copies so the upgrade can proceed?"
                    " Their arch is kept and the change is reversible."
                    " (Y/n, v = view the differences, w = full screen) : ",
                    default="y",
                )
                .strip()
                .lower()
            )
            if answer == "v":
                self.show_cow_drift(database_name, next_version, "diff")
                self.show_cow_drift(database_name, next_version, "shape")
                continue
            if answer == "w":
                self.show_cow_drift(database_name, next_version, "tui")
                continue
            break

        if answer == "n":
            print(
                "⚠️ -> Skipped. The data migration will very likely stop on these views."
            )
            return
        self.todo_upgrade_execute(f"{cmd} --apply", wait_at_error=False)
        print(
            "ℹ -> List them later with:"
            f" {PYTHON_BIN} ./script/odoo/migration/neutralize_cow_views.py"
            f" -d {database_name} --list"
        )

    def post_upgrade_repairs(
        self, database_name, database_name_upgrade, next_version, index, total
    ):
        """Les réparations du site qui suivent la mise à jour des modules
        d'un palier, une fois par palier.

        Thème depuis la 14 : la 14 numérote les couleurs sans que la
        conversion reporte la palette, et les paliers suivants changent
        l'endroit où elle est rangée. En-tête et démo depuis la 17, donc
        aussi à la cible : la 17 retire des en-têtes et injecte une démo
        (téléphone, bouton, bloc d'entreprise) que la mise à jour des
        modules remet. Les deux outils lisent la source et sont sans effet
        rejoués. À chaque palier enfin, les vues personnalisées qui nomment
        un champ renommé par ce palier sont réécrites (rename_view_fields) :
        le registre de la cible est alors complet. Sans effet rejoué non
        plus, l'ancien nom ayant disparu. Les menus dont l'action a
        disparu redeviennent des dossiers (repair_menu_actions), sans
        effet rejoué. `state_4_post_repair_odoo_lst
        [index]` les marque faits ; la reprise d'un palier déjà mis à niveau
        les relance tant qu'il ne l'est pas.
        """
        lst_done = list(
            self.dct_progression.get("state_4_post_repair_odoo_lst") or []
        )
        lst_done += [False] * (total - len(lst_done))
        if lst_done[index]:
            return
        if next_version >= 14:
            self.run_captured(
                f"{PYTHON_BIN}"
                " ./script/odoo/migration/theme_palette_repair.py"
                f" -s {database_name} -d {database_name_upgrade}"
                " --apply"
            )
        if next_version >= 17:
            self.run_captured(
                f"{PYTHON_BIN}"
                " ./script/odoo/migration/fix_website_header_demo.py"
                f" -s {database_name} -d {database_name_upgrade}"
                " --apply --json ./private/migration/"
                f"website_header_demo_{database_name_upgrade}.json"
            )
        self.rename_view_fields(database_name_upgrade, f"{next_version}.0")
        self.repair_menu_actions(database_name_upgrade, next_version)
        lst_done[index] = True
        self.dct_progression["state_4_post_repair_odoo_lst"] = lst_done
        self.write_config()

    def repair_menu_actions(self, database_name, version):
        """Les menus dont l'action vise un enregistrement disparu, ramenés
        à des dossiers (script/odoo/migration/menu_action_repair.py).

        Sans réparation, le chargement des menus du client web lève
        MissingError et toute page qui les charge répond 500. Sans
        question : NULL est ce que le XML d'Odoo déclare quand il retire
        l'action d'un menu. Chaque menu réparé est inscrit dans
        `module_actions` (action `menu_action_cleared`) pour le rapport ;
        une référence que l'outil ne sait pas vérifier est seulement
        affichée. Rend la liste des menus réparés, False quand le relevé
        ou la réparation a échoué.
        """
        from script.odoo.migration import menu_action_repair as mar

        rapport = mar.scan(database_name)
        if rapport.get("error"):
            print(
                f"⚠️ {t('Cannot check the menu actions of')}"
                f" '{database_name}' : {rapport['error'][-500:]}"
            )
            return False
        for r in rapport.get("unhandled") or []:
            print(
                f"⚠️ {mar.label(r)} : {r['action']!r}"
                f" {t('is a menu action the tool cannot check')}"
            )
        lignes = rapport.get("rows") or []
        if not lignes:
            return []
        fait = mar.apply(database_name, lignes)
        if fait.get("error"):
            print(
                f"❌ {t('Menu action repair failed, nothing changed')} :"
                f" {fait['error'][-500:]}"
            )
            return False
        etape = f"{str(version).split('.')[0]}.0"
        # Une entrée par module : note_module_action n'en garde qu'une par
        # (étape, action, module), le détail liste donc tous ses menus.
        dct_module = {}
        for r in lignes:
            print(
                f"🧭 {mar.label(r)} : {r['action']}"
                f" {t('no longer exists, the menu becomes a folder')}"
            )
            xmlid = r.get("xmlid") or ""
            dct_module.setdefault(xmlid.split(".", 1)[0], []).append(
                f"{mar.label(r)} : {r['action']}"
            )
        for module, lst_detail in dct_module.items():
            self.note_module_action(
                etape, "menu_action_cleared", module, " ; ".join(lst_detail)
            )
        self.lst_command_executed.append(
            f"# Menu actions on {database_name}:"
            f" {len(lignes)} stale reference(s) cleared"
        )
        self.dct_progression["command_executed"] = self.lst_command_executed
        self.write_config()
        return lignes

    @staticmethod
    def restore_command(database_name, file_path, filestore_json, neutralize):
        """La ligne shell qui restaure `file_path` dans `database_name`.

        L'archive passe par son chemin absolu, jamais par un nom nu : un
        nom nu se lit dans image_db/, clone du dépôt public d'images, où
        une sauvegarde de client n'a pas sa place. Un chemin qui contient
        « / » est lu tel quel par db_restore.py et n'entre pas en cache.
        Chaque valeur est citée par shlex.quote, car la ligne passe par
        bash : une espace ou une apostrophe dans le chemin reste dans
        l'argument. Le script tourne sous PYTHON_BIN et non sous le venv
        de la version restaurée, Python 2.7 à 3.8 d'Odoo 8 à 15 : il ne
        parle à la base que par psql et ./odoo_bin.sh, qui active lui-même
        le venv d'Odoo.
        """
        cmd = [
            PYTHON_BIN,
            "./script/database/db_restore.py",
            "--database",
            shlex.quote(database_name),
            "--image",
            shlex.quote(os.path.abspath(file_path)),
            "--ignore_cache",
        ]
        if neutralize:
            cmd.append("--neutralize")
        cmd += ["--filestore_json", shlex.quote(filestore_json)]
        return " ".join(cmd)

    @staticmethod
    def restore_filestore_path(database_name):
        """Le JSON où `db_restore.py --filestore_json` écrit le contrôle
        du filestore de la restauration de `database_name`."""
        return os.path.join(
            migration_state.STATE_DIR,
            f"restore_filestore_{database_name}.json",
        )

    def record_restore_filestore(self, database_name, chemin):
        """Reporter dans `restore_filestore` de la progression le contrôle
        du filestore que `db_restore.py` a écrit dans `chemin`.

        Sans fichier, le contrôle n'a pas eu lieu — archive absente,
        outil d'analyse introuvable, restauration tombée avant — et
        l'enregistrement le dit par `checked: False`, pour que le rapport
        de migration ne laisse pas croire à un filestore vérifié. Rend
        l'enregistrement.
        """
        try:
            with open(chemin, encoding="utf-8") as fichier:
                record = json.load(fichier)
            if not isinstance(record, dict):
                raise ValueError(chemin)
            record["checked"] = True
        except (OSError, ValueError):
            record = {"checked": False}
        record["database"] = database_name
        self.dct_progression["restore_filestore"] = record
        self.write_config()
        return record

    def foreign_keys_report(self, database_name, apply=False):
        """Le rapport JSON de `repair_missing_foreign_keys.py`, ou None.

        Lecture seule sans `apply`. Le fichier est retiré avant le
        lancement : un rapport resté d'un passage précédent serait lu
        comme celui-ci si l'outil tombait avant d'écrire.
        """
        outil = os.path.join(
            PATH_MIGRATION_GLOBAL, "repair_missing_foreign_keys.py"
        )
        if not os.path.isfile(outil):
            return None
        chemin = os.path.join(
            "private", "migration", f"foreign_keys_{database_name}.json"
        )
        if os.path.exists(chemin):
            os.remove(chemin)
        cmd = f"{PYTHON_BIN} ./{outil} -d {database_name} --json {chemin}"
        if apply:
            status = self.run_tool(
                "repair_missing_foreign_keys", f"{cmd} --apply"
            )
        else:
            # Pas `run_tool` : le code 1 (« il en manque ») n'est pas un
            # échec, et l'apply qui suit le retient déjà.
            status = self.run_captured(cmd)
        try:
            with open(chemin, encoding="utf-8") as fichier:
                return json.load(fichier)
        except (OSError, ValueError):
            if not apply:
                # Sans JSON, l'outil est tombé (code 2) : l'événement
                # le garde, l'apply ne passera pas pour le noter.
                self.record_event(
                    "test", "repair_missing_foreign_keys", status or 2, cmd
                )
            return None

    def repair_missing_foreign_keys(self, database_name):
        """Les clés étrangères déclarées par Odoo et absentes de la base.

        Odoo jusqu'à 16 échoue en silence à les recréer quand des lignes
        orphelines les en empêchent ; Odoo 17 lève une erreur au chargement
        du registre et le palier meurt. Les orphelines sont traitées selon
        le `ondelete` déclaré, puis la clé est créée — voir l'outil.

        La question vaut oui par défaut : refuser laisse la base dans
        l'état qui fera échouer un palier. Chaque clé traitée est gardée
        dans `foreign_keys_repaired[base]` pour le rapport de migration ;
        un refus y est gardé aussi, action « declined ».

        Rend la liste inscrite, None quand rien n'est absent, et False
        quand l'outil n'a pas pu lire la base : le contrôle n'a alors pas
        eu lieu, et une ligne « check_failed » le dit dans le rapport
        plutôt que de laisser croire qu'aucune clé ne manquait.
        """
        rapport = self.foreign_keys_report(database_name)
        if rapport is None:
            print(
                f"⚠️ {t('Cannot check the foreign keys of')}"
                f" '{database_name}' — {t('see the command output above')}"
            )
            dct = dict(self.dct_progression.get("foreign_keys_repaired") or {})
            dct[database_name] = [
                {
                    "table": "",
                    "column": "",
                    "target": "",
                    "ondelete": "",
                    "orphans": 0,
                    "removed": 0,
                    "action": "check_failed",
                    "applied": False,
                }
            ]
            self.dct_progression["foreign_keys_repaired"] = dct
            self.lst_command_executed.append(
                f"# Foreign keys on {database_name}: check failed"
            )
            self.dct_progression["command_executed"] = (
                self.lst_command_executed
            )
            self.write_config()
            return False
        if not rapport.get("missing"):
            return None
        absentes = rapport["missing"]
        orphelines = sum(fk.get("orphans") or 0 for fk in absentes)
        print(
            f"🔗 {len(absentes)}"
            f" {t('foreign key(s) declared by Odoo missing')}"
            f" {t('in PostgreSQL')} — '{database_name}'"
        )
        for fk in absentes[:20]:
            print(
                f"   {fk['table']}.{fk['column']} → {fk['target']}"
                f" [{fk['ondelete']}] : {fk.get('orphans') or 0}"
                f" {t('orphan row(s)')}"
            )
        if len(absentes) > 20:
            print(f"   … {len(absentes) - 20} {t('more')}")
        reponse = (
            self.ask(
                f"💬 {len(absentes)}"
                f" {t('foreign key(s) declared by Odoo are missing')}"
                f" ({orphelines} {t('orphan row(s)')})."
                f" {t('Repair them? (Y/n)')} : ",
                default="y",
            )
            .strip()
            .lower()
        )
        if reponse in ("n", "no", "non"):
            for fk in absentes:
                fk["action"] = "declined"
                fk["applied"] = False
        else:
            applique = self.foreign_keys_report(database_name, apply=True)
            if applique is None:
                for fk in absentes:
                    fk["action"] = "failed"
                    fk["applied"] = False
            else:
                absentes = applique.get("missing") or []
        lst = [
            {
                "table": fk["table"],
                "column": fk["column"],
                "target": fk["target"],
                "ondelete": fk["ondelete"],
                "orphans": fk.get("orphans") or 0,
                "removed": fk.get("removed") or 0,
                "action": fk.get("action") or "",
                "applied": bool(fk.get("applied")),
            }
            for fk in absentes
        ]
        dct = dict(self.dct_progression.get("foreign_keys_repaired") or {})
        dct[database_name] = lst
        self.dct_progression["foreign_keys_repaired"] = dct
        crees = sum(1 for fk in lst if fk["applied"])
        commentaire = (
            f"# Foreign keys on {database_name}: {crees}/{len(lst)} created,"
            f" {sum(fk['removed'] for fk in lst)} orphan row(s) changed"
        )
        self.lst_command_executed.append(commentaire)
        self.dct_progression["command_executed"] = self.lst_command_executed
        self.write_config()
        return lst

    def repair_lang_codes(self, database_name, version):
        """Les codes de langue que la version cible renomme ou retire,
        portés dans toute la base avant OpenUpgrade.

        Le plan vient de script/odoo/migration/lang_code_repair.py : sa
        table, puis l'xmlid que le `res.lang.csv` de la cible garde sous
        un autre code. Le relevé et la réparation se font en SQL, la base
        n'étant pas encore à la version du code. La réparation tient en
        une transaction : tout ou rien.

        La question vaut oui par défaut : refuser laisse OpenUpgrade
        tomber sur la clé d'ir_translation. Chaque langue est gardée dans
        `lang_code_repair[base]` pour le rapport, avec son action :
        renamed, merged, declined, failed ; une langue que la cible
        retire sans correspondance y est listée sous `unresolved`. Un
        relevé vide y est gardé aussi. Rend la liste des langues, None
        quand rien n'est à réparer, False quand le relevé a échoué.
        """
        from script.odoo.migration import lang_code_repair as lcr

        def noter(lignes, non_resolus, erreur=""):
            dct = dict(self.dct_progression.get("lang_code_repair") or {})
            avant = dct.get(database_name) or {}
            # Une reprise du palier relit une base déjà réparée : le relevé
            # vide ne doit pas effacer ce que le premier passage a fait.
            if not lignes and not erreur and isinstance(avant, dict):
                lignes = [
                    r
                    for r in avant.get("rows") or []
                    if isinstance(r, dict)
                    and r.get("action") in ("renamed", "merged")
                ]
            dct[database_name] = {
                "version": f"{lcr.major(version)}.0",
                "rows": lignes,
                "unresolved": non_resolus,
                "error": erreur,
            }
            self.dct_progression["lang_code_repair"] = dct
            faites = sum(
                1 for r in lignes if r.get("action") in ("renamed", "merged")
            )
            self.lst_command_executed.append(
                f"# Language codes on {database_name}:"
                f" {faites}/{len(lignes)} repaired,"
                f" {len(non_resolus)} without replacement"
                + (f", check failed: {erreur}" if erreur else "")
            )
            self.dct_progression["command_executed"] = (
                self.lst_command_executed
            )
            self.write_config()

        rapport = lcr.scan(database_name, version)
        if rapport.get("error"):
            print(
                f"⚠️ {t('Cannot check the language codes of')}"
                f" '{database_name}' : {rapport['error'][-500:]}"
            )
            noter([], [], rapport["error"][-500:])
            return False
        lignes = [dict(r, action="") for r in rapport.get("rows") or []]
        non_resolus = list(rapport.get("unresolved") or [])
        for u in non_resolus:
            print(
                f"⚠️ {u['code']} ({', '.join(u['xmlids'])})"
                f" {t('leaves the target version without a replacement')}"
            )
        if not lignes:
            if not non_resolus:
                print(
                    f"✅ {t('No language code to repair')}"
                    f" (Odoo {lcr.major(version)}.0) — '{database_name}'"
                )
            noter([], non_resolus)
            return None
        for r in lignes:
            verbe = t("merged into") if r["merge"] else "→"
            print(f"🌐 {r['old']} {verbe} {r['new']}")
        reponse = (
            self.ask(
                f"💬 {len(lignes)} {t(MSG_LANG_REPAIR_ASK)} : ",
                default="y",
            )
            .strip()
            .lower()
        )
        if reponse in ("n", "no", "non"):
            for r in lignes:
                r["action"] = "declined"
            noter(lignes, non_resolus)
            return lignes
        fait = lcr.apply(database_name, lignes, version)
        if fait.get("error"):
            print(
                f"❌ {t('Language code repair failed, nothing changed')} :"
                f" {fait['error'][-500:]}"
            )
        actions = fait.get("actions") or {}
        for r in lignes:
            r["action"] = actions.get(r["old"]) or "failed"
            if fait.get("error"):
                r["error"] = fait["error"][-300:]
        noter(lignes, non_resolus)
        return lignes

    def set_aside_company_dependent_columns(self, database_name, version):
        """Les colonnes des champs devenus company_dependent, renommées
        avant le palier vers 18 (company_dependent_columns.py).

        La question vaut oui par défaut : refuser laisse la mise à jour
        tomber sur la conversion en jsonb. Chaque colonne est gardée dans
        `company_dependent_columns[base]` pour le rapport, avec son action :
        renamed, declined, failed. Un relevé vide y est gardé aussi, sauf
        quand il suit un passage qui a déjà renommé : une reprise du
        palier ne l'efface pas. Rend la liste, None quand rien n'est à
        faire, False quand le relevé a échoué.
        """
        from script.odoo.migration import company_dependent_columns as cdc

        if cdc.major(version) < cdc.FIRST_VERSION:
            return None

        def noter(lignes, erreur="", stockees=()):
            dct = dict(
                self.dct_progression.get("company_dependent_columns") or {}
            )
            avant = dct.get(database_name) or {}
            if not lignes and not erreur and isinstance(avant, dict):
                lignes = [
                    r
                    for r in avant.get("rows") or []
                    if isinstance(r, dict) and r.get("action") == "renamed"
                ]
            dct[database_name] = {
                "version": f"{cdc.major(version)}.0",
                "rows": lignes,
                "stored": list(stockees),
                "error": erreur,
            }
            self.dct_progression["company_dependent_columns"] = dct
            faites = sum(1 for r in lignes if r.get("action") == "renamed")
            self.lst_command_executed.append(
                f"# Company-dependent columns on {database_name}:"
                f" {faites}/{len(lignes)} set aside"
                + (f", check failed: {erreur}" if erreur else "")
            )
            self.dct_progression["command_executed"] = (
                self.lst_command_executed
            )
            self.write_config()

        rapport = cdc.scan(database_name, version)
        if rapport.get("error"):
            print(
                f"⚠️ {t('Cannot check the company-dependent columns of')}"
                f" '{database_name}' : {rapport['error'][-500:]}"
            )
            noter([], rapport["error"][-500:])
            return False
        lignes = [dict(r, action="") for r in rapport.get("rows") or []]
        stockees = list(rapport.get("stored") or [])
        for r in stockees:
            print(
                f"⚠️ {r['table']}.{r['field']} ({r['type']})"
                f" {t(cdc.MSG_STORED)}"
            )
        if not lignes:
            if not stockees:
                print(
                    f"✅ {t('No company-dependent column to set aside')}"
                    f" (Odoo {cdc.major(version)}.0) — '{database_name}'"
                )
            noter([], stockees=stockees)
            return None
        for r in lignes:
            print(
                f"🗄️ {r['table']}.{r['field']} ({r['type']})"
                f" → {r['legacy']}"
            )
        reponse = (
            self.ask(
                f"💬 {len(lignes)} {t(MSG_COMPANY_DEPENDENT_ASK)} : ",
                default="y",
            )
            .strip()
            .lower()
        )
        if reponse in ("n", "no", "non"):
            for r in lignes:
                r["action"] = "declined"
            noter(lignes, stockees=stockees)
            return lignes
        fait = cdc.apply(database_name, lignes)
        if fait.get("error"):
            print(
                f"❌ {t('Setting the columns aside failed, nothing changed')} :"
                f" {fait['error'][-500:]}"
            )
        for r in lignes:
            r["action"] = "failed" if fait.get("error") else "renamed"
            if fait.get("error"):
                r["error"] = fait["error"][-300:]
        noter(lignes, stockees=stockees)
        return lignes

    def install_python_dependencies(self, database_name, version):
        """Les paquets Python que déclarent les modules installés et que
        le venv de la version n'a pas, installés par pip
        (python_dependencies.py).

        La question vaut oui par défaut : refuser laisse la mise à jour
        tomber à l'import du module. Le venv est celui de la version,
        partagé par les checkouts : un paquet installé ainsi ne figure pas
        dans son poetry.lock, et le rapport le dit pour qu'il y soit
        déclaré. `python_dependencies[base]` garde chaque paquet et son
        action — installed, declined, failed — ; un relevé vide ne remplace
        pas un passage qui a déjà installé. Rend la liste, None quand rien
        ne manque, False quand le relevé a échoué.
        """
        from script.odoo.migration import python_dependencies as pyd

        cible = f"{pyd.major(version)}.0"

        def noter(lignes, erreur=""):
            dct = dict(self.dct_progression.get("python_dependencies") or {})
            avant = dct.get(database_name) or {}
            if not lignes and not erreur and isinstance(avant, dict):
                lignes = [
                    r
                    for r in avant.get("rows") or []
                    if isinstance(r, dict) and r.get("action") == "installed"
                ]
            dct[database_name] = {
                "version": cible,
                "rows": lignes,
                "error": erreur,
            }
            self.dct_progression["python_dependencies"] = dct
            faites = sum(1 for r in lignes if r.get("action") == "installed")
            self.lst_command_executed.append(
                f"# Python packages for Odoo {cible} on {database_name}:"
                f" {faites}/{len(lignes)} installed"
                + (f", check failed: {erreur}" if erreur else "")
            )
            self.dct_progression["command_executed"] = (
                self.lst_command_executed
            )
            self.write_config()

        rapport = pyd.scan(database_name, version)
        if rapport.get("error"):
            print(
                f"⚠️ {t('Cannot check the Python packages of')}"
                f" '{database_name}' : {rapport['error'][-500:]}"
            )
            noter([], rapport["error"][-500:])
            return False
        lignes = [dict(r, action="") for r in rapport.get("rows") or []]
        if not lignes:
            noter([])
            return None
        for r in lignes:
            print(f"📦 {r['module']} : {r['name']} (pip {r['pip']})")
        reponse = (
            self.ask(
                f"💬 {len(lignes)} {t(MSG_PYTHON_DEPENDENCIES_ASK)} : ",
                default="y",
            )
            .strip()
            .lower()
        )
        if reponse in ("n", "no", "non"):
            for r in lignes:
                r["action"] = "declined"
            noter(lignes)
            return lignes
        commande = " ".join(
            shlex.quote(a) for a in pyd.install_argv(rapport["venv"], lignes)
        )
        status, _cmd = self.todo_upgrade_execute(commande, wait_at_error=False)
        relu = pyd.scan(database_name, version)
        restants = {
            (r["module"], r["name"]) for r in relu.get("rows") or []
        }
        for r in lignes:
            echec = bool(
                status or relu.get("error") or (r["module"], r["name"]) in restants
            )
            r["action"] = "failed" if echec else "installed"
        noter(lignes)
        return lignes

    def restore_missing_primary_keys(self, database_name):
        """Les tables de modèle sans clé primaire, réparées
        (missing_primary_keys.py).

        Une version tourne sans la clé ; le palier suivant crée une clé
        étrangère vers la table et PostgreSQL la refuse. La question vaut
        oui par défaut. Une table aux `id` en double est dédoublonnée
        avant sa clé ; une table aux `id` nuls est seulement signalée.
        `primary_keys_restored[base]` garde pour le rapport chaque table
        et son action — added, declined, failed, manual — ; un relevé
        vide ne remplace pas un passage qui a déjà réparé. Rend la liste,
        None quand rien ne manque, False quand le relevé a
        échoué.
        """
        from script.odoo.migration import missing_primary_keys as mpk

        def noter(lignes, erreur=""):
            dct = dict(self.dct_progression.get("primary_keys_restored") or {})
            avant = dct.get(database_name) or {}
            if not lignes and not erreur and isinstance(avant, dict):
                lignes = [
                    r
                    for r in avant.get("rows") or []
                    if isinstance(r, dict) and r.get("action") == "added"
                ]
            dct[database_name] = {"rows": lignes, "error": erreur}
            self.dct_progression["primary_keys_restored"] = dct
            faites = sum(1 for r in lignes if r.get("action") == "added")
            self.lst_command_executed.append(
                f"# Primary keys on {database_name}:"
                f" {faites}/{len(lignes)} added"
                + (f", check failed: {erreur}" if erreur else "")
            )
            self.dct_progression["command_executed"] = (
                self.lst_command_executed
            )
            self.write_config()

        rapport = mpk.scan(database_name)
        if rapport.get("error"):
            print(
                f"⚠️ {t('Cannot check the primary keys of')}"
                f" '{database_name}' : {rapport['error'][-500:]}"
            )
            noter([], rapport["error"][-500:])
            return False
        lignes = [dict(r, action="") for r in rapport.get("rows") or []]
        if not lignes:
            noter([])
            return None
        for r in lignes:
            print(mpk.describe(r))
            if not r["repairable"]:
                r["action"] = "manual"
        a_faire = [r for r in lignes if r["repairable"]]
        if not a_faire:
            noter(lignes)
            return lignes
        reponse = (
            self.ask(
                f"💬 {len(a_faire)} {t(MSG_PRIMARY_KEYS_ASK)} : ",
                default="y",
            )
            .strip()
            .lower()
        )
        if reponse in ("n", "no", "non"):
            for r in a_faire:
                r["action"] = "declined"
            noter(lignes)
            return lignes
        fait = mpk.apply(database_name, a_faire)
        if fait.get("error"):
            print(
                f"❌ {t('Adding the primary keys failed, nothing changed')} :"
                f" {fait['error'][-500:]}"
            )
        for r in a_faire:
            r["action"] = "failed" if fait.get("error") else "added"
            if fait.get("error"):
                r["error"] = fait["error"][-300:]
        noter(lignes)
        return lignes

    def dedupe_unique_constraints(self, database_name, version):
        """Les doublons que rencontre une contrainte UNIQUE de la version,
        réparés avant le palier selon la stratégie de chacune
        (unique_constraint_duplicates.py).

        La question vaut oui par défaut : refuser laisse la contrainte
        absente, ou le palier tomber quand la colonne change de type.
        Chaque contrainte est gardée dans `unique_duplicates[base]` pour
        le rapport, avec son action : renamed (réparée), declined,
        failed ; une contrainte qu'aucune stratégie ne couvre va dans
        `manual`. La progression ne porte que des comptes ; les ids et
        les valeurs de chaque groupe, réparé ou non, vont au fichier de
        `ucd.values_path`, dans le dossier de la migration sous private/,
        nommé par `values_file`. Un
        relevé vide ne remplace pas un passage qui a déjà réparé. Rend la
        liste, None quand rien n'est à faire, False quand le relevé a
        échoué.
        """
        from script.odoo.migration import unique_constraint_duplicates as ucd

        def garder_valeurs(lignes, manuelles, membres=()):
            """Écrit les groupes de toutes les contraintes relevées : ceux
            que la réparation a rendus (membres), et ceux, lus sans rien
            changer, des contraintes qu'elle n'a pas touchées. La console
            ne montre que le chemin. Rend le chemin absolu, vide quand
            l'écriture a échoué."""
            autres = [r for r in lignes if r.get("action") != "renamed"]
            lues = ucd.members(database_name, autres + list(manuelles))
            if lues.get("error"):
                print(
                    f"⚠️ {t('Cannot read the duplicate groups')} :"
                    f" {lues['error'][-300:]}"
                )
            fiches = list(lignes) + [
                dict(r, action="manual") for r in manuelles
            ]
            # Le fichier va dans le dossier de la migration, nommé par la
            # base d'origine comme les journaux d'étape, et non dans un
            # dossier par palier : l'archive des rapports l'emporte ainsi.
            dossier_base = (
                self.dct_progression.get("config_database_name")
                or database_name
            )
            try:
                chemin = ucd.save_values(
                    ucd.values_path(dossier_base, version),
                    version,
                    fiches,
                    list(membres) + list(lues.get("members") or []),
                )
            except OSError as exc:
                print(f"⚠️ {t('Cannot write the duplicate groups')} : {exc}")
                return ""
            chemin = os.path.abspath(chemin)
            print(f"📄 {t('Duplicate groups and their values')} : {chemin}")
            return chemin

        def noter(lignes, erreur="", manuelles=(), fichier=""):
            dct = dict(self.dct_progression.get("unique_duplicates") or {})
            avant = dct.get(database_name) or {}
            if not lignes and not erreur and isinstance(avant, dict):
                lignes = [
                    r
                    for r in avant.get("rows") or []
                    if isinstance(r, dict) and r.get("action") == "renamed"
                ]
                if lignes and not fichier:
                    fichier = avant.get("values_file") or ""
            dct[database_name] = {
                "version": f"{ucd.major(version)}.0",
                "rows": lignes,
                "manual": list(manuelles),
                "error": erreur,
                "values_file": fichier,
            }
            self.dct_progression["unique_duplicates"] = dct
            faites = sum(1 for r in lignes if r.get("action") == "renamed")
            self.lst_command_executed.append(
                f"# Unique constraints on {database_name}:"
                f" {faites}/{len(lignes)} deduplicated"
                + (f", check failed: {erreur}" if erreur else "")
            )
            self.dct_progression["command_executed"] = (
                self.lst_command_executed
            )
            self.write_config()

        rapport = ucd.scan(database_name, version)
        if rapport.get("error"):
            print(
                f"⚠️ {t('Cannot check the unique constraints of')}"
                f" '{database_name}' : {rapport['error'][-500:]}"
            )
            noter([], rapport["error"][-500:])
            return False
        lignes = [dict(r, action="") for r in rapport.get("rows") or []]
        manuelles = list(rapport.get("manual") or [])
        for r in manuelles:
            print(
                f"⚠️ {r['constraint']} ({', '.join(r['columns'])}):"
                f" {r['groups']} / {r['rows']} {t(ucd.MSG_MANUAL)}"
            )
        if not lignes:
            if not manuelles:
                print(
                    f"✅ {t('No duplicate under a unique constraint')}"
                    f" (Odoo {ucd.major(version)}.0) — '{database_name}'"
                )
                noter([])
                return None
            noter(
                [],
                manuelles=manuelles,
                fichier=garder_valeurs([], manuelles),
            )
            return None
        for r in lignes:
            print(f"🔁 {ucd.console_line(r)}")
        reponse = (
            self.ask(
                f"💬 {len(lignes)} {t(MSG_UNIQUE_DUPLICATES_ASK)} : ",
                default="y",
            )
            .strip()
            .lower()
        )
        if reponse in ("n", "no", "non"):
            for r in lignes:
                r["action"] = "declined"
            noter(
                lignes,
                manuelles=manuelles,
                fichier=garder_valeurs(lignes, manuelles),
            )
            return lignes
        fait = ucd.apply(database_name, lignes)
        if fait.get("error"):
            print(
                f"❌ {t('Repairing the duplicates failed, nothing changed')} :"
                f" {fait['error'][-500:]}"
            )
        for r in lignes:
            r["action"] = "failed" if fait.get("error") else "renamed"
            if fait.get("error"):
                r["error"] = fait["error"][-300:]
        noter(
            lignes,
            manuelles=manuelles,
            fichier=garder_valeurs(
                lignes, manuelles, fait.get("members") or ()
            ),
        )
        return lignes

    def deactivate_orphan_views(self, database_name, version, modules=None):
        """Les vues héritées que leur module ne déclare plus, désactivées
        avant une mise à jour (orphan_views.py) : de tous les modules, ou
        des seuls `modules` et de leurs dépendants installés.

        Odoo les supprime à la fin du chargement, mais les valide d'abord
        avec leur parent rechargé : une ancre ou un champ disparu fait
        tomber la mise à jour. La question vaut oui par défaut. Chaque vue
        est gardée dans `orphan_views[base]` pour le rapport, avec son
        action : deactivated, declined, failed ; un nouveau relevé de la
        même version garde les vues qu'un passage précédent a déjà
        désactivées. Rend la liste, None quand rien n'est à faire, False
        quand le relevé a échoué.
        """
        from script.odoo.migration import orphan_views as ov

        def noter(lignes, erreur=""):
            dct = dict(self.dct_progression.get("orphan_views") or {})
            avant = dct.get(database_name) or {}
            if (
                not erreur
                and isinstance(avant, dict)
                and avant.get("version") == f"{ov.major(version)}.0"
            ):
                vues = {r.get("id") for r in lignes}
                lignes = [
                    r
                    for r in avant.get("rows") or []
                    if isinstance(r, dict)
                    and r.get("action") == "deactivated"
                    and r.get("id") not in vues
                ] + lignes
            dct[database_name] = {
                "version": f"{ov.major(version)}.0",
                "rows": lignes,
                "error": erreur,
            }
            self.dct_progression["orphan_views"] = dct
            faites = sum(1 for r in lignes if r.get("action") == "deactivated")
            self.lst_command_executed.append(
                f"# Orphan views on {database_name}:"
                f" {faites}/{len(lignes)} deactivated"
                + (f", check failed: {erreur}" if erreur else "")
            )
            self.dct_progression["command_executed"] = (
                self.lst_command_executed
            )
            self.write_config()

        rapport = ov.scan(database_name, version, modules=modules)
        if rapport.get("error"):
            print(
                f"⚠️ {t('Cannot check the orphan views of')}"
                f" '{database_name}' : {rapport['error'][-500:]}"
            )
            noter([], rapport["error"][-500:])
            return False
        lignes = [dict(r, action="") for r in rapport.get("rows") or []]
        if not lignes:
            print(
                f"✅ {t('No inherited view left without its declaration')}"
                f" (Odoo {ov.major(version)}.0) — '{database_name}'"
            )
            noter([])
            return None
        for r in lignes:
            print(f"👻 {r['module']}.{r['name']} (#{r['id']} → #{r['parent']})")
        reponse = (
            self.ask(
                f"💬 {len(lignes)} {t(MSG_ORPHAN_VIEWS_ASK)} : ",
                default="y",
            )
            .strip()
            .lower()
        )
        if reponse in ("n", "no", "non"):
            for r in lignes:
                r["action"] = "declined"
            noter(lignes)
            return lignes
        fait = ov.apply(database_name, lignes)
        if fait.get("error"):
            print(
                f"❌ {t('Deactivating the views failed, nothing changed')} :"
                f" {fait['error'][-500:]}"
            )
        for r in lignes:
            r["action"] = "failed" if fait.get("error") else "deactivated"
            if fait.get("error"):
                r["error"] = fait["error"][-300:]
        noter(lignes)
        return lignes

    def remove_obsolete_model_refs(self, database_name, version):
        """Les règles automatiques et tâches planifiées qui retiennent un
        modèle disparu, retirées avant la mise à jour de la version.

        La mise à jour supprime les modèles que le code ne déclare plus ;
        une règle ou une tâche dont l'action serveur vise l'un d'eux la
        bloque par une clé RESTRICT, et le palier tombe. Celles d'un module
        sans code à la version sont retirées aussi : elles appellent du
        code absent. Le relevé se fait dans le shell de la version active
        — voir script/odoo/migration/obsolete_model_refs.py.

        La question vaut oui par défaut : refuser laisse la mise à jour
        échouer. Chaque ligne est gardée dans
        `obsolete_model_refs[base]` pour le rapport, avec son action :
        removed, failed, declined ; une table qui retient un modèle
        disparu et que l'outil ne sait pas vider y est listée sous
        `unhandled`. Un relevé vide y est gardé aussi, sans ligne : le
        rapport montre que le contrôle a eu lieu. Rend la liste des lignes,
        None quand rien ne retient, False quand le relevé a échoué.
        """
        from script.odoo.migration import obsolete_model_refs as omr

        def noter(lignes, bloques, erreur=""):
            dct = dict(self.dct_progression.get("obsolete_model_refs") or {})
            dct[database_name] = {
                "version": str(version),
                "rows": lignes,
                "unhandled": bloques,
                "error": erreur,
            }
            self.dct_progression["obsolete_model_refs"] = dct
            retirees = sum(1 for r in lignes if r.get("action") == "removed")
            self.lst_command_executed.append(
                f"# Obsolete model references on {database_name}:"
                f" {retirees}/{len(lignes)} removed, {len(bloques)} table(s)"
                " not handled"
                + (f", check failed: {erreur}" if erreur else "")
            )
            self.dct_progression["command_executed"] = (
                self.lst_command_executed
            )
            self.write_config()

        try:
            rapport = omr.scan(database_name)
        except RuntimeError as exc:
            rapport = {"error": str(exc)}
        if rapport.get("error"):
            print(
                f"⚠️ {t('Cannot check the automations holding a removed model of')}"
                f" '{database_name}' : {rapport['error'][-500:]}"
            )
            noter([], [], rapport["error"][-500:])
            return False
        lignes = [
            {
                "table": r.get("table") or "",
                "id": r.get("id"),
                "kind": r.get("kind") or "",
                "name": r.get("name") or "",
                "model": r.get("model") or "",
                "owner": r.get("owner") or "",
                "active": bool(r.get("active")),
                "reasons": list(r.get("reasons") or []),
                "action": "",
            }
            for r in rapport.get("rows") or []
            if isinstance(r, dict)
        ]
        bloques = [
            u for u in rapport.get("unhandled") or [] if isinstance(u, dict)
        ]
        for u in bloques:
            print(
                f"⚠️ {u.get('table')}.{u.get('column')} → {u.get('target')} :"
                f" {u.get('rows')}"
                f" {t('row(s) hold a removed model, not handled by the tool')}"
            )
        if not lignes:
            if not bloques:
                print(
                    f"✅ {t('No automated or scheduled action holds a removed model')}"
                    f" (Odoo {version}) — '{database_name}'"
                )
            noter([], bloques)
            return None
        print(
            f"🤖 {len(lignes)} {t(MSG_OBSOLETE_REFS)}"
            f" (Odoo {version}) — '{database_name}'"
        )
        for r in lignes[:30]:
            raisons = ", ".join(
                t(omr.REASON_LABEL.get(m, m)) for m in r["reasons"]
            )
            print(
                f"   {t(omr.KIND_LABEL.get(r['kind'], r['table']))}"
                f" #{r['id']} « {r['name']} » ({r['model'] or '?'}"
                f"{', ' + r['owner'] if r['owner'] else ''}) : {raisons}"
            )
        if len(lignes) > 30:
            print(f"   … {len(lignes) - 30} {t('more')}")
        reponse = (
            self.ask(
                f"💬 {len(lignes)} {t(MSG_OBSOLETE_REFS_ASK)} : ",
                default="y",
            )
            .strip()
            .lower()
        )
        if reponse in ("n", "no", "non"):
            for r in lignes:
                r["action"] = "declined"
            noter(lignes, bloques)
            return lignes
        try:
            applique = omr.apply(
                database_name, [(r["table"], r["id"]) for r in lignes]
            )
        except RuntimeError as exc:
            applique = {"error": str(exc)}
        retires = {
            (str(p[0]), p[1])
            for p in applique.get("removed") or []
            if isinstance(p, (list, tuple)) and len(p) >= 2
        }
        erreurs = {
            (str(p[0]), p[1]): str(p[2])
            for p in applique.get("errors") or []
            if isinstance(p, (list, tuple)) and len(p) >= 3
        }
        for r in lignes:
            cle = (r["table"], r["id"])
            if cle in retires:
                r["action"] = "removed"
            else:
                r["action"] = "failed"
                r["error"] = erreurs.get(cle) or applique.get("error") or ""
        echecs = [r for r in lignes if r["action"] == "failed"]
        if echecs:
            print(
                f"⚠️ {len(echecs)}/{len(lignes)}"
                f" {t('automated or scheduled action(s) could not be removed')}"
                f" : {echecs[0]['error'][-300:]}"
            )
        else:
            print(
                f"✅ {len(lignes)}"
                f" {t('automated or scheduled action(s) removed')}"
            )
        noter(lignes, bloques)
        return lignes

    def rename_view_fields(self, database_name, version):
        """Les vues personnalisées qui nomment un champ que le palier a
        renommé, réécrites vers le nouveau nom.

        Une copie de site, une vue retouchée ou sans xmlid modifiable n'est
        rechargée par aucun module : l'expression QWeb qui lit l'ancien
        champ lève une AttributeError au rendu, et la page rend 500. Le
        relevé et la réécriture sont dans
        script/odoo/migration/view_field_renames.py ; le registre est lu
        dans le shell de la version active, donc APRÈS le passage du
        checkout à la cible.

        La question vaut oui par défaut : refuser laisse les pages en 500.
        `view_field_renames[base]` garde pour le rapport le relevé et son
        action — rewritten, failed, declined, ou rien quand aucune vue
        n'est à réécrire ; un champ que l'outil ne sait pas faire
        correspondre y reste listé dans `unmapped` de sa vue. Rend le
        relevé, None quand rien n'est à réécrire, False quand il a échoué.
        """
        from script.odoo.migration import view_field_renames as vfr

        def noter(rapport, action):
            dct = dict(self.dct_progression.get("view_field_renames") or {})
            rec = vfr.public(rapport)
            rec["action"] = action
            dct[database_name] = rec
            self.dct_progression["view_field_renames"] = dct
            a_ecrire = len(vfr.to_rewrite(rapport))
            manques = sum(len(v["unmapped"]) for v in rec["views"])
            self.lst_command_executed.append(
                f"# Renamed fields in customized views on {database_name}:"
                f" {a_ecrire} view(s) {action or 'checked'},"
                f" {manques} field(s) not mapped"
                + (f", check failed: {rec['error']}" if rec["error"] else "")
            )
            self.dct_progression["command_executed"] = (
                self.lst_command_executed
            )
            self.write_config()

        rapport = vfr.scan(database_name, version)
        if rapport.get("error"):
            print(
                f"⚠️ {t('Cannot check the customized views of')}"
                f" '{database_name}' : {rapport['error']}"
            )
            noter(rapport, "")
            return False
        print("\n".join(vfr.render(rapport)))
        a_ecrire = vfr.to_rewrite(rapport)
        if not a_ecrire:
            noter(rapport, "")
            return None
        reponse = (
            self.ask(
                f"💬 {len(a_ecrire)} {t(MSG_VIEW_RENAMES_ASK)} : ",
                default="y",
            )
            .strip()
            .lower()
        )
        if reponse in ("n", "no", "non"):
            noter(rapport, "declined")
            return rapport
        if not vfr.apply(database_name, rapport):
            print(f"⚠️ {t('The correction failed.')}")
            noter(rapport, "failed")
            return rapport
        # RELIRE avec le même registre : une écriture qui n'a rien changé
        # se voit ici, sans relancer le shell.
        apres = vfr.scan(database_name, version, registry=rapport["registry"])
        reste = vfr.to_rewrite(apres)
        if reste:
            print(
                f"⚠️ {len(reste)}"
                f" {t('customized view(s) still name a renamed field')}"
            )
            noter(rapport, "failed")
            return rapport
        print(f"✅ {len(a_ecrire)} {t('customized view(s) rewritten')}")
        noter(rapport, "rewritten")
        return rapport

    def note_module_action(self, step, action, module, detail=""):
        """Inscrit dans `module_actions` ce que l'outil a fait d'un module.

        Une entrée par (étape, action, module) : une reprise qui refait la
        même action ne la double pas. Le rapport de migration la reprend
        dans ses décisions.
        """
        lst = list(self.dct_progression.get("module_actions") or [])
        entree = {
            "step": step,
            "action": action,
            "module": module,
            "detail": detail,
        }
        lst = [
            e
            for e in lst
            if (e.get("step"), e.get("action"), e.get("module"))
            != (step, action, module)
        ]
        lst.append(entree)
        self.dct_progression["module_actions"] = lst
        self.write_config()

    def purge_transient_records(self, database_name):
        """Vide les tables des modèles transitoires de database_name et
        retire leurs xmlids, avant une commande qui met des modules à jour.

        Un enregistrement de réglages créé à une version antérieure ne
        porte pas les colonnes `module_*` ajoutées depuis : elles se lisent
        fausses. Les données d'un module qui le rejouent (`<function
        model="res.config.settings" name="execute">`) désinstallent alors
        des modules que la base utilise, et rechargent le registre dans le
        registre en chargement — la commande boucle ou meurt sur un verrou.
        Sans l'enregistrement ni son xmlid, les données en créent un neuf,
        dont `get_values` lit l'état réel des modules. Les assistants ne
        portent rien qui survive à la session qui les a ouverts ; Odoo les
        purge de lui-même au nettoyage automatique.

        Rend [(modèle, lignes retirées, erreur)], ou None quand la base ne
        répond pas ; une table gardée (erreur non vide) est signalée, la
        commande suit quand même.
        """
        colonnes = self.psql_lines(
            database_name,
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'ir_model'"
            " AND column_name IN ('transient', 'osv_memory')"
            " ORDER BY column_name DESC",
        )
        if not colonnes:
            return None
        try:
            sortie = subprocess.run(
                [
                    "psql",
                    "-X",
                    "-w",
                    "-q",
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-d",
                    database_name,
                    "-tAc",
                    transient_purge_sql(colonnes[0]),
                ],
                capture_output=True,
                text=True,
                timeout=600,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if sortie.returncode:
            print(
                f"⚠️ {t('Cannot remove the wizard records of')}"
                f" '{database_name}' : {sortie.stderr.strip()}"
            )
            return None
        lst = parse_transient_purge(sortie.stdout.splitlines())
        retirees = sum(n for _m, n, erreur in lst if not erreur)
        if retirees:
            print(
                f"🧹 {retirees}"
                f" {t('wizard record(s) removed before the update')}"
                f" — '{database_name}'"
            )
        for modele, _n, erreur in lst:
            if erreur:
                print(f"⚠️ {modele} : {t('wizard records kept')} — {erreur}")
        if lst:
            self.lst_command_executed.append(
                f"# Wizard records on {database_name}: {retirees} removed,"
                f" {sum(1 for _m, _n, e in lst if e)} table(s) kept"
            )
            self.dct_progression["command_executed"] = (
                self.lst_command_executed
            )
            self.write_config()
        return lst

    def module_guard_journal_path(self, database_name, version):
        """Le journal de module_guard pour la montée de database_name vers
        version, vidé : un fichier par montée, dans le dossier temporaire."""
        chemin = os.path.join(
            tempfile.gettempdir(),
            f"erplibre_module_guard_{database_name}_{version}.jsonl",
        )
        try:
            os.remove(chemin)
        except OSError:
            pass
        return chemin

    def forget_module_actions(self, step, lst_action):
        """Retire de `module_actions` les entrées de step dont l'action est
        dans lst_action."""
        lst = list(self.dct_progression.get("module_actions") or [])
        garde = [
            e
            for e in lst
            if not (e.get("step") == step and e.get("action") in lst_action)
        ]
        if len(garde) != len(lst):
            self.dct_progression["module_actions"] = garde
            self.write_config()

    def note_module_guard(self, version, chemin):
        """Inscrit dans `module_actions`, à l'étape « version.0 », chaque
        installation ou désinstallation que module_guard a écartée pendant
        la montée vers version, lue du journal chemin, puis retire le
        journal. Les entrées d'une tentative précédente de la même montée
        sont retirées d'abord : seule la dernière tentative compte. Rend
        la liste lue."""
        etape = f"{version}.0"
        self.forget_module_actions(etape, set(MODULE_GUARD_ACTION.values()))
        lst = read_module_guard_journal(chemin)
        for operation, module, source in lst:
            self.note_module_action(
                etape, MODULE_GUARD_ACTION[operation], module, source
            )
        if lst:
            print(
                f"ℹ {len(lst)}"
                f" {t('module change(s) asked by module data during the')}"
                f" {t('hop were skipped, the modules keep their state')} :"
                f" {', '.join(sorted({m for _o, m, _s in lst}))}"
            )
        try:
            os.remove(chemin)
        except OSError:
            pass
        return lst

    def source_manifests(self, lst_module, version):
        """{module: manifeste} du code de Odoo version, lu sur le disque."""
        lst_dir = addons_dirs_of_version(version)
        dct = {}
        for module in lst_module:
            for dossier in lst_dir:
                manifeste = read_manifest(os.path.join(dossier, module))
                if manifeste is not None:
                    dct[module] = manifeste
                    break
        return dct

    def code_ahead(self, database_name, start_version):
        """Les modules installés dont le code source devance la base.

        Rend code_ahead_of_database sur la base et le code de
        start_version, complété par les modules dont le code déclare un
        champ stocké sans colonne dans la base (schema_behind_code) :
        leur version de manifeste n'a pas bougé, mais tant que la mise à
        jour n'a pas ajouté la colonne, toute lecture du modèle échoue.
        None quand la base ne répond pas ou que le relevé de schéma
        échoue : l'étape n'est pas tenue pour faite, et une comparaison
        d'après la mise à jour ne prend pas un relevé manqué pour un
        module à jour.
        """
        lignes = self.psql_lines(
            database_name,
            "SELECT name, state, coalesce(latest_version, '')"
            " FROM ir_module_module WHERE state IN"
            " ('installed', 'to upgrade', 'to install')",
        )
        if lignes is None:
            return None
        lst_known = []
        dct_database = {}
        for ligne in lignes:
            nom, _sep, reste = ligne.partition("|")
            etat, _sep, version = reste.partition("|")
            lst_known.append(nom)
            if etat in ("installed", "to upgrade"):
                dct_database[nom] = version
        serie = f"{int(float(start_version))}.0"
        dct = code_ahead_of_database(
            dct_database,
            self.source_manifests(sorted(dct_database), start_version),
            serie,
            lst_known,
        )
        from script.odoo.migration import schema_behind_code as sbc

        releve = sbc.scan(database_name, serie)
        if releve["error"]:
            print(
                f"⚠️ {t('Cannot compare the stored fields with the columns of')}"
                f" '{database_name}' : {releve['error']}"
            )
            return None
        return merge_missing_columns(
            dct, sbc.by_module(releve["rows"]), dct_database
        )

    def module_states(self, database_name):
        """{module: état} de ir_module_module, ou None quand la base ne
        répond pas."""
        lignes = self.psql_lines(
            database_name, "SELECT name, state FROM ir_module_module"
        )
        if lignes is None:
            return None
        dct = {}
        for ligne in lignes:
            nom, _sep, etat = ligne.partition("|")
            dct[nom] = etat
        return dct

    def restore_pending(self, database_name, dct_before):
        """Remet à leur état d'avant les modules qu'une commande a laissés
        en attente (pending_to_restore). Rend {module: état remis}, vide
        quand rien n'est à remettre ou que la base ne répond pas."""
        if dct_before is None:
            return {}
        dct_after = self.module_states(database_name)
        if dct_after is None:
            return {}
        dct = pending_to_restore(dct_before, dct_after)
        par_etat = {}
        for module, etat in dct.items():
            if re.fullmatch(r"[A-Za-z0-9_]+", module) and re.fullmatch(
                r"[a-z ]+", etat
            ):
                par_etat.setdefault(etat, []).append(module)
        for etat, lst in sorted(par_etat.items()):
            liste = ", ".join(f"'{m}'" for m in lst)
            self.psql_lines(
                database_name,
                f"UPDATE ir_module_module SET state = '{etat}'"
                f" WHERE name IN ({liste}) AND state IN"
                " ('to upgrade', 'to install') RETURNING name",
            )
        return dct

    def settle_pending_modules(self, database_name, lst_module):
        """Ramène à un état stable ceux de lst_module laissés en attente.

        « module uninstall » ne cherche que l'état « installed » : un module
        resté « to upgrade » ou « to remove » passerait à travers, et un
        module « to install » n'est pas dans la base. Le premier redevient
        « installed », le second « uninstalled ». Rend les noms ramenés,
        vide quand la base ne répond pas.
        """
        noms = sorted(
            {m for m in lst_module if re.fullmatch(r"[A-Za-z0-9_]+", m or "")}
        )
        if not noms:
            return []
        liste = ", ".join(f"'{nom}'" for nom in noms)
        return (
            self.psql_lines(
                database_name,
                "UPDATE ir_module_module SET state = CASE state"
                " WHEN 'to install' THEN 'uninstalled' ELSE 'installed' END"
                f" WHERE name IN ({liste}) AND state IN"
                " ('to upgrade', 'to install', 'to remove') RETURNING name",
            )
            or []
        )

    def update_code_ahead(self, database_name, start_version):
        """Met à jour, à la version source, les modules dont le code
        devance la base.

        Le code d'un module peut être plus récent que la base : une
        version de manifeste plus haute que latest_version, une
        dépendance nouvelle que la base n'a pas, ou un champ stocké sans
        colonne à version égale. Odoo ne charge pas un tel module, ou
        échoue à chaque lecture du modèle — le site source rend 500 —, et
        le nettoyage verrait ses tables comme obsolètes. Un
        « -u » de ces seuls modules fait ce qu'Odoo fait à la mise à jour :
        button_upgrade installe les dépendances nouvelles, et les
        migrations du module à la version source tournent (un renommage de
        table, par exemple). Un module dont une dépendance n'a pas de code
        à la version source ne peut pas être mis à jour : il est signalé.

        « -u » passe aussi « to upgrade » les dépendants installés, et une
        commande qui échoue les y laisse : chaque commande rend ensuite aux
        modules qu'elle a laissés en attente leur état d'avant
        (restore_pending), pour que la suivante ne touche que les siens et
        qu'un module sans code ne reste pas en attente. Ceux-là, hors des
        modules en avance, sont signalés « not_loaded ».

        Chaque module traité entre dans `code_ahead_updated` et dans
        `module_actions`. Rend ce dict, ou None quand la base ne répond
        pas : l'étape sera refaite à la reprise.
        """
        version = f"{int(float(start_version))}.0"
        dct_ahead = self.code_ahead(database_name, start_version)
        if dct_ahead is None:
            print(
                f"⚠️ {t('Cannot compare the code with the database')}"
                f" '{database_name}'"
            )
            return None
        if not dct_ahead:
            return {}
        lst_dep = sorted(
            {d for v in dct_ahead.values() for d in v["missing_depends"]}
        )
        dct_code = module_code_versions(lst_dep, [start_version])
        sans_code = {d for d in lst_dep if not dct_code.get(d)}
        dct_result = {}
        lst_update = []
        print(
            f"⬆ {len(dct_ahead)}"
            f" {t('installed module(s) whose code is ahead of the database')}"
            f" — Odoo {version} :"
        )
        for module, info in sorted(dct_ahead.items()):
            bloque = sorted(set(info["missing_depends"]) & sans_code)
            # Le détail gardé reste en anglais, comme les autres motifs de
            # la progression : le rapport le montre tel quel, sa langue
            # vient du libellé de l'action.
            detail = f"{info['db_version'] or '?'} → {info['code_version']}"
            if info["missing_depends"]:
                detail += f", needs {', '.join(info['missing_depends'])}"
            if info.get("missing_columns"):
                colonnes = info["missing_columns"]
                detail += f", missing columns: {', '.join(colonnes[:5])}" + (
                    f" (+{len(colonnes) - 5})" if len(colonnes) > 5 else ""
                )
            print(f"   {module} : {detail}")
            entree = dict(info, detail=detail)
            if bloque:
                entree["status"] = "blocked"
                entree["detail"] = (
                    f"{detail}; dependency without code at Odoo {version}:"
                    f" {', '.join(bloque)}"
                )
            else:
                entree["status"] = "pending"
                lst_update.append(module)
            dct_result[module] = entree
        commande = (
            f"./run.sh {http_off_option(int(float(start_version)))}"
            f" --stop-after-init -d {database_name} -u"
        )
        dct_remis = {}

        def lancer(modules):
            self.purge_transient_records(database_name)
            avant = self.module_states(database_name)
            status, _cmd = self.todo_upgrade_execute(
                f"{commande} {modules}",
                single_source_odoo=True,
                wait_at_error=False,
            )
            for module, etat in self.restore_pending(
                database_name, avant
            ).items():
                dct_remis.setdefault(module, etat)
            return status

        if lst_update:
            # Le « -u » valide chaque parent rechargé avec ses vues
            # héritées actives : une vue que son module ne déclare plus le
            # ferait tomber à chaque essai.
            self.deactivate_orphan_views(
                database_name, start_version, modules=lst_update
            )
            status = lancer(",".join(lst_update))
            # Un seul module dont la vue ou la migration échoue fait tomber
            # le lot entier ; Odoo garde ce qui a été validé module par
            # module. Ceux qui restent en avance sont repris un par un : un
            # « -u » seul ne touche que le module et ses dépendants.
            if status:
                for module in sorted(
                    set(lst_update)
                    & set(self.code_ahead(database_name, start_version) or {})
                ):
                    print(f"⧖ {t('Retrying alone:')} {module}")
                    lancer(module)
        dct_after = self.code_ahead(database_name, start_version)
        for module, entree in dct_result.items():
            reste = (dct_after or {}).get(module)
            if entree["status"] == "pending" and dct_after is None:
                # Une relecture manquée ne prouve rien : le module n'est
                # pas compté à jour.
                entree["status"] = "failed"
                entree["detail"] = f"{entree['detail']}; could not check after the update"
            elif entree["status"] == "pending":
                if reste is None:
                    entree["status"] = "updated"
                elif reste["missing_depends"]:
                    # Une dépendance toujours absente : Odoo ne charge pas
                    # le module, et ses modèles sortent du registre.
                    entree["status"] = "not_loaded"
                    entree["detail"] = (
                        f"still not loaded, needs"
                        f" {', '.join(reste['missing_depends'])}"
                    )
                else:
                    # Il se charge, à l'ancienne version : sa mise à jour a
                    # échoué, la sortie de la commande dit pourquoi.
                    entree["status"] = "failed"
                    entree["detail"] = (
                        f"update failed, still {reste['db_version'] or '?'}"
                        f" → {reste['code_version']}"
                    )
            action = {
                "updated": "updated_at_source",
                "failed": "update_failed",
            }.get(entree["status"], "not_loaded")
            self.note_module_action(version, action, module, entree["detail"])
            if entree["status"] == "updated":
                print(f"✅ {module} : {t('updated at the source version')}")
            elif entree["status"] == "failed":
                print(
                    f"⚠️ {module} : {t('update failed at the source version')}"
                    f" — {entree['detail']}"
                )
            else:
                print(
                    f"❌ {module} : {t('installed module not loaded')} —"
                    f" {entree['detail']}"
                )
        for module, etat in sorted(dct_remis.items()):
            # Une dépendance nouvelle remise « uninstalled » n'est pas dans
            # la base : le module qui la réclame le dit déjà.
            if module in dct_result or etat != "installed":
                continue
            # Un dépendant, ou une dépendance nouvelle, que la commande a
            # laissé en attente : sans code ou sans chargement possible.
            entree = {
                "status": "not_loaded",
                "detail": f"left pending by the update, put back {etat}",
            }
            dct_result[module] = entree
            self.note_module_action(
                version, "not_loaded", module, entree["detail"]
            )
            print(
                f"❌ {module} : {t('installed module not loaded')} —"
                f" {entree['detail']}"
            )
        self.dct_progression["code_ahead_updated"] = dct_result
        self.write_config()
        return dct_result

    def module_applications(self, database_name, lst_module):
        """Parmi lst_module, les applications ; vide quand la base ne
        répond pas."""
        noms = sorted(
            {m for m in lst_module if re.fullmatch(r"[A-Za-z0-9_]+", m or "")}
        )
        if not noms:
            return set()
        liste = ", ".join(f"'{nom}'" for nom in noms)
        lignes = self.psql_lines(
            database_name,
            f"SELECT name FROM ir_module_module WHERE name IN ({liste})"
            " AND application",
        )
        return set(lignes or [])

    def targets_with_models(self, database_name, lst_module):
        """Parmi lst_module, ceux qui possèdent au moins un modèle dans la
        base ; None quand la base ne répond pas."""
        noms = sorted(
            {m for m in lst_module if re.fullmatch(r"[A-Za-z0-9_]+", m or "")}
        )
        if not noms:
            return set()
        liste = ", ".join(f"'{nom}'" for nom in noms)
        lignes = self.psql_lines(
            database_name,
            "SELECT DISTINCT module FROM ir_model_data"
            f" WHERE model = 'ir.model' AND module IN ({liste})",
        )
        return None if lignes is None else set(lignes)

    def merge_groups(self, last_database_name, database_name, merged):
        """classify_merges sur la base du palier, dépendants lus dans la
        base d'avant le palier et dans celle du palier ; None quand la base
        du palier ne répond pas."""
        lst_base = self.modules_of_database(database_name)
        if lst_base is None:
            return None
        set_installed = set(lst_base)
        lst_source = [
            m
            for m in sorted(set_installed)
            if merged.get(m)
            and merged[m] != m
            and merged[m] not in set_installed
        ]
        if not lst_source:
            return []
        dct_before = {
            m: self.installed_dependents(
                last_database_name, m, with_pending=True
            )
            for m in lst_source
        }
        dct_after = {
            m: self.installed_dependents(database_name, m, with_pending=True)
            for m in lst_source
        }
        return classify_merges(
            merged,
            set_installed,
            dct_before,
            dct_after,
            self.module_applications(database_name, lst_source),
        )

    def uninstall_no_code_before_hop(
        self, last_database_name, database_name, next_version, end_version
    ):
        """Retire de la base du palier les modules sans code à next_version.

        La liste vient de la base elle-même, nom porté par OpenUpgrade
        compris (renommage ou fusion) : un module ne se cherche pas sous un
        nom qu'il n'aura pas. Un module qu'apriori supprime est laissé à
        OpenUpgrade. Un module dont un dépendant a du code à next_version
        est gardé (split_removable). Le retrait se fait à la version
        source, où le code existe : Odoo désinstalle aussi les dépendants.
        Chaque module retiré est inscrit pour la cible et dans
        `module_actions`. Rend la liste retirée, ou None quand la base ne
        répond pas.
        """
        lst_base = self.modules_of_database(database_name)
        if lst_base is None:
            return None
        apriori = self.read_apriori(next_version) or {
            "renamed": {},
            "merged": {},
            "deleted": [],
        }
        dct_nom = {}
        for module in lst_base:
            if module in apriori["deleted"]:
                continue
            dct_nom[module] = (
                apriori["renamed"].get(module)
                or apriori["merged"].get(module)
                or module
            )
        if not dct_nom:
            return []
        self.switch_odoo(next_version)
        lst_missing, _dup = self.check_addons_exist(
            sorted(set(dct_nom.values()))
        )
        set_missing = set(lst_missing or [])
        lst_sans_code = sorted(
            m for m, nom in dct_nom.items() if nom in set_missing
        )
        if not lst_sans_code:
            return []
        dct_dependents = {
            module: self.installed_dependents(
                database_name, module, with_pending=True
            )
            for module in lst_sans_code
        }
        lst_retrait, dct_gardes = split_removable(
            lst_sans_code, dct_dependents
        )
        for module, survivants in dct_gardes.items():
            print(
                f"🛡 {module} : {t('kept, uninstalling it would remove')}"
                f" {', '.join(survivants or ['?'])}"
            )
        if not lst_retrait:
            return []
        print(
            f"🧹 {t('No code in Odoo')}{next_version},"
            f" {t('uninstalled before the hop')} : {', '.join(lst_retrait)}"
        )
        # Une réponse antérieure a pu garder ces modules, en attendant que
        # leur code soit migré : il ne l'a pas été, et OpenUpgrade ne
        # chargerait rien pour eux.
        lst_garde = (
            self.dct_progression.get("state_4_missing_kept") or {}
        ).get(str(next_version)) or []
        lst_contre = sorted(set(lst_retrait) & set(lst_garde))
        if lst_contre:
            print(
                f"⚠️ {t('Kept by an earlier answer, still without code:')}"
                f" {', '.join(lst_contre)}"
            )
        self.note_removed_without_code(
            database_name, lst_retrait, next_version, end_version
        )
        # « module uninstall » ne voit que l'état « installed ».
        self.settle_pending_modules(database_name, lst_retrait)
        self.switch_odoo(next_version - 1)
        self.uninstall_from_database(
            lst_retrait, database_name, next_version - 1
        )
        self.forget_modules(database_name, lst_retrait)
        self.switch_odoo(next_version)
        lst_reste = self.still_installed(database_name, lst_retrait) or []
        for module in lst_retrait:
            if module in lst_reste:
                continue
            self.note_module_action(
                f"{next_version}.0",
                "no_code_uninstalled",
                module,
                f"no code in Odoo {next_version}.0",
            )
        return [m for m in lst_retrait if m not in lst_reste]

    def handle_apriori_merges(
        self, last_database_name, database_name, next_version
    ):
        """Traite les fusions d'OpenUpgrade vers un module non installé.

        Voir classify_merges. Les orphelins sont désinstallés à la version
        source : sans eux, la fusion n'allume pas la cible. Une cible dont
        le groupe n'a que des auxiliaires est installée à la version
        source, pour que ses tables existent quand ses scripts de
        migration tournent. Un groupe qui a une tête est laissé à la
        fusion : la migration de la cible reprend les données de la tête,
        sauf quand une tête n'a pas de code à la version source — la cible
        y est alors installée, comme pour des auxiliaires. Un renommage
        n'est pas examiné : c'est le même module sous un autre nom, et ses
        tables viennent avec lui.

        Puis la garde : rend False, avec un message, quand une fusion
        copierait encore un état installé sur une cible sans aucun modèle
        dans la base, sans tête qui en ait, et dont des scripts de
        migration tourneraient à next_version (merge_target_scripts) ;
        True sinon. Une fusion vers une cible sans script passe comme un
        renommage, notée « merge_as_rename » dans module_actions. La
        version source n'est activée que pour désinstaller des orphelins
        ou installer une cible qui y a son code.
        """
        apriori = self.read_apriori(next_version)
        if not apriori or not apriori["merged"]:
            return True
        merged = apriori["merged"]
        lst_group = self.merge_groups(
            last_database_name, database_name, merged
        )
        if not lst_group:
            return True
        version_source = f"{next_version - 1}.0"
        lst_orphan = sorted(m for g in lst_group for m in g["orphans"])
        lst_head = sorted(m for g in lst_group for m in g["heads"])
        dct_code_head = (
            module_code_versions(lst_head, [next_version - 1])
            if lst_head
            else {}
        )
        lst_target = sorted(
            g["target"]
            for g in lst_group
            if (not g["heads"] and g["helpers"])
            or any(not dct_code_head.get(m) for m in g["heads"])
        )
        # Le code se lit sur le disque : la version source n'est activée que
        # s'il y a un module à désinstaller ou à installer.
        dct_code = (
            module_code_versions(lst_target, [next_version - 1])
            if lst_target
            else {}
        )
        lst_installable = [m for m in lst_target if dct_code.get(m)]
        if lst_orphan or lst_installable:
            self.switch_odoo(next_version - 1)
        if lst_orphan:
            print(
                f"🧹 {t('Merged by OpenUpgrade into a module that is not')}"
                f" {t('installed, nothing to carry')} :"
                f" {', '.join(lst_orphan)}"
            )
            self.uninstall_from_database(
                lst_orphan, database_name, next_version - 1
            )
            lst_reste = self.still_installed(database_name, lst_orphan) or []
            for groupe in lst_group:
                for module in groupe["orphans"]:
                    if module in lst_reste:
                        continue
                    self.note_module_action(
                        version_source,
                        "merge_orphan_uninstalled",
                        module,
                        f"merged into {groupe['target']}, not installed:"
                        " nothing to carry",
                    )
        if lst_target:
            if lst_installable:
                print(
                    f"⧖ {t('Installed at the source version, target of an')}"
                    f" {t('OpenUpgrade merge')} : {', '.join(lst_installable)}"
                )
                self.install_from_database(
                    lst_installable, database_name, next_version - 1
                )
            lst_ok = self.installed_among(database_name, lst_installable) or []
            for groupe in lst_group:
                if groupe["target"] in lst_ok:
                    self.note_module_action(
                        version_source,
                        "merge_target_installed",
                        groupe["target"],
                        f"{', '.join(groupe['heads'] + groupe['helpers'])}"
                        f" merged into it at Odoo {next_version}.0",
                    )
        if lst_orphan or lst_installable:
            self.switch_odoo(next_version)

        lst_group = self.merge_groups(
            last_database_name, database_name, merged
        )
        if not lst_group:
            return True
        avec_modeles = self.targets_with_models(
            database_name,
            [g["target"] for g in lst_group]
            + [m for g in lst_group for m in g["heads"]],
        )
        dct_scripts = merge_target_scripts(
            sorted({g["target"] for g in lst_group}), next_version
        )
        avec_scripts = {c for c, lst in dct_scripts.items() if lst != []}
        lst_sans_script = blocking_merges(lst_group, avec_modeles or set())
        lst_bloque = blocking_merges(
            lst_group, avec_modeles or set(), avec_scripts
        )
        for groupe in lst_sans_script:
            if groupe in lst_bloque:
                continue
            membres = groupe["heads"] + groupe["orphans"] + groupe["helpers"]
            print(
                f"ℹ️ {t('Merged by OpenUpgrade into a module without')}"
                f" {t('migration script at this version, a plain rename')} :"
                f" {', '.join(membres)} → {groupe['target']}"
            )
            self.note_module_action(
                f"{next_version}.0",
                "merge_as_rename",
                groupe["target"],
                f"{', '.join(membres)} merged into it at Odoo"
                f" {next_version}.0, no migration script: renamed",
            )
        if not lst_bloque:
            return True
        print(
            f"\n❌ {t('OpenUpgrade would merge an installed module into a')}"
            f" {t('module that has no model in the database: its migration')}"
            f" {t('scripts would run against tables that do not exist.')}"
        )
        for groupe in lst_bloque:
            print(
                "   "
                + ", ".join(
                    groupe["heads"] + groupe["orphans"] + groupe["helpers"]
                )
                + f" → {groupe['target']}"
            )
        print(
            f"   {t('Install the target at the source version, or uninstall')}"
            f" {t('the merged modules, then relaunch.')}"
            f" '{database_name}' {t('is left as it is.')}"
        )
        self.record_event(
            "test",
            "apriori_merge_guard",
            1,
            "; ".join(
                ",".join(g["heads"] + g["orphans"] + g["helpers"])
                + f"->{g['target']}"
                for g in lst_bloque
            ),
        )
        return False

    def prepare_hop_modules(
        self, last_database_name, database_name, next_version, end_version
    ):
        """Ce que la base du palier doit être juste avant OpenUpgrade.

        D'abord les modules sans code à next_version, retirés avec leurs
        dépendants ; puis les fusions d'apriori vers un module non
        installé ; puis les modules sans code une seconde fois. Un module
        sans code est gardé tant qu'un dépendant a du code sous son nom
        d'apriori : un module fusionné dans une cible non installée en a,
        et la fusion le désinstalle comme orphelin. Le second passage voit
        le graphe sans lui, et retire ce qu'il gardait. Rend False quand
        la garde refuse le palier.
        """
        self.uninstall_no_code_before_hop(
            last_database_name, database_name, next_version, end_version
        )
        if not self.handle_apriori_merges(
            last_database_name, database_name, next_version
        ):
            return False
        self.uninstall_no_code_before_hop(
            last_database_name, database_name, next_version, end_version
        )
        return True

    def repair_cow_render(self, database_name):
        """Les copies de site qui passent le palier et rendent 500 après.

        Deux ruptures qu'aucune autre étape ne voit : un ancrage que la
        vue héritière de la CIBLE réclame et que la copie n'a jamais eu,
        et un `t-call` vers un gabarit que la cible ne livre plus. Une
        page qui rend 500 depuis un palier intermédiaire n'est sinon
        signalée que par le test de fumée final.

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

    def graft_cow_blocks(self, database_name, version):
        """Les copies de site qui appellent une méthode que la cible a
        retirée, greffées du bloc équivalent de la vue module
        (graft_cow_blocks.py).

        Après repair_cow_render, pour la même raison : la vue module de
        la base porte l'arch de la cible une fois le palier passé. Seul le
        bloc fautif est remplacé, et seulement s'il est resté tel que le
        module l'avait livré ; le reste de la copie ne bouge pas. Une
        copie dont un bloc ne se greffe pas — retouché, ambigu, sans
        équivalent — est archivée entière, réversiblement, et le site
        rend la vue module.

        La question vaut oui par défaut : refuser laisse les pages en 500.
        `cow_block_grafts[base]` garde pour le rapport le relevé et son
        action — grafted (greffes et archivages écrits), failed,
        declined, ou rien quand rien n'est à faire ; chaque vue dit si
        elle est archivée. Rend le relevé, None quand rien n'est à faire,
        False quand le relevé a échoué.
        """
        from script.odoo.migration import graft_cow_blocks as gcb

        def noter(rapport, action):
            dct = dict(self.dct_progression.get("cow_block_grafts") or {})
            rec = gcb.public(rapport)
            rec["action"] = action
            dct[database_name] = rec
            self.dct_progression["cow_block_grafts"] = dct
            a_greffer = len(gcb.to_graft(rapport))
            self.lst_command_executed.append(
                f"# Blocks grafted into website copies on {database_name}:"
                f" {a_greffer} view(s) {action or 'checked'},"
                f" {len(gcb.to_archive(rapport))} view(s) to archive,"
                f" {len(gcb.remaining(rapport))} block(s) left by hand"
                + (f", check failed: {rec['error']}" if rec["error"] else "")
            )
            self.dct_progression["command_executed"] = (
                self.lst_command_executed
            )
            self.write_config()

        rapport = gcb.scan(database_name, version)
        if rapport.get("error"):
            print(
                f"⚠️ {t('Cannot check the website copies of')}"
                f" '{database_name}' : {rapport['error']}"
            )
            noter(rapport, "")
            return False
        print("\n".join(gcb.render(rapport)))
        a_greffer = gcb.to_graft(rapport) + gcb.to_archive(rapport)
        if not a_greffer:
            noter(rapport, "")
            return None
        reponse = (
            self.ask(
                f"💬 {len(a_greffer)} {t(MSG_COW_GRAFT_ASK)} : ",
                default="y",
            )
            .strip()
            .lower()
        )
        if reponse in ("n", "no", "non"):
            noter(rapport, "declined")
            return rapport
        dossier = os.path.join(
            PATH_MIGRATION_PRIVATE, database_name, "cow_graft"
        )
        if gcb.apply(database_name, rapport, dossier) is None:
            print(f"⚠️ {t('The correction failed.')}")
            noter(rapport, "failed")
            return rapport
        # RELIRE : une écriture qui n'a rien changé se voit ici, et une
        # relecture impossible ne vaut pas vérification.
        relu = gcb.scan(database_name, version)
        if relu.get("error"):
            print(
                f"⚠️ {t('Cannot check the website copies of')}"
                f" '{database_name}' : {relu['error']}"
            )
            noter(dict(rapport, error=relu["error"]), "failed")
            return rapport
        reste = gcb.to_graft(relu) + gcb.to_archive(relu)
        if reste:
            print(
                f"⚠️ {len(reste)}"
                f" {t('website copy(ies) still call a removed method')}"
            )
            noter(rapport, "failed")
            return rapport
        print(f"✅ {len(a_greffer)} {t('website copy(ies) grafted or archived')}")
        noter(rapport, "grafted")
        return rapport

    def drop_duplicate_index(self, database_name, next_version):
        """Les index qu'Odoo 17 a rebaptisés sans supprimer les anciens.

        `make_index_name` a changé de convention en 17 — `table_col_index`
        est devenu `table__col_index` — et rien ne retire le premier. Les
        deux restent, et PostgreSQL les entretient TOUS LES DEUX à chaque
        écriture. Deux chaînes 12 → 18 indépendantes en laissent le même
        nombre, à l'index près : c'est le chemin qui les produit, non un
        accident d'exécution.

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
        outil = os.path.join(PATH_MIGRATION_GLOBAL, "restore_config_defaults.py")
        if not os.path.isfile(outil):
            return
        self.todo_upgrade_execute(
            f"{PYTHON_BIN} ./{outil} -d {database_name} --apply",
            wait_at_error=False,
        )

    def diff_cow_views(self, database_name, label_before, label_after):
        """Print what the version bump did to the website COW views."""
        directory = os.path.join(PATH_MIGRATION_PRIVATE, database_name, "cow_snapshots")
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

        The previous parser was « f.readline().split() »: it kept only the FIRST
        line, so a multi-line list was silently truncated, and a comma-separated
        list collapsed into one bogus module name.

        Les conditions « if_installed=… » ne sont pas des modules : voir
        parse_module_list_entries, qui les rend.
        """
        return [
            (module_name, reason)
            for module_name, reason, _lst_requis in (
                TodoUpgrade.parse_module_list_entries(file_path)
            )
        ]

    @staticmethod
    def parse_module_list_entries(file_path):
        """Comme parse_module_list_file, condition comprise : [(module,
        raison, [requis])].

        Un jeton « if_installed=a|b » sur une ligne vaut pour chaque module
        de la ligne : elle ne s'applique que si la base porte a ou b.

            web_responsive  if_installed=muk_web_theme  # exclu par MuK en 18

        Sans jeton, [requis] est vide et la ligne s'applique toujours.
        """
        lst_entry = []
        with open(file_path, "r", encoding="utf-8") as f:
            for line in f:
                content, _, reason = line.partition("#")
                lst_requis = []
                lst_nom = []
                for jeton in content.replace(",", " ").split():
                    if jeton.startswith("if_installed="):
                        lst_requis.extend(
                            nom
                            for nom in jeton.split("=", 1)[1].split("|")
                            if nom
                        )
                    else:
                        lst_nom.append(jeton)
                for module_name in lst_nom:
                    lst_entry.append(
                        (module_name, reason.strip(), list(lst_requis))
                    )
        return lst_entry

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

    def uninstall_list_conditions(self, start_version, database_name):
        """{module: [requis]} des lignes conditionnelles du palier.

        Mêmes fichiers et même ordre que read_uninstall_module_list : la
        première occurrence d'un module gagne, liste privée d'abord.
        """
        file_name = (
            f"uninstall_module_list_odoo{start_version * 10}"
            f"_to_odoo{(start_version + 1) * 10}.txt"
        )
        dct = {}
        for file_path in (
            os.path.join(PATH_MIGRATION_PRIVATE, database_name, file_name),
            os.path.join(PATH_MIGRATION_GLOBAL, file_name),
        ):
            if not os.path.exists(file_path):
                continue
            for module_name, _r, lst_requis in self.parse_module_list_entries(
                file_path
            ):
                dct.setdefault(module_name, lst_requis)
        return dct

    def drop_unmet_conditions(
        self, lst_module, start_version, database_name, check_database
    ):
        """Retire de lst_module les lignes dont la condition manque.

        La condition se lit dans check_database, la base qu'on s'apprête à
        désinstaller. Chaque module retenu se dit, avec le module absent ;
        une base muette garde la liste entière.
        """
        dct_condition = {
            module: requis
            for module, requis in self.uninstall_list_conditions(
                start_version, database_name
            ).items()
            if module in lst_module and requis
        }
        if not dct_condition:
            return list(lst_module)
        dct_manque = unmet_conditions(
            dct_condition, self.modules_of_database(check_database)
        )
        for module, requis in dct_manque.items():
            print(
                f"⏭  {module} : {t('kept, the line applies only with')}"
                f" {' / '.join(requis)}"
            )
        return [m for m in lst_module if m not in dct_manque]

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

    def prompt_uninstall_missing(
        self, lst_present, lst_missing, lst_dependent=()
    ):
        """Demande quoi faire quand une partie de la liste n'a plus de code.

        Rend (présents à désinstaller, absents à retirer de la base). Entrée
        rend les deux listes entières : c'est le défaut que prend
        l'auto-exécution. lst_dependent nomme les modules installés qui
        dépendent d'un absent ; Odoo les désinstalle avec lui, et l'invite
        les montre avant qu'on choisisse.
        """
        print()
        print(
            f"⚠️  {len(lst_missing)} "
            f"{t('modules of the list have no code in the active Odoo:')}"
        )
        for name in lst_missing:
            print(f"      {name}")
        print(
            "    "
            + t("Odoo uninstalls them from the database without their code:")
        )
        print(f"    {t('Their views, menus, fields and records go.')}")
        print(
            "    "
            + t(
                "The tables of their own models stay, left to the database"
                " cleanup."
            )
        )
        if lst_dependent:
            print(
                "    "
                + t(
                    "Installed modules that depend on them, uninstalled"
                    " with them:"
                )
            )
            for name in lst_dependent:
                print(f"      {name}")
        print()
        if lst_present:
            print(f"    {len(lst_present)} {t('are present and can be uninstalled:')}")
            for name in lst_present:
                print(f"      {name}")
        else:
            print(f"    {t('No module of the list is present.')}")
        print()
        if lst_present:
            libelle = t(
                "Uninstall the present ones, remove the missing ones from"
                " the database"
            )
        else:
            libelle = t("Remove the missing ones from the database")
        print(f"    [1] {libelle} *")
        if lst_present:
            print(
                "    [2] "
                + t(
                    "Uninstall the present ones, keep the missing ones"
                    " installed"
                )
            )
        print(f"    [3] {t('Uninstall nothing, continue')}")
        # Seuls les choix affichés sont acceptés : une réponse non offerte
        # (« 2 » sans module présent, une faute de frappe) repose la
        # question au lieu de tomber sur [1], qui détruit des données.
        lst_offert = ["1", "2", "3"] if lst_present else ["1", "3"]
        while True:
            answer = self.ask(
                f"💬 {t('Your choice')} ({t('Enter = 1')}) : ", default="1"
            ).strip()
            if answer in ("", "1"):
                return list(lst_present), list(lst_missing)
            if answer in lst_offert:
                break
            print(f"⚠️  {t('Choice not offered:')} {answer}")
        if answer == "3":
            return [], []
        return list(lst_present), []

    def uninstall_list_for(
        self, next_version, database_name, extra=(), check_database=None
    ):
        """Ce qu'il faut retirer avant `next_version`, liste du palier comprise.

        DEUX endroits bâtissent le clone intermédiaire : l'étape
        « Uninstall module », et « Choose delete missing module » qui le
        jette et le refait depuis la version précédente. Le second ne
        rejouait que les modules choisis là, donc la liste du palier était
        perdue avec le clone : web_responsive revenait, et la 18 refusait
        de charger sur l'exclusion de muk_web_theme — après que la première
        désinstallation eut pourtant réussi. Une seule fonction, pour que
        les deux ne puissent plus diverger.

        `dict.fromkeys` dédoublonne au passage : la liste choisie porte
        parfois deux fois le même nom.

        check_database, la base qu'on va désinstaller, tranche les lignes
        « if_installed= » du fichier ; sans elle, elles s'appliquent toutes.
        """
        lst_file, lst_detail = self.read_uninstall_module_list(
            next_version - 1, database_name
        )
        if check_database and lst_file:
            lst_file = self.drop_unmet_conditions(
                lst_file, next_version - 1, database_name, check_database
            )
            lst_detail = [d for d in lst_detail if d[0] in lst_file]
        if lst_detail:
            print(f"✨ {t('Modules to uninstall before Odoo')}{next_version} :")
            self.print_uninstall_reason(lst_detail)
        return list(dict.fromkeys(list(extra) + lst_file))

    FORGET_SCRIPT = """
import json
rapport = {{"forgotten": []}}
try:
    modules = env["ir.module.module"].search(
        [("name", "in", {noms!r}), ("state", "=", "uninstalled")]
    )
    rapport["forgotten"] = sorted(modules.mapped("name"))
    modules.unlink()
    env.cr.commit()
except Exception as exc:
    rapport["error"] = "%s: %s" % (type(exc).__name__, exc)
print({debut!r})
print(json.dumps(rapport))
print({fin!r})
"""

    def forget_modules(self, database_name, lst_module):
        """Retire de la base la fiche des modules désinstallés de lst_module.

        La fiche d'un module désinstallé garde son drapeau auto_install :
        dans la version suivante, qui n'a pas son code, installer un module
        dont il dépend le remet d'office « to install », et il ne se charge
        jamais. Sans fiche, rien ne le ramène ; update_list la recrée si le
        code revient. Passe par l'ORM, qui retire aussi leurs xmlid. Rend
        les noms retirés, ou None quand le shell n'a pas répondu.
        """
        noms = sorted(
            {m for m in lst_module if re.fullmatch(r"[A-Za-z0-9_]+", m or "")}
        )
        if not noms:
            return []
        from script.odoo.migration import database_cleanup

        script = self.FORGET_SCRIPT.format(
            noms=noms,
            debut=database_cleanup.START,
            fin=database_cleanup.END,
        )
        try:
            rapport = database_cleanup.run_shell(
                database_name, "config.conf", script
            )
        except RuntimeError as exc:
            print(f"⚠️  {t('Could not forget the removed modules:')} {exc}")
            return None
        if rapport.get("error"):
            print(
                f"⚠️  {t('Could not forget the removed modules:')}"
                f" {rapport['error']}"
            )
            return None
        if rapport.get("forgotten"):
            print(
                f"🧹 {t('Forgotten, so nothing installs them again:')}"
                f" {', '.join(rapport['forgotten'])}"
            )
        return rapport.get("forgotten", [])

    def uninstall_from_database(
        self, lst_module_to_uninstall, database_name, actual_version
    ):
        if not lst_module_to_uninstall:
            return
        # « module uninstall » ne voit que l'état « installed » : un module
        # qu'OpenUpgrade a laissé « to upgrade » au palier précédent, faute
        # de pouvoir le charger, passerait à travers sans rien dire.
        self.settle_pending_modules(database_name, lst_module_to_uninstall)
        # Sort out what the active code still holds BEFORE calling the script:
        # it aborts on the first missing name and takes the rest down with it.
        lst_present, lst_missing = self.split_present_missing(
            lst_module_to_uninstall
        )
        lst_without_code = []
        lst_dependent = []
        if lst_missing:
            self.add_comment_progression(
                "uninstall - no code for: " + ", ".join(lst_missing)
            )
            lst_dependent = self.dependents_of(
                database_name, lst_missing, lst_module_to_uninstall
            )
            lst_module_to_uninstall, lst_without_code = (
                self.prompt_uninstall_missing(
                    lst_present, lst_missing, lst_dependent
                )
            )
            if not lst_without_code:
                lst_dependent = []
            if not lst_module_to_uninstall and not lst_without_code:
                print(f"⏭  {t('Nothing uninstalled.')}")
                return
        if lst_module_to_uninstall:
            uninstall_module = ",".join(lst_module_to_uninstall)
            self.todo_upgrade_execute(
                "./script/addons/uninstall_addons.sh"
                f" {database_name} {uninstall_module}",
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

        # Les absents passent après les présents, par leur propre commande :
        # celle de uninstall_addons.sh les refuserait tous.
        lst_left_without_code = []
        if lst_without_code:
            lst_left_without_code = self.uninstall_without_code(
                database_name, lst_without_code, lst_dependent
            )
        # Base illisible : on ne sait pas. Le dire, plutôt que de trancher.
        # Les deux vérifications sont indépendantes : celle qui n'a pas de
        # réponse ne fait pas oublier ce que l'autre a établi.
        if lst_left is None or lst_left_without_code is None:
            print(f"⚠️  {t('Could not verify the uninstall.')}")
        if lst_left_without_code is None:
            lst_left_without_code = []
        if lst_left is None:
            lst_left = []
        elif lst_left:
            self.add_comment_progression(
                "uninstall - still installed: " + ", ".join(lst_left)
            )
            print(f"❌ {t('The uninstall did not take:')} {', '.join(lst_left)}")
            print(f"   {t('Odoo exits 0 even when it removes nothing.')}")

        # Update list installed module — only what was REALLY uninstalled, so
        # a module left in place stays counted as installed. Les dépendants
        # d'un absent partent avec lui : ils sortent aussi du décompte.
        lst_done = lst_module_to_uninstall + lst_without_code + lst_dependent
        set_left = set(lst_left) | set(lst_left_without_code)
        self.dct_module_per_version[actual_version] = sorted(
            list(
                set(self.dct_module_per_version[actual_version])
                - (set(lst_done) - set_left)
            )
        )
        self.dct_progression["dct_module_per_version"] = self.dct_module_per_version
        self.write_config()

    def dependents_of(self, database_name, lst_module, lst_exclude=()):
        """Les modules installés qui dépendent de lst_module, hors liste.

        Union, triée, de installed_dependents pour chaque nom, moins
        lst_exclude : ce qui est déjà dans la liste à désinstaller n'est pas
        un dépendant à annoncer. Un nom pour lequel la base ne répond pas
        n'ajoute rien : la liste ne sert qu'à prévenir et à tenir le
        décompte, la vérification finale relit la base.
        """
        trouves = set()
        for module in lst_module:
            lst = self.installed_dependents(database_name, module)
            if lst:
                trouves.update(lst)
        return sorted(trouves - set(lst_module) - set(lst_exclude))

    def uninstall_without_code(
        self, database_name, lst_module, lst_dependent=()
    ):
        """Retire de la base des modules sans code dans la version active.

        Appelle « odoo_bin.sh module uninstall » sans passer par
        uninstall_addons.sh, dont check_addons_exist.py refuse tout nom sans
        code. La commande de chaque version marque les modules « to remove »
        avec leurs dépendants installés, puis recharge le registre avec
        update_module : l'étape de chargement qui traite « to remove »
        appelle module_uninstall sur les fiches, sans charger le code.
        _module_data_uninstall retire alors ce que leurs xmlid possèdent :
        vues, menus, actions, droits, champs et colonnes des modèles
        chargés, contraintes, tables many2many. Le crochet uninstall_hook
        est sauté, faute de module Python. Restent la table et les
        enregistrements de leurs propres modèles, absents du registre, que
        le nettoyage de la base purge ensuite.

        Odoo 13 à 16 cherchent le modèle de chaque xmlid hors de tout try,
        sans le garde que portent 12 (try) et 17+ (`model in self.env`) :
        un seul xmlid vers un modèle absent du registre lève KeyError et
        annule toute la désinstallation. Ces xmlid sont donc retirés avant,
        par drop_xmlids_of_unloaded_models, quelle que soit la version : le
        résultat est alors celui des autres versions.

        Un nom qui n'est pas un identifiant de module (un nom de dépôt à
        tirets, par exemple) ne peut porter aucun code : Odoo ne le charge
        ni ne le désinstalle jamais. Sa fiche est supprimée en SQL par
        delete_module_rows. Un nom qui porte un caractère hors de
        [A-Za-z0-9_.-] n'entre dans aucune commande et reste signalé.

        Rend les noms que la base porte encore (lst_module et lst_dependent),
        ou None quand elle ne répond pas.
        """
        noms = [m for m in lst_module if re.fullmatch(r"[A-Za-z0-9_]+", m)]
        invalides = [
            m
            for m in lst_module
            if m not in noms and re.fullmatch(r"[A-Za-z0-9_.\-]+", m)
        ]
        rejetes = [m for m in lst_module if m not in noms + invalides]
        if invalides:
            self.delete_module_rows(database_name, invalides)
        if noms:
            print(
                f"🧹 {t('Removing from the database, without their code:')}"
                f" {', '.join(noms)}"
            )
            self.drop_xmlids_of_unloaded_models(
                database_name, noms + list(lst_dependent)
            )
            self.todo_upgrade_execute(
                f"./odoo_bin.sh module uninstall -d {database_name}"
                f" {','.join(noms)}",
                single_source_odoo=True,
                wait_at_error=False,
            )
        lst_left = self.still_installed(
            database_name, noms + invalides + list(lst_dependent)
        )
        if lst_left is None:
            return None
        lst_left = rejetes + lst_left
        if lst_left:
            self.add_comment_progression(
                "uninstall - no code, not removed: " + ", ".join(lst_left)
            )
            print(
                f"❌ {t('Without their code, Odoo did not remove:')}"
                f" {', '.join(lst_left)}"
            )
        return lst_left

    def delete_module_rows(self, database_name, lst_module):
        """Supprime la fiche ir_module_module de lst_module, en SQL.

        Pour les noms qui ne sont pas des identifiants de module : aucun
        code ne les porte, Odoo ne sait donc ni les charger ni les
        désinstaller, et la fiche restée « installed » rend les états de
        modules incohérents à chaque chargement. Partent avec elle ses
        lignes ir_module_module_dependency et ses xmlid de modèle
        ir.module.module. La requête est une seule instruction, donc une
        seule transaction : tout part, ou rien.

        Seuls les noms de [A-Za-z0-9_.-] entrent dans la requête. Rend les
        noms supprimés, ou None quand la base ne répond pas.
        """
        noms = sorted(
            {
                m
                for m in lst_module
                if re.fullmatch(r"[A-Za-z0-9_.\-]+", m or "")
            }
        )
        if not noms:
            return []
        print(
            f"🧹 {t('Not a module name, deleted from the database:')}"
            f" {', '.join(noms)}"
        )
        liste = ", ".join(f"'{nom}'" for nom in noms)
        status, _cmd, output = self.todo_upgrade_execute(
            f"psql -X -w -v ON_ERROR_STOP=1 -d {database_name} -tAc"
            ' "WITH cible AS (SELECT id FROM ir_module_module'
            f" WHERE name IN ({liste})), dep AS (DELETE FROM"
            " ir_module_module_dependency WHERE module_id IN"
            " (SELECT id FROM cible)), xid AS (DELETE FROM ir_model_data"
            " WHERE model = 'ir.module.module' AND res_id IN"
            " (SELECT id FROM cible)), fiche AS (DELETE FROM"
            " ir_module_module WHERE id IN (SELECT id FROM cible)"
            ' RETURNING name) SELECT name FROM fiche ORDER BY name;"',
            get_output=True,
            wait_at_error=False,
            quiet=True,
        )
        if status:
            return None
        supprimes = [line.strip() for line in (output or []) if line.strip()]
        if supprimes:
            self.add_comment_progression(
                "uninstall - invalid module name, row deleted: "
                + ", ".join(supprimes)
            )
        return supprimes

    def drop_xmlids_of_unloaded_models(self, database_name, lst_module):
        """Retire les xmlid de lst_module qui visent un modèle hors registre.

        Un modèle est hors registre quand seuls des modules de lst_module
        le déclarent (xmlid sur sa fiche ir.model) : sans leur code, aucun
        module chargé ne le définit. Un modèle aussi déclaré par un module
        installé hors de la liste, ou créé à la main (state « manual »),
        reste dans le registre et garde ses xmlid. Les xmlid de la fiche
        ir.model elle-même restent : leur retrait passe par _drop_table,
        qui tolère un modèle absent du registre. Les enregistrements et la
        table restent, pour le nettoyage de la base.

        Rend le nombre de xmlid retirés, ou None quand la base ne répond
        pas ; la désinstallation est tentée dans les deux cas.
        """
        noms = sorted(
            {m for m in lst_module if re.fullmatch(r"[A-Za-z0-9_]+", m or "")}
        )
        if not noms:
            return 0
        liste = ", ".join(f"'{nom}'" for nom in noms)
        status, _cmd, output = self.todo_upgrade_execute(
            f"psql -X -w -v ON_ERROR_STOP=1 -d {database_name} -tAc"
            ' "WITH hors_registre AS (SELECT m.model FROM ir_model m'
            " JOIN ir_model_data d ON d.model = 'ir.model'"
            f" AND d.res_id = m.id WHERE d.module IN ({liste})"
            " AND m.state <> 'manual' AND NOT EXISTS (SELECT 1"
            " FROM ir_model_data d2 JOIN ir_module_module mm"
            " ON mm.name = d2.module WHERE d2.model = 'ir.model'"
            f" AND d2.res_id = m.id AND d2.module NOT IN ({liste})"
            " AND mm.state = 'installed')), retire AS (DELETE FROM"
            f" ir_model_data WHERE module IN ({liste}) AND model IN"
            " (SELECT model FROM hors_registre) RETURNING 1)"
            ' SELECT count(*) FROM retire;"',
            get_output=True,
            wait_at_error=False,
            quiet=True,
        )
        if status:
            print(f"⚠️  {t('Could not drop the xmlids of unloaded models.')}")
            return None
        lignes = [line.strip() for line in (output or []) if line.strip()]
        nombre = int(lignes[-1]) if lignes and lignes[-1].isdigit() else 0
        if nombre:
            print(
                f"🧹 {t('External ids of models without code dropped:')}"
                f" {nombre}"
            )
        return nombre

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
                set(self.dct_module_per_version[actual_version] + lst_module_to_install)
            )
        )
        self.dct_progression["dct_module_per_version"] = self.dct_module_per_version
        self.write_config()

    def has_website_views(self, database_name):
        """Vrai quand ir_ui_view porte `website_id` : sans le module
        website, une base n'a aucune copie de site, et les réparations
        COW du menu d'erreur n'ont rien à proposer."""
        if not database_name:
            return False
        return bool(
            self.psql_lines(
                database_name,
                "SELECT 1 FROM information_schema.columns"
                " WHERE table_name = 'ir_ui_view'"
                " AND column_name = 'website_id'",
            )
        )

    def psql_lines(self, database_name, sql):
        """Les lignes non vides de `psql -tA -c sql`, ou None en échec.

        Sans shell : la requête passe en argument, guillemets compris. psql
        suit PGHOST et PGPORT, posés par use_migration_cluster.
        """
        try:
            sortie = subprocess.run(
                ["psql", "-X", "-w", "-d", database_name, "-tAc", sql],
                capture_output=True,
                text=True,
                timeout=600,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if sortie.returncode:
            return None
        return [ligne for ligne in sortie.stdout.splitlines() if ligne]

    def module_settings_path(self, module):
        """Où vit la configuration sauvée de module, pour cette migration."""
        database_name = (
            self.dct_progression.get("config_database_name") or "unknown"
        )
        return os.path.join(
            PATH_MIGRATION_PRIVATE,
            database_name,
            "module_settings",
            f"{module}.json",
        )

    def save_module_settings(self, database_name, module):
        """Sauve ce que module a posé sur les modèles qui lui survivent.

        Deux parts : les valeurs non nulles des champs stockés que module
        ajoute à un modèle qu'un autre module déclare aussi (un champ de
        website ou de res.company ; Odoo pose un xmlid ir.model par module
        qui étend le modèle, d'où « seul module » pour exclure ses propres
        modèles), et les paramètres système qu'il possède ou qui
        portent son préfixe « <module>. ». Les champs relationnels multiples
        et binaires n'en sont pas, ni les modèles transitoires. Les tables
        de ses propres modèles restent en base jusqu'au nettoyage et ne
        sont pas copiées. Rend le chemin du JSON écrit, ou None quand la
        base ne répond pas ou que module n'a rien posé.
        """
        if not re.fullmatch(r"[A-Za-z0-9_]+", module or ""):
            return None
        lst_champ = self.psql_lines(
            database_name,
            "SELECT DISTINCT f.model, f.name FROM ir_model_fields f"
            " JOIN ir_model_data d ON d.model = 'ir.model.fields'"
            f" AND d.res_id = f.id AND d.module = '{module}'"
            " JOIN information_schema.columns c"
            " ON c.table_schema = current_schema()"
            " AND c.table_name = replace(f.model, '.', '_')"
            " AND c.column_name = f.name"
            " WHERE f.ttype NOT IN ('one2many', 'many2many', 'binary')"
            " AND f.name NOT IN ('id', 'create_uid', 'create_date',"
            " 'write_uid', 'write_date')"
            " AND NOT EXISTS (SELECT 1 FROM ir_model m WHERE"
            " m.model = f.model AND m.transient)"
            " AND f.model NOT IN (SELECT m.model FROM ir_model m"
            " JOIN ir_model_data dm ON dm.model = 'ir.model'"
            " AND dm.res_id = m.id GROUP BY m.model"
            f" HAVING bool_and(dm.module = '{module}'))"
            " ORDER BY 1, 2",
        )
        if lst_champ is None:
            return None
        lst_select = []
        for ligne in lst_champ:
            modele, _, champ = ligne.partition("|")
            if not re.fullmatch(r"[a-z0-9_.]+", modele) or not re.fullmatch(
                r"[a-z0-9_]+", champ
            ):
                continue
            table = modele.replace(".", "_")
            lst_select.append(
                f"SELECT json_build_object('model', '{modele}', 'field',"
                f" '{champ}', 'values', (SELECT json_object_agg(id,"
                f' "{champ}") FROM "{table}" WHERE "{champ}" IS NOT NULL))'
            )
        lst_select.append(
            "SELECT json_build_object('config', (SELECT"
            " json_object_agg(key, value) FROM ir_config_parameter WHERE"
            f" key LIKE '{module}.%' OR id IN (SELECT res_id FROM"
            " ir_model_data WHERE model = 'ir.config_parameter'"
            f" AND module = '{module}')))"
        )
        lst_ligne = self.psql_lines(
            database_name, " UNION ALL ".join(lst_select)
        )
        if lst_ligne is None:
            return None
        donnees = {"module": module, "database": database_name, "fields": []}
        for ligne in lst_ligne:
            try:
                bloc = json.loads(ligne)
            except ValueError:
                continue
            if "config" in bloc:
                donnees["config"] = bloc["config"] or {}
            elif bloc.get("values"):
                donnees["fields"].append(bloc)
        if not donnees["fields"] and not donnees.get("config"):
            return None
        chemin = self.module_settings_path(module)
        try:
            os.makedirs(os.path.dirname(chemin), exist_ok=True)
            with open(chemin, "w", encoding="utf-8") as handle:
                json.dump(donnees, handle, indent=2, ensure_ascii=False)
        except OSError:
            return None
        return chemin

    RESTORE_SETTINGS_SCRIPT = """# -*- coding: utf-8 -*-
from __future__ import print_function
import json
donnees = json.loads({donnees!r})
rapport = {{"written": 0, "skipped": []}}
for bloc in donnees.get("fields") or []:
    modele, champ = bloc["model"], bloc["field"]
    if modele not in env or champ not in env[modele]._fields:
        rapport["skipped"].append("%s.%s" % (modele, champ))
        continue
    for res_id, valeur in sorted((bloc.get("values") or {{}}).items()):
        enr = env[modele].browse(int(res_id)).exists()
        if not enr:
            continue
        try:
            with env.cr.savepoint():
                if isinstance(valeur, dict):
                    for lang, texte in sorted(
                        valeur.items(), key=lambda kv: kv[0] != "en_US"
                    ):
                        enr.with_context(lang=lang).write({{champ: texte}})
                else:
                    enr.write({{champ: valeur}})
            rapport["written"] += 1
        except Exception as exc:
            rapport["skipped"].append(
                "%s.%s,%s: %s" % (modele, champ, res_id, exc)
            )
for cle, valeur in sorted((donnees.get("config") or {{}}).items()):
    env["ir.config_parameter"].sudo().set_param(cle, valeur)
    rapport["written"] += 1
env.cr.commit()
print({debut!r})
print(json.dumps(rapport))
print({fin!r})
"""

    def restore_module_settings(self, database_name, chemin):
        """Réécrit dans database_name la configuration sauvée dans chemin.

        Par l'ORM de la version active : un champ traduit retrouve chaque
        langue, un paramètre système passe par set_param. Un champ que la
        cible ne déclare plus, ou une valeur qu'elle refuse, est sauté et
        compté, sans annuler le reste. Rend {"written": n, "skipped": [...]},
        ou None quand le shell ne répond pas.
        """
        try:
            with open(chemin, encoding="utf-8") as handle:
                donnees = handle.read()
        except OSError:
            return None
        from script.odoo.migration import database_cleanup

        script = self.RESTORE_SETTINGS_SCRIPT.format(
            donnees=donnees,
            debut=database_cleanup.START,
            fin=database_cleanup.END,
        )
        try:
            rapport = database_cleanup.run_shell(
                database_name, "config.conf", script
            )
        except RuntimeError as exc:
            print(f"⚠️  {t('Could not restore the module settings:')} {exc}")
            return None
        return rapport

    def print_back_at_target(self, lst_module, start_version, end_version):
        """Annonce les modules sans code à un palier mais revenus à la cible.

        Une prévision lue sur le disque (back_at_target) : ces modules
        seront retirés au palier qui n'a pas leur code, puis réinstallés à
        la cible. Rend {module: [versions sans code]}.
        """
        dct = back_at_target(lst_module, start_version, end_version)
        if dct:
            print(
                f"↩  {t('Without code at an intermediate version, back at')}"
                f" Odoo{int(float(end_version))}"
                f" ({t('removed there, reinstalled at the target')}) :"
            )
            for module, trous in sorted(dct.items()):
                print(f"      {module} : {', '.join(str(v) for v in trous)}")
        return dct

    def note_removed_without_code(
        self, database_name, lst_module, removed_at, end_version
    ):
        """Inscrit les modules retirés faute de code, pour la cible.

        Chaque module de lst_module, et chaque module installé qui en
        dépend et part avec lui, entre dans
        dct_progression["modules_reinstalled"] : « pending » s'il a du code
        à end_version (sa configuration est alors sauvée depuis
        database_name, qui le porte encore), « no_code_at_target » sinon.
        Un module sans code à la cible qui a un remplaçant
        (MODULE_REPLACEMENT) y fait entrer le remplaçant, quand la base porte
        ce qu'il exige, et module_renamed le note. Un module déjà inscrit
        garde sa première entrée : c'est le palier où il est parti.
        Rend la liste des modules qui seront réinstallés.
        """
        if not lst_module:
            return []
        dct = dict(self.dct_progression.get("modules_reinstalled") or {})
        dct_renomme = dict(self.dct_progression.get("module_renamed") or {})
        version = f"{int(float(removed_at))}.0"
        cible = int(float(end_version))
        lst_dependant = self.dependents_of(database_name, lst_module)
        lst_remplacant = [
            MODULE_REPLACEMENT[m][0]
            for m in lst_module
            if m in MODULE_REPLACEMENT
        ]
        dct_code = module_code_versions(
            list(lst_module) + lst_dependant + lst_remplacant, [cible]
        )
        lst_base = None
        lst_retour = []

        def inscrire(module, raison, a_du_code):
            if module in dct:
                return
            entree = {
                "removed_at": version,
                "reason": raison,
                "reinstalled_at": None,
                "status": (
                    REINSTALL_PENDING if a_du_code else "no_code_at_target"
                ),
                "detail": "",
            }
            if a_du_code:
                chemin = self.save_module_settings(database_name, module)
                if chemin:
                    entree["settings_file"] = chemin
                lst_retour.append(module)
            dct[module] = entree

        for module in lst_module:
            a_du_code = cible in dct_code.get(module, [])
            inscrire(module, f"no code in Odoo {version}", a_du_code)
            if a_du_code or module not in MODULE_REPLACEMENT:
                continue
            remplacant, lst_requis = MODULE_REPLACEMENT[module]
            if cible not in dct_code.get(remplacant, []):
                continue
            if lst_base is None:
                lst_base = self.modules_of_database(database_name) or []
            if not all(requis in lst_base for requis in lst_requis):
                continue
            dct_renomme[module] = remplacant
            inscrire(
                remplacant,
                f"replaces {module}, without code from Odoo {version}",
                True,
            )
        for module in lst_dependant:
            inscrire(
                module,
                "depends on "
                + ", ".join(sorted(lst_module))
                + f", removed with it in Odoo {version}",
                cible in dct_code.get(module, []),
            )

        self.dct_progression["modules_reinstalled"] = dct
        self.dct_progression["module_renamed"] = dct_renomme
        self.write_config()
        for module in lst_retour:
            print(
                f"↩  {module} : {t('removed without its code, reinstalled at')}"
                f" Odoo{cible} — {dct[module]['reason']}"
            )
        return lst_retour

    def installed_among(self, database_name, lst_module):
        """Parmi lst_module, ceux que la base porte « installed ».

        Rend None quand la base ne répond pas.
        """
        noms = sorted(
            {m for m in lst_module if re.fullmatch(r"[A-Za-z0-9_]+", m or "")}
        )
        if not noms:
            return []
        liste = ", ".join(f"'{nom}'" for nom in noms)
        return self.psql_lines(
            database_name,
            f"SELECT name FROM ir_module_module WHERE name IN ({liste})"
            " AND state = 'installed' ORDER BY name",
        )

    def reinstall_modules_at_target(self, database_name, end_version):
        """Réinstalle à la cible les modules retirés faute de code en route.

        Lit dct_progression["modules_reinstalled"] et tranche chaque entrée
        qui n'est pas « no_code_at_target » : le code de la version active
        (check_addons_exist) confirme ou non la prévision ; un module déjà
        installé est « ok » ; un module dont le manifeste exclut un module
        installé n'est pas installé — Odoo refuserait — et le détail nomme
        lequel. Les autres s'installent ensemble ; un échec de groupe se
        rejoue un par un, pour que le fautif n'emporte pas les autres. La
        configuration sauvée se réécrit ensuite. Entrée vaut oui ; « n »
        n'installe rien et le note. Chaque entrée finit « ok », « failed »
        ou « no_code_at_target », avec reinstalled_at et detail.
        """
        dct = dict(self.dct_progression.get("modules_reinstalled") or {})
        version = f"{int(float(end_version))}.0"
        lst_candidat = sorted(
            m for m, e in dct.items() if e.get("status") != "no_code_at_target"
        )
        if not lst_candidat:
            return []

        def trancher(module, status, detail, reinstalled=False):
            entree = dict(dct[module])
            entree["status"] = status
            entree["detail"] = detail
            entree["reinstalled_at"] = version if reinstalled else None
            dct[module] = entree

        lst_manquant, _dup, lst_existe, _err = self.check_addons_exist(
            lst_candidat, get_all_info=True
        )
        for module in lst_manquant or []:
            if module in dct:
                trancher(
                    module, "no_code_at_target", f"no code in Odoo {version}"
                )
        dct_chemin = {nom: chemin for nom, chemin in (lst_existe or [])}
        lst_candidat = [m for m in lst_candidat if m in dct_chemin]

        lst_installe = self.modules_of_database(database_name)
        if lst_installe is None:
            lst_installe = []
        lst_a_installer = []
        for module in lst_candidat:
            if module in lst_installe:
                trancher(module, "ok", "already installed", reinstalled=True)
                continue
            lst_exclu = [
                m
                for m in manifest_excludes(dct_chemin[module])
                if m in lst_installe
            ]
            if lst_exclu:
                trancher(
                    module,
                    "failed",
                    "excluded by installed " + ", ".join(lst_exclu),
                )
                print(
                    f"⏭  {module} : {t('not reinstalled, it excludes')}"
                    f" {', '.join(lst_exclu)}"
                )
                continue
            lst_a_installer.append(module)

        if lst_a_installer:
            print(
                f"↩  {t('Modules removed without their code on the way,')}"
                f" {t('with code in')} Odoo{int(float(end_version))} :"
            )
            for module in lst_a_installer:
                print(
                    f"      {module} — {dct[module].get('removed_at')}"
                    f" : {dct[module].get('reason')}"
                )
            reponse = (
                self.ask(
                    f"💬 {t('Reinstall them now?')} (Y/n) : ", default="y"
                )
                .strip()
                .lower()
            )
            if reponse not in ("", "y", "o", "yes", "oui"):
                for module in lst_a_installer:
                    trancher(module, "failed", "declined at the prompt")
                lst_a_installer = []

        if lst_a_installer:
            self.todo_upgrade_execute(
                "./script/addons/install_addons.sh"
                f" {database_name} {','.join(lst_a_installer)}",
                single_source_odoo=True,
                wait_at_error=False,
            )
            lst_ok = self.installed_among(database_name, lst_a_installer) or []
            lst_reste = [m for m in lst_a_installer if m not in lst_ok]
            if lst_reste and len(lst_a_installer) > 1:
                for module in lst_reste:
                    self.todo_upgrade_execute(
                        "./script/addons/install_addons.sh"
                        f" {database_name} {module}",
                        single_source_odoo=True,
                        wait_at_error=False,
                    )
                lst_ok = (
                    self.installed_among(database_name, lst_a_installer) or []
                )
            for module in lst_a_installer:
                if module not in lst_ok:
                    trancher(module, "failed", "install did not complete")
                    print(f"❌ {module} : {t('reinstall failed')}")
                    continue
                detail = "reinstalled"
                chemin = dct[module].get("settings_file")
                if chemin and os.path.isfile(chemin):
                    rapport = self.restore_module_settings(
                        database_name, chemin
                    )
                    if rapport is None or rapport.get("error"):
                        detail += ", settings not restored"
                    else:
                        detail += (
                            f", settings restored: {rapport.get('written', 0)}"
                        )
                        if rapport.get("skipped"):
                            detail += f", skipped: {len(rapport['skipped'])}"
                trancher(module, "ok", detail, reinstalled=True)
                print(f"✅ {module} : {t('reinstalled')} ({detail})")

        self.dct_progression["modules_reinstalled"] = dct
        self.write_config()
        return [m for m, e in dct.items() if e.get("status") == "ok"]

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

    def arm_outbound_guard(self):
        """Arme le verrou des envois pour tous les processus de la migration.

        Exporte GUARD_ENV, place script/odoo/outbound_guard en tête de
        PYTHONPATH et nomme le journal : chaque processus Python lancé
        ensuite — Odoo par run.sh, odoo_bin.sh, un shell, OpenUpgrade, les
        serveurs des tests et du rapport — importe sitecustomize, qui
        bloque l'envoi de courriel, la relève, les sauvegardes d'auto_backup
        et les tâches planifiées (erplibre_outbound_guard.py). Vaut pour
        toute migration, neutralisée ou de production : la neutralisation
        n'empêche pas un envoi forcé pendant la montée. Rend le chemin du
        journal.
        """
        from script.odoo.outbound_guard import erplibre_outbound_guard as og

        dossier = os.path.abspath(
            os.path.join("script", "odoo", "outbound_guard")
        )
        chemins = [
            c for c in os.environ.get("PYTHONPATH", "").split(os.pathsep) if c
        ]
        if dossier not in chemins:
            os.environ["PYTHONPATH"] = os.pathsep.join([dossier] + chemins)
        journal = os.path.abspath(OUTBOUND_JOURNAL)
        os.makedirs(os.path.dirname(journal), exist_ok=True)
        os.environ[og.GUARD_ENV] = "1"
        os.environ[og.JOURNAL_ENV] = journal
        print(
            f"🔒 {t('Outbound mail, mail fetching, backups and scheduled actions are blocked in every Odoo process of this migration.')}"
        )
        # Le réseau, en plus : ce qu'un module enverrait sans passer par
        # les méthodes d'Odoo. Sans espaces de noms, ou avec un PostgreSQL
        # joint en TCP, la coupure n'est pas armée, et cela se dit.
        pret, raison = netns.available()
        if pret:
            os.environ[netns.NETNS_ENV] = "1"
            og.journal("netns_armed")
            print(
                f"🔒 {t('Every Odoo process of this migration runs without outbound network.')}"
            )
        else:
            os.environ.pop(netns.NETNS_ENV, None)
            og.journal("netns_unavailable", reason=raison)
            print(
                f"⚠️ {t('Outbound network NOT cut for this migration:')} {raison}"
            )
        return journal

    def use_migration_cluster(self):
        """Branche la migration sur le cluster PostgreSQL 16, si demandé.

        Le choix se fixe au début d'une migration, d'après la préférence
        migration_postgresql, et se garde dans config_pg_cluster : une
        reprise se rebranche sur le même cluster. Une sauvegarde produite
        par un PostgreSQL plus récent que 16 ne s'y restaure pas ; la
        migration reste alors sur le serveur du système, et le dit.

        Exporte PGHOST et PGPORT, que suivent Odoo, psql et pg_dump tant
        que config.conf laisse db_host et db_port à False. Rend False quand
        la migration doit s'arrêter : binaires absents, cluster qui ne
        démarre pas.
        """
        dct = self.dct_progression.get("config_pg_cluster")
        if dct is None:
            dct = {}
            if todo_prefs.get("migration_postgresql", "system") == "16":
                origine = migration_cluster.version_du_dump(self.file_path)
                if origine is None or origine > migration_cluster.VERSION:
                    print(
                        f"⚠️ {t('This backup comes from PostgreSQL')}"
                        f" {origine or '?'} :"
                        f" {t('it does not restore into PostgreSQL 16;')}"
                        f" {t('the migration stays on the system server.')}"
                    )
                else:
                    dct = {
                        "root": migration_cluster.RACINE,
                        "port": migration_cluster.PORT,
                    }
            self.dct_progression["config_pg_cluster"] = dct
            self.write_config()
        if not dct:
            return True
        bindir = migration_cluster.trouver_bindir()
        if not bindir:
            print(f"❌ {t('PostgreSQL 16 server binaries not found.')}")
            print(
                f"   {t('Install them with')}"
                " ./script/install/install_postgresql_migration.sh"
            )
            return False
        if migration_cluster.demarrer(bindir, dct["root"], dct["port"]):
            print(
                f"❌ {t('The migration PostgreSQL cluster does not start.')}"
                f" {migration_cluster.chemins(dct['root'])[2]}"
            )
            return False
        os.environ.update(
            migration_cluster.environnement(dct["root"], dct["port"])
        )
        print(
            f"✅ {t('Migration on the PostgreSQL 16 cluster')}"
            f" ({os.environ['PGHOST']}, {t('port')} {os.environ['PGPORT']})"
        )
        return True

    def ask_database_name(self, default, start_version, end_version):
        """Le nom de la base de travail, ou None après trois refus.

        Deux contrôles. Sur le serveur du système, quand la migration
        tourne sur son cluster, un nom déjà pris est refusé : le filestore
        est commun par nom de base. Sur le serveur de la migration, les
        bases qu'elle écraserait (names_written_by_migration) sont listées,
        puis Entrée les écrase — le défaut, que prend l'auto-exécution — ou
        un autre nom est proposé et contrôlé à son tour.
        """
        # Un nom donné d'avance vaut la première réponse, et l'écrasement
        # des bases existantes, le défaut, sans le demander. Refusé (nom pris
        # sur le serveur du système), on retombe sur l'invite.
        reponse = self.preset_value("database") or ""
        impose = bool(reponse)
        refus = 0
        while True:
            nom = reponse or (
                self.ask(
                    f"💬 {t('Which database name do you want to work with?')}"
                    f" {t('Default')} ({default}) : "
                ).strip()
                or default
            )
            reponse = ""
            lst_pris = self.names_on_system_server(nom)
            if lst_pris:
                print(
                    f"⚠️ {t('The system server already holds')}"
                    f" {', '.join(lst_pris)} :"
                    f" {t('both servers share the filestore by database name,')}"
                    f" {t('and restoring here would delete its files.')}"
                    f" {t('Choose another name.')}"
                )
                impose = False
                refus += 1
                if refus >= 3:
                    return None
                continue
            lst_ecrase = self.existing_databases(
                names_written_by_migration(nom, start_version, end_version)
            )
            if not lst_ecrase:
                return nom
            print(
                f"⚠️ {t('These databases already exist and the migration will drop and recreate them')} :"
            )
            for base in lst_ecrase:
                print(f"   - {base}")
            if impose:
                return nom
            reponse = self.ask(
                f"💬 {t('Enter = overwrite them, or type another database name')} : "
            ).strip()
            if not reponse:
                return nom

    @staticmethod
    def existing_databases(lst_nom):
        """Ceux de lst_nom qui existent sur le serveur de la migration.

        Le serveur est celui de l'environnement (PGHOST, PGPORT), donc le
        cluster de migration quand il est branché. Rend [] quand le serveur
        ne répond pas : l'avertissement manque alors, la migration non.
        Garde l'ordre de lst_nom.
        """
        lst_nom = [
            nom for nom in lst_nom if re.fullmatch(r"[A-Za-z0-9_-]+", nom)
        ]
        if not lst_nom:
            return []
        liste = ",".join(f"'{nom}'" for nom in lst_nom)
        try:
            done = subprocess.run(
                [
                    "psql",
                    "-X",
                    "-w",
                    "-d",
                    "postgres",
                    "-tAc",
                    f"SELECT datname FROM pg_database WHERE datname IN ({liste})",
                ],
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            return []
        if done.returncode:
            return []
        lst_existe = set(done.stdout.split())
        return [nom for nom in lst_nom if nom in lst_existe]

    def names_on_system_server(self, database_name):
        """Les bases du serveur du système nommées database_name ou
        database_name_…, quand la migration tourne sur son cluster.

        Odoo range le filestore par nom de base sous un data_dir commun aux
        deux serveurs : restaurer ou supprimer une base du cluster efface les
        fichiers de sa jumelle du système. Rend [] hors cluster, pour un nom
        qui n'est pas un identifiant, ou quand le serveur ne répond pas.
        """
        if not self.dct_progression.get("config_pg_cluster"):
            return []
        if not re.fullmatch(r"[A-Za-z0-9_-]+", database_name or ""):
            return []
        motif = database_name.replace("_", "\\_")
        environ = {
            cle: valeur
            for cle, valeur in os.environ.items()
            if cle not in ("PGHOST", "PGPORT")
        }
        try:
            done = subprocess.run(
                [
                    "psql",
                    "-X",
                    "-w",
                    "-d",
                    "postgres",
                    "-tAc",
                    "SELECT datname FROM pg_database WHERE datname ="
                    f" '{database_name}' OR datname LIKE '{motif}\\_%'"
                    " ORDER BY datname",
                ],
                env=environ,
                capture_output=True,
                text=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            return []
        if done.returncode:
            return []
        return [ligne for ligne in done.stdout.split() if ligne]

    def switch_odoo_for_bump(self, lst_switch_odoo, index, next_version):
        """Rend actif Odoo next_version pour la montée de rang index.

        La bascule se refait même quand lst_switch_odoo la note faite : une
        reprise rejoue la recherche des modules de l'étape 0, qui rebascule
        sur la version de la sauvegarde, et OpenUpgrade tournerait alors
        dans l'Odoo de départ. switch_odoo ne fait rien quand la version
        active est déjà la bonne.
        """
        self.switch_odoo(next_version)
        if lst_switch_odoo[index]:
            print(f"✅ -> {t('Switch already done for Odoo')}{next_version}")
            return
        lst_switch_odoo[index] = True
        self.dct_progression["state_4_switch_odoo_lst"] = lst_switch_odoo
        self.write_config()
        print(f"✅ -> {t('Switch done with update for Odoo')}{next_version}")

    def switch_odoo(self, odoo_version):
        int_odoo_version = int(float(odoo_version))

        # Expect odoo_version like 12.0
        lst_version, lst_version_installed, odoo_installed_version = get_odoo_version()
        if odoo_installed_version != f"odoo{int_odoo_version}.0":
            print(
                f"⧖ -> Was '{odoo_installed_version}', Switch to odoo{int_odoo_version}.0"
            )
            self.todo_upgrade_execute(f"make switch_odoo_{int_odoo_version}")
            self.todo_upgrade_execute("make config_gen_all")

    def install_OCA_odoo_module_migrator(self):
        if not os.path.exists(PATH_VENV_MODULE_MIGRATOR):
            self.todo_upgrade_execute(
                f"cd {PATH_OCA_ODOO_MODULE_MIGRATOR} && python3 -m venv {VENV_NAME_MODULE_MIGRATOR} && source {VENV_NAME_MODULE_MIGRATOR}/bin/activate && pip3 install -r requirements.txt"
            )

    def install_OCA_openupgrade(self, next_version):
        # TODO install odoorpc==0.7.0
        # openupgradelib
        # openupgrade_path = f"odoo{next_version}.0/OCA_OpenUpgrade"
        # venv_oca_path = f"{openupgrade_path}/.venv"
        # if os.path.exists(venv_oca_path):
        #     return
        lst_version, lst_version_installed, odoo_installed_version = get_odoo_version()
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

    def reparer_not_null_postgresql_18(self, database_name, sortie):
        """Répare la base `database_name` quand `sortie`, celle d'une
        commande en échec, porte la signature du NOT NULL de
        discuss_channel que PostgreSQL 18 enregistre comme contrainte
        nommée (voir FIX_PG18_DISCUSS_CHANNEL) et que la base porte bien
        cette contrainte. Rend True quand le correctif l'a retirée : la
        commande peut être relancée."""
        if not any(
            signature in ligne
            for ligne in sortie or ()
            for signature in SIGNATURES_PG18_DISCUSS_CHANNEL
        ):
            return False
        # Le correctif est idempotent et passe même sans rien changer :
        # relancer n'a de sens que si la contrainte est là.
        _status, _cmd, presente = self.todo_upgrade_execute(
            f'psql -X -w -At -d {database_name} -c "SELECT count(*)'
            f" FROM pg_constraint WHERE conname = '{CONTRAINTE_PG18}'\"",
            get_output=True,
            quiet=True,
            wait_at_error=False,
        )
        if "1" not in [ligne.strip() for ligne in presente or ()]:
            return False
        print(
            f"🔧 {t('PostgreSQL 18 NOT NULL constraint on discuss_channel: removing it, then retrying.')}"
        )
        status, _cmd = self.todo_upgrade_execute(
            f"psql -v ON_ERROR_STOP=1 -d {database_name}"
            f" -f ./{FIX_PG18_DISCUSS_CHANNEL}",
            wait_at_error=False,
        )
        return not status

    def verifier_postgresql(self, cible):
        """Vérifie le serveur que la migration va utiliser (pg_state) :
        rend False et dit pourquoi quand un saut vers Odoo `cible`
        échouerait sans que la base y soit pour rien. Appelée à chaque
        début et à chaque reprise, puisqu'une mise à jour du paquet peut
        tomber entre deux. Le serveur du système se redémarre par sudo :
        la commande est donnée, pas lancée."""
        # La connexion d'Odoo, celle de config.conf, et non celle
        # qu'auraient les valeurs par défaut de libpq.
        defauts = pg_state.verifier(
            pg_connexion.environnement(),
            version_dump=pg_state.version_du_dump(self.file_path),
            cible=cible,
        )
        etiquettes = {
            pg_state.DECALAGE: (t("running version"), t("installed version")),
            pg_state.DUMP_PLUS_RECENT: (
                t("backup version"),
                t("server version"),
            ),
            pg_state.TROP_ANCIEN_ODOO_20: (t("server version"),),
        }
        for gravite, cle, valeurs in defauts:
            marque = "❌" if gravite == pg_state.ARRET else "⚠️"
            detail = ", ".join(
                f"{nom} {valeur}"
                for nom, valeur in zip(etiquettes.get(cle, ()), valeurs)
            )
            print(f"{marque} {t(cle)}" + (f" ({detail})" if detail else ""))
            if cle == pg_state.DECALAGE:
                print(f"   $ {pg_state.COMMANDE_REDEMARRER}")
        if any(gravite == pg_state.ARRET for gravite, _, _ in defauts):
            print(f"ℹ {t('Rerun the migration once fixed: it resumes here.')}")
            return False
        return True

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
        on_error=None,
    ):
        """Lance `cmd` et, quand elle échoue, propose de la refaire.

        `on_error`, s'il est donné, reçoit les lignes de sortie d'un échec
        avant toute invite : il dit ce qu'il a reconnu et rend True quand
        il a réparé, et la commande est alors relancée d'office, dans la
        limite de MAX_ERROR_RETRY. La sortie est donc lue dès qu'il y a un
        `on_error`, même sans `get_output`. Quand la sortie est lue et
        montre un serveur
        PostgreSQL qui ne charge pas ses bibliothèques, le message nomme le
        remède avant l'invite : redémarrer le serveur, pas toucher la
        base."""
        if output_is_json and not get_output:
            get_output = True
        output = None
        if get_output or on_error:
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
        if (
            (status is None or status)
            and output is not None
            and pg_state.bibliotheque_en_cause(output)
        ):
            print(
                f"🛑 {t('PostgreSQL cannot load one of its libraries: the running server is older than its package. Restart it, then redo the command.')}"
            )
            print(f"   $ {pg_state.COMMANDE_REDEMARRER}")
        if (
            (status is None or status)
            and on_error
            and output is not None
            and attempt < self.MAX_ERROR_RETRY
            and on_error(output)
        ):
            self.record_event("command", cmd, status if status else 1)
            return self.todo_upgrade_execute(
                cmd,
                single_source_odoo=single_source_odoo,
                new_env=new_env,
                quiet=quiet,
                get_output=get_output,
                output_is_json=output_is_json,
                wait_at_error=wait_at_error,
                attempt=attempt + 1,
                on_error=on_error,
            )
        # None means « the command never reported a status » -> treat it as a
        # failure, never as a success (defence in depth: exec_command_live now
        # always sets one, but a silent None must not skip this prompt).
        if (status is None or status) and wait_at_error:
            # AVANT l'invite : si l'on répond ctrl+c, l'échec doit tout de
            # même figurer dans l'état — c'est précisément celui qu'on
            # cherchera en revenant.
            self.record_event("command", cmd, status if status else 1)
            database_name = self.database_from_command(cmd)
            # « 3 » par défaut, car le motif d'échec le plus fréquent ici est
            # une copie COW en retard : la réparer est presque toujours ce
            # qu'on allait faire. Sans base nommée, les options 2 à 4
            # n'existent pas et le défaut redevient « continuer ».
            defaut = "3" if self.has_website_views(database_name) else ""
            repare = False
            wait_status, repare = self._prompt_on_error(database_name, defaut, repare)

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
                        on_error=on_error,
                    )

        if get_output:
            if output_is_json:
                str_output = json.loads("".join(output))
                return status, cmd_executed, str_output
            return status, cmd_executed, output
        return status, cmd_executed

    def update_all_addons(self, database, single_source_odoo=False):
        """Mettre à jour tous les modules de `database` ; rendre (statut, cmd).

        Le statut est celui de `todo_upgrade_execute`, après ses relances.
        Un échec qui survit à l'invite d'erreur — « continuer », la réponse
        par défaut d'une migration sans surveillance — laisse la base avec
        des modules non mis à jour, et la migration poursuit. Il est donc
        annoncé par une ligne « ❌ », que le détecteur de problèmes relève
        dans le journal, et retenu comme événement d'échec, que le rapport
        HTML liste.
        """
        status, cmd_executed = self.todo_upgrade_execute(
            f"./script/addons/update_addons_all.sh {database}",
            single_source_odoo=single_source_odoo,
        )
        if status is None or status:
            code = status if status else 1
            print(
                f"❌ -> {t('The update of all modules failed on')}"
                f" {database} ({t('status')} {code}):"
                f" {t('the migration goes on with modules not updated.')}"
            )
            self.record_event(
                "command",
                f"update_addons_all.sh {database}",
                code,
                "not applied: the migration goes on with modules not updated",
            )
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
        branch_target = branch_source.replace(str(next_version - 1), str(next_version))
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
                remote, _branche = self.ask_git_remote(
                    source_addons_path, with_branch=False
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
        branch_to_clone = branch_target if has_existing_target_branch else branch_source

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
        dct_remote, dct_project, default_remote = git_tool.get_manifest_xml_info(
            filename=LOCAL_MANIFEST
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
                # Split 'origin/main' into 'origin' and 'main'
                # remote, remote_branch = remote_info.split("/", 1)
                try:
                    remote, remote_branch = remote_info.split("/", 1)
                except ValueError as e:
                    # # TODO this means no remote, take default one? or last one?
                    # # TODO supporter la migration 17 vers 18
                    # print("👹 BUG, you need to push ")
                    # TODO search remote and associate branch
                    remote, remote_branch = self.ask_git_remote(
                        parts[1], with_branch=True
                    )
                return parts[1], remote, remote_branch
        return None, None, None

    def ask_git_remote(self, depot, with_branch):
        """(distant, branche) d'un dépôt dont la branche ne suit rien.

        La question passe par `ask` : la TUI du lot voit l'attente, le
        journal des réponses la garde, et le mode auto y répond. Aucun
        défaut n'a de sens pour un nom de distant : la réponse vide que
        donne le compte à rebours, comme une réponse malformée, lève une
        erreur qui nomme le dépôt. L'étape échoue visiblement au lieu
        d'attendre une frappe ou de casser plus loin sur un `split`.

        Sans `with_branch`, seul le distant est demandé ; la branche
        rendue est alors vide.
        """
        etiquette = (
            t("Remote/branch name") if with_branch else t("Remote name")
        )
        valeur = (
            self.ask(
                f"👹 {t('The current branch tracks no remote; push it first.')}"
                f" {depot} — {etiquette} : ",
                default="",
            )
            or ""
        ).strip()
        if with_branch:
            remote, _sep, branche = valeur.partition("/")
        else:
            remote, branche = valeur.rstrip("/"), ""
        if (
            not remote
            or (with_branch and not branche)
            or (not with_branch and "/" in remote)
        ):
            raise RuntimeError(f"{t('No remote given for')} {depot}")
        return remote, branche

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
        atterrissent donc sous « sans-nom », hors de la migration à laquelle
        ils appartiennent et invisibles depuis son écran d'état.

        En AJOUT si le fichier existe déjà : une reprise peut avoir écrit
        des deux côtés, et écraser perdrait le premier passage.
        """
        if getattr(self, "_unnamed_adopted", False):
            return
        self._unnamed_adopted = True
        source = os.path.join(PATH_MIGRATION_PRIVATE, UNNAMED_MIGRATION, STEP_LOG_DIR)
        if not os.path.isdir(source) or os.path.abspath(source) == os.path.abspath(
            chemin
        ):
            return
        for nom in sorted(os.listdir(source)):
            depart = os.path.join(source, nom)
            arrivee = os.path.join(chemin, nom)
            if not os.path.isfile(depart):
                continue
            try:
                with open(depart, "r", encoding="utf-8", errors="replace") as f:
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
        un tube y ferait renoncer les pleins écrans, la leçon a été payée.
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
        # tout ce qu'on y avait mis disparaissait alors de l'écran d'état,
        # au moment précis où l'on cherchait à comprendre pourquoi il avait
        # fallu recommencer.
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
        Ne poser l'étape courante que dans l'autre laissait donc chaque
        verdict d'outil estampillé d'une étape périmée — et le résumé des
        tests semblait global alors qu'il aurait dû suivre les paliers.

        C'est le MÊME marqueur que `journal_by_step` découpe : une seule
        notion d'étape, posée à un seul endroit.
        """
        comment_to_add = f"# {comment}"
        self.lst_command_executed.append(comment_to_add)
        self.dct_progression["command_executed"] = self.lst_command_executed
        self.current_step = comment
        self.open_step_log(comment)
        self.write_config()
        # Un repère d'étape dans le journal de session : le détecteur de
        # problèmes (migration_problems.py) y rattache chaque erreur à son
        # étape. Seuls les en-têtes numérotés en sont : ce chemin porte
        # aussi des notes (« uninstall - … »).
        if re.match(r"\d+(\.\d+)*(\.[A-Z])? - ", comment):
            print(f"🔹 {comment}", flush=True)
