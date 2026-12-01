
# Migration

Exécutez ce script lors de la migration de base de données. Exemple :

```bash
source ./.venv.odoo15.0_python3.8.20/bin/activate && cat ./script/odoo/migration/fix_migration_odoo140_to_odoo150.py | ./odoo15.0/odoo/odoo-bin shell -d DATABASE
```

Consultez [uninstall_module_list_odoo140_to_odoo150.txt](uninstall_module_list_odoo140_to_odoo150.txt)

## Listes de modules à désinstaller

Avant une montée de version, la migration désinstalle les modules listés dans
`uninstall_module_list_odoo<depuis>_to_odoo<vers>.txt`. Deux emplacements sont
lus, le privé d'abord, puis fusionnés (doublons éliminés) :

1. `private/odoo/migration/<base>/uninstall_module_list_odooXX0_to_odooYY0.txt`
   — propre à UNE base de données, non versionné. Les modules à supprimer
   dépendent des données : c'est ici que va la quasi-totalité des entrées.
2. `script/odoo/migration/uninstall_module_list_odooXX0_to_odooYY0.txt`
   — valeurs par défaut partagées, versionnées, valables pour toute base.

Syntaxe : un module par ligne, avec une justification après `#`. Les virgules et
plusieurs noms par ligne sont acceptés ; lignes vides et commentaires pleine
ligne sont ignorés. Un module sans raison est signalé à l'exécution : supprimer
un module est une décision qui doit pouvoir être relue plus tard.

```
queue_job                        # blocks 12->13, trigger queue_job_notify
mgmtsystem_hazard                # not ported to 13.0
web_syncer                       # dropped upstream
```

## Rapport de migration du site web

À la fin d'une migration, TODO propose un rapport HTML destiné aux responsables
du site. Il compare le site entre la première et la dernière version, page par
page :

- captures pleine page, en-tête et pied de page compris, sur bureau (1366 px)
  et mobile (500 px : Firefox ne descend pas plus bas, et c'est déjà la
  disposition téléphone de Bootstrap) ;
- l'état de chaque page : ajoutée, supprimée, déplacée, modifiée, inchangée,
  en erreur ;
- ce qui a changé dans le texte, le titre, la description, les titres `h1`, les
  formulaires, les liens et images cassés, et l'apparence, et le texte devenu
  presque invisible sur son fond (contraste WCAG sous 1,5) ;
- le contenu de démonstration d'Odoo qu'un gabarit par défaut a ramené
  (`+1 555-555-5556`) ;
- les menus, les redirections 301 à créer, les modules sans successeur, et ce
  que chaque version a fait des personnalisations du site ;
- pour chaque page, sa capture à chaque version intermédiaire et la première où
  elle a changé (`--no-hops` les saute) ;
- la première page de chaque application du back-office, avec l'utilisateur
  test de la base neutralisée (`--no-backoffice` la saute) ;
- la palette du thème de la première version face à celle de la dernière : la
  migration convertit les classes de couleur des blocs, pas les couleurs.

Chaque base est servie par l'Odoo de sa propre version, démarré depuis son
venv : la version active du checkout n'importe pas. Le rapport s'écrit dans
`private/odoo/migration/<base source>/report_migration/index.html`, ses
captures dans `images/` et ses données dans `report.json`.

```bash
./script/odoo/migration/report_migration.py -s <base_12> -t <base_12>_upgrade_19
./script/odoo/migration/report_migration.py --apply-redirects private/odoo/migration/<base_12>/report_migration/report.json
./script/odoo/migration/report_migration.py --restore-pages private/odoo/migration/<base_12>/report_migration/report.json --path /aboutus --apply
./script/odoo/migration/report_migration.py --restore-theme private/odoo/migration/<base_12>/report_migration/report.json --apply
```