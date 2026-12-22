
# Base de données

Les outils de ce dossier, par tâche. La sauvegarde d'une base est un `.zip` de `./odoo_bin.sh db dump` ou du
gestionnaire de bases d'Odoo ; celle d'un client se garde **hors du checkout** : `image_db/`, où `db_restore.py --image`
cherche une sauvegarde par son nom, est le clone d'un dépôt public.

## Restaurer

| Outil | Ce qu'il fait |
|---|---|
| `db_restore.py -d BASE [--image NOM\|CHEMIN] [--neutralize] [--ignore_cache]` | Restaure dans BASE, **supprimée d'abord sans question**. Un nom est cherché dans `image_db/`, une valeur avec `/` est un chemin ; défaut `odoo<V>_base`. Sans `--ignore_cache`, une image est restaurée une fois dans `_cache_<image>`, non neutralisée, puis clonée ; un chemin n'a jamais de cache. `--neutralize` : Odoo 16 et suivants. |
| `db_restore.py --clean_cache` | Supprime chaque base `_cache_*`. |
| `migrate_prod_to_test.sh BASE` | Passe la main à `script/addons/update_prod_to_dev.sh BASE` : utilisateur test/test, serveurs de courriel, fournisseurs de paiement et sauvegardes automatiques coupés. |
| `make db_restore_prod_client BACKUP=CHEMIN [DB=NOM]` | Lance `db_restore.py --ignore_cache` sur la sauvegarde, puis `update_prod_to_dev.sh`, dans `NOM_neutralize`, comme TODO › Exécution › Database › Restaurer à partir d'une sauvegarde (.zip). |
| `image_db_guard.py` | Exclut toute archive `.zip` non suivie du clone `image_db/` : une sauvegarde qui y est déposée n'est jamais committable. Lancé de lui-même après chaque repo sync (`make repo_sync`, `script/manifest/update_manifest_*.sh`). |
| `odoo_db_legacy.py` | Traduit la syntaxe d'Odoo 18 de `./odoo_bin.sh db …`, `module …` et `theme …` vers les anciennes options des cœurs d'Odoo qui ne l'ont pas ; `--neutralize` y est refusé avant Odoo 16. |

## Avant de restaurer : ce qu'exige la sauvegarde

| Outil | Ce qu'il fait |
|---|---|
| `get_repo_from_backup.py --backup_path CHEMIN` | Liste les dépôts qui portent les modules installés dans la sauvegarde. |
| `compare_backup.py --backup_file_1 A --backup_file_2 B` | Modules de deux sauvegardes : différence, intersection. |
| `script/addons/check_addons_exist.py -m a,b` | Sort en 1 quand un module manque, en 2 quand il est en double. |
| `script/git/git_repo_update_group.py --from_backup_path CHEMIN --add_repo odoo<V>/addons/MathBenTech_development` | Réécrit `./script/generate_config.sh` pour que `addons_path` ne garde que ces dépôts ; le lancer ensuite. `--add_repo` garde le dépôt des modules qu'installe `update_prod_to_dev.sh` (`user_test`, `disable_*`), qu'aucune sauvegarde de client ne liste. |

## Copier, lire, récupérer, supprimer

