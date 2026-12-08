<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->

<!-- [en] -->
# Porting the code of Odoo modules

`port_module.py` ports the code of Odoo modules from one version to a target
version. It chains two tools for each module:

1. the OCA `odoo-module-migrator` (`script/OCA_odoo-module-migrator`), from
   `--from` to `--to`: the tool walks the intermediate versions itself;
2. when the target is 18.0 or above and the source 17.0 or below, the
   `upgrade_code` scripts of Odoo 18 (`odoo18.0/odoo/odoo/upgrade_code/`,
   today `17.5-01-tree-to-list`), run standalone with the Odoo 18 venv and
   limited to the module. The examples of that folder are never run.

```bash
# Show what would change, write nothing
.venv.erplibre/bin/python script/migration/port_module.py \
  --from 16.0 --to 18.0 --dry-run odoo18.0/addons/<repository>
# Port in place, then review with git diff and commit yourself
.venv.erplibre/bin/python script/migration/port_module.py \
  --to 18.0 --modules my_module,other_module odoo18.0/addons/<repository>
# Without argument in a terminal: a form asks for everything; TODO ›
# Execute › Code › Port Odoo modules (code only) opens it
.venv.erplibre/bin/python script/migration/port_module.py
```

A path is a module directory or an addons directory, whose subdirectories
carrying a `__manifest__.py` are all ported; `--modules` keeps only the named
ones. Without `--from`, the source version is read in each manifest
(`16.0.1.0.0` → `16.0`); modules that disagree, or whose version does not
start with an Odoo series, are refused.

In the form, **Browse…** beside the other paths opens TODO's directory
browser (`script/todo/todo_file_browser.py`) over the suspended form: `..`
goes up, `.` picks the current directory, `q`, Escape or Ctrl+C cancels the
browser only. The pick is appended to the field, unless it is already there
or its name holds a comma, the field's separator. The browser opens beside
the last directory typed in the field, else in `odoo<source>/addons`, else
in `odoo<target>/addons`.

- `--dry-run` ports a temporary copy of each module and prints the unified
  diff between the module and its ported copy. The migrator has no dry-run
  mode, and `upgrade_code --dry-run` would not see what the migrator wrote
  first: only a copy shows what both steps change together.
- Without `--dry-run`, the module is ported in place, and its git tree must be
  clean: the port is reviewed with `git diff`. A path that its repository
  ignores, such as `odoo<V>/addons/addons` in ERPLibre, is not tracked and is
  refused too. `--force` ports a dirty or untracked module anyway.
- Nothing is committed by default. `--commit` commits each step that changed
  a module, in the module's repository (`[MIG] <module>: Migration to 18.0`,
  then one commit per `upgrade_code` script); it needs a clean tree, even with
  `--force`, and a branch: on a detached HEAD, the message gives the
  `script/git/manifest_repo.py branch` command to type. `--dry-run` and
  `--commit` together are refused.
- `--copy-to DIR` first replaces `DIR/<module>` with a copy of the module, then
  ports the copy: it moves a module from the `odoo<V>.0/addons/<repository>`
  tree to the next version's. TODO › Code › Upgrade Module uses it for each
  version bump, then commits with `script/code/git_commit_migration_addons_path.py`.
- `--jobs N` ports N modules at once; `--json` prints the full report.

The report lists, for each module and each step, the files added, removed or
modified, then the migrator's warnings and errors: what is left to do by hand
(a renamed method, a removed dependency, a field to drop from a view). The exit
code is 0 when every step passed, 1 when a step failed, 2 when the port was
refused before writing anything, 130 after Ctrl+C: the modules not started yet
are left untouched, and the step that Ctrl+C stopped is never committed.

When the migrator is missing, the message says what to type from the ERPLibre
root: `make repo_configure_all` clones it (it comes from
`manifest/git_manifest_erplibre_odoo_dev.xml`), and
`cd script/OCA_odoo-module-migrator && python3 -m venv .venv && .venv/bin/pip
install -r requirements.txt` creates its venv. `--migrator-python` points to
another interpreter that has its requirements.

<!-- [fr] -->
# Porter le code de modules Odoo

`port_module.py` porte le code de modules Odoo d'une version vers une version
cible. Il enchaîne deux outils pour chaque module :

1. le `odoo-module-migrator` de l'OCA (`script/OCA_odoo-module-migrator`), de
   `--from` à `--to` : l'outil parcourt lui-même les versions intermédiaires ;
