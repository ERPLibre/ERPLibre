---
name: erplibre-doc-i18n
description: >-
  Documentation bilingue ERPLibre (mmg, fichiers .base.md, CHANGELOG,
  README, doc/) et internationalisation du CLI TODO et des scripts
  (todo_i18n.py, t(), clés TRANSLATIONS en phrase anglaise). À charger
  pour rédiger, corriger ou régénérer de la documentation, écrire une
  entrée du changelog, ou ajouter une chaîne traduisible à un script.
---

# Documentation bilingue et i18n

## Documentation : mmg

Les sources sont les `.base.md`. `mmg` en génère `FICHIER.md` (anglais) et
`FICHIER.fr.md` (français). **Ne jamais modifier un `.md` ou `.fr.md`
généré** : la modification est perdue à la génération suivante.

Marqueurs :

- `<!-- [en] -->`, `<!-- [fr] -->` : le texte de chaque langue.
- `<!-- [common] -->` : ce qui va aux deux sorties (blocs de code, titres de
  version du changelog).
- `<!-- [ignore] -->`, et tout marqueur inconnu : le texte qui suit ne va
  dans aucune sortie. Un marqueur inconnu fait échouer `--validation-only`.

En-tête obligatoire :

```
<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->
```

```bash
.venv.erplibre/bin/mmg --yes doc/<X>.base.md             # un fichier
.venv.erplibre/bin/mmg --validation-only -vv doc/<X>.base.md
make doc_markdown                                        # tous
```

`make doc_markdown` exclut les venvs, `odoo*`, `.repo/`, `node_modules/`,
`mobile/` et les clones de l'extension GNOME et du Stream Deck sous
`script/` : ce sont d'autres dépôts. Committer le `.base.md` avec la paire
générée.

## Le changelog

`CHANGELOG.base.md`, sous `## [Unreleased]`, dans la section qui convient
(Added / Ajouté, Changed / Modifié, Fixed / Corrigé, Removed / Retiré,
Security / Sécurité). Les puces anglaises sous `[en]`, les françaises sous
`[fr]`, dans le même ordre. Une puce dit ce que le logiciel FAIT ou REFUSE
désormais, pour qui n'était pas sur la branche ; rien d'identifiant. Règles
complètes : `conf/template_claude_commands_git_prepare_merge.md`, section
« The changelog entry ».

## i18n des scripts : t()

`script/todo/todo_i18n.py` porte `TRANSLATIONS` et `t()`, importé par le
CLI TODO et par de nombreux scripts de `script/`.

**La clé est la phrase anglaise elle-même** : qui lit le code comprend le
message sans aller chercher sa traduction, et `t()` rend la clé quand
l'entrée manque, donc l'utilisateur lit encore de l'anglais. Les clés en
snake_case qui existent restent ; une nouvelle clé est une phrase.

1. Ajouter `"Phrase in English": {"fr": "…", "en": "Phrase in English"}`
   dans `TRANSLATIONS`.
2. Remplacer la chaîne en dur par `t("Phrase in English")` dans le fichier
   de `script/` qui l'affiche.
3. Une entrée de `script/todo/todo.json` peut porter `prompt_description_key`,
   résolue par `t()`.

Mêmes champs `{nom}` dans les deux langues ; pas de clé en double (la
seconde écrase la première). Les deux se vérifient :

```bash
make test_unit_file F=test/test_todo_i18n.py
make test_unit_file F=test/test_i18n_duplicates.py
```

Pour ajouter une commande au menu TODO : `/todo_add_command`.

## Langue du CLI

`get_lang()` lit d'abord `EL_LANG` dans `env_var.sh`, puis la variable
d'environnement, puis prend `fr`. `env_var.sh` est un fichier SUIVI qui
porte déjà `EL_LANG` : la question de langue que TODO pose à la première
exécution ne s'affiche donc jamais, et un `export EL_LANG=en` reste sans
effet. TODO › Configuration › Langue réécrit `env_var.sh` : ne pas
committer ce changement.

## Hors de cette skill

- Traductions d'un module Odoo : `./odoo_bin.sh i18n --help` (module
  `erplibre_odoo_cli_base`).
- Extension GNOME : `make extension_i18n_compile`.
