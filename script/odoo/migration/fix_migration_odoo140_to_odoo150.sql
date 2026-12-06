-- © 2021-2026 TechnoLibre (http://www.technolibre.ca)
-- License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

-- Correctif du palier 14 → 15, passé par psql (-v ON_ERROR_STOP=1) sur la
-- base encore au schéma 14, avant OpenUpgrade. Pas de shell Odoo : le
-- registre de la 15 chargé sur un schéma 14 lit des colonnes que la 15
-- ajoute (un champ stocké de res.partner, par exemple), et le shell
-- tombe avant la première ligne. Chaque partie qui suppose une table
-- optionnelle la vérifie d'abord (to_regclass).

-- 0. OCA project_category devient OCA project_type en 15, en conflit avec
-- le project_type d'un autre dépôt d'addons de la 14 : l'enregistrement du
-- module non installé est retiré, comme le ferait son unlink. Installé, il
-- arrête le palier : le retirer ici effacerait un module en service.
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM ir_module_module
         WHERE name = 'project_type'
           AND state IN ('installed', 'to upgrade', 'to remove', 'to install')
    ) THEN
        RAISE EXCEPTION 'project_type is installed: uninstall it before the 14 to 15 hop';
    END IF;
    DELETE FROM ir_model_data
     WHERE model = 'ir.module.module'
       AND res_id IN (SELECT id FROM ir_module_module WHERE name = 'project_type');
    DELETE FROM ir_module_module WHERE name = 'project_type';
END
$$;

-- 1. Le post-migration 15.0.1.1 de stock écrit return_type_id sur chaque
-- entrepôt, et cette écriture revérifie TOUS les champs check_company de
-- l'entrepôt. Une base multisociété venue d'Odoo 8 peut porter un entrepôt
-- dont l'adresse, ou les routes, appartiennent à une autre société : la 14
-- le tolère, la 15 arrête la migration sur « Incompatible companies on
-- records ».
DO $$
DECLARE
    nombre integer;
BEGIN
    IF to_regclass('stock_warehouse') IS NULL THEN
        RETURN;
    END IF;

    -- L'adresse d'entrepôt tenue par une autre société devient partagée
    -- (NULL) : la valeur que check_company accepte de toute société, et qui
    -- garde valide tout autre enregistrement pointant vers ce partenaire.
    UPDATE res_partner p
       SET company_id = NULL
      FROM stock_warehouse w
     WHERE w.partner_id = p.id
       AND p.company_id IS NOT NULL
       AND p.company_id <> w.company_id;
    GET DIAGNOSTICS nombre = ROW_COUNT;
    RAISE NOTICE 'warehouse addresses made shared: %', nombre;

    -- Une route liée à un entrepôt d'une autre société prend la société de
    -- ses entrepôts quand ils en partagent une seule et que ni ses règles ni
    -- ses produits n'appartiennent ailleurs ; sinon elle devient partagée
    -- (NULL), ce que l'entrepôt, les règles et les produits acceptent.
    WITH lien AS (
        SELECT rel.route_id,
               min(w.company_id) AS societe,
               count(DISTINCT w.company_id) AS nombre
          FROM stock_route_warehouse rel
          JOIN stock_warehouse w ON w.id = rel.warehouse_id
         GROUP BY rel.route_id
    ), cible AS (
        SELECT r.id,
               CASE WHEN l.nombre = 1
                     AND NOT EXISTS (
                         SELECT 1 FROM stock_rule s
                          WHERE s.route_id = r.id
                            AND s.company_id IS NOT NULL
                            AND s.company_id <> l.societe)
                     AND NOT EXISTS (
                         SELECT 1 FROM stock_route_product rp
                           JOIN product_template t ON t.id = rp.product_id
                          WHERE rp.route_id = r.id
                            AND t.company_id IS NOT NULL
                            AND t.company_id <> l.societe)
                    THEN l.societe
               END AS societe
          FROM stock_location_route r
          JOIN lien l ON l.route_id = r.id
         WHERE r.company_id IS NOT NULL
           AND EXISTS (
               SELECT 1 FROM stock_route_warehouse rel
                 JOIN stock_warehouse w ON w.id = rel.warehouse_id
                WHERE rel.route_id = r.id
                  AND w.company_id <> r.company_id)
    )
    UPDATE stock_location_route r
       SET company_id = cible.societe
      FROM cible
     WHERE r.id = cible.id;
    GET DIAGNOSTICS nombre = ROW_COUNT;
    RAISE NOTICE 'warehouse routes realigned: %', nombre;

    -- Le même post-migration écrit ensuite les types d'opération de
    -- réception et de livraison de chaque entrepôt. Une séquence qui numérote
    -- des types d'opération d'une autre société prend leur société quand ils
    -- en partagent une seule, sinon elle devient partagée (NULL).
    WITH cible AS (
        SELECT s.id,
               CASE WHEN count(DISTINCT t.company_id) = 1
                    THEN min(t.company_id)
               END AS societe
          FROM ir_sequence s
          JOIN stock_picking_type t ON t.sequence_id = s.id
         WHERE s.company_id IS NOT NULL
         GROUP BY s.id
        HAVING bool_or(t.company_id IS NOT NULL AND t.company_id <> s.company_id)
    )
    UPDATE ir_sequence s
       SET company_id = cible.societe
      FROM cible
     WHERE s.id = cible.id;
    GET DIAGNOSTICS nombre = ROW_COUNT;
    RAISE NOTICE 'operation type sequences realigned: %', nombre;
