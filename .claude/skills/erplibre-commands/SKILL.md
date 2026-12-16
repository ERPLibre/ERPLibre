---
name: erplibre-commands
description: >-
  Commandes ERPLibre pour travailler sur le code : changer de version Odoo,
  lancer une instance (run.sh, dev.sh, test.sh) sans bloquer ni tuer celle
  de l'utilisateur, installer, mettre à jour ou désinstaller un module,
  tester un module (tags, fichier, couverture, navigateur), lancer la suite
  unitaire, formater, commiter dans un dépôt d'addons, porter un module
  vers Odoo 18, travailler dans un worktree, et quelle commande remplace un
  menu TODO. À charger dès qu'une commande make ou un script du dépôt est
  nécessaire. Restaurer une base : erplibre-database. Dépôts, manifestes,
  gel : erplibre-git-repo. Client ou private/ : erplibre-private-project.
---

# Travailler sur le code

## Règles d'agent

- TODO (`./todo.sh`, `make`, `make todo`) est un menu interactif : un agent
  ne le pilote pas, il lance la commande que le menu lance (table en bas).
- Toujours nommer la base. `make run` et `./run.sh` sans argument ouvrent un
  sélecteur qui attend un terminal ; sous l'outil Bash, Odoo démarre alors
  sur toutes les bases et ne rend jamais la main. `make repo_pull` pose des
  questions, lui aussi.
- Ne jamais libérer 8069 ni 8072 : c'est l'instance de l'utilisateur.
  Prendre d'autres ports (voir Lancer).
- Une cible inconnue se lit avant de se lancer : `make -n <cible>`. Les
  cibles qui suppriment une base sont dans erplibre-database.
- Version active : `cat .odoo-version`. Venv d'Odoo :
  `.venv.$(cat .erplibre-version)`. Venv de l'outillage : `.venv.erplibre`.
- Les dépôts d'addons sont sous `odoo$(cat .odoo-version)/addons/<Org>_<dépôt>/`.
  Il n'y a pas de dossier `addons` à la racine du checkout.
- Un projet de client vit dans `private/` : ses cibles make
  (`private/make.private.Makefile`, inclus par le `Makefile`), ses instances
  TODO (`private/todo/todo_override.json`), son manifeste privé
  (`private/manifest/`). C'est le seul endroit qui peut porter une donnée de
  client, et il ne se commite que sur un dépôt privé : lire `git remote -v`
  avant. Ses modules démarrent dans `odoo<V>/addons/addons` ; sa sauvegarde
  reste hors du checkout. Le détail : erplibre-private-project.
- Un commit d'ERPLibre se fait sur une branche `dev/<nom>`, fusionnée dans
  master par `git merge --no-ff`. Le hook pre-commit refuse un commit fait
  sur master. Convention du message : `.claude/rules/04-code-conventions.md`.

## Version d'Odoo

```bash
make switch_odoo_18          # 12 à 18 : change de version, puis make config_gen_all
make switch_odoo_18_update FREEZE=1   # idem, et régénère le manifeste puis repo sync ; Poetry n'est pas touché
```

Lire le mode du checkout avant `switch_odoo_<V>_update` (erplibre-git-repo) :
`FREEZE=1` sur un checkout gelé, rien sur un checkout en mode branches. Sans
`FREEZE=1`, le manifeste régénéré n'est pas gelé et le repo sync passe chaque
dépôt en mode branches, ce qui **dégèle** un checkout gelé.

`config_gen_all` réécrit `config.conf` et `script/generate_config.sh` (suivi) :
committer ce dernier seulement si la liste des dépôts publics a vraiment changé.

## Lancer une instance

```bash
ss -ltn | grep -E ':(8069|8072)\b'                        # ports déjà pris ?
./dev.sh -d <base> --http-port 8169 --gevent-port 8172    # en arrière-plan (run_in_background)
./script/process/kill_process_by_port.py 8169 --dry-run   # ce qu'un arrêt tuerait
```

- `run.sh` : production, rien par-dessus `config.conf`.
- `dev.sh` : HTTP et workers de `config.conf`, limites de temps et de mémoire levées.
- `test.sh` : `--workers 0`, `--test-enable --no-http --stop-after-init
  --log-level=test`, limites levées.
- `--dev cg` (posé par `install_addons_dev.sh`) ne recharge PAS qweb ni le
  XML ; pour cela, `--dev xml`.

