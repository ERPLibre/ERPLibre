# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## ERPLibre Multi-Version Odoo Platform

## Projet

ERPLibre est un fork communautaire d'Odoo Community Edition (OCE) supportant les versions 12 à 18.
Version actuelle : **1.8.0** | Licence : **AGPL-3.0+**
Version Odoo par défaut : **18.0** (support officiel ERPLibre 1.8.0)

## Points d'attention pour Claude

- Toujours vérifier la version Odoo active avant de modifier du code (`cat .odoo-version`)
- Les addons sont dans `odoo<version>/addons/<Org>_<dépôt>/`, clonés par
  Google Repo — ne pas modifier la structure des dépôts. Il n'y a pas
  d'`addons/` à la racine. `odoo<version>/addons/addons`, ignoré par git, est
  toujours dans addons_path
- Le venv Odoo actif est `.venv.$(cat .erplibre-version)` (par exemple
  `.venv.odoo18.0_python3.12.16/bin/python`), celui qu'active `odoo_bin.sh`.
  Son nom porte les DEUX versions : le lire dans `.erplibre-version` plutôt
  que de le composer de tête ; `ls -d .venv.odoo*` en liste plusieurs dès que
  plusieurs versions sont installées
- Les scripts ERPLibre utilisent `.venv.erplibre/bin/python`
- Le Makefile principal inclut des fragments depuis `conf/make.*.Makefile`
- Le travail se fait sur une branche `dev/<nom>` tirée de `master`, fusionnée
  par `git merge --no-ff`. Le hook `pre-commit` refuse un commit écrit sur
  `master` (section Git de `.claude/rules/04-code-conventions.md`)
- Un module cloné depuis un module existant hérite de ses commentaires
  et de ses docstrings : les relire avant de committer, un nom de client
  ou de base y arrive tout seul
- Les fichiers privés vont dans `private/`. C'est le SEUL endroit qui a le
  droit de porter une donnée de client — nom, base, machine, adresse,
  chiffres. Il peut être commité, mais seulement sur un dépôt privé : poussé
  sur un dépôt public, ERPLibre ou un fork, ce qui s'y trouve devient public
  comme le reste. `private/noms_interdits.txt` y donne aux garde-fous les
  noms à refuser (règle 04) ; `.gitignore` l'ignore, un dépôt privé le
  versionne par `git add -f`
- Partout ailleurs — code, commentaires, messages de commit, documentation
  — aucune donnée identifiante, jamais. Ce sont les fichiers qui suivent le
  dépôt en amont. La règle complète, avec l'épreuve qui tranche, est dans
  `.claude/rules/04-code-conventions.md`
- La DB PostgreSQL par défaut est sur le port 5432, mot de passe admin : `admin`
- Port Odoo par défaut : 8069, longpolling : 8072
- Pour la documentation : modifier les `.base.md`, jamais les `.md` ou `.fr.md` directement
- Les skills `odoo-*` de `.claude/skills/` sont celles d'Odoo (LGPL-3.0),
  installées par le hook SessionStart (`script/claude/sync_odoo_skills.sh`)
  et jamais versionnées : seuls leurs `ERPLIBRE.md` le sont. Voir
  `conf/odoo_skills/README.md`
- Outil mmg disponible via `source .venv.erplibre/bin/activate && mmg`
- Les tests qui créent de VRAIES machines vivent dans `long_test/` et non dans
  `test/` : le lanceur unitaire balaie `test/test_*.py` et doit rester lançable
  en quelques secondes, même sans virtualisation. Ils durent des heures et se
  défont par `--detruire` — voir `long_test/README.md`

L'arborescence et la liste des venvs ne sont plus documentées : `ls` et
`ls -d .venv.*` en donnent l'état réel, la doc dérivait de la réalité.
