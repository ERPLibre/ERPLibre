---
name: erplibre-commands
description: Commandes ERPLibre — changer de version Odoo, lancer/tester une instance, opérations base de données, tester un module précis avec couverture, formatage, Docker, Google Repo, installation. À charger dès qu'une commande make ou un script du dépôt est nécessaire.
---


## Changement de version Odoo
```bash
make switch_odoo_18          # Passer à Odoo 18 (défaut)
make switch_odoo_17          # Passer à Odoo 17
make switch_odoo_16          # Passer à Odoo 16
make switch_odoo_15          # Passer à Odoo 15
make switch_odoo_14          # Passer à Odoo 14
make switch_odoo_13          # Passer à Odoo 13
make switch_odoo_12          # Passer à Odoo 12
make switch_odoo_16_update   # Passer + mettre à jour les dépendances
```

## Exécution
```bash
make run                     # Lancer Odoo (port 8069)
make run_test                # Lancer avec la DB "test"
./run.sh -d ma_base          # Lancer avec une DB spécifique
./odoo_bin.sh [args]         # Exécuter odoo-bin directement
```

## Base de données
```bash
make db_create_db_test                        # Créer la DB "test"
make db_clone_test_to_test2                   # Cloner test -> test2
./script/database/db_restore.py --database NOM --image IMAGE
./script/addons/install_addons_dev.sh DB module1,module2
./script/addons/update_addons_all.sh DB
```

## Tests
### Unitaires python (rapides, sans base de données)
```bash
make test_unit                            # tout ce qui tourne sans DB ni Odoo
make test_unit_file F=test/test_qemu_motd.py   # un seul fichier
```
Ils lisent le code et exécutent les fragments de shell générés par `todo.py`,
avec `sudo`, `pgrep` et `pkill` bouchonnés — quelques secondes. Le lanceur
annonce sa dépendance à `mobile/erplibre_home_mobile` : absent, les tests du
transfert mobile se déclarent ignorés au lieu de passer en silence.

```bash
./script/test/run_unit_test.sh --coverage      # + couverture (make test_unit_coverage)
./script/test/run_unit_test.sh -k MOTIF        # seulement les tests dont le nom contient MOTIF
./script/test/run_unit_test.sh --ordre-aleatoire   # ordre mélangé, graine imprimée
.venv.erplibre/bin/python script/test/couverture_tui.py   # suivi de la couverture
```
`--coverage` mesure script/, long_test/ et docker/, sous-processus Python
compris, et ajoute le passage à l'historique
(`~/.cache/erplibre/couverture/erplibre/`). TODO › Exécution ›
Développement › [11] Couverture regroupe la TUI, les passages mesurés et le
rapport HTML.

### Suite complète (base de données requise)
```bash
make test                    # Tests de base + format
make test_full_fast          # Scénarios du générateur de code, en parallèle
make test_full_fast_coverage # Avec couverture des modules Odoo
make open_test_coverage JEU=odoo   # Ouvrir le rapport HTML (JEU=erplibre : suite unitaire ; sans JEU : htmlcov/)
make test_odoo_scenario S=demo_test   # Un seul scénario
```
Les scénarios passent par `script/test/run_odoo_scenarios.sh` (même moteur
que la suite unitaire : délai, Ctrl+C qui supprime les bases du passage,
`--tui`, `--failed`, `--junit`). Les scénarios sont décrits dans
`script/test/config_testcase.odoo<version>.json`, validé au chargement.

### Tester un module spécifique
```bash
# 1. Supprimer la DB de test et lancer les tests du module
./odoo_bin.sh db drop --if-exists test_mon_module
./test.sh -d test_mon_module --db-filter test_mon_module -i mon_module

# 2. Lancer un fichier de test précis
./odoo_bin.sh db drop --if-exists test_mon_module
./script/addons/install_addons_dev.sh test_mon_module mon_module
./test.sh -d test_mon_module --db-filter test_mon_module -i mon_module \
  --test-file=addons/MON_REPO/mon_module/tests/test_mon_fichier.py

# 3. Avec couverture de code
./.venv.erplibre/bin/coverage erase
./odoo_bin.sh db drop --if-exists test_mon_module
./test.sh -d test_mon_module --db-filter test_mon_module -i mon_module
./.venv.erplibre/bin/coverage combine -a
./.venv.erplibre/bin/coverage report -m
./.venv.erplibre/bin/coverage html
```

> `test.sh` est un alias de `run.sh` avec `ODOO_MODE_TEST=true --workers 0`.
> `dev.sh` lance `run.sh` avec `ODOO_MODE_DEV=true` : HTTP et workers de
> `config.conf`, limites de temps et de mémoire levées. `run.sh` seul, la
> production, ne force rien par-dessus `config.conf`.


## Formatage du code
```bash
make format                  # Fichiers à commiter uniquement
make format_all              # Tout formater (parallèle)
make test_format             # Vérifier les dépôts du générateur de code

# Un dépôt d'addons : la norme qu'il déclare, à la version d'outil qu'il fige
./.venv.erplibre/bin/python script/maintenance/format_addon.py --explain odoo18.0/addons/<dépôt>
./.venv.erplibre/bin/python script/maintenance/format_addon.py --check <chemin>...
```

L'outillage (`script/`, `test/`) suit ruff réglé par `.ruff.toml`. Un dépôt
d'addons, ou tout dépôt git séparé du checkout (clone Google Repo sous
`script/` ou `mobile/`), suit son `.pre-commit-config.yaml` (hooks ruff,
black, isort), sinon sa configuration ruff ; chaque outil tourne dans un venv
à sa version, sous `~/.cache/erplibre/format_tools/`, installé à la première
utilisation. Sans norme déclarée, seules les lignes modifiées reçoivent le
profil OCA (`conf/ruff.addons.toml`). Du cœur d'Odoo, seuls les fichiers
indexés ou nommés : son Python n'est jamais formaté (lint en `--check`
seulement), son JavaScript passe par son propre `addons/web/tooling`
(eslint + prettier, versions de `conf/eslint.coeur.toml`), le reste jamais.

JS, TS, CSS, SCSS, HTML et XML : l'outillage et les dépôts d'addons gardent
`prettier.sh` et `prettier_xml.sh` (options d'ERPLibre). Un dépôt git
séparé suit le `.prettierrc*` (ou `prettier.config.*`, ou la clé `prettier`
de son `package.json`) qu'il déclare, à la version que son `package.json`
fige, sinon celle de `node_modules` ; sans configuration, rien n'est
réécrit.

## Docker
```bash
make docker_run_daemon       # Lancer en production
make docker_build_odoo_18    # Builder l'image Odoo 18
```

## Google Repo (gestion multi-dépôts)
```bash
make repo_show_status        # Statut de tous les dépôts addons
make repo_configure_all      # Configurer tous les dépôts
make repo_do_stash           # Stash tous les dépôts
.venv.erplibre/bin/repo sync # Synchroniser les dépôts
```

## Installation
```bash
make install_os              # Dépendances système
make install_odoo_18         # Installer Odoo 18 complet
```

# Tester un seul module Odoo

./run.sh -d test --log-level=test --test-enable --stop-after-init -i nom_module

# Tester un fichier de test spécifique
./run.sh -d test --log-level=test --test-enable --stop-after-init --test-file chemin/vers/test.py