END
$$;

-- 2. Odoo 14 charge chaque copie de fichier faite par l'éditeur (palette,
-- réglages du thème, SCSS ou JS personnalisé) par une vue
-- `web_editor.scss_*` ou `web_editor.js_*`, qui remplace dans le bundle
-- l'URL d'origine par celle de la copie. La 15 charge ses copies par des
-- règles ir.asset et supprime ces vues sans en créer : la pièce jointe
-- reste, plus rien ne la charge, et le site perd ses couleurs, son en-tête
-- et son JS. La table ir_asset n'existe pas encore sur ce schéma 14 :
-- chaque copie chargée est déposée dans le paramètre
-- `erplibre.migration.view_assets` ([{path, target, website_id}]), que
-- theme_palette_repair.py convertit en règle « replace » une fois la base
-- en 15. La cible est l'URL que l'xpath cherche (`@href` d'un lien SCSS,
-- `@src` d'un script), la copie celle que l'attribut écrit ; une vue sans
-- l'une des deux, ou inactive, n'est pas reprise. `website_id` est lu par
-- to_jsonb : la colonne n'existe qu'avec le module website.
DO $$
DECLARE
    nombre integer;
BEGIN
    IF to_regclass('ir_asset') IS NOT NULL THEN
        RETURN;
    END IF;
    INSERT INTO ir_config_parameter (key, value, create_date, write_date)
    SELECT 'erplibre.migration.view_assets',
           json_agg(
               json_build_object(
                   'path', m.copie,
                   'target', m.cible,
                   'website_id', coalesce(to_json(m.website_id), 'false'::json)
               )
               ORDER BY m.id
           )::text,
           now() AT TIME ZONE 'UTC',
           now() AT TIME ZONE 'UTC'
      FROM (
          SELECT v.id,
                 (to_jsonb(v) ->> 'website_id')::int AS website_id,
                 substring(v.arch_db FROM '@(?:href|src)=[''"]([^''"]+)[''"]') AS cible,
                 substring(
                     v.arch_db
                     FROM '<attribute name=[''"](?:href|src)[''"]>\s*([^<\s]+)\s*<'
                 ) AS copie
            FROM ir_ui_view v
           WHERE v.active
             AND v.key ~ '^web_editor[.](scss|js)_'
             AND v.arch_db LIKE '%.custom.%'
      ) m
     WHERE m.cible IS NOT NULL
       AND m.copie LIKE '%.custom.%'
    HAVING count(*) > 0
    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value;
    GET DIAGNOSTICS nombre = ROW_COUNT;
    RAISE NOTICE 'editor file copies kept for 15: %', nombre;
END
$$;
