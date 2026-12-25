#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Run the OCA « Database cleanup » purges, in order, until nothing moves.

Why a tool rather than the eight screens
----------------------------------------
A migration leaves obsolete models, columns, tables, data and menus behind.
The `database_cleanup` module offers one wizard per kind, and they are not
independent: purging a model frees the columns that referenced it, purging a
table frees the data rows pointing at it. One pass is never enough — the
order matters, and so does going round again.

Errors are expected, and are not a reason to stop
-------------------------------------------------
Some entries cannot be purged: a foreign key still holds, a record is
protected, a module refuses. Purging the whole list at once loses everything
to the first failure, so each entry is purged INSIDE ITS OWN SAVEPOINT: a
refusal rolls back that entry alone and the rest of the pass continues. What
one pass could not repair, the next may — once its neighbours are gone.

The loop stops when a full pass repairs nothing new. Whatever remains is
reported as a warning, not as a failure: a database can carry leftovers that
nothing can remove, and refusing to move on would help no one.

What a module of the database owns is never purged
--------------------------------------------------
A model, table, column or data entry owned by a module in state installed,
to upgrade or to install stays, whether the registry loaded that module or
not. A module whose code needs a dependency the database lacks is not
loaded: the wizards then see its models and tables as obsolete, and purging
them destroys data that its own migration still expects. Such entries are
listed as kept, with their module. Such a module is not uninstalled either,
even when its code is missing: uninstalling a module without code belongs to
the migration tool, which records it. A table is matched to its model by
name, by many2many relation, or, for a model with its own table name, by its
columns all being fields of that model.

Exit codes: 0 nothing left, 1 leftovers remain, 2 the tool failed.
"""

import argparse
import json
import os
import subprocess
import sys
import threading
import time

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
)

from script import lib_processus  # noqa: E402

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


# L'ordre demandé, et il compte : purger un modèle libère les colonnes qui le
# référençaient, purger une table libère les données qui la visaient. Les
# index viennent après les purges — inutile d'indexer ce qu'on va retirer.
#
# `property` n'existe plus en 18.0 : Odoo y a remplacé ir.property par une
# colonne jsonb. On le garde dans la liste et on le saute quand il manque,
# plutôt que d'échouer sur une version où il n'a plus lieu d'être.
ORDER = [
    ("models", "cleanup.purge.wizard.model"),
    ("modules", "cleanup.purge.wizard.module"),
    ("columns", "cleanup.purge.wizard.column"),
    ("tables", "cleanup.purge.wizard.table"),
    ("data", "cleanup.purge.wizard.data"),
    ("menus", "cleanup.purge.wizard.menu"),
    ("indexes", "cleanup.create_indexes.wizard"),
    ("properties", "cleanup.purge.wizard.property"),
]

LABEL = {
    "models": "obsolete models",
    "modules": "obsolete modules",
    "columns": "obsolete columns",
    "tables": "obsolete tables",
    "data": "obsolete data entries",
    "menus": "obsolete menu entries",
    "indexes": "missing indexes",
    "properties": "obsolete properties",
}

# Lignes purgées par appel à purge() : chaque appel sur des modules recharge
# le registre une fois, et un paquet validé reste acquis si la suite est
# interrompue. Les lignes de modules désinstallés, qui s'effacent sans
# rechargement, vont par paquets plus gros.
CHUNK = 50
QUIET_CHUNK = 500
BATCH_LABEL = "purged by batch"
QUIET_LABEL = "removed without reloading the registry"

STEP = "ERPLIBRE_CLEANUP_STEP"
START = "ERPLIBRE_CLEANUP_START"
END = "ERPLIBRE_CLEANUP_END"
# Odoo 9 et 10 exécutent l'entrée standard du shell comme un FICHIER
# Python 2 (« exec sys.stdin ») : sans cette déclaration en tête, un seul
# caractère non ASCII y est une erreur de syntaxe.
CODING = "# -*- coding: utf-8 -*-\n"

SHELL_SCRIPT = """# -*- coding: utf-8 -*-
# Exécuté par le shell de la version active, Odoo 8 compris : la syntaxe
# reste celle de Python 2.7 — ni f-string, ni print(..., flush=).
from __future__ import print_function

