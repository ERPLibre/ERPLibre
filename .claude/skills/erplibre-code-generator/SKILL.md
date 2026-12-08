---
name: erplibre-code-generator
description: >-
  Générateur de code ERPLibre : démarrer un module avec new_project.py,
  mettre un module existant sous le générateur et le régénérer en place
  (template, puis code_generator, puis module), l'environnement du
  générateur (config_gen_code_generator, base code_generator, --dev),
  régénérer et vérifier les modules de référence (scénarios, ERPLibre
  studio, git status vide du dépôt -template). À charger avant toute
  génération de module, ou toute modification du générateur ou de ses
  gabarits.
---

# Générateur de code

## Où

- `odoo<V>/addons/TechnoLibre_odoo-code-generator/` : le moteur
  (`code_generator`, `code_generator_*`).
- `odoo<V>/addons/TechnoLibre_odoo-code-generator-template/` : les
  gabarits, les démos et les modules de référence (`code_generator_demo`,
  `code_generator_template_*`, `code_generator_*`, `demo_*`).
- `script/code_generator/new_project.py` : la porte d'entrée en ligne de
  commande.

## Trois sortes de modules

- `code_generator_template_X` lit le module X installé et produit
  `code_generator_X`.
- `code_generator_X` produit le module X.
- `code_generator_demo`, sans suffixe, produit un template : c'est le
  template des templates.

## Règles d'agent

- **Committer le dépôt cible avant toute génération** : la génération
  réécrit les fichiers, seul git les rend.
- Le module `code_generator` refuse de s'installer sans `--dev` et retire
  une contrainte du cœur d'Odoo (`ir_model_fields_name_manual_field`) :
  jamais sur une base de production, toujours sur une base jetable.
  `install_addons_dev.sh` passe `--dev cg`.
- `make addons_install_code_generator_basic` **supprime et recrée** la base
  `code_generator`.

## Démarrer un module, ou régénérer un module existant

```bash
./script/code_generator/new_project.py -d addons/<Org>_<dépôt> -m <module> [--config '<JSON>'] [--keep_bd_alive]
```

- `-d addons/<Org>_<dépôt>` : le script réécrit ce chemin en
  `odoo<V>/addons/<Org>_<dépôt>`. Lui donner `odoo18.0/addons/…` double le
  préfixe et échoue. Le répertoire doit être la racine d'un dépôt git.
- Sur un module qui existe déjà, il le met sous le générateur : il écrit
  `code_generator_template_<module>` et `code_generator_<module>` à côté,
  puis **régénère le module en place**.
- Refus avant d'écrire : le module, son `code_generator_` ou son
  `code_generator_template_` porte une modification non commitée (`-f`
  passe outre et écrase), ou `code_generator_demo` du dépôt `-template`
  n'est pas propre (`-f` ne lève pas ce contrôle).
- `--keep_bd_alive` garde les bases temporaires et leur configuration.

## Environnement du générateur

```bash
make config_gen_code_generator              # config.conf et generate_config.sh : groupes base et code_generator seulement
make addons_install_code_generator_basic    # recrée la base code_generator, installe code_generator
make run_code_generator                     # ./run.sh --database code_generator
make config_gen_all                         # retour à la configuration normale
```

`script/generate_config.sh` est suivi : ne pas committer la version réduite.

## Vérifier : un scénario réussit quand il ne change rien

Chaque scénario régénère des modules de référence dans le dépôt
`-template` ; il passe quand `git status` de ce dépôt reste vide. Le dépôt
`-template` doit donc être commité ou remisé d'abord.

```bash
make test_odoo_scenario S=<nom>        # un nom de script/test/config_testcase.odoo<V>.json
make test_full_fast                    # tous les scénarios, en parallèle ; supprime puis recrée la base test
./script/test/run_odoo_scenarios.sh --failed   # les seuls en échec la fois précédente
./script/test/run_odoo_scenarios.sh --purge    # bases test_scn_* et test_demo_* laissées, après confirmation
make clean_code_generator_template     # annule les changements qui ne sont qu'une date
```

Le menu TODO › Execute › Test › ERPLibre studio lance ces mêmes scénarios.

## Commentaires du code produit

La règle `.claude/rules/04-code-conventions.md` vaut pour le code généré :
le code pour sujet, rien d'identifiant. Un module régénéré à partir d'une
base hérite de ses données : relire ses commentaires et docstrings avant de
committer. `check_comment_hygiene.py` ne lit aucun chemin qui contient
`/addons/` : il ne voit donc jamais un module généré.

## Documentation

`doc/CODE_GENERATOR.md` : chaque type de module, les cibles `make` par
exemple, et ce qui décide qu'un test passe.
