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
double. Sans l'un ni l'autre, `ALTER TABLE … ADD PRIMARY KEY (id)` :
PostgreSQL la nomme `<table>_pkey`, comme Odoo. Sinon la table est
seulement signalée.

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


def scan(database):
    """{rows, error} : une ligne par table sans clé primaire, {table,
    nulls, duplicates, repairable}."""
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
        lignes.append(
            {
                "table": table,
                "nulls": comptes["nulls"],
                "duplicates": comptes["duplicates"],
                "repairable": not (comptes["nulls"] or comptes["duplicates"]),
            }
        )
    return {"rows": lignes, "error": ""}


def apply_sql(lignes):
    """Les clés des tables réparables, en une transaction."""
    instructions = [
        f"ALTER TABLE {ident(r['table'])} ADD PRIMARY KEY (id);"
        for r in lignes
        if r.get("repairable")
    ]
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
        return f"🔑 {r['table']}"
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