import json
import sys

# openerp d'abord : en Odoo 8 et 9, le répertoire de lancement porte aussi
# un script odoo.py, qu'« import odoo » prendrait pour le paquet. UserError
# date d'Odoo 9 ; Odoo 8 lève openerp.exceptions.Warning.
try:
    from openerp.exceptions import UserError
except Exception:
    try:
        from openerp.exceptions import Warning as UserError
    except Exception:
        try:
            from odoo.exceptions import UserError
        except Exception:
            class UserError(Exception):
                pass

ORDER = %(order)r
MAX_ROUND = %(max_round)d
DRY_RUN = %(dry_run)s

CHUNK = %(chunk)d
QUIET_CHUNK = %(quiet_chunk)d
t_batch = "%(batch_label)s"
t_quiet = "%(quiet_label)s"
report = {"rounds": [], "missing": [], "failed": []}


def texte(exc, limite):
    try:
        return str(exc)[:limite]
    except Exception:
        return repr(exc)[:limite]


def note(label, name, exc):
    report["failed"].append([label, name, texte(exc, 200)])


# Ce qu'un module de la base possède ne part jamais, chargé ou non. Un
# module « installed » que le registre ne charge pas — son code exige une
# dépendance absente de la base — n'a plus ses modèles dans le registre :
# l'assistant voit alors ses modèles, ses tables, ses colonnes et ses
# xmlid comme obsolètes, et les purger détruit des données que le palier
# suivant, ou sa propre migration, attend encore. Les modules eux-mêmes
# en sont : la purge OCA des modules désinstalle tout module installé dont
# le code manque, et ses tables partaient alors à la passe suivante, sans
# plus aucun propriétaire. Désinstaller un module sans code est l'affaire
# de l'outil de migration, qui le consigne.
KEPT_STATES = "('installed', 'to upgrade', 'to install')"
KEPT_KINDS = ("models", "modules", "columns", "tables", "data")
# Colonnes que l'ORM ajoute à toute table : elles ne disent pas à quel
# modèle une table appartient.
MAGIC_COLUMNS = set(["id", "create_uid", "create_date", "write_uid",
                     "write_date"])
report["kept"] = []


def lignes(sql):
    env.cr.execute(sql)
    return env.cr.fetchall() or []


def colonne_existe(table, colonne):
    return bool(lignes(
        "SELECT 1 FROM information_schema.columns WHERE table_name = '%%s'"
        " AND column_name = '%%s'" %% (table, colonne)))


def ownership():
    # {modèles, tables, colonnes, modules} que possède un module de la
    # base, lus en SQL : ce qui n'est pas chargé n'existe pas pour l'ORM.
    # Rend None quand la lecture échoue ; on ne purge alors rien de ce que
    # cette lecture devait protéger.
    try:
        modules = set(r[0] for r in lignes(
            "SELECT name FROM ir_module_module WHERE state IN "
            + KEPT_STATES))
        models = {}
        for model, module in lignes(
                "SELECT m.model, d.module FROM ir_model m"
                " JOIN ir_model_data d ON d.model = 'ir.model'"
                " AND d.res_id = m.id"
                " JOIN ir_module_module mm ON mm.name = d.module"
                " WHERE mm.state IN " + KEPT_STATES):
            models.setdefault(model, module)
        tables = {}
        for model, module in models.items():
            tables.setdefault(model.replace(".", "_"), module)
        relation = (", f.relation_table"
                    if colonne_existe("ir_model_fields", "relation_table")
                    else ", NULL")
        columns = {}
        fields = {}
        for model, name, module, rel in lignes(
                "SELECT f.model, f.name, d.module" + relation
                + " FROM ir_model_fields f"
                " JOIN ir_model_data d ON d.model = 'ir.model.fields'"
                " AND d.res_id = f.id"
                " JOIN ir_module_module mm ON mm.name = d.module"
                " WHERE mm.state IN " + KEPT_STATES):
            columns.setdefault((model, name), module)
            if model in models:
                fields.setdefault(model, set()).add(name)
            if rel:
                tables.setdefault(rel, module)
        for name, module in lignes(
                "SELECT r.name, mm.name FROM ir_model_relation r"
                " JOIN ir_module_module mm ON mm.id = r.module"
                " WHERE mm.state IN " + KEPT_STATES):
            tables.setdefault(name, module)
        # Un modèle qui déclare son propre _table n'a pas la table que son
        # nom laisse deviner : on garde ses champs pour reconnaître sa
        # table à ses colonnes.
        existing = set(r[0] for r in lignes(
            "SELECT table_name FROM information_schema.tables"
            " WHERE table_schema = 'public'"))
        unresolved = dict(
            (model, (models[model], names))
            for model, names in fields.items()
            if model.replace(".", "_") not in existing)
        return {"modules": modules, "models": models, "tables": tables,
                "columns": columns, "unresolved": unresolved}
    except Exception:
        recover()
        return None


