#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les tables de modèle Odoo dont la clé primaire manque.

Odoo crée chaque table de modèle avec `id SERIAL PRIMARY KEY`, mais une
base peut l'avoir perdue — une sauvegarde qui ne déclare pas la
contrainte, une restauration interrompue. La version où elle vit tourne
sans elle ; le palier suivant crée une clé étrangère vers cette table
(un champ ou une table nouvelle de la cible, ou la réparation des clés
étrangères) et PostgreSQL la refuse : « there is no unique constraint
matching given keys for referenced table ». Le registre ne se charge
plus et le palier tombe.

Une table de modèle se reconnaît sans registre : une colonne `id`
entière dont la valeur par défaut vient d'une séquence. Elle est
relevée quand ni clé primaire ni index unique sur `id` seul ne la
couvre. Les comptes se lisent sans les valeurs : `id` nuls, `id` en
double, et parmi ces doubles les copies exactes d'une autre ligne. Sans
`id` nul, `ALTER TABLE … ADD PRIMARY KEY (id)` : PostgreSQL la nomme
`<table>_pkey`, comme Odoo. Une table à `id` nul est seulement signalée.

Un `id` en double est d'abord défait dans la même transaction : les
copies exactes (même texte de ligne) sont supprimées, puis chaque ligne
restante qui partage encore son `id` en reçoit un nouveau par la valeur
par défaut de la colonne, `nextval` de la séquence de la table. La
première ligne de chaque `id`, dans l'ordre physique (`ctid`), le garde ;
une ligne qui y renvoie le désigne donc toujours. La séquence est d'abord
avancée au-delà du plus grand `id`, pour qu'un nouveau ne tombe pas sur
un existant.

Lecture seule par défaut ; `--apply` ajoute toutes les clés en une
transaction, puis relit. Codes de sortie : 0 rien ne manque, 1 il en
reste, 2 l'outil a échoué.
"""

import argparse
import json
import os
import re
import subprocess
import sys

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
)

try:
    from script.todo.todo_i18n import t
except Exception:  # pragma: no cover - repli si i18n indisponible

    def t(key: str) -> str:
        return key


TABLES_SQL = """
SELECT coalesce(json_agg(c.relname ORDER BY c.relname), '[]')
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_attribute a ON a.attrelid = c.oid AND a.attname = 'id'
    AND NOT a.attisdropped
JOIN pg_attrdef d ON d.adrelid = c.oid AND d.adnum = a.attnum
WHERE n.nspname = current_schema()
  AND c.relkind = 'r'
  AND format_type(a.atttypid, a.atttypmod) IN ('integer', 'bigint')
  AND pg_get_expr(d.adbin, d.adrelid) LIKE 'nextval(%'
  AND NOT EXISTS (
      SELECT 1 FROM pg_constraint p
      WHERE p.conrelid = c.oid AND p.contype = 'p')
  AND NOT EXISTS (
      SELECT 1 FROM pg_index i
      WHERE i.indrelid = c.oid AND i.indisunique AND i.indpred IS NULL
        AND i.indkey::text = a.attnum::text)
"""


def ident(nom):
    """Un identifiant SQL entre guillemets ; refuse ce qui n'est pas un
    nom de table d'Odoo."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", nom or ""):
        raise ValueError(f"table: {nom!r}")
    return f'"{nom}"'


def _psql(database, sql, read_only=True):
    """(sortie, erreur) d'une requête psql ; la lecture seule est tenue
    par le serveur. L'erreur est réduite à sa première ligne."""
    env = os.environ.copy()
    if read_only:
        env["PGOPTIONS"] = "-c default_transaction_read_only=on"
    env["PSQLRC"] = ""
    resultat = subprocess.run(
        ["psql", "-X", "-w", "-d", database, "-tA", "-c", sql],
        capture_output=True,
        text=True,
        env=env,
    )
    if resultat.returncode:
        erreur = (resultat.stderr or resultat.stdout).strip().splitlines()
        return None, erreur[0] if erreur else "psql"
    return resultat.stdout, ""


def count_sql(table):
    """Les `id` nuls et en double d'une table, sans lire une valeur."""
    nom = ident(table)
    return (
        "SELECT json_build_object("
        "'nulls', count(*) FILTER (WHERE id IS NULL),"
        " 'duplicates', count(id) - count(DISTINCT id))"
        f" FROM {nom}"
    )


def copies_sql(table):
    """Parmi les lignes d'un `id` en double, celles qui copient
    exactement une autre ligne, comparées par leur texte entier."""
    nom = ident(table)
    return (
        "SELECT count(*) - count(DISTINCT x::text)"
        f" FROM {nom} x WHERE x.id IN"
        f" (SELECT id FROM {nom} GROUP BY id HAVING count(*) > 1)"
    )


