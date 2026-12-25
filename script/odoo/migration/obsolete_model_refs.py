#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les règles automatiques et tâches planifiées qui retiennent un modèle
disparu.

À la mise à jour qui suit OpenUpgrade, Odoo supprime les fiches
`ir_model` des modèles que le code de la version ne déclare plus
(`_process_end`). La suppression descend en cascade sur leurs actions
serveur ; une règle automatique (`base_automation.action_server_id`, de
11 à 16) ou une tâche planifiée (`ir_cron.ir_actions_server_id`, depuis
11) qui en hérite la retient par une clé ON DELETE RESTRICT : la mise à
jour tombe sur une RestrictViolation et le palier s'arrête.

Ce que l'outil relève, dans le shell de la version active (le registre
dit quels modèles existent) :

  modèle disparu     une fiche `ir_model` absente du registre ; ses
                     champs et ses actions serveur la suivent
  clé qui retient    toute clé de `pg_constraint` vers `ir_model`,
                     `ir_model_fields` ou `ir_act_server` en RESTRICT,
                     NO ACTION, ou SET NULL sur une colonne NOT NULL
  module sans code   un module installé que le registre n'a pas chargé :
                     ses règles et ses tâches visent du code absent

Seules les lignes de `base_automation`, `base_action_rule` (8 à 10) et
`ir_cron` sont retirables, avec leur action serveur et leurs xmlid ; une
autre table qui retient un modèle disparu est listée (`unhandled`), sans
être touchée.

`scan` lit, `apply` retire les lignes qu'on lui nomme, chacune dans son
point de sauvegarde : une ligne qu'une autre clé retient reste, et son
erreur est rendue.

Codes de sortie de la ligne de commande : 0 rien à retirer, 1 il en
reste, 2 l'outil a échoué.
"""

import argparse
import json
import os
import sys

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
)

from script import lib_processus  # noqa: E402
from script.odoo.migration import database_cleanup  # noqa: E402

# Table → nom du modèle Odoo, pour les xmlid.
HANDLED = {
    "base_automation": "base.automation",
    "base_action_rule": "base.action.rule",
    "ir_cron": "ir.cron",
}

# Ce qu'est une ligne retirable, pour l'affichage et le rapport.
KIND = {
    "base_automation": "automated_action",
    "base_action_rule": "automated_action",
    "ir_cron": "scheduled_action",
}

# Libellés anglais, clés de traduction de todo_i18n.
KIND_LABEL = {
    "automated_action": "Automated action",
    "scheduled_action": "Scheduled action",
}
REASON_LABEL = {
    "model_gone": "its model is removed at this version",
    "owner_no_code": "its module has no code at this version",
}

# Poussé dans « odoo-bin shell », Odoo 8 compris : syntaxe Python 2.7, et
# aucun « % » de mise en forme — les variables sont posées en tête par
# build_script, les requêtes gardent leurs « %s ».
SHELL_BODY = """from __future__ import print_function
import json

HANDLED = %(handled)r
SERVER_COLUMN = {"base_automation": "action_server_id",
                 "ir_cron": "ir_actions_server_id"}
SQL_FK = (
    "SELECT c.conrelid::regclass::text, a.attname,"
    " c.confrelid::regclass::text"
    " FROM pg_constraint c JOIN pg_attribute a"
    " ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]"
    " WHERE c.contype = 'f' AND c.conrelid <> c.confrelid"
    " AND c.confrelid::regclass::text IN"
    " ('ir_model', 'ir_model_fields', 'ir_act_server')"
    " AND (c.confdeltype IN ('r', 'a')"
    " OR (c.confdeltype = 'n' AND a.attnotnull))"
    " ORDER BY 1, 2"
)


def colonne(cr, table, nom):
    cr.execute(
        "SELECT 1 FROM information_schema.columns"
        " WHERE table_name = %%s AND column_name = %%s", (table, nom))
    return bool(cr.fetchone())


def existe(cr, table):
    cr.execute("SELECT to_regclass(%%s)", (table,))
    return cr.fetchone()[0] is not None


def texte(valeur):
    if isinstance(valeur, dict):
        valeur = valeur.get("en_US") or next(iter(valeur.values()), "")
    return u"%%s" %% (valeur if valeur is not None else "")


def un(cr, requete, args):
    cr.execute(requete, args)
    ligne = cr.fetchone()
    return ligne[0] if ligne else None