def owner(label, line, name, owned):
    # Le module de la base qui possède l'entrée, ou None.
    try:
        if label == "models":
            return owned["models"].get(name)
        if label == "modules":
            return name if name in owned["modules"] else None
        if label == "tables":
            return owned["tables"].get(name) or table_owner(
                name, owned["unresolved"])
        if label == "columns":
            model = getattr(getattr(line, "model_id", None), "model", None)
            return owned["columns"].get((model, name))
        if label == "data":
            module = getattr(getattr(line, "data_id", None), "module", None)
            return module if module in owned["modules"] else None
    except Exception:
        return None
    return None


def table_owner(table, unresolved):
    # Le module d'un modèle protégé dont la table n'est pas celle que son
    # nom laisse deviner, reconnue à ses colonnes : toutes sont des champs
    # de ce modèle. Rend None sinon.
    if not unresolved:
        return None
    cols = set(r[0] for r in lignes(
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_schema = 'public' AND table_name = '%%s'"
        %% table)) - MAGIC_COLUMNS
    if not cols:
        return None
    for model in sorted(unresolved):
        module, names = unresolved[model]
        if cols <= names:
            return module
    return None


def loaded_modules():
    try:
        return set(getattr(env.registry, "_init_modules", None) or ())
    except Exception:
        return set()


def keep(label, name, module, loaded):
    entry = [label, name, module, module in loaded]
    if entry not in report["kept"]:
        report["kept"].append(entry)


def step(label, name, index=0, total=0):
    # Dire ce qu'on fait PENDANT qu'on le fait. Sans cela l'outil se taisait
    # jusqu'au rapport final : mesuré, dix-sept minutes de silence complet
    # sur une base de 5984 modules, impossible à distinguer d'un blocage.
    detail = " %%d/%%d" %% (index, total) if total else ""
    print("%(step)s %%s%%s %%s" %% (label, detail, name))
    sys.stdout.flush()


def recover():
    # Rendre la transaction utilisable, quoi qu'il vienne de se passer.
    #
    # PAS de point de reprise ici, et c'est mesure : purge_modules.find()
    # purge lui-meme (purge_modules.py:91), et purge_columns appelle
    # cr.commit() (purge_columns.py:57). Or un COMMIT DETRUIT tous les
    # points de reprise : le notre disparaissait sous nos pieds, d'ou
    # « savepoint ... does not exist », puis tout ce qui suivait mourait
    # sur une transaction avortee. Un rollback franc remet les compteurs
    # a zero ; ce qu'on perd est borne, puisqu'on valide apres chaque
    # entree reussie.
    try:
        env.cr.rollback()
    except Exception:
        pass


# Ce que chaque catégorie a dit purger à la passe précédente. Un purge()
# qui rend la main sans rien faire — un module laissé « to remove », dont
# la désinstallation n'aboutit pas — ramène la même entrée à la passe
# suivante : la recompter faisait tourner les dix passes à vide et
# annoncer « rien ne reste ».
previous = {}


def names_from(query, names):
    env.cr.execute(query, (tuple(names),))
    return {row[0] for row in env.cr.fetchall()}