def dedupe_sql(table):
    """Les instructions qui défont les `id` en double d'une table, à
    passer avant d'ajouter sa clé : supprime les copies exactes, avance
    la séquence de la colonne `id` au-delà du plus grand `id`, puis
    renumérote par la valeur par défaut chaque ligne qui suit la
    première (ordre `ctid`) d'un `id` encore répété."""
    nom = ident(table)
    doubles = f"(SELECT id FROM {nom} GROUP BY id HAVING count(*) > 1)"
    return [
        f"DELETE FROM {nom} a USING {nom} b"
        f" WHERE a.id IN {doubles} AND a.id = b.id"
        " AND a.ctid > b.ctid AND a::text = b::text;",
        f"SELECT setval(q.s, greatest((SELECT max(id) FROM {nom}),"
        " nextval(q.s))) FROM (SELECT d.refobjid::regclass AS s"
        " FROM pg_attrdef ad"
        " JOIN pg_attribute att ON att.attrelid = ad.adrelid"
        " AND att.attnum = ad.adnum AND att.attname = 'id'"
        " JOIN pg_depend d ON d.classid = 'pg_attrdef'::regclass"
        " AND d.objid = ad.oid AND d.refclassid = 'pg_class'::regclass"
        " JOIN pg_class sq ON sq.oid = d.refobjid AND sq.relkind = 'S'"
        f" WHERE ad.adrelid = '{nom}'::regclass) q;",
        f"UPDATE {nom} SET id = DEFAULT WHERE ctid IN (SELECT ctid FROM"
        " (SELECT ctid, row_number() OVER (PARTITION BY id ORDER BY ctid)"
        f" AS rang FROM {nom} WHERE id IN {doubles}) r WHERE rang > 1);",
    ]


def scan(database):
    """{rows, error} : une ligne par table sans clé primaire, {table,
    nulls, duplicates, copies, repairable}. `copies` compte les doubles
    qui sont des copies exactes ; une table réparable n'a pas d'`id`
    nul."""
    sortie, erreur = _psql(database, TABLES_SQL)
    if erreur:
        return {"rows": [], "error": erreur}
    try:
        tables = json.loads(sortie.strip() or "[]")
    except ValueError as exc:
        return {"rows": [], "error": str(exc)}
    lignes = []
    for table in tables:
        sortie, erreur = _psql(database, count_sql(table))
        if erreur:
            return {"rows": [], "error": erreur}
        comptes = json.loads(sortie.strip())
        copies = 0
        if comptes["duplicates"]:
            sortie, erreur = _psql(database, copies_sql(table))
            if erreur:
                return {"rows": [], "error": erreur}
            copies = int(sortie.strip() or 0)
        lignes.append(
            {
                "table": table,
                "nulls": comptes["nulls"],
                "duplicates": comptes["duplicates"],
                "copies": copies,
                "repairable": not comptes["nulls"],
            }
        )
    return {"rows": lignes, "error": ""}


def apply_sql(lignes):
    """Les clés des tables réparables, en une transaction ; une table à
    `id` en double est d'abord dédoublonnée (dedupe_sql)."""
    instructions = []
    for r in lignes:
        if not r.get("repairable"):
            continue
        if r.get("duplicates"):
            instructions += dedupe_sql(r["table"])
        instructions.append(
            f"ALTER TABLE {ident(r['table'])} ADD PRIMARY KEY (id);"
        )
    if not instructions:
        return ""
    return "BEGIN;\n" + "\n".join(instructions) + "\nCOMMIT;"


def apply(database, lignes):
    """{added: [table], error} ; tout ou rien."""
    sql = apply_sql(lignes)
    if not sql:
        return {"added": [], "error": ""}
    _sortie, erreur = _psql(database, sql, read_only=False)
    if erreur:
        return {"added": [], "error": erreur}
    return {
        "added": [r["table"] for r in lignes if r.get("repairable")],
        "error": "",
    }


def describe(r):
    """Une ligne lisible du relevé."""
    if r["repairable"]:
        if not r.get("duplicates"):
            return f"🔑 {r['table']}"
        copies = r.get("copies", 0)
        return (
            f"🔑 {r['table']} : {r['duplicates']} {t('duplicate id(s)')} —"
            f" {copies} {t('exact copy(ies) to delete')},"
            f" {r['duplicates'] - copies} {t('row(s) to renumber')}"
        )
    return (
        f"⚠️ {r['table']} : {r['nulls']} {t('null id(s)')},"
        f" {r['duplicates']} {t('duplicate id(s)')}"
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-d", "--database", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    rapport = scan(args.database)
    if rapport["error"]:
        print(f"❌ {rapport['error']}")
        return 2
    for r in rapport["rows"]:
        print(describe(r))
    if not rapport["rows"]:
        print(f"✅ {t('Every model table has its primary key')}")
        return 0
    if not args.apply:
        return 1
    fait = apply(args.database, rapport["rows"])
    if fait["error"]:
        print(f"❌ {fait['error']}")
        return 2
    relu = scan(args.database)
    if relu["error"]:
        print(f"❌ {relu['error']}")
        return 2
    return 1 if relu["rows"] else 0


if __name__ == "__main__":
    sys.exit(main())
