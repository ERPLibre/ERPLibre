---
name: erplibre-database
description: >-
  Bases de données ERPLibre : restaurer une base ou une sauvegarde .zip
  (image_db/ ou chemin), neutraliser une copie de production, passer une
  base de prod en dev (update_prod_to_dev), le cache _cache_, copier,
  sauvegarder ou télécharger une base, vérifier la version et les dépôts
  qu'exige une sauvegarde, migrer entre versions d'Odoo, et les commandes
  qui suppriment des bases. À charger avant toute commande db_restore,
  db_duplicate, odoo_bin.sh db, db_drop ou image_db.
---

# Bases de données

Carte des outils : `script/database/README.md`.

## Ce qui détruit

- `script/database/db_restore.py -d <base>` **supprime `<base>` sans
  question** s'il existe, puis restaure. `--only_drop` ne fait que supprimer.
- `script/database/db_drop.py <base> [<base>...]` supprime des bases nommées
  et leur filestore, après avoir contrôlé chaque nom : une base absente est
  refusée sans `--if-exists`, une base à laquelle une session est connectée
  sans `--force`, et la suppression se confirme au terminal, Non par défaut,
  ou par `--yes`. Un refus ne supprime rien (sortie 2). Le préférer à
  `./odoo_bin.sh db drop`, qui termine sans prévenir les sessions de
  l'instance qui sert la base.
- `script/database/db_drop_all.py` sans option supprime **toutes** les bases du
  rôle PostgreSQL, celles des autres checkouts de la machine comprises.
- `make db_drop_test` supprime `test`, `test_*` et `new_project_*` : ne jamais
  nommer `test` ni `test_*` une copie à garder.
- `make test_full_fast`, `make db_create_db_test` et les cibles
  `db_restore_*_db_test*` suppriment puis recréent `test` ; `make run_test`
  l'ouvre sur 8069 ;
  `make db_clone_test_to_test2` écrase `test2` ; `make db_clean_cache`
  supprime tous les `_cache_*`.
- `script/database/delete_production.sh` retire un **déploiement** entier
  (`EL_HOME`, systemd, nginx) : jamais, et ne jamais répondre à sa question.

Toujours lister d'abord et viser un nom libre :

```bash
./odoo_bin.sh db list
```

## Où est la sauvegarde

- `--image NOM` : cherché dans `image_db/`, `.zip` facultatif. Une valeur qui
  contient `/` est un chemin. Défaut : `odoo<V>_base`.
- La sauvegarde d'un client se garde **hors du checkout** et se passe par
  son chemin. `image_db/` est le clone du dépôt public des images : seule
  l'exclusion locale (`script/database/image_db_guard.py`, posée après
  chaque repo sync) y empêche le commit d'un `.zip` non suivi. Pour git, une
  archive ignorée est jetable : un fichier amont du même nom l'écrase au sync
  suivant. Ne jamais nommer une sauvegarde gardée là comme une image publiée
  (`odoo<V>_*.zip`).
- Le cache : une image d'`image_db/` est restaurée une fois dans
  `_cache_<image>`, **non neutralisée**, puis clonée. Il est retrouvé par son
  nom seulement : remplacer le `.zip` ne le rafraîchit pas, et la restauration
  redonne l'ancienne base sans avertir. `--ignore_cache` passe à côté ; un
  chemin n'a jamais de cache.

## Avant de restaurer

```bash
# Version de la sauvegarde, à comparer à cat .odoo-version (sinon make switch_odoo_<V>)
.venv.erplibre/bin/python -I -c 'import json,sys,zipfile;m=json.load(zipfile.ZipFile(sys.argv[1]).open("manifest.json"));print(m["version"],m.get("pg_version"))' <chemin>.zip
# Dépôts des modules installés dans la sauvegarde, présence des modules
.venv.erplibre/bin/python script/database/get_repo_from_backup.py --backup_path <chemin>.zip
./script/addons/check_addons_exist.py -m mod1,mod2
```

`db_restore.py` ne lit pas la version de la sauvegarde : une sauvegarde 16
se restaure dans un checkout 18, puis le premier `-u` l'abîme.

