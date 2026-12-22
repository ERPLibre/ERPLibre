
# Database

The tools of this directory, by task. A database's backup is a `.zip` from `./odoo_bin.sh db dump` or Odoo's database
manager; a client's backup is kept **outside the checkout**: `image_db/`, where `db_restore.py --image` looks up a
backup by name, is a clone of a public repository.

## Restore

| Tool | What it does |
|---|---|
| `db_restore.py -d DB [--image NAME\|PATH] [--neutralize] [--ignore_cache]` | Restores into DB, **dropped first without a question**. A name is looked up in `image_db/`, a value with `/` is a path; default `odoo<V>_base`. Without `--ignore_cache`, an image is restored once into `_cache_<image>`, not neutralized, then cloned; a path never gets a cache. `--neutralize`: Odoo 16 and later. |
| `db_restore.py --clean_cache` | Drops every `_cache_*` database. |
| `migrate_prod_to_test.sh DB` | Hands over to `script/addons/update_prod_to_dev.sh DB`: user test/test, mail servers, payment providers and auto backups disabled. |
| `make db_restore_prod_client BACKUP=PATH [DB=NAME]` | Runs `db_restore.py --ignore_cache` on the backup, then `update_prod_to_dev.sh`, into `NAME_neutralize`, as TODO › Execute › Database › Restore from backup (.zip) does. |
| `image_db_guard.py` | Excludes every untracked `.zip` of the `image_db/` clone, so a backup dropped there is never committable. Runs by itself after each repo sync (`make repo_sync`, `script/manifest/update_manifest_*.sh`). |
| `odoo_db_legacy.py` | Translates the Odoo 18 syntax of `./odoo_bin.sh db …`, `module …` and `theme …` into the old options of the Odoo cores that lack it; `--neutralize` is refused before Odoo 16. |

## Before restoring: what the backup needs

| Tool | What it does |
|---|---|
| `get_repo_from_backup.py --backup_path PATH` | Lists the repositories that hold the modules installed in the backup. |
| `compare_backup.py --backup_file_1 A --backup_file_2 B` | Modules of two backups: difference, intersection. |
| `script/addons/check_addons_exist.py -m a,b` | Exits 1 when a module is missing, 2 when it is duplicated. |
| `script/git/git_repo_update_group.py --from_backup_path PATH --add_repo odoo<V>/addons/MathBenTech_development` | Rewrites `./script/generate_config.sh` so `addons_path` keeps only those repositories; run it afterwards. `--add_repo` keeps the repository of the modules that `update_prod_to_dev.sh` installs (`user_test`, `disable_*`), which no customer backup lists. |

## Copy, read, fetch, drop

| Tool | What it does |
|---|---|
| `db_duplicate.py -s SRC -d DST [--neutralize]` | Copies a database through Odoo, filestore included, with a new UUID; refuses an existing DST. |
| `get_module_list_from_database.py --database DB` | Prints the installed modules; `get_repo_from_module.py --module "a;b"` gives their repositories. |
| `compare_database_application.py --csv_1 A --csv_2 B --compare_key K` | Compares two CSV files on the key K: difference, intersection. |
| `list_remote.py --odoo-url URL` and `download_remote.sh` | List the databases of an Odoo server, download one (`MASTER_PWD`, `DATABASE_NAME`, `OUTPUT_FILE_PATH`, `ODOO_URL`). |
| `db_drop.py NAME [NAME...] [--if-exists] [--yes] [--force]` | Drops the named databases and their filestore through `./odoo_bin.sh db drop`, then checks they are gone. Every name is checked first, and one refusal drops nothing: a missing database is an error without `--if-exists`; a database a session is connected to is refused without `--force`, since Odoo's drop terminates the sessions of the instance serving it; the drop is confirmed on a terminal, No by default, or by `--yes`, and without a terminal the refusal prints the command to type. A master password other than `admin` is read from `MASTER_PWD` when exported and accepted by Odoo, else asked on a terminal; without a terminal, the refusal prints what to type. Exit 0 done, 1 failure, 2 refused. |
| `db_drop_all.py [--test_only\|--database A,B]` | Without option, drops **every** database of the role; `--test_only`: `test`, `test_*` and `new_project_*`. |
| `delete_production.sh` | Removes a whole **deployment** (`EL_HOME`, systemd, nginx) after a Y/n question. |
| `pg_connexion.py`, `pg_state.py`, `lib_db_select.sh` | Libraries: Odoo's PostgreSQL connection for `psql`, the server's state before a migration, the database picker of `run.sh`. |

## Code generator: MariaDB migrator

This configuration is for development environnement. You need to install script
`./script/install/install_dev_extra_ubuntu.sh`, then restore the example database:

```bash
./script/database/restore_mariadb_sql_example_1.sh
```

## PostgreSQL 16 migration cluster

A migration can run on a PostgreSQL 16 cluster next to the system server, the catalogue OpenUpgrade was written for. It only takes backups dumped by PostgreSQL 16 or older: a dump from a newer server is not meant to restore into an older one, and PostgreSQL 18's fails outright, so such a migration stays on the system server. The cluster belongs to the account that runs the migration, lives in `private/postgresql/16` and listens only on its own socket, port 5433.

Install the binaries (AUR `postgresql16` on Arch, `postgresql-16` on Debian and Ubuntu), then set `TODO › Configuration › PostgreSQL of the migration` to 16: the migration menu starts the cluster and points Odoo, `psql` and `pg_dump` at it through `PGHOST` and `PGPORT`. A database name the system server already holds is refused, since both servers share the filestore by name. By hand:

```bash
./script/install/install_postgresql_migration.sh
./.venv.erplibre/bin/python script/database/migration_cluster.py start
eval "$(./.venv.erplibre/bin/python script/database/migration_cluster.py env)"
./.venv.erplibre/bin/python script/database/migration_cluster.py dump-version image_db/<backup>.zip
./.venv.erplibre/bin/python script/database/migration_cluster.py stop
```

## Archive what a database copy sends out

A restored production copy keeps its outgoing and incoming mail servers, its scheduled backups and its payment providers: started, it writes to customers, polls the production mailbox and takes real payments. `db_archive_outbound.py` archives them through `odoo shell`, from Odoo 8 to 19, without installing a module: mail servers become inactive, OCA `auto_backup`'s scheduled actions are archived (`db.backup` has no `active` field), payment providers are disabled or put in test mode and unpublished. Nothing is deleted, so each one comes back with a click. Without `--apply` it only reports. The migration offers it when the neutralization is skipped.

```bash
./script/database/db_archive_outbound.py -d <database>
./script/database/db_archive_outbound.py -d <database> --apply
```