def quiet_module_names(names):
    # Les noms de modules dont la ligne peut partir sans désinstallation :
    # état « uninstalled » ou « uninstallable », aucun module d'un autre état
    # qui en dépende directement (la même borne que downstream_dependencies()
    # d'OCA, qui ne traverse pas les modules désinstallés), et aucune ligne
    # ir_model_data à son nom, que seule la désinstallation sait défaire.
    if not names or "ir.module.module" not in env:
        return set()
    quiet = names_from(
        "SELECT name FROM ir_module_module WHERE name IN %%s"
        " AND state IN ('uninstalled', 'uninstallable')",
        names,
    )
    if quiet:
        quiet -= names_from(
            "SELECT d.name FROM ir_module_module_dependency d"
            " JOIN ir_module_module m ON m.id = d.module_id"
            " WHERE d.name IN %%s"
            " AND m.state NOT IN ('uninstalled', 'uninstallable')",
            quiet,
        )
    if quiet:
        quiet -= names_from(
            "SELECT DISTINCT module FROM ir_model_data WHERE module IN %%s",
            quiet,
        )
    return quiet


def drop_quiet_modules(label, wizard_lines, lst_quiet, total):
    # Effacer ces lignes par paquets, chacun validé. Rend (nombre retiré,
    # lignes à rendre à purge()) : un paquet refusé est annulé seul.
    done = 0
    lst_back = []
    for start in range(0, len(lst_quiet), QUIET_CHUNK):
        chunk = lst_quiet[start:start + QUIET_CHUNK]
        step(label, t_quiet, done, total)
        try:
            env["ir.module.module"].search(
                [("name", "in", [name for _line, name in chunk])]
            ).unlink()
            wizard_lines.browse([line.id for line, _name in chunk]).write(
                {"purged": True}
            )
            env.cr.commit()
            done += len(chunk)
        except Exception:
            recover()
            lst_back.extend(chunk)
    if lst_quiet:
        step(label, t_quiet, done, total)
    return done, lst_back


