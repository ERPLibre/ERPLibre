# Skills d'agent d'Odoo

`.claude/skills/odoo-guidelines`, `odoo-web-guidelines`, `odoo-review`,
`odoo-security`, `odoo-stable-policy` et `odoo-git` sont les skills du
répertoire `skills/` du dépôt
[odoo/odoo](https://github.com/odoo/odoo/tree/20.0/skills), propriété d'Odoo
S.A. et publiées sous LGPL-3.0. **ERPLibre ne les versionne pas et ne les
distribue pas** : chaque checkout les installe depuis le dépôt d'Odoo, au
commit noté dans `UPSTREAM`, comme le prévoit le README de `skills/` lui-même.
`.gitignore` exclut le contenu de `.claude/skills/odoo-*`, sauf les
`ERPLIBRE.md` ; chaque installation pose la même exclusion dans
`.git/info/exclude`, qui vaut aussi sur une branche dont le `.gitignore` ne
l'a pas.

## Provenance

Commit installé et relu contre les `ERPLIBRE.md` :
[`263e2b803bf7dfab8a812c07ae557e86991c9caf`](https://github.com/odoo/odoo/tree/263e2b803bf7dfab8a812c07ae557e86991c9caf/skills),
branche `20.0`, du 2026-12-03.

`UPSTREAM` fait foi ; une mise à niveau change les deux ensemble, et un test
(`test/test_sync_odoo_skills.py`) refuse un README qui ne nomme plus le
commit d'`UPSTREAM`.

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
script/claude/sync_odoo_skills.sh --status    # l'état de la copie installée, sans réseau
```

`--status` rend 0 quand tout est en place, 1 quand une skill manque ou porte
un autre commit, 3 quand seul un renvoi d'un `ERPLIBRE.md` n'a plus de cible.

Les mêmes gestes sont dans TODO, sous **Execute › GPT code › Skills Odoo pour
Claude** : état, installation, vérification de l'amont, mise à niveau. Le
**Bilan de santé** passe `--status` à son ouverture (« Skills Odoo pour
Claude ») et offre l'installation quand une skill manque ; il saute la
vérification sans Claude Code.

## Ce qui appartient à qui

| Fichier | Rôle |
| --- | --- |
| `UPSTREAM` | dépôt, branche suivie, commit et date installés |
| `encart.md` | l'encart d'ERPLibre posé en tête de chaque `SKILL.md` |
| `portee.tsv` | la phrase de portée d'ERPLibre ajoutée au bout d'une description |
| `.claude/skills/odoo-*/ERPLIBRE.md` | les surcharges d'ERPLibre, sous AGPL-3.0 |
| `script/claude/sync_odoo_skills.sh` | installation, état, vérification, mise à niveau |
| `script/claude/odoo_skills_encart.py` | pose l'encart et la phrase de portée |
| `script/claude/odoo_skills_renvois.py` | liste les renvois des `ERPLIBRE.md` sans cible |

Les skills d'Odoo visent la branche master (20.0). ERPLibre tourne en 18.0 par
défaut, où une partie de leurs API n'existe pas (`ir.access`,
`models.Constraint`, `fields.Domain`, routes `json2`...). Les écarts vivent
dans les `ERPLIBRE.md`, que l'installation garde tels quels.

L'installation ne retire ni ne réécrit aucune ligne d'Odoo. Elle ajoute
deux textes d'ERPLibre (`script/claude/odoo_skills_encart.py`) :

- l'encart, qui renvoie à `ERPLIBRE.md` et nomme le commit installé ;
- une phrase au bout de la description de cinq skills, que Claude lit pour
  décider de les déclencher : `odoo-git` seulement dans les dépôts Odoo et
  OCA, `odoo-review` et `odoo-security` seulement pour un addon,
  `odoo-stable-policy` seulement pour un addon ou le cœur, jamais pour
  l'outillage d'ERPLibre, `odoo-web-guidelines` jamais pour l'application
  mobile.

## Modifier une surcharge

Un `ERPLIBRE.md` est un fichier d'ERPLibre comme un autre : l'éditer, puis le
committer. L'installation n'y touche jamais, et la session suivante le lit
tel quel.

Chaque section d'un `ERPLIBRE.md` renvoie à celle d'Odoo qu'elle surcharge,
par un lien relatif à la skill dont l'ancre est celle que GitHub donne au
titre : `## [Imports](guidelines/python.md#imports)`. Un lien vers un titre de
l'`ERPLIBRE.md` lui-même s'écrit `[Fields](#fields)`. `--status` vérifie
chaque lien contre la copie installée.

## Mettre à niveau

1. **Voir ce qui a changé**, sans rien installer :

   ```bash
   script/claude/sync_odoo_skills.sh --check
   script/claude/sync_odoo_skills.sh --check --ref <branche ou SHA complet>
   ```

   L'écran porte le résumé : le commit noté et celui de l'amont, les skills
   apparues en amont, les fichiers de `skills/` qui ont changé, et les
   renvois des `ERPLIBRE.md` qui n'ont plus de cible dans la nouvelle
   version (« `odoo-guidelines/ERPLIBRE.md:166 : guidelines/stable.md#… :
   fichier absent` »). Le diff complet, trop long pour l'écran, va dans
   `~/.cache/erplibre/odoo_skills_<noté>_<amont>.diff` (sous
   `$XDG_CACHE_HOME` s'il est défini) : la sortie se termine sur son chemin,
   et seul le plus récent est gardé. Depuis TODO,
   l'entrée « Vérifier l'amont » offre de l'ouvrir dans `less`.

2. **Installer et noter la nouvelle version** :

   ```bash
   script/claude/sync_odoo_skills.sh --upgrade                 # tête de la branche suivie
   script/claude/sync_odoo_skills.sh --upgrade --ref <SHA complet>
   ```

   `UPSTREAM` reçoit le commit et sa date ; une branche passée à `--ref`
   devient la branche suivie, un SHA non. La liste des renvois sans cible
   s'affiche de nouveau.

3. **Accorder chaque `ERPLIBRE.md` au diff.**
   - Un renvoi sans cible suit la section renommée, ou disparaît avec elle
     quand Odoo a retiré la règle.
   - Une règle nouvelle vise master (20.0) : si elle ne vaut pas en 18.0 (une
     API absente, un comportement différent), la surcharger.
   - Une règle qu'ERPLibre surchargeait et qu'Odoo a alignée sur nous rend la
     surcharge inutile : la retirer.

   `script/claude/sync_odoo_skills.sh --status` doit rendre 0.

4. **Décider d'une skill apparue en amont.** Elle est signalée, jamais
   installée d'office : elle peut contredire une règle d'ERPLibre. Pour
   l'adopter, l'ajouter à `SKILLS` dans `script/claude/sync_odoo_skills.sh`
   et aux listes de `test/test_sync_odoo_skills.py`, lui donner au besoin une
   phrase dans `portee.tsv`, lui écrire un `ERPLIBRE.md`, et ajouter la paire
   de lignes de son répertoire si son nom ne commence pas par `odoo-`.

5. **Mettre à jour la Provenance de ce README** : le SHA, son lien, la branche
   et la date d'`UPSTREAM`.

6. **Committer ensemble** `UPSTREAM`, ce README et les `ERPLIBRE.md`
   retouchés. Au démarrage suivant, le hook de chaque checkout voit le
   nouveau commit et réinstalle de lui-même.