def decrire(cr, ligne):
    table, ident = ligne["table"], ligne["id"]
    action = None
    col = SERVER_COLUMN.get(table)
    if col and colonne(cr, table, col):
        action = un(cr, 'SELECT "%%s" FROM "%%s" WHERE id = %%%%s'
                    %% (col, table), (ident,))
    nom = None
    for champ in ("cron_name", "name"):
        if colonne(cr, table, champ):
            nom = un(cr, 'SELECT "%%s" FROM "%%s" WHERE id = %%%%s'
                     %% (champ, table), (ident,))
            break
    if nom is None and action:
        nom = un(cr, "SELECT name FROM ir_act_server WHERE id = %%s",
                 (action,))
    ligne["name"] = texte(nom)
    if not ligne.get("model"):
        if colonne(cr, table, "model_id"):
            ligne["model"] = texte(un(
                cr, 'SELECT m.model FROM "%%s" t JOIN ir_model m'
                ' ON m.id = t.model_id WHERE t.id = %%%%s' %% table,
                (ident,)))
        elif action:
            ligne["model"] = texte(un(
                cr, "SELECT m.model FROM ir_act_server s JOIN ir_model m"
                " ON m.id = s.model_id WHERE s.id = %%s", (action,)))
        elif colonne(cr, table, "model"):
            ligne["model"] = texte(un(
                cr, 'SELECT model FROM "%%s" WHERE id = %%%%s' %% table,
                (ident,)))
    if colonne(cr, table, "active"):
        ligne["active"] = bool(un(
            cr, 'SELECT active FROM "%%s" WHERE id = %%%%s' %% table,
            (ident,)))
    if not ligne.get("owner"):
        ligne["owner"] = texte(un(
            cr, "SELECT module FROM ir_model_data WHERE model = %%s"
            " AND res_id = %%s ORDER BY id LIMIT 1",
            (HANDLED[table], ident)))
    ligne["kind"] = %(kind)r[table]


def relever(cr, registre):
    rapport = {"obsolete_models": [], "no_code_modules": [], "rows": [],
               "unhandled": []}
    cr.execute("SELECT id, model FROM ir_model")
    disparus = dict((i, m) for i, m in cr.fetchall() if m not in registre)
    rapport["obsolete_models"] = sorted(disparus.values())
    charges = set(getattr(registre, "_init_modules", None) or ())
    sans_code = []
    if charges:
        cr.execute("SELECT name FROM ir_module_module WHERE state IN"
                   " ('installed', 'to upgrade', 'to remove')")
        sans_code = sorted(n for (n,) in cr.fetchall() if n not in charges)
    rapport["no_code_modules"] = sans_code
    cibles = {"ir_model": disparus, "ir_model_fields": {},
              "ir_act_server": {}}
    if disparus:
        cr.execute("SELECT f.id, m.model FROM ir_model_fields f"
                   " JOIN ir_model m ON m.id = f.model_id"
                   " WHERE f.model_id IN %%s", (tuple(disparus),))
        cibles["ir_model_fields"] = dict(cr.fetchall())
        if existe(cr, "ir_act_server"):
            cr.execute("SELECT s.id, m.model FROM ir_act_server s"
                       " JOIN ir_model m ON m.id = s.model_id"
                       " WHERE s.model_id IN %%s", (tuple(disparus),))
            cibles["ir_act_server"] = dict(cr.fetchall())
    lignes = {}
    cr.execute(SQL_FK)
    for table, col, cible in cr.fetchall():
        refs = cibles.get(cible) or {}
        if not refs:
            continue
        if table not in HANDLED:
            n = un(cr, 'SELECT count(*) FROM "%%s" WHERE "%%s" IN %%%%s'
                   %% (table, col), (tuple(refs),))
            if n:
                rapport["unhandled"].append({"table": table, "column": col,
                                             "target": cible, "rows": n})
            continue
        cr.execute('SELECT id, "%%s" FROM "%%s" WHERE "%%s" IN %%%%s'
                   %% (col, table, col), (tuple(refs),))
        for ident, ref in cr.fetchall():
            ligne = lignes.setdefault((table, ident), {
                "table": table, "id": ident, "model": refs[ref],
                "reasons": []})
            if "model_gone" not in ligne["reasons"]:
                ligne["reasons"].append("model_gone")
    if sans_code:
        for table in sorted(HANDLED):
            if not existe(cr, table):
                continue
            cr.execute('SELECT d.res_id, d.module FROM ir_model_data d'
                       ' JOIN "%%s" t ON t.id = d.res_id'
                       ' WHERE d.model = %%%%s AND d.module IN %%%%s' %% table,
                       (HANDLED[table], tuple(sans_code)))
            for ident, module in cr.fetchall():
                ligne = lignes.setdefault((table, ident), {
                    "table": table, "id": ident, "model": "",
                    "reasons": []})
                ligne["owner"] = module
                if "owner_no_code" not in ligne["reasons"]:
                    ligne["reasons"].append("owner_no_code")
    for cle in sorted(lignes):
        decrire(cr, lignes[cle])
        rapport["rows"].append(lignes[cle])
    return rapport


