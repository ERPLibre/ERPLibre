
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
| `db_drop_all.py [--test_only\|--database A,B] [--force]` | Sans option, examine **toutes** les bases du rôle ; `--test_only` : `test`, `test_*` et `new_project_*`. Ces filtres ne font que restreindre la liste : une base n'est supprimée que si `drill_guard.py` prouve qu'elle est une copie d'exercice (drapeau de neutralisation ou compte `test` actif, aucun fournisseur de paiement vivant, aucune action planifiée active). Les autres sont listées comme refusées et la sortie vaut 1. `--force` passe ce contrôle et l'écrit sur la sortie (`contrôle passé en force`) ; contrairement à celui de `db_drop.py`, il ne concerne pas les sessions connectées, que ce script ne contrôle pas. |
| `drill_guard.py` | Bibliothèque : dit si une base est une copie d'exercice d'après ce que la base répond, jamais d'après son nom. Verdicts `drill`, `real`, `unreadable`, `not-odoo`. Deux témoins positifs, l'un ou l'autre suffit : le drapeau `database.is_neutralized`, un compte `test` actif. Deux vetos : un fournisseur de paiement vivant, une action planifiée active autre que `base.autovacuum_job`, que la neutralisation d'Odoo laisse active. Un seul contrôle illisible refuse. Seul `drill` ouvre la porte, pour `db_drop_all.py` et pour TODO, qui n'y fait alors pas retaper le nom. |
| `backup_verify.py`, `backup_witness.py`, `backup_ship.py` | Bibliothèques des sauvegardes de TODO. `backup_verify` contrôle un `.zip` sans le restaurer (présent, non vide, zip, `dump.sql`, chaque membre se décompresse) et dit jusqu'où il est allé, jamais que la sauvegarde se restaure. `backup_witness` garde chaque constat daté dans `~/.erplibre/backup_witness.json` (`EL_BACKUP_WITNESS`). `backup_ship` dépose une sauvegarde saine sur la première cible de déploiement de type `backup-ssh`, et compare les empreintes SHA-256 des deux côtés. |
| `delete_production.sh` | Retire un **déploiement** entier (`EL_HOME`, systemd, nginx) après une question O/n. |
| `pg_connexion.py`, `pg_state.py`, `lib_db_select.sh` | Bibliothèques : la connexion PostgreSQL d'Odoo pour `psql`, l'état du serveur avant une migration, le choix de la base de `run.sh`. |

## Générateur de code : migrateur MariaDB

Cette configuration est pour l'environnement de développement. Vous devez installer le script
`./script/install/install_dev_extra_ubuntu.sh`, puis restaurer la base d'exemple :

```bash
./script/database/restore_mariadb_sql_example_1.sh
```