try:
    for index in range(MAX_ROUND):
        this_round = []
        purged_this_round = 0
        step("pass", str(index + 1), index + 1, MAX_ROUND)
        # Relu à chaque passe, et la liste des entrées gardées repart de
        # zéro : le rapport dit ce qui reste gardé à la DERNIÈRE passe, pas
        # ce qu'une passe antérieure a gardé puis vu partir.
        owned = ownership()
        report["kept"] = []
        loaded = loaded_modules()
        for label, model in ORDER:
            if model not in env:
                if label not in report["missing"]:
                    report["missing"].append(label)
                continue
            ok = 0
            errors = []
            would = []
            try:
                wizard = env[model].create({})
                # Les noms sont matérialisés TOUT DE SUITE : les relire plus
                # tard relancerait une requête, et c'est là que le script
                # mourait quand la transaction avait été avortée entre-temps.
                todo = [
                    (line, line.name or str(line.id))
                    for line in wizard.purge_line_ids
                ]
            except UserError:
                # « No orphaned models found » : le module signale le VIDE
                # en levant. Le compter comme un échec faisait passer une
                # base saine pour cassée.
                recover()
                this_round.append({"kind": label, "purged": 0,
                                   "errors": [], "would": []})
                continue
            except Exception as exc:
                recover()
                note(label, "-", exc)
                continue
            # Écartées par la LIGNE et non par le nom : deux modèles portent
            # souvent une colonne du même nom.
            kept = []
            if label in KEPT_KINDS:
                if owned is None:
                    if todo:
                        note(label, "-", "ownership of the entries"
                             " unreadable: nothing purged")
                    kept = list(todo)
                else:
                    for line, n in todo:
                        module = owner(label, line, n, owned)
                        if module:
                            keep(label, n, module, loaded)
                            kept.append((line, n))
                todo = [(ligne, n) for ligne, n in todo
                        if not any(ligne is k for k, _n in kept)]
            last = previous.pop(label, set())
            back = [n for _line, n in todo if n in last]
            if back and not DRY_RUN:
                errors = [[n, "still there after the previous pass purged it"]
                          for n in back]
                todo = [(ligne, n) for ligne, n in todo if n not in back]
            # find() peut avoir purgé de lui-même : on garde ce qu'il a fait.
            if not DRY_RUN:
                try:
                    env.cr.commit()
                except Exception:
                    recover()
            if DRY_RUN:
                would = [name for _line, name in todo]
            elif todo:
                total = len(todo)
                if label == "modules":
                    # Une ligne de module déjà désinstallé, dont aucun module
                    # actif ne dépend et qui ne possède aucune donnée, se
                    # retire sans rien désinstaller : on efface la ligne,
                    # sans le rechargement du registre que coûte purge().
                    quiet = quiet_module_names([name for _line, name in todo])
                    lst_quiet = [item for item in todo if item[1] in quiet]
                    todo = [item for item in todo if item[1] not in quiet]
                    done, lst_back = drop_quiet_modules(
                        label, wizard.purge_line_ids, lst_quiet, total
                    )
                    ok += done
                    todo = lst_back + todo
                # PAR PAQUETS BORNÉS, et non ligne par ligne ni d'un bloc.
                # `purge()` d'un module appelle button_immediate_uninstall(),
                # qui RECHARGE LE REGISTRE ENTIER : ligne par ligne, c'est un
                # rechargement par module. D'un seul bloc, des milliers de
                # lignes dépassent le délai, et l'arrêt annule tout. Un
                # paquet validé reste acquis si la suite est interrompue.
                #
                # L'isolement ligne à ligne ne sert qu'après le refus d'un
                # paquet : un refus ne doit pas emporter ses voisines.
                # Ce que cette passe purge : la suivante y reconnaît les
                # revenants (voir previous).
                previous[label] = set()
                for start in range(0, len(todo), CHUNK):
                    chunk = todo[start:start + CHUNK]
                    step(label, t_batch, ok, total)
                    try:
                        wizard.purge_line_ids.browse(
                            [line.id for line, _name in chunk]
                        ).purge()
                        env.cr.commit()
                        ok += len(chunk)
                        previous[label].update(n for _l, n in chunk)
                    except Exception:
                        recover()
                        for line, name in chunk:
                            step(label, name, ok + 1, total)
                            try:
                                line.purge()
                                # Valider ENTRÉE PAR ENTRÉE : un refus plus
                                # loin ne doit pas emporter ce qui vient
                                # d'être réparé.
                                env.cr.commit()
                                ok += 1
                                previous[label].add(name)
                            except Exception as exc:
                                recover()
                                errors.append([name, texte(exc, 160)])
                if todo:
                    step(label, t_batch, ok, total)
            purged_this_round += ok
            this_round.append({"kind": label, "purged": ok,
                               "errors": errors, "would": would})
        report["rounds"].append(this_round)
        # On s'arrête quand une passe ENTIÈRE n'a plus rien réparé : ce qui
        # résistait au tour d'avant résistera encore. En simulation, une
        # seule passe suffit — rien ne change, donc rien ne se libère.
        if purged_this_round == 0 or DRY_RUN:
            break
except Exception as exc:
    # Le rapport de CE QUI A ÉTÉ FAIT vaut plus que la trace de ce qui a
    # cassé : sans lui, on ne sait même pas si la base a été touchée.
    note("*", "fatal", exc)

if DRY_RUN:
    # Une simulation qui écrit n'est pas une simulation. Et celle-ci
    # écrivait : purge_modules.find() purge de lui-meme, avant meme
    # qu'on ait rien decide. On defait tout ce que la lecture a
    # provoque — c'est possible ici, justement parce qu'on n'a valide
    # aucune entree.
    recover()

