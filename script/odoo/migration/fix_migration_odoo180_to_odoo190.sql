-- © 2021-2026 TechnoLibre (http://www.technolibre.ca)
-- License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
--
-- Correctifs à appliquer AVANT qu'OpenUpgrade ne migre vers Odoo 19.
--
-- En SQL et non en Python : ce fichier tourne sur une base encore en
-- 18, que le code de la 19 ne saurait pas charger.

-- Vue du rapport des sessions de Live Chat.
--
-- En 18, `im_livechat.report.channel` est une vue PostgreSQL que son
-- `init` recrée à chaque mise à jour. En 19, le même modèle passe par
-- `_table_query` : la requête se calcule à la lecture, et plus aucun code
-- ne recrée ni ne retire la vue. Elle survit au saut, figée sur les
-- colonnes de la 18, et retient discuss_channel.anonymous_name, que la 19
-- n'a plus : le nettoyage d'après-migration ne peut pas la retirer.
--
-- Rien ne lit la vue en 19. Rejouer ce fichier ne change rien.
DROP VIEW IF EXISTS im_livechat_report_channel;