## Boucle d'un addon

```bash
./script/addons/install_addons.sh <base> mod1,mod2       # -i ET -u, sans HTTP, s'arrête après
./script/addons/install_addons_dev.sh <base> mod1,mod2   # idem, --dev cg et mémoire haute
./script/addons/uninstall_addons.sh <base> mod1,mod2     # et ce qui en dépend
./script/addons/reinstall_addons.sh <base> mod1
./script/addons/update_addons_all.sh <base>              # -u all
./odoo_bin.sh shell -d <base>
./odoo_bin.sh scaffold <nom> odoo$(cat .odoo-version)/addons/<dépôt>/
./script/addons/check_addons_exist.py -m mod1,mod2       # 1 : absent, 2 : en double
```

## Tester un module

`script/test/test_module.py` porte la chaîne entière sur une base jetable
`test_<module>` (restaurée depuis l'image de base, donc vite) :
`db_restore.py`, `install_addons.sh`, `test.sh` sur un port HTTP libre,
puis `db_drop.py` sauf `--keep`, même après un échec ou un Ctrl+C. Il
refuse une base à laquelle une session est connectée. Le code de sortie est
celui des tests. TODO › Execute › Test › Test a module en ouvre le
formulaire.

```bash
.venv.erplibre/bin/python script/test/test_module.py <module> --log-level test
.venv.erplibre/bin/python script/test/test_module.py <module> --test-tags /<module>:<Classe>.<méthode>
.venv.erplibre/bin/python script/test/test_module.py <module> --test-file odoo$(cat .odoo-version)/addons/<dépôt>/<module>/tests/test_x.py
```

- Toujours nommer le module : sans lui, au terminal, il ouvre un formulaire
  Textual qui attend ; hors terminal, il imprime l'usage et sort en 2.
  `--mode install`, `--extra m1,m2`, `--db`, et tout ce qui suit `--` passe
  à Odoo : `--help` les donne toutes.
- Couverture : `--coverage` fait passer odoo-bin sous `coverage run -p`
  (`ODOO_MODE_COVERAGE=true`) ; sans lui le rapport est vide ou périmé.
  ```bash
  ./.venv.erplibre/bin/coverage erase
  .venv.erplibre/bin/python script/test/test_module.py <module> --coverage
  ./.venv.erplibre/bin/coverage combine -a && ./.venv.erplibre/bin/coverage report -m
  ```
- Navigateur (tours, hoot, `HttpCase`) : sans Chrome ni `websocket-client`,
  chaque test lève SkipTest et la passe reste VERTE. `make install_browser_test`
  pose le navigateur. Détail : `doc/RUN.md`, section des tests navigateur.

## Suite unitaire de l'outillage (sans base)

```bash
make test_unit                          # tout test/test_*.py
make test_unit_file F=test/test_<nom>.py
make test_unit_changed REF=master       # ce qu'un changement peut toucher
make test_unit_failed                   # les fichiers en échec au passage précédent
./script/test/run_unit_test.sh -k MOTIF
```

Un test qui crée de vraies machines va dans `long_test/`, pas dans `test/`.
Détail : `script/test/README.md`.

## Format et hygiène

```bash
make format                                                     # les fichiers à commiter
./.venv.erplibre/bin/python script/maintenance/format_addon.py --explain odoo18.0/addons/<dépôt>
python3 script/analyse/check_comment_hygiene.py --staged        # ne lit aucun chemin contenant /addons/
python3 script/analyse/shellcheck_files.py -z | xargs -0 shellcheck -S error   # barrière de .github/workflows/shellcheck.yml ; shellcheck de la CI : pip install shellcheck-py==0.11.0.1 dans un venv
./.venv.erplibre/bin/python script/analyse/check_view_type_tree.py   # <tree> restants, supprimés en 18
./.venv.erplibre/bin/python script/analyse/check_module_dependency.py -d <base> --no-tui   # dépendances des modules, en texte, lecture seule
```

Tout script shell commence par `#!/usr/bin/env bash`, bibliothèques sourcées comprises : le shebang dit le dialecte à ShellCheck et au lecteur, et un fichier sourcé reste en mode 644.

L'outillage (`script/`, `test/`) suit `.ruff.toml` à 88 colonnes ; un dépôt
d'addons suit la norme qu'il déclare (`format_addon.py --explain`).

## Commiter dans un dépôt d'addons

Le clone du dépôt vit dans le checkout principal (un worktree d'ERPLibre
n'a pas `odoo<V>/addons`). Sur un checkout gelé, il est en HEAD détachée :
un commit qui y est fait est perdu de vue au repo sync suivant. Brancher
d'abord :

```bash
.venv.erplibre/bin/python script/git/manifest_repo.py branch odoo18.0/addons/<dépôt> dev/<nom>
```

Aucun hook ne tourne dans un dépôt sous `odoo<V>/addons/` : ni la convention
ni `Assisted-by` n'y sont vérifiés.

```bash
python3 script/git/commit_convention.py odoo18.0/addons/<dépôt> --explain   # erplibre, oca ou odoo
python3 script/git/hooks/commit-msg <fichier_message>                       # vérifier à la main (classe erplibre)
```

Classe odoo ou oca : skill `odoo-git`.

## Porter un module vers Odoo 18

`script/migration/port_module.py` enchaîne l'odoo-module-migrator de l'OCA
puis, pour une cible 18.0 ou plus, `upgrade_code` d'Odoo 18 :

```bash
.venv.erplibre/bin/python script/migration/port_module.py --from 16.0 --to 18.0 --dry-run odoo18.0/addons/<dépôt>
.venv.erplibre/bin/python script/migration/port_module.py --to 18.0 --modules <module> odoo18.0/addons/<dépôt>
```

- `--dry-run` porte une copie et affiche le diff : rien n'est écrit. Sans
  lui, le module est porté en place et son arbre git doit être propre,
  pour relire le portage par `git diff`.
- Rien n'est commité sans `--commit` : un agent ne le passe que si
  l'utilisateur le demande.
- Le rapport liste ce qui reste à faire à la main. Sortie 0 tout a passé,
  1 une étape a échoué, 2 refus avant toute écriture, 130 Ctrl+C.
- Toutes les options : `--help`, et `script/migration/README.md`.

En 18, les vues `tree` deviennent `list` : migrer le module, pas le générateur.

## Worktree

TODO › Execute › Git repository › Worktrees crée le worktree À CÔTÉ du
checkout (`~/git/erplibre` et `dev/x` donnent `~/git/erplibre_x`), jamais
dedans. Un worktree ne porte que les fichiers suivis : ni venv, ni
`odoo<V>/addons`, ni `config.conf`, ni les fichiers de version, ni la partie
ignorée de `private/`.

- Suite unitaire : lier `.venv.erplibre` et copier `.odoo-version`,
  `.erplibre-version`, `.poetry-version`, `.python-odoo-version` depuis le
  checkout principal. Les tests qui lisent les modules d'Odoo y échouent
  faute d'`odoo<V>/`, sans que ce soit une régression : les relancer dans
  le checkout principal avant de conclure.
- Une instance Odoo exige le checkout principal.
- Les hooks et `check_comment_hygiene.py` lisent
  `<racine>/private/noms_interdits.txt`, absent d'un worktree : sans lui,
  aucun nom de client n'est reconnu, sans avertissement. Copier ce fichier
  du checkout principal dans `private/` du worktree. Garder
  `core.hooksPath` relatif (`script/git/hooks`) : un chemin absolu vers le
  checkout principal fait relire au rapport d'hygiène les fichiers de ce
  checkout-là, pas ceux qu'on commit.

## TODO → commande

| Menu TODO | Commande |
|---|---|
| Execute › Run (instance de la configuration) | `make <makefile_cmd>` (la cible `makefile_cmd` de l'instance dans `script/todo/todo.json`), puis `./dev.sh -d <base> --http-port 8169 --gevent-port 8172` en arrière-plan |
| Execute › Test › Test a module | la chaîne de « Tester un module » |
| Execute › Code › Port Odoo modules (code only) | `script/migration/port_module.py` sans argument, son formulaire (« Porter un module vers Odoo 18 ») |
| Execute › Test › ERPLibre unit tests | `make test_unit` |
| Execute › Test › ERPLibre studio | `make test_odoo_scenario S=<nom>` (erplibre-code-generator) |
| Execute › Database | `script/database/` (erplibre-database) |
| Execute › Git repository | `script/git/manifest_repo.py`, `script/git/repo_pull.py` (erplibre-git-repo) |
| Execute › Code › Update › Upgrade Odoo - Migration Database | humain seulement ; état en lecture : `.venv.erplibre/bin/python script/todo/migration_status.py --text` |
