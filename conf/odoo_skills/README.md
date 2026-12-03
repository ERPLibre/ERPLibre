# Skills d'agent d'Odoo

`.claude/skills/odoo-guidelines`, `odoo-web-guidelines`, `odoo-review`,
`odoo-security` et `odoo-git` sont les skills du répertoire `skills/` du dépôt
[odoo/odoo](https://github.com/odoo/odoo/tree/20.0/skills), propriété d'Odoo
S.A. et publiées sous LGPL-3.0. **ERPLibre ne les versionne pas et ne les
distribue pas** : chaque checkout les installe depuis le dépôt d'Odoo, au
commit noté dans `UPSTREAM`, comme le prévoit le README de `skills/` lui-même.
`.gitignore` exclut le contenu de `.claude/skills/odoo-*`, sauf les
`ERPLIBRE.md` ; chaque installation pose la même exclusion dans
`.git/info/exclude`, qui vaut aussi sur une branche dont le `.gitignore` ne
l'a pas.

## Installation

Le hook `SessionStart` de `.claude/settings.json` lance
`script/claude/sync_odoo_skills.sh --hook` à l'ouverture et à la reprise d'une
session. Il ne fait rien si chaque skill est installée au commit noté ; sinon
il l'installe (un clone partiel réduit à `skills/`, environ une seconde) et le
dit dans le terminal. En échec (hors ligne, réseau lent au-delà de 80 s), il
en dit la cause et quoi relancer, sans bloquer la session. Une installation
interrompue ne touche jamais un `ERPLIBRE.md` et se refait à la suivante.

```bash
script/claude/sync_odoo_skills.sh             # installe le commit noté
script/claude/sync_odoo_skills.sh --if-needed # seulement si une skill manque ou diffère
```

## Ce qui appartient à qui

| Fichier | Rôle |
| --- | --- |
| `UPSTREAM` | dépôt, branche suivie, commit et date installés |
| `encart.md` | l'encart d'ERPLibre posé en tête de chaque `SKILL.md` |
| `portee.tsv` | la phrase de portée d'ERPLibre ajoutée au bout d'une description |
| `.claude/skills/odoo-*/ERPLIBRE.md` | les surcharges d'ERPLibre, sous AGPL-3.0 |

Les skills d'Odoo visent la branche master (20.0). ERPLibre tourne en 18.0 par
défaut, où une partie de leurs API n'existe pas (`ir.access`,
`models.Constraint`, `fields.Domain`, routes `json2`...). Les écarts vivent
dans les `ERPLIBRE.md`, que l'installation garde tels quels.

L'installation ne retire ni ne réécrit aucune ligne d'Odoo. Elle ajoute
deux textes d'ERPLibre (`script/claude/odoo_skills_encart.py`) :

- l'encart, qui renvoie à `ERPLIBRE.md` ;
- une phrase au bout de la description de quatre skills, que Claude lit pour
  décider de les déclencher : `odoo-git` seulement dans les dépôts Odoo et
  OCA, `odoo-review` et `odoo-security` seulement pour un addon,
  `odoo-web-guidelines` jamais pour l'application mobile.

## Mettre à niveau

```bash
script/claude/sync_odoo_skills.sh --check            # le diff amont, rien n'est écrit
script/claude/sync_odoo_skills.sh --upgrade          # note et installe la tête de la branche suivie
script/claude/sync_odoo_skills.sh --upgrade --ref <branche ou SHA complet>
```

Les `ERPLIBRE.md` renvoient aux sections des fichiers d'Odoo par leur titre :
après une mise à niveau, relire le diff amont contre chacun, puis committer
`UPSTREAM`. Une règle nouvelle vise master et peut ne pas valoir en 18. Une
skill apparue en amont est signalée, jamais installée d'office : elle peut
contredire une règle d'ERPLibre.