Pour réduire `addons_path` aux dépôts de la sauvegarde, en gardant
`odoo<V>/addons/MathBenTech_development`, le dépôt des modules
d'`update_prod_to_dev.sh` qu'aucune sauvegarde de client ne liste :
`script/git/git_repo_update_group.py --from_backup_path <chemin>.zip --add_repo
odoo$(cat .odoo-version)/addons/MathBenTech_development`, puis
`./script/generate_config.sh`. Ces commandes réécrivent `config.conf` et
`script/generate_config.sh` (suivi) : ne pas committer ce dernier, et revenir
par `make config_gen_all`.

## Restaurer une copie de production

La chaîne de TODO › Execute › Database › Restore from backup (.zip) :

```bash
./script/database/db_restore.py -d <base>_neutralize --image /chemin/hors/checkout/<sauvegarde>.zip --neutralize --ignore_cache
./script/addons/update_prod_to_dev.sh <base>_neutralize
.venv.erplibre/bin/python script/analyse/check_instance_state.py -d <base>_neutralize --expect copy
```

ou, d'un coup : `make db_restore_prod_client BACKUP=<chemin> [DB=<base>]`.

- `--neutralize` : la neutralisation d'Odoo (actions planifiées, serveurs de
  courriel sortant, fournisseurs de paiement), Odoo 16 et suivants
  seulement.
- `script/database/db_archive_outbound.py -d <base>` liste, puis `--apply`
  archive, les serveurs de courriel entrant et sortant, les sauvegardes
  planifiées et les fournisseurs de paiement, par odoo shell et sans
  installer de module, d'Odoo 8 à 19 : la voie d'une copie d'avant 16.
- `update_prod_to_dev.sh` installe puis désinstalle `user_test`,
  `disable_mail_server`, `disable_payment_provider`, et
  `disable_auto_backup` quand `auto_backup` est installé. Ces modules
  vivent dans `odoo<V>/addons/MathBenTech_development`, qui doit être dans
  `addons_path` ; sinon `check_addons_exist.py` arrête la chaîne.
- `update_addons_all.sh <base>` entre les deux, au besoin.
- Mot de passe maître : quand `admin_passwd` de `config.conf` n'est pas
  `admin`, `db_restore.py` et `db_drop.py` prennent un `MASTER_PWD` exporté
  qu'Odoo accepte, sinon le demandent au terminal. Un agent s'arrête là et
  laisse l'utilisateur lancer la commande.

## Copier, sauvegarder, télécharger

```bash
.venv.erplibre/bin/python script/database/db_duplicate.py -s <source> -d <copie> [--neutralize]   # refuse une copie existante
./odoo_bin.sh db dump <base> /chemin/hors/checkout/<base>.zip                                   # --image NOM écrit dans image_db/
.venv.erplibre/bin/python script/database/list_remote.py --odoo-url <URL>
./script/database/download_remote.sh   # MASTER_PWD, DATABASE_NAME, OUTPUT_FILE_PATH, ODOO_URL dans l'environnement
```

## Migrer entre versions d'Odoo

Un humain lance la migration : TODO › Execute › Code › Update › Upgrade
Odoo - Migration Database. L'état se lit sans rien changer :

```bash
.venv.erplibre/bin/python script/todo/migration_status.py --text
```

Les listes propres à une base vont sous `private/odoo/migration/<base>/`,
ignoré par git. Détail : `script/odoo/migration/README.md`.

Une migration peut tourner sur la grappe PostgreSQL 16 de l'outil (port
5433, `private/postgresql/16`), choisie dans TODO › Configuration ›
PostgreSQL de la migration. Avant un `psql` ou un `pg_dump` sur une de ses
bases : `eval "$(.venv.erplibre/bin/python script/database/migration_cluster.py env)"`.
Détail : `script/database/README.md`.

## Documentation

- `script/database/README.md` : chaque outil et ses options.
- `doc/DEVELOPMENT.md`, section « Move database from prod to dev ».
- `doc/PRODUCTION.md` : restaurer une copie de production sur un serveur.
