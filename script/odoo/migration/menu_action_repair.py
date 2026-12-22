#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les menus dont l'action pointe un enregistrement disparu, ramenés à de
simples dossiers après un palier de migration.

À partir d'Odoo 9, `ir_ui_menu.action` est une référence texte
« modèle,id ». Quand une version retire une action et que le XML du menu
ne déclare plus d'action, la mise à jour ne réécrit jamais la colonne :
la référence survit à l'action. Le chargement des menus du client web
(`load_web_menus`) lit alors un enregistrement absent, lève MissingError,
et toute page qui charge les menus — le portail compris — répond 500.

La réparation remet `action` à NULL, ce que déclare le XML d'Odoo
lui-même quand il retire l'action d'un menu : le menu reste un dossier.
Seuls les modèles d'action connus sont vérifiés, chacun dans sa table ;
une valeur mal formée, ou dont le modèle est inconnu ou sans table dans
la base, est laissée telle quelle et listée à part.

En Odoo 8 la colonne n'existe pas, l'action passant par ir_values : le
relevé est alors vide.

Codes de sortie de la ligne de commande : 0 rien à réparer, 1 il en
reste (sans --apply), 2 l'outil a échoué.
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

# Le modèle d'action d'une référence de menu et la table qui le porte.
# `ir.actions.report.xml` est le nom du modèle jusqu'à la 10.
ACTION_TABLES = {
    "ir.actions.act_window": "ir_act_window",
    "ir.actions.server": "ir_act_server",
    "ir.actions.client": "ir_act_client",
    "ir.actions.report": "ir_act_report_xml",
    "ir.actions.report.xml": "ir_act_report_xml",
    "ir.actions.act_url": "ir_act_url",
}

# Le relevé SQL compare l'id en texte à `id::text`, après un trim() qui
# n'ôte que les espaces : seule une référence que ce texte lit pareil est
# acceptée, sans zéro en tête ni autre blanc. « 0907 » y passerait pour
# absent alors qu'Odoo le lit 907 ; il est laissé et listé.
REFERENCE = re.compile(r"^ *([A-Za-z_][\w.]*) *, *([1-9]\d*) *$")


def parse_action(valeur):
    """(modèle, id) d'une référence « modèle,id », ou None si elle est mal
    formée."""
    trouve = REFERENCE.match(valeur or "")
    if not trouve:
        return None
    return trouve.group(1), int(trouve.group(2))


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


def _read_json(database, sql):
    """(valeur, erreur) d'une requête qui rend un seul JSON."""
    sortie, erreur = _psql(database, sql)
    if erreur:
        return None, erreur
    try:
        return json.loads(sortie.strip() or "null"), ""
    except ValueError as exc:
        return None, str(exc)


def _litteral(texte):
    """Un littéral SQL entre apostrophes."""
    return "'" + str(texte).replace("'", "''") + "'"


# La forme de la base : la colonne action existe-t-elle, le type du nom
# du menu (jsonb à partir de la 16) et les tables d'action présentes.
META_SQL = """
SELECT json_build_object(
    'action', EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'ir_ui_menu' AND column_name = 'action'),
    'name_type', (
        SELECT data_type FROM information_schema.columns
        WHERE table_schema = current_schema()
          AND table_name = 'ir_ui_menu' AND column_name = 'name'),
    'tables', (
        SELECT coalesce(json_agg(table_name::text), '[]')
        FROM information_schema.tables
        WHERE table_schema = current_schema()
          AND table_name IN ({tables})))
"""


def meta_sql():
    """La requête qui lit la forme de la base."""
    tables = ", ".join(_litteral(t) for t in sorted(set(ACTION_TABLES.values())))
    return META_SQL.format(tables=tables)