def retirer(cr, cibles):
    retires, erreurs = [], []
    for table, ident in cibles:
        if table not in HANDLED:
            continue
        cr.execute("SAVEPOINT obsolete_model_ref")
        try:
            action = None
            col = SERVER_COLUMN.get(table)
            if col and colonne(cr, table, col):
                action = un(cr, 'SELECT "%%s" FROM "%%s" WHERE id = %%%%s'
                            %% (col, table), (ident,))
            cr.execute('DELETE FROM "%%s" WHERE id = %%%%s' %% table,
                       (ident,))
            cr.execute("DELETE FROM ir_model_data WHERE model = %%s"
                       " AND res_id = %%s", (HANDLED[table], ident))
            if action:
                cr.execute("DELETE FROM ir_act_server WHERE id = %%s",
                           (action,))
                cr.execute("DELETE FROM ir_model_data WHERE model ="
                           " 'ir.actions.server' AND res_id = %%s", (action,))
            cr.execute("RELEASE SAVEPOINT obsolete_model_ref")
            retires.append([table, ident])
        except Exception as exc:
            cr.execute("ROLLBACK TO SAVEPOINT obsolete_model_ref")
            erreurs.append([table, ident, u"%%s" %% exc])
    cr.commit()
    return retires, erreurs


rapport = {}
try:
    if %(targets)r is not None:
        retires, erreurs = retirer(env.cr, %(targets)r)
        rapport = {"removed": retires, "errors": erreurs}
    else:
        rapport = relever(env.cr, env.registry)
except Exception as exc:
    env.cr.rollback()
    rapport = {"error": u"%%s: %%s" %% (type(exc).__name__, exc)}
print(%(debut)r)
print(json.dumps(rapport))
print(%(fin)r)
"""


def build_script(targets=None):
    """Le script du shell : le relevé, ou, avec `targets` — des paires
    (table, id) —, le retrait de ces lignes."""
    return SHELL_BODY % {
        "handled": HANDLED,
        "kind": KIND,
        "targets": (
            None if targets is None else [[t, int(i)] for t, i in targets]
        ),
        "debut": database_cleanup.START,
        "fin": database_cleanup.END,
    }


def scan(database, config_path="config.conf"):
    """Le relevé de `database`, dans le shell de la version active.

    Rend {"obsolete_models", "no_code_modules", "rows", "unhandled"},
    ou {"error": …} quand le script a échoué dans le shell. Lève
    RuntimeError quand le shell ne rend aucun rapport.
    """
    return database_cleanup.run_shell(
        database, config_path, build_script(), timeout=1800
    )


def apply(database, targets, config_path="config.conf"):
    """Retire de `database` les lignes `targets` [(table, id)].

    Rend {"removed": [[table, id]], "errors": [[table, id, message]]},
    ou {"error": …} ; lève RuntimeError comme `scan`.
    """
    return database_cleanup.run_shell(
        database, config_path, build_script(targets), timeout=1800
    )


def targets_of(rows):
    """Les paires (table, id) retirables d'un relevé."""
    return [
        (r["table"], r["id"])
        for r in rows or []
        if isinstance(r, dict) and r.get("table") in HANDLED
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("-d", "--database", required=True)
    parser.add_argument("-c", "--config", default="config.conf")
    parser.add_argument(
        "--apply", action="store_true", help="Remove what is found."
    )
    args = parser.parse_args()
    try:
        rapport = scan(args.database, args.config)
        if args.apply and not rapport.get("error") and rapport.get("rows"):
            applique = apply(
                args.database, targets_of(rapport["rows"]), args.config
            )
            rapport = scan(args.database, args.config)
            rapport["applied"] = applique
    except RuntimeError as exc:
        print(json.dumps({"error": str(exc)}))
        return 2
    print(json.dumps(rapport, indent=2, ensure_ascii=False))
    if rapport.get("error"):
        return 2
    return 1 if rapport.get("rows") or rapport.get("unhandled") else 0


if __name__ == "__main__":
    # Ici et non dans main() : main() sert aussi de bibliothèque. Un
    # SIGTERM ou un SIGHUP déroule ainsi le finally qui arrête odoo-bin.
    lib_processus.sortir_sur_signal()
    sys.exit(main())