2. quand la cible est 18.0 ou plus et la source 17.0 ou moins, les scripts
   `upgrade_code` d'Odoo 18 (`odoo18.0/odoo/odoo/upgrade_code/`, aujourd'hui
   `17.5-01-tree-to-list`), lancés seuls avec le venv d'Odoo 18 et bornés au
   module. Les exemples de ce dossier ne sont jamais joués.

```bash
# Montrer ce qui changerait, ne rien écrire
.venv.erplibre/bin/python script/migration/port_module.py \
  --from 16.0 --to 18.0 --dry-run odoo18.0/addons/<dépôt>
# Porter en place, puis relire par git diff et commiter soi-même
.venv.erplibre/bin/python script/migration/port_module.py \
  --to 18.0 --modules mon_module,autre_module odoo18.0/addons/<dépôt>
# Sans argument dans un terminal : un formulaire demande tout ; TODO ›
# Execute › Code › Porter des modules Odoo (code seulement) l'ouvre
.venv.erplibre/bin/python script/migration/port_module.py
```

Un chemin est un dossier de module ou un dossier d'addons, dont tous les
sous-dossiers portant un `__manifest__.py` sont portés ; `--modules` ne garde
que ceux qu'il nomme. Sans `--from`, la version source se lit dans chaque
manifeste (`16.0.1.0.0` → `16.0`) ; des modules en désaccord, ou dont la
version ne commence pas par une série d'Odoo, sont refusés.

Dans le formulaire, **Parcourir…**, à côté des autres chemins, ouvre le
navigateur de dossiers de TODO (`script/todo/todo_file_browser.py`) par-dessus
le formulaire suspendu : `..` remonte, `.` choisit le dossier courant, `q`,
Échap ou Ctrl+C n'annule que le navigateur. Le choix s'ajoute au champ, sauf
s'il y est déjà ou si son nom porte une virgule, le séparateur du champ. Le
navigateur s'ouvre à côté du dernier dossier saisi dans le champ, sinon dans
`odoo<source>/addons`, sinon dans `odoo<cible>/addons`.

- `--dry-run` porte une copie temporaire de chaque module et imprime le diff
  unifié entre le module et sa copie portée. Le migrateur n'a pas de mode à
  blanc, et `upgrade_code --dry-run` ne verrait pas ce que le migrateur a
  écrit avant lui : seule une copie montre ce que les deux étapes changent
  ensemble.
- Sans `--dry-run`, le module est porté en place, et son arbre git doit être
  propre : le portage se relit par `git diff`. Un chemin que son dépôt ignore,
  tel `odoo<V>/addons/addons` dans ERPLibre, n'est pas suivi et se refuse
  aussi. `--force` porte quand même un module modifié ou hors git.
- Rien n'est commité par défaut. `--commit` commite chaque étape qui a changé
  un module, dans le dépôt du module (`[MIG] <module>: Migration to 18.0`,
  puis un commit par script `upgrade_code`) ; il exige un arbre propre, même
  avec `--force`, et une branche : sur une HEAD détachée, le message donne la
  commande `script/git/manifest_repo.py branch` à taper. `--dry-run` et
  `--commit` ensemble sont refusés.
- `--copy-to DOSSIER` remplace d'abord `DOSSIER/<module>` par une copie du
  module, puis porte la copie : c'est le passage d'un module de l'arbre
  `odoo<V>.0/addons/<dépôt>` à celui de la version suivante. TODO › Code ›
  Mise à jour de module s'en sert à chaque palier, puis commite par
  `script/code/git_commit_migration_addons_path.py`.
- `--jobs N` porte N modules à la fois ; `--json` imprime le rapport complet.

Le rapport liste, pour chaque module et chaque étape, les fichiers ajoutés,
retirés ou modifiés, puis les avertissements et les erreurs du migrateur : ce
qui reste à faire à la main (une méthode renommée, une dépendance retirée, un
champ à enlever d'une vue). Le code de sortie vaut 0 quand toutes les étapes
ont passé, 1 quand une étape a échoué, 2 quand le portage a été refusé avant
toute écriture, 130 après un Ctrl+C : les modules pas encore commencés restent
intacts, et l'étape que Ctrl+C arrête n'est jamais commitée.

Quand le migrateur manque, le message dit quoi taper depuis la racine
d'ERPLibre : `make repo_configure_all` le clone (il vient de
`manifest/git_manifest_erplibre_odoo_dev.xml`), et
`cd script/OCA_odoo-module-migrator && python3 -m venv .venv && .venv/bin/pip
install -r requirements.txt` crée son venv. `--migrator-python` désigne un
autre interpréteur qui porte ses requis.