def scan_sql(tables, name_jsonb=False):
    """La requête qui rend en un JSON les menus à action non vide : id,
    action, name, xmlid et `missing`. `missing` vaut true quand
    l'enregistrement visé manque dans la table de son modèle, false quand
    il existe, null quand le modèle n'a pas de table parmi `tables`.
    L'id est comparé en texte : une valeur mal formée ne fait pas tomber
    la requête."""
    cas = []
    for modele, table in sorted(ACTION_TABLES.items()):
        if table not in tables:
            continue
        cas.append(
            f"WHEN {_litteral(modele)} THEN NOT EXISTS ("
            f"SELECT 1 FROM {table} a"
            " WHERE a.id::text = trim(split_part(m.action, ',', 2)))"
        )
    missing = (
        "CASE trim(split_part(m.action, ',', 1)) " + " ".join(cas) + " ELSE NULL END"
        if cas
        else "NULL::boolean"
    )
    nom = "m.name->>'en_US'" if name_jsonb else "m.name::text"
    return f"""
SELECT coalesce(json_agg(json_build_object(
    'id', m.id, 'action', m.action, 'name', {nom},
    'xmlid', (SELECT d.module || '.' || d.name FROM ir_model_data d
              WHERE d.model = 'ir.ui.menu' AND d.res_id = m.id
              ORDER BY d.id LIMIT 1),
    'missing', {missing}) ORDER BY m.id), '[]')
FROM ir_ui_menu m
WHERE coalesce(trim(m.action), '') <> ''
"""


def classify(menus, tables):
    """(à réparer, non traités) des menus lus par `scan_sql`. Un menu non
    traité porte `reason` : malformed, ou unknown_model quand le modèle
    n'a pas de table connue dans la base."""
    a_reparer, non_traites = [], []
    for menu in menus:
        reference = parse_action(menu.get("action"))
        if reference is None:
            non_traites.append(dict(menu, reason="malformed"))
            continue
        table = ACTION_TABLES.get(reference[0])
        if table is None or table not in tables:
            non_traites.append(dict(menu, reason="unknown_model"))
            continue
        if menu.get("missing"):
            a_reparer.append(menu)
    return a_reparer, non_traites


def scan(database):
    """{rows, unhandled, error} : les menus dont l'action vise un
    enregistrement absent, et ceux que l'outil ne sait pas vérifier."""
    meta, erreur = _read_json(database, meta_sql())
    if erreur:
        return {"rows": [], "unhandled": [], "error": erreur}
    if not meta or not meta.get("action"):
        return {"rows": [], "unhandled": [], "error": ""}
    tables = set(meta.get("tables") or [])
    menus, erreur = _read_json(
        database, scan_sql(tables, meta.get("name_type") == "jsonb")
    )
    if erreur:
        return {"rows": [], "unhandled": [], "error": erreur}
    lignes, non_traites = classify(menus or [], tables)
    return {"rows": lignes, "unhandled": non_traites, "error": ""}


def apply_sql(lignes):
    """Une seule instruction : l'action remise à NULL, seulement si elle
    porte encore la valeur relevée."""
    conditions = " OR ".join(
        f"(id = {int(r['id'])} AND action = {_litteral(r['action'])})" for r in lignes
    )
    return f"UPDATE ir_ui_menu SET action = NULL WHERE {conditions};"


def apply(database, lignes):
    """{cleared: [id], error} ; tout ou rien."""
    if not lignes:
        return {"cleared": [], "error": ""}
    _sortie, erreur = _psql(database, apply_sql(lignes), read_only=False)
    if erreur:
        return {"cleared": [], "error": erreur}
    return {"cleared": [int(r["id"]) for r in lignes], "error": ""}


def label(menu):
    """« xmlid (« nom ») » d'un menu, ou « #id » sans xmlid."""
    nom = menu.get("xmlid") or f"#{menu.get('id')}"
    if menu.get("name"):
        nom += f" « {menu['name']} »"
    return nom


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-d", "--database", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    rapport = scan(args.database)
    if rapport["error"]:
        print(f"❌ {rapport['error']}")
        return 2
    for r in rapport["unhandled"]:
        print(f"⚠️ {label(r)} : {r['action']!r} ({r['reason']})")
    for r in rapport["rows"]:
        print(f"🧭 {label(r)} : {r['action']}")
    if not rapport["rows"]:
        return 0
    if not args.apply:
        return 1
    fait = apply(args.database, rapport["rows"])
    if fait["error"]:
        print(f"❌ {fait['error']}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