print("%(start)s")
print(json.dumps(report))
print("%(end)s")
"""


def build_script(max_round, dry_run):
    return SHELL_SCRIPT % {
        "order": ORDER,
        "max_round": max_round,
        "dry_run": "True" if dry_run else "False",
        "start": START,
        "end": END,
        "step": STEP,
        "chunk": CHUNK,
        "quiet_chunk": QUIET_CHUNK,
        "batch_label": BATCH_LABEL,
        "quiet_label": QUIET_LABEL,
    }


def checkout_version():
    """La version d'Odoo que le checkout servira, d'après .odoo-version."""
    try:
        with open(".odoo-version", "r", encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return None


def database_version(database):
    """La version que la BASE dit être la sienne, via le module `base`."""
    env = os.environ.copy()
    env["PGOPTIONS"] = "-c default_transaction_read_only=on"
    env["PSQLRC"] = ""
    done = subprocess.run(
        [
            "psql",
            "-X",
            "-w",
            "-d",
            database,
            "-tAc",
            "SELECT latest_version FROM ir_module_module WHERE name='base';",
        ],
        capture_output=True,
        text=True,
        env=env,
    )
    if done.returncode:
        return None
    parts = done.stdout.strip().split(".")
    return ".".join(parts[:2]) if len(parts) >= 2 else None


def require_matching_version(database):
    """Refuser d'ouvrir une base avec un Odoo d'une autre version.

    Un Odoo plus ancien qui charge une base plus récente ne se contente pas
    d'échouer : il ÉCRIT en chemin — mesuré, un shell en 14.0 lancé sur une
    base 17.0 est parti réécrire ir_model avant de mourir sur un jsonb qu'il
    ne connaissait pas. Le checkout suit la migration, et rien ne garantit
    qu'il soit resté sur la version de la base qu'on veut nettoyer.
    """
    checkout = checkout_version()
    database_side = database_version(database)
    if not checkout or not database_side:
        return None  # Rien pour trancher : ne pas bloquer sur une supposition.
    if checkout != database_side:
        return (
            f"{t('The checkout is on Odoo')} {checkout}"
            f" {t('and the database on')} {database_side}."
            f"\n   {t('Opening it with the wrong version writes to it before')}"
            f" {t('failing. Switch the checkout first.')}"
        )
    return None


def module_state(database, module="database_cleanup"):
    """L'état du module dans cette base, ou None si on ne peut pas lire."""
    env = os.environ.copy()
    env["PGOPTIONS"] = "-c default_transaction_read_only=on"
    env["PSQLRC"] = ""
    done = subprocess.run(
        [
            "psql",
            "-X",
            "-w",
            "-d",
            database,
            "-tAc",
            f"SELECT state FROM ir_module_module WHERE name='{module}';",
        ],
        capture_output=True,
        text=True,
        env=env,
    )
    if done.returncode:
        return None
    return done.stdout.strip() or None