| Outil | Ce qu'il fait |
|---|---|
| `db_duplicate.py -s SRC -d DST [--neutralize]` | Copie une base par Odoo, filestore compris, avec un nouvel UUID ; refuse une DST qui existe. |
| `get_module_list_from_database.py --database BASE` | Affiche les modules installés ; `get_repo_from_module.py --module "a;b"` donne leurs dépôts. |
| `compare_database_application.py --csv_1 A --csv_2 B --compare_key K` | Compare deux fichiers CSV sur la clé K : différence, intersection. |
| `list_remote.py --odoo-url URL` et `download_remote.sh` | Listent les bases d'un serveur Odoo, en téléchargent une (`MASTER_PWD`, `DATABASE_NAME`, `OUTPUT_FILE_PATH`, `ODOO_URL`). |
| `db_drop.py NOM [NOM...] [--if-exists] [--yes] [--force]` | Supprime les bases nommées et leur filestore par `./odoo_bin.sh db drop`, puis vérifie qu'elles ont disparu. Chaque nom est contrôlé d'abord, et un refus ne supprime rien : une base absente est une erreur sans `--if-exists` ; une base à laquelle une session est connectée est refusée sans `--force`, car la suppression d'Odoo termine les sessions de l'instance qui la sert ; la suppression est confirmée au terminal, Non par défaut, ou par `--yes`, et sans terminal le refus imprime la commande à taper. Un mot de passe maître autre que `admin` se lit dans `MASTER_PWD` quand il y est exporté et qu'Odoo l'accepte, sinon il est demandé au terminal ; sans terminal, le refus imprime quoi taper. Sortie 0 fait, 1 échec, 2 refus. |
| `db_drop_all.py [--test_only\|--database A,B]` | Sans option, supprime **toutes** les bases du rôle ; `--test_only` : `test`, `test_*` et `new_project_*`. |
| `delete_production.sh` | Retire un **déploiement** entier (`EL_HOME`, systemd, nginx) après une question O/n. |
| `pg_connexion.py`, `pg_state.py`, `lib_db_select.sh` | Bibliothèques : la connexion PostgreSQL d'Odoo pour `psql`, l'état du serveur avant une migration, le choix de la base de `run.sh`. |

## Générateur de code : migrateur MariaDB

Cette configuration est pour l'environnement de développement. Vous devez installer le script
`./script/install/install_dev_extra_ubuntu.sh`, puis restaurer la base d'exemple :

```bash
./script/database/restore_mariadb_sql_example_1.sh
```

## Cluster PostgreSQL 16 de migration

Une migration peut tourner sur un cluster PostgreSQL 16 à côté du serveur du système, le catalogue pour lequel OpenUpgrade a été écrit. Il ne prend que les sauvegardes produites par PostgreSQL 16 ou plus ancien : le dump d'un serveur plus récent n'est pas fait pour un serveur plus ancien, et celui de PostgreSQL 18 y échoue franchement ; une telle migration reste donc sur le serveur du système. Le cluster appartient au compte qui lance la migration, vit dans `private/postgresql/16` et n'écoute que sur son propre socket, port 5433.

Installez les binaires (AUR `postgresql16` sur Arch, `postgresql-16` sur Debian et Ubuntu), puis réglez `TODO › Configuration › PostgreSQL de la migration` sur 16 : le menu de migration démarre le cluster et y branche Odoo, `psql` et `pg_dump` par `PGHOST` et `PGPORT`. Un nom de base que porte déjà le serveur du système est refusé, les deux serveurs partageant le filestore par nom. À la main :

```bash
./script/install/install_postgresql_migration.sh
./.venv.erplibre/bin/python script/database/migration_cluster.py start
eval "$(./.venv.erplibre/bin/python script/database/migration_cluster.py env)"
./.venv.erplibre/bin/python script/database/migration_cluster.py dump-version image_db/<backup>.zip
./.venv.erplibre/bin/python script/database/migration_cluster.py stop
```

## Archiver ce qu'une copie de base envoie au-dehors

Une copie de production restaurée garde ses serveurs de courriel sortant et entrant, ses sauvegardes planifiées et ses fournisseurs de paiement : démarrée, elle écrit aux clients, relève la boîte de production et encaisse pour de vrai. `db_archive_outbound.py` les archive par `odoo shell`, d'Odoo 8 à 19, sans installer de module : les serveurs de courriel deviennent inactifs, les actions planifiées d'OCA `auto_backup` sont archivées (`db.backup` n'a pas de champ `active`), les fournisseurs de paiement sont désactivés ou mis en mode test et dépubliés. Rien n'est supprimé : chacun revient d'un clic. Sans `--apply`, il ne fait que rapporter. La migration le propose quand la neutralisation est ignorée.

```bash
./script/database/db_archive_outbound.py -d <database>
./script/database/db_archive_outbound.py -d <database> --apply
```