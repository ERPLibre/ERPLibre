---
name: erplibre-private-project
description: >-
  Projet privé ou projet d'un client dans ERPLibre : ce que private/ peut
  contenir et où il se committe, private/make.private.Makefile et ses
  cibles, les instances TODO (todo_override.json, makefile_cmd), les
  modules d'un client (odoo<V>/addons/addons puis manifeste privé
  private/manifest), restaurer et lancer la base d'un client,
  private/noms_interdits.txt, déployer un projet privé. À charger dès
  qu'une demande parle d'un client, de private/, d'un dépôt ou d'un
  manifeste privé.
---

# Projet privé, projet d'un client

## Règle d'or

`private/` est le SEUL endroit qui peut porter une donnée de client. Il se
versionne, mais **seulement sur un dépôt privé**, jamais poussé vers le
dépôt principal public d'ERPLibre. Partout ailleurs (code, commentaires,
messages de commit, doc, skills) : rien d'identifiant
(`.claude/rules/04-code-conventions.md`).

Avant d'écrire ou de committer sous `private/` :

```bash
git remote -v                               # le remote de ce checkout est-il privé ? Sinon, ne rien committer de private/
git check-ignore -v private/<chemin>        # ignoré, ou committable ?
git add private/<fichier>                   # par nom, jamais git add -A
```

| Sous `private/` | Statut git | Contenu |
|---|---|---|
| `make.private.Makefile`, `default_git_manifest.csv`, `manifest/`, `todo/todo_override.json` | committable | configuration du projet |
| `noms_interdits.txt` | ignoré par `.gitignore` | `git add -f`, sur un dépôt privé seulement |
| `analyse/`, `transform/`, tout `.zip` ou fichier déposé ailleurs | **non ignoré** | données brutes d'un client : ne jamais les committer |
| `odoo/`, `conf/`, `vpn/presets/`, `repondeur/`, `sms/`, `diagnostic/`, `*.kdbx`, `sceau/`, `todo/todo_override_private.json` | ignoré | secrets, listes par base, état d'une machine |

La sauvegarde d'un client ne va ni sous `private/` ni dans `image_db/` :
hors du checkout, passée par chemin (erplibre-database).

## Les cibles du projet

`Makefile` inclut `private/make.private.Makefile` s'il existe, sans erreur
s'il manque. Modèles : `custom_run_example` et `custom_update_example` dans
`Makefile`. Préfixer chaque cible du nom du projet : une cible du même nom
qu'une cible publique la remplace ou est remplacée, selon l'ordre
d'inclusion. Recettes indentées par une tabulation.

```make
.PHONY: projet_restore
projet_restore:
	./script/database/db_restore.py --database projet_neutralize --image /chemin/hors/checkout/projet.zip --neutralize --ignore_cache
	./script/addons/update_prod_to_dev.sh projet_neutralize
```

Vérifier avant de lancer : `make -n projet_restore`.

## Instance TODO

Une entrée de la clé `instance` de `private/todo/todo_override.json`
(modèle : `script/todo/todo_example.json`) :
`prompt_description`, `makefile_cmd`, `database`, puis `kdbx_key` ou
`user`/`password`. Un mot de passe va dans le coffre (`kdbx_key`) ou dans
`private/todo/todo_override_private.json`, ignoré, jamais dans le fichier
committable. Les listes des deux fichiers s'ajoutent à celles de
`script/todo/todo.json`.

TODO › Execute › Run demande « Do you want a new instance? » (oui : `make
<makefile_cmd>`), puis ouvre la base. Un agent lance directement :
`make <makefile_cmd>`, puis `./dev.sh -d <database> --http-port 8169
--gevent-port 8172` en arrière-plan, jamais sur 8069 (erplibre-commands).

## Les modules du client : deux endroits

1. **`odoo<V>/addons/addons`** pour démarrer : toujours dans `addons_path`,
   ignoré par le `.gitignore` d'ERPLibre, monté par `docker-compose.yml`
   (`make docker_run_daemon`). Un dépôt git, sans manifeste.
2. **Le manifeste privé** dès que le projet doit vivre sur une autre
   machine, être gelé ou compter plusieurs dépôts :
   `private/manifest/git_manifest_private_odoo<V>.xml`.
   - `script/git/manifest_repo.py`, qui déclare les dépôts des manifestes :
     `add <URL> --private` (dépôt distant) ou `add-local <chemin> --private
     [--set-aside]` (clone déjà présent ; `--set-aside` le met de côté et
     laisse repo le cloner de nouveau) écrit le manifeste,
     `groups="addons,odoo<V>"` sur le projet, et l'inscrit dans
     `private/default_git_manifest.csv`, sans quoi le manifeste fusionné
     (`.repo/local_manifests/erplibre_manifest.xml`) l'ignore.
   - Un `<project>` écrit à la main sans `odoo<V>` dans `groups` est écarté
     d'`addons_path` ; la génération de la configuration le signale par un
     WARNING.
   - `make config_gen_all` lit le manifeste FUSIONNÉ
     (`.repo/local_manifests/erplibre_manifest.xml`). `--set-aside` régénère
     ce manifeste fusionné ; après un `add-local` sans `--set-aside`, lancer
     d'abord `manifest_repo.py sync <chemin>` (ou `make repo_configure_all
     FREEZE=1` sur un checkout gelé), sinon le dépôt sort d'`addons_path` et
     la génération le nomme dans un WARNING.
   - `make config_gen_all` écrit un dépôt du manifeste privé dans
     `private/conf/addons_path_private.txt` (ignoré), jamais dans
     `script/generate_config.sh` (suivi) : `git status --short
     script/generate_config.sh` doit rester vide.
   - `make repo_freeze` gèle aussi le manifeste privé ;
     `manifest_repo.py refreeze|remove|sync|branch <chemin>` le trouvent.

Passage de l'un à l'autre, étape par étape : `doc/DEVELOPMENT.md`, section
« A customer's modules: from odoo<V>/addons/addons to the private
manifest ». Gel : erplibre-git-repo.

## La base du client

Chaîne de restauration, neutralisation et passage en dev : erplibre-database.
La copie se nomme `<base>_neutralize`, jamais `test_*`.

## Garde-fous

- `private/noms_interdits.txt` : un terme par ligne, `#` pour un
  commentaire, comparé sans casse à frontières de lettres, le souligné et
  les chiffres comptant pour frontière (`<nom>_prod` et `copy_<nom>3`
  sortent, `<nom>corp` non). `EL_NOMS_INTERDITS` en donne un autre chemin.
  `script/analyse/check_comment_hygiene.py` et le hook commit-msg le
  lisent ; sans lui, **aucun nom de client n'est reconnu**, ce que stderr
  signale. Ignoré par `.gitignore` : un dépôt privé le versionne par
  `git add -f`.
- `python3 script/analyse/check_comment_hygiene.py --staged` avant un commit.
- Aucun hook ne tourne dans un dépôt d'addons : vérifier un message à la
  main par `python3 script/git/hooks/commit-msg <fichier>`.

## Déployer

`make ssh_push` exclut `private/` et `.git/` : il suppose un clone git
d'ERPLibre déjà présent dans `SSH_PATH` (rsync laisse en place un `.git`
exclu). Sans lui, `make repo_configure_all` échoue sur « impossible de
déterminer une branche pour repo init » : cloner d'abord ERPLibre dans
`SSH_PATH` par `git clone`. Puis copier explicitement le
manifeste privé, le CSV et `make.private.Makefile` sur l'hôte, et `make -n
<cible privée>` avant `make repo_configure_all FREEZE=1`
(erplibre-deployment).
