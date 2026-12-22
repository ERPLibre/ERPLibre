#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les codes de langue qu'une version renomme ou retire, réparés dans la
base AVANT OpenUpgrade.

Un code de `res_lang` n'est pas qu'une ligne : `ir_translation.lang` le
référence par une clé sans ON UPDATE CASCADE (jusqu'à 15), d'autres
colonnes le recopient sans clé (`res_partner.lang`, `mail_template.lang`,
`website.default_lang_code`...), `ir_default` le garde en json, et dès 16
il est la clé des valeurs traduites jsonb. Un script de version qui ne
change que `res_lang.code` tombe sur la clé, ou laisse ces copies pointer
vers un code qui n'existe plus. Une langue que la version retire de ses
données est supprimée à la fin de la mise à jour, ce qu'Odoo refuse pour
une langue active.

Le plan, pour la version cible :

  table        RENAMES, ce que les versions renomment ou fusionnent
               d'après OpenUpgrade et les données d'Odoo
  xmlid        une langue dont l'xmlid `base.lang_*` reste dans le
               `res.lang.csv` de la cible avec un autre code est renommée
               vers ce code : ce qu'une version future renommera de la
               même façon est pris sans retoucher la table
  non résolu   une langue dont l'xmlid disparaît de la cible sans
               correspondance : signalée, jamais touchée

`apply` exécute le plan en UNE transaction : les clés vers
`res_lang(code)` sont levées puis restaurées avec leur propre définition,
le code est porté dans chaque colonne qui en garde un, dans `ir_default`,
dans `ir_translation` ou les clés jsonb. Quand le nouveau code existe déjà,
l'ancienne langue y est fusionnée : les références par id la suivent, une
ligne qui doublerait une ligne de la nouvelle langue sous un index unique
est retirée, puis l'ancienne fiche est supprimée. L'xmlid de la langue qui
reste est celui que la cible charge, si bien que la mise à jour ne crée ni
ne supprime de langue. Rejoué, le plan ne trouve plus rien.

Codes de sortie de la ligne de commande : 0 rien à réparer, 1 il en
reste, 2 l'outil a échoué.
"""

import argparse
import csv
import json
import os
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


# Version cible (majeure) → {ancien code: nouveau code}. Les renommages
# d'OpenUpgrade (base, pré-migration de la cible) et les langues que la
# cible retire au profit d'une autre.
RENAMES = {
    12: {"km_KM": "km_KH"},
    13: {"ar_AA": "ar_001", "fil": "fil_PH"},
    14: {"fil_PH": "tl_PH"},
    18: {"sr_RS": "sr@Cyrl"},
}

LANG_CSV = os.path.join("odoo", "odoo", "addons", "base", "data", "res.lang.csv")


def major(version):
    """13 pour « 13.0 », 13 ou « 13 »."""
    return int(str(version).split(".")[0])


def target_languages(version, racine="."):
    """{code: {"xmlid", "iso_code"}} du `res.lang.csv` de la cible, None
    quand le checkout de cette version n'en a pas (avant 12)."""
    chemin = os.path.join(racine, f"odoo{major(version)}.0", LANG_CSV)
    if not os.path.isfile(chemin):
        return None
    with open(chemin, newline="", encoding="utf-8") as fichier:
        return {
            r["code"]: {"xmlid": r["id"], "iso_code": r.get("iso_code") or ""}
            for r in csv.DictReader(fichier)
            if r.get("code")
        }


def _xmlid(nom):
    """« base.lang_ar » : un xmlid sans module est celui de base."""
    return nom if "." in nom else f"base.{nom}"


def plan(rows, version, target=None):
    """Le plan d'une base, sans y toucher : (paires, non_resolus).

    rows : [{id, code, iso_code, active, xmlids}] de `res_lang`. Une
    paire dit {old, new, merge, active, source, new_xmlid, new_iso} ;
    source vaut « table » ou « xmlid ». Un non résolu dit {code, active,
    xmlids}."""
    table = RENAMES.get(major(version), {})
    par_code = {r["code"]: r for r in rows}
    cible_par_xmlid = {}
    if target:
        cible_par_xmlid = {_xmlid(v["xmlid"]): code for code, v in target.items()}
    paires, non_resolus = [], []
    for r in sorted(rows, key=lambda x: x["code"]):
        code = r["code"]
        xmlids = [x for x in r.get("xmlids") or [] if x.startswith("base.")]
        nouveau, source = table.get(code), "table"
        if not nouveau and target and code not in target:
            trouves = {cible_par_xmlid[x] for x in xmlids if x in cible_par_xmlid}
            if len(trouves) == 1:
                nouveau, source = trouves.pop(), "xmlid"
            elif xmlids:
                non_resolus.append(
                    {"code": code, "active": bool(r.get("active")), "xmlids": xmlids}
                )
        if not nouveau or nouveau == code:
            continue
        info = (target or {}).get(nouveau) or {}
        paires.append(
            {
                "old": code,
                "new": nouveau,
                "merge": nouveau in par_code,
                "active": bool(r.get("active")),
                "source": source,
                "new_xmlid": _xmlid(info["xmlid"]) if info.get("xmlid") else "",
                "new_iso": info.get("iso_code") or "",
            }
        )
    return paires, non_resolus


def _psql(database, sql, read_only=True):
    """(sortie, erreur) d'une requête psql ; la lecture seule est tenue
    par le serveur. Plusieurs instructions d'un même -c forment une seule
    transaction : une erreur annule tout."""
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
        return None, (resultat.stderr or resultat.stdout).strip()
    return resultat.stdout, ""


READ_SQL = """
SELECT coalesce(json_agg(json_build_object(
    'id', l.id, 'code', l.code, 'iso_code', l.iso_code,
    'active', l.active,
    'xmlids', (SELECT coalesce(json_agg(d.module || '.' || d.name), '[]')
               FROM ir_model_data d
               WHERE d.model = 'res.lang' AND d.res_id = l.id)
) ORDER BY l.code), '[]')
FROM res_lang l
"""


def read_languages(database):
    """Les langues de la base, ou RuntimeError si elle ne répond pas."""
    sortie, erreur = _psql(database, READ_SQL)
    if sortie is None:
        raise RuntimeError(erreur or "psql")
    return json.loads(sortie.strip() or "[]")


def scan(database, version, racine="."):
    """{"rows": paires, "unresolved": non résolus, "error": ""}."""
    try:
        langues = read_languages(database)
    except (RuntimeError, ValueError) as exc:
        return {"rows": [], "unresolved": [], "error": str(exc)}
    paires, non_resolus = plan(langues, version, target_languages(version, racine))
    return {"rows": paires, "unresolved": non_resolus, "error": ""}


# Les fonctions vivent dans pg_temp : elles disparaissent avec la session
# et n'entrent jamais dans la base migrée.
FUNCTIONS_SQL = r"""
CREATE FUNCTION pg_temp.erplibre_move(
    tbl regclass, col text, old_v text, new_v text, cond text)
RETURNS bigint AS $f$
-- Porte old_v vers new_v dans tbl.col. Une ligne qui doublerait, sous un
-- index unique simple qui contient col, une ligne qui porte déjà new_v
-- est retirée avant : la nouvelle valeur l'emporte.
DECLARE
    idx record;
    autres text;
    filtre text := coalesce(cond || ' AND ', '');
    n bigint;
BEGIN
    FOR idx IN
        SELECT i.indkey FROM pg_index i
        WHERE i.indrelid = tbl AND i.indisunique
          AND i.indexprs IS NULL AND i.indpred IS NULL
          AND (SELECT a.attnum FROM pg_attribute a
               WHERE a.attrelid = tbl AND a.attname = col)
              = ANY (i.indkey::int2[])
    LOOP
        SELECT string_agg(
            format('n.%1$I IS NOT DISTINCT FROM o.%1$I', a.attname),
            ' AND ')
        INTO autres
        FROM pg_attribute a
        WHERE a.attrelid = tbl AND a.attnum = ANY (idx.indkey::int2[])
          AND a.attname <> col;
        EXECUTE format(
            'DELETE FROM %s o WHERE %s o.%I = %L AND EXISTS'
            ' (SELECT 1 FROM %s n WHERE n.%I = %L%s)',
            tbl, filtre, col, old_v, tbl, col, new_v,
            coalesce(' AND ' || autres, ''));
    END LOOP;
    EXECUTE format('UPDATE %s o SET %I = %L WHERE %s o.%I = %L',
                   tbl, col, new_v, filtre, col, old_v);
    GET DIAGNOSTICS n = ROW_COUNT;
    RETURN n;
END
$f$ LANGUAGE plpgsql;

CREATE FUNCTION pg_temp.erplibre_lang(
    old_c text, new_c text, new_xmlid text, new_iso text, keep text[])
RETURNS text AS $f$
-- Renomme old_c en new_c, ou fusionne old_c dans new_c s'il existe.
-- Les clés vers res_lang(code) sont déjà levées par l'appelant.
DECLARE
    old_id integer;
    old_active boolean;
    new_id integer;
    reste integer;
    r record;
    n bigint;
    total bigint := 0;
    action text;
BEGIN
    SELECT id, active INTO old_id, old_active
    FROM res_lang WHERE code = old_c;
    IF old_id IS NULL THEN
        RETURN 'absent';
    END IF;
    SELECT id INTO new_id FROM res_lang WHERE code = new_c;

    -- Les traductions que la nouvelle langue a déjà : les index uniques
    -- d'ir_translation, sur des expressions, les refuseraient.
    IF new_id IS NOT NULL AND to_regclass('ir_translation') IS NOT NULL THEN
        DELETE FROM ir_translation o USING ir_translation n
        WHERE o.lang = old_c AND n.lang = new_c AND n.type = o.type AND (
            (o.type = 'code' AND md5(n.src) = md5(o.src))
            OR (o.type IN ('model', 'model_terms') AND n.name = o.name
                AND n.res_id = o.res_id
                AND (o.type = 'model' OR md5(n.src) = md5(o.src)))
            OR (n.name = o.name AND md5(n.src) = md5(o.src)
                AND (n.res_id IS NOT DISTINCT FROM o.res_id
                     OR o.type IN ('selection', 'constraint',
                                   'sql_constraint'))));
    END IF;

    -- Les colonnes qui recopient un code de langue.
    FOR r IN
        SELECT c.table_name AS tbl, c.column_name AS col
        FROM information_schema.columns c
        JOIN information_schema.tables tb
          ON tb.table_schema = c.table_schema
         AND tb.table_name = c.table_name
        WHERE c.table_schema = current_schema()
          AND tb.table_type = 'BASE TABLE'
          AND c.table_name <> 'res_lang'
          AND c.data_type IN ('character varying', 'text')
          AND c.column_name ~ '(^|_)lang(_code)?$'
        ORDER BY 1, 2
    LOOP
        total := total + pg_temp.erplibre_move(
            quote_ident(r.tbl)::regclass, r.col, old_c, new_c, NULL);
    END LOOP;

    IF to_regclass('ir_default') IS NOT NULL THEN
        UPDATE ir_default SET json_value = to_json(new_c)::text
        WHERE json_value = to_json(old_c)::text
          AND field_id IN (SELECT id FROM ir_model_fields
                           WHERE name = 'lang');
    END IF;

    -- Dès 16, le code est la clé des valeurs traduites. Toute colonne
    -- jsonb qui porte le nom d'un champ traduit est visée, quelle que soit
    -- sa table : un _table propre au modèle (ir_act_window pour
    -- ir.actions.act_window) ne se déduit pas du nom du modèle. Une table
    -- ir_translation restée après la 16 n'y change rien ; avant 16, aucune
    -- colonne traduite n'est en jsonb. Celle déjà sous le nouveau code
    -- l'emporte.
    FOR r IN
        SELECT DISTINCT c.table_name AS tbl, c.column_name AS col
        FROM information_schema.columns c
        JOIN information_schema.tables tb
          ON tb.table_schema = c.table_schema
         AND tb.table_name = c.table_name
         AND tb.table_type = 'BASE TABLE'
        WHERE c.table_schema = current_schema()
          AND c.udt_name = 'jsonb'
          AND c.column_name IN (
              SELECT f.name FROM ir_model_fields f
              WHERE f.translate::text NOT IN ('false', 'f', ''))
    LOOP
        EXECUTE format(
            'UPDATE %I SET %I = jsonb_build_object(%L, %I -> %L)'
            ' || (%I - %L) WHERE %I ? %L',
            r.tbl, r.col, new_c, r.col, old_c, r.col, old_c,
            r.col, old_c);
    END LOOP;

    IF new_id IS NOT NULL THEN
        -- Les références par id suivent la langue qui reste.
        FOR r IN
            SELECT con.conrelid::regclass AS tbl, a.attname AS col
            FROM pg_constraint con
            JOIN pg_attribute a
              ON a.attrelid = con.conrelid AND a.attnum = con.conkey[1]
            WHERE con.contype = 'f'
              AND con.confrelid = 'res_lang'::regclass
              AND array_length(con.conkey, 1) = 1
              AND con.confkey = ARRAY[(
                  SELECT attnum FROM pg_attribute
                  WHERE attrelid = 'res_lang'::regclass AND attname = 'id'
              )]::int2[]
        LOOP
            total := total + pg_temp.erplibre_move(
                r.tbl, r.col, old_id::text, new_id::text, NULL);
        END LOOP;
        FOR r IN
            SELECT a.attrelid::regclass AS tbl
            FROM pg_attribute a
            JOIN pg_class k ON k.oid = a.attrelid AND k.relkind = 'r'
            JOIN pg_namespace s
              ON s.oid = k.relnamespace AND s.nspname = current_schema()
            WHERE a.attname = 'res_model' AND NOT a.attisdropped
              AND k.relname <> 'ir_model_data'
              AND EXISTS (SELECT 1 FROM pg_attribute b
                          WHERE b.attrelid = a.attrelid
                            AND b.attname = 'res_id'
                            AND NOT b.attisdropped)
        LOOP
            total := total + pg_temp.erplibre_move(
                r.tbl, 'res_id', old_id::text, new_id::text,
                'o.res_model = ''res.lang''');
        END LOOP;
        FOR r IN
            SELECT DISTINCT c.table_name AS tbl, c.column_name AS col
            FROM ir_model_fields f
            JOIN information_schema.columns c
              ON c.table_schema = current_schema()
             AND c.column_name = f.name
             AND c.data_type IN ('character varying', 'text')
             AND c.table_name = replace(f.model, '.', '_')
            WHERE f.ttype = 'reference'
            UNION
            SELECT 'ir_property', 'value_reference'
            WHERE to_regclass('ir_property') IS NOT NULL
        LOOP
            EXECUTE format('UPDATE %I SET %I = %L WHERE %I = %L',
                           r.tbl, r.col, 'res.lang,' || new_id,
                           r.col, 'res.lang,' || old_id);
        END LOOP;
        IF old_active THEN
            UPDATE res_lang SET active = TRUE WHERE id = new_id;
        END IF;
        UPDATE ir_model_data SET res_id = new_id
        WHERE model = 'res.lang' AND res_id = old_id;
        DELETE FROM res_lang WHERE id = old_id;
        action := 'merged';
    ELSE
        UPDATE res_lang
        SET code = new_c, iso_code = coalesce(nullif(new_iso, ''), iso_code)
        WHERE id = old_id;
        new_id := old_id;
        action := 'renamed';
    END IF;

    -- La langue qui reste porte l'xmlid que la cible charge : sinon la
    -- mise à jour créerait une seconde fiche au même code, ou supprimerait
    -- celle-ci avec l'xmlid que la cible ne déclare plus.
    IF coalesce(new_xmlid, '') <> '' THEN
        IF NOT EXISTS (
            SELECT 1 FROM ir_model_data
            WHERE module = split_part(new_xmlid, '.', 1)
              AND name = substr(new_xmlid, strpos(new_xmlid, '.') + 1))
        THEN
            UPDATE ir_model_data
            SET module = split_part(new_xmlid, '.', 1),
                name = substr(new_xmlid, strpos(new_xmlid, '.') + 1)
            WHERE id = (
                SELECT id FROM ir_model_data
                WHERE model = 'res.lang' AND res_id = new_id
                  AND module = 'base'
                  AND NOT (module || '.' || name = ANY (keep))
                ORDER BY id LIMIT 1);
            IF NOT FOUND THEN
                INSERT INTO ir_model_data (module, name, model, res_id,
                                           noupdate)
                VALUES (split_part(new_xmlid, '.', 1),
                        substr(new_xmlid, strpos(new_xmlid, '.') + 1),
                        'res.lang', new_id, FALSE);
            END IF;
        END IF;
    END IF;
    IF array_length(keep, 1) > 0 THEN
        DELETE FROM ir_model_data
        WHERE model = 'res.lang' AND res_id = new_id AND module = 'base'
          AND NOT (module || '.' || name = ANY (keep));
    END IF;
    RETURN action;
END
$f$ LANGUAGE plpgsql;
"""


def _literal(valeur):
    """Un littéral SQL : les codes viennent de la base et du CSV de la
    cible, ils sont tout de même échappés."""
    return "'" + str(valeur).replace("'", "''") + "'"


def apply_sql(paires, target=None):
    """Le SQL d'apply : les fonctions, les clés vers res_lang(code) levées,
    chaque paire, les clés restaurées. La dernière requête rend
    {ancien code: action} en json."""
    keep = sorted(_xmlid(v["xmlid"]) for v in (target or {}).values())
    tableau = (
        "ARRAY[" + ", ".join(_literal(x) for x in keep) + "]::text[]"
        if keep
        else "ARRAY[]::text[]"
    )
    appels = ", ".join(
        f"{_literal(p['old'])}, pg_temp.erplibre_lang("
        f"{_literal(p['old'])}, {_literal(p['new'])},"
        f" {_literal(p.get('new_xmlid') or '')},"
        f" {_literal(p.get('new_iso') or '')}, {tableau})"
        for p in paires
    )
    return (
        FUNCTIONS_SQL
        + """
CREATE TEMP TABLE erplibre_lang_fk ON COMMIT DROP AS
SELECT conrelid::regclass::text AS tbl, conname,
       pg_get_constraintdef(oid) AS def
FROM pg_constraint
WHERE contype = 'f' AND confrelid = 'res_lang'::regclass
  AND confkey = ARRAY[(SELECT attnum FROM pg_attribute
                       WHERE attrelid = 'res_lang'::regclass
                         AND attname = 'code')]::int2[];
DO $d$
DECLARE r record;
BEGIN
    FOR r IN SELECT * FROM erplibre_lang_fk LOOP
        EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I',
                       r.tbl, r.conname);
    END LOOP;
END
$d$;
CREATE TEMP TABLE erplibre_lang_result ON COMMIT DROP AS
SELECT json_build_object("""
        + appels
        + """) AS result;
DO $d$
DECLARE r record;
BEGIN
    FOR r IN SELECT * FROM erplibre_lang_fk LOOP
        EXECUTE format('ALTER TABLE %s ADD CONSTRAINT %I %s',
                       r.tbl, r.conname, r.def);
    END LOOP;
END
$d$;
SELECT result FROM erplibre_lang_result;
"""
    )


def apply(database, paires, version, racine="."):
    """{"actions": {ancien code: renamed|merged|absent}, "error": ""} ;
    tout ou rien."""
    if not paires:
        return {"actions": {}, "error": ""}
    sortie, erreur = _psql(
        database,
        apply_sql(paires, target_languages(version, racine)),
        read_only=False,
    )
    if sortie is None:
        return {"actions": {}, "error": erreur or "psql"}
    try:
        lignes = [x for x in sortie.splitlines() if x.strip()]
        return {"actions": json.loads(lignes[-1]), "error": ""}
    except (IndexError, ValueError):
        return {"actions": {}, "error": sortie[-500:]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("-d", "--database", required=True)
    parser.add_argument("-t", "--target", required=True, help="13.0")
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    rapport = scan(args.database, args.target)
    if rapport["error"]:
        print(f"❌ {rapport['error']}")
        return 2
    for p in rapport["rows"]:
        verbe = t("merged into") if p["merge"] else "→"
        print(f"🌐 {p['old']} {verbe} {p['new']} ({p['source']})")
    for u in rapport["unresolved"]:
        print(
            f"⚠️ {u['code']} ({', '.join(u['xmlids'])})"
            f" {t('leaves the target version without a replacement')}"
        )
    if not rapport["rows"]:
        return 1 if rapport["unresolved"] else 0
    if not args.apply:
        return 1
    fait = apply(args.database, rapport["rows"], args.target)
    if fait["error"]:
        print(f"❌ {fait['error'][-500:]}")
        return 2
    print(json.dumps(fait["actions"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
