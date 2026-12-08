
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