def install_module(database, module="database_cleanup", timeout=1800):
    """Poser le module avant de s'en servir.

    Sans lui, aucun assistant n'existe et l'outil rend « rien à faire » sur
    une base qui en aurait eu besoin — un silence qu'on prend pour un
    succès. La migration l'installait plus tard, à l'étape 3 ; l'attendre
    revenait à nettoyer trop tard.
    """
    done = subprocess.run(
        ["./script/addons/install_addons.sh", database, module],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    return done.returncode, done.stdout + done.stderr


# Secondes laissées à odoo-bin après SIGTERM, avant SIGKILL : de quoi
# annuler sa transaction et rendre ses verrous sur la base.
GRACE = 20


def run_shell(database, config_path, script, timeout=3600, echo=None):
    """Pousser le script dans « odoo-bin shell » et rendre son rapport.

    On LIT au fil de l'eau plutôt que de tout capturer : sur une base qui
    porte des milliers de modules, ce nettoyage dure des minutes, et une
    sortie capturée n'affiche rien avant la fin. Un travail qui avance et
    un blocage se ressemblent alors trait pour trait, et l'on interrompt
    une réparation à moitié faite.

    Les journaux d'Odoo se mêlent à la sortie, d'où les sentinelles : on ne
    lit comme rapport que ce qui est entre elles. Leur absence est une
    erreur franche, pas un rapport vide qu'on prendrait pour « rien à
    faire ».
    """
    # Un groupe de processus (lib_processus) : « ./odoo_bin.sh » est un
    # script bash, et arrêter son seul processus laisserait odoo-bin vivant
    # sur la base, avec ses verrous. Le délai, l'interruption ou une erreur
    # arrêtent le groupe entier.
    groupe = lib_processus.lancer(
        [
            "./odoo_bin.sh",
            "shell",
            "-c",
            config_path,
            "-d",
            database,
            "--log-level=warn",
        ],
        grace=GRACE,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    process = groupe.processus
    # Le délai ne peut pas vivre dans la boucle de lecture : celle-ci BLOQUE
    # tant qu'aucune ligne n'arrive, et c'est exactement le cas qu'il faut
    # couvrir. Un minuteur à part, donc.
    expire = {"fired": False}

    def couper():
        expire["fired"] = True
        groupe.tuer()

    minuteur = threading.Timer(timeout, couper)
    minuteur.daemon = True
    minuteur.start()
    lst_line = []
    if not script.startswith(CODING):
        script = CODING + script
    try:
        process.stdin.write(script)
        process.stdin.close()
        for line in process.stdout:
            lst_line.append(line)
            if echo and line.startswith(STEP):
                echo(line[len(STEP) :].strip())
        groupe.attendre()
    finally:
        minuteur.cancel()
        # Pas encore récolté : sorti sur une erreur ou un Ctrl+C, ou encore
        # en vie. Le groupe entier part, odoo-bin compris s'il survit à son
        # script ; un second Ctrl+C pendant la grâce le tue aussitôt.
        if groupe.code is None:
            groupe.tuer()
    output = "".join(lst_line)
    if expire["fired"]:
        raise RuntimeError(
            f"{t('The cleanup was still running after')} {timeout}"
            f" {t('seconds and was stopped.')}"
        )
    if START not in output or END not in output:
        raise RuntimeError(
            f"{t('The cleanup produced no report.')}\n{output.strip()[-1500:]}"
        )
    body = output.split(START, 1)[1].split(END, 1)[0].strip()
    try:
        return json.loads(body)
    except ValueError as exc:
        raise RuntimeError(f"{t('Unreadable report')} : {exc}")


def make_echo(depart):
    """Relayer la progression du script poussé, horodatée.

    Le temps écoulé n'est pas décoratif : c'est lui qui distingue « ça
    avance lentement » de « ça ne bouge plus », et c'est précisément la
    question qu'on se pose devant un écran muet.
    """

    def echo(ligne):
        morceaux = ligne.split(" ", 1)
        etiquette = morceaux[0]
        reste = morceaux[1] if len(morceaux) > 1 else ""
        secondes = int(time.monotonic() - depart)
        if etiquette == "pass":
            print(f"   [{secondes:>4}s] {t('pass')} {reste}")
        else:
            # « 50/1703 purged by batch » : seul le libellé après le compteur
            # se traduit, un nom de module ou de colonne reste tel quel.
            compteur, _, nom = reste.partition(" ")
            if nom in (BATCH_LABEL, QUIET_LABEL):
                reste = f"{compteur} {t(nom)}"
            print(f"   [{secondes:>4}s] {t(LABEL.get(etiquette, etiquette))} — {reste}")

    return echo


def leftovers(report):
    """[(kind, name, message)] de ce que la DERNIÈRE passe n'a pas pu purger."""
    if not report.get("rounds"):
        return []
    lst = []
    for entry in report["rounds"][-1]:
        for name, message in entry.get("errors", []):
            lst.append((entry["kind"], name, message))
    for kind, name, message in report.get("failed", []):
        lst.append((kind, name, message))
    return lst


def kept_lines(report):
    """Les lignes qui disent ce qu'un module de la base a gardé.

    Une entrée gardée n'est pas un reste : son module est dans la base. Un
    module installé que le registre ne charge pas est nommé comme tel,
    c'est la panne à corriger avant le palier suivant.
    """
    lst = report.get("kept") or []
    if not lst:
        return []
    lines = [
        f"🛡 {len(lst)} {t('entries kept, owned by a module of the database')}"
        " :"
    ]
    for kind, name, module, loaded in lst[:30]:
        motif = (
            f"{t('installed module')}: {module}"
            if loaded
            else f"{t('installed module not loaded')}: {module}"
        )
        lines.append(f"   - [{kind}] {name} — {motif}")
    if len(lst) > 30:
        lines.append(f"   … {len(lst) - 30} {t('more')}")
    return lines


def render(report, database):
    lines = [f"🧹 {t('Database cleanup on')} '{database}'"]
    lines.extend(kept_lines(report))
    # La simulation ne répare rien : la présenter comme un échec ferait
    # croire à 585 refus là où il n'y a que 585 candidats.
    lst_would = [
        (entry["kind"], name)
        for this_round in report.get("rounds", [])
        for entry in this_round
        for name in entry.get("would", [])
    ]
    if lst_would:
        lines.append(
            f"ℹ {len(lst_would)} {t('entries would be purged')}"
            f" ({t('nothing was changed')}) :"
        )
        by_kind = {}
        for kind, _name in lst_would:
            by_kind[kind] = by_kind.get(kind, 0) + 1
        for kind, count in by_kind.items():
            lines.append(f"   - {t(LABEL.get(kind, kind))} : {count}")
        # Les échecs comptent AUSSI en simulation : une catégorie qui ne
        # s'ouvre même pas est une information, pas un silence.
        for kind, name, message in report.get("failed", []):
            lines.append(f"   ⚠ [{kind}] {name} : {message[:90]}")
        for kind in report.get("missing", []):
            lines.append(
                f"   ℹ {t(LABEL.get(kind, kind))} :"
                f" {t('no such wizard in this version, skipped.')}"
            )
        return "\n".join(lines) + "\n"
    total = 0
    for index, this_round in enumerate(report.get("rounds", []), start=1):
        purged = sum(entry["purged"] for entry in this_round)
        total += purged
        detail = ", ".join(
            f"{t(LABEL[entry['kind']])} {entry['purged']}"
            for entry in this_round
            if entry["purged"]
        )
        lines.append(
            f"   {t('pass')} {index} : {purged} {t('purged')}"
            + (f" — {detail}" if detail else "")
        )
    for kind in report.get("missing", []):
        lines.append(
            f"   ℹ {t(LABEL.get(kind, kind))} :"
            f" {t('no such wizard in this version, skipped.')}"
        )
    lst_left = leftovers(report)
    if not lst_left:
        lines.append(f"✅ -> {total} {t('entries purged, nothing left.')}")
        return "\n".join(lines) + "\n"
    lines.append(
        f"⚠️ {total} {t('purged;')} {len(lst_left)}"
        f" {t('could not be, and are left as they are')} :"
    )
    for kind, name, message in lst_left[:20]:
        lines.append(f"   - [{kind}] {name} : {message[:90]}")
    if len(lst_left) > 20:
        lines.append(f"   … {len(lst_left) - 20} {t('more')}")
    lines.append(
        f"   {t('A database can carry leftovers nothing can remove.')}"
        f" {t('This is a warning, not a failure.')}"
    )
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=(
            "Run the OCA database_cleanup purges in order, repeating until"
            " a full pass repairs nothing new."
        )
    )
    parser.add_argument("-d", "--database", required=True)
    parser.add_argument("-c", "--config", default="./config.conf")
    parser.add_argument(
        "--max-round",
        type=int,
        default=10,
        help="how many full passes at most (default 10)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="list what would be purged, purge nothing",
    )
    parser.add_argument("--timeout", type=int, default=3600)
    config = parser.parse_args(argv)

    mismatch = require_matching_version(config.database)
    if mismatch:
        print(f"⛔ {mismatch}")
        return 2

    state = module_state(config.database)
    if state != "installed":
        print(
            f"⧖ {t('database_cleanup is not installed on this base;')}"
            f" {t('installing it first.')}"
        )
        code, output = install_module(config.database)
        if code:
            print(output.strip()[-1500:])
            print(f"❌ {t('Could not install database_cleanup.')}")
            return 2

    print(f"⧖ {t('Cleaning')} '{config.database}'…")
    print(
        f"   {t('Purging modules reloads the whole registry: on a big')}"
        f" {t('addons path this takes minutes, not seconds.')}"
    )
    depart = time.monotonic()
    try:
        report = run_shell(
            config.database,
            config.config,
            build_script(config.max_round, config.dry_run),
            timeout=config.timeout,
            echo=make_echo(depart),
        )
    except (RuntimeError, subprocess.SubprocessError, OSError) as exc:
        print(f"❌ {exc}")
        return 2
    print(render(report, config.database))
    print(f"⌛ {t('Took')} {int(time.monotonic() - depart)} {t('seconds.')}")
    return 1 if leftovers(report) else 0


if __name__ == "__main__":
    # Ici et non dans main() : main() sert aussi de bibliothèque. Un
    # SIGTERM ou un SIGHUP déroule ainsi le finally qui arrête odoo-bin.
    lib_processus.sortir_sur_signal()
    sys.exit(main())
