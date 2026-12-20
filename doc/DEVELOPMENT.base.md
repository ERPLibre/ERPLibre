<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->

<!-- [en] -->
# Development guide

Setup your environment to develop modules and debug the platform.

## Local installation procedure

### 1. Clone the project:

<!-- [fr] -->
# Guide de développement

Configurez votre environnement pour développer des modules et déboguer la plateforme.

## Procédure d'installation locale

### 1. Cloner le projet :

<!-- [common] -->
```bash
git clone https://github.com/ERPLibre/ERPLibre.git
```

<!-- [en] -->
### 2. Execute the script:

<!-- [fr] -->
### 2. Exécuter le script :

<!-- [common] -->
```bash
cd ERPLibre
./script/install/install_dev.sh
./script/install/install_locally_dev.sh
```

<!-- [en] -->
### 3. Run ERPLibre

<!-- [fr] -->
### 3. Lancer ERPLibre

<!-- [common] -->
```bash
./run.sh
```

<!-- [en] -->
## Develop in Odoo repository

The Odoo core is a shallow clone, at the `clone-depth` of its project in `./manifest/git_manifest_odoo<version>.xml`.
Complete its history before committing and pushing in it:

```bash
git -C odoo<version>/odoo fetch --unshallow ERPLibre_origin_odoo ERPLibre/<version>
```

<!-- [fr] -->
## Développer dans le dépôt Odoo

Le cœur d'Odoo est un clone superficiel, à la `clone-depth` de son projet dans `./manifest/git_manifest_odoo<version>.xml`.
Complétez son historique avant d'y faire des commits et des pushs :

```bash
git -C odoo<version>/odoo fetch --unshallow ERPLibre_origin_odoo ERPLibre/<version>
```

<!-- [en] -->
## Fork a repository for your organisation

To push your own commits on an addons repository, fork it into your organisation (or your own GitHub account) and
make the manifest take the fork. You need a GitHub token allowed to create repositories in that organisation
(classic token: `public_repo`, or `repo` for a private repository). Export it in the shell that opens TODO ›
Execute › Git repository › Fork a repository for an organisation, rather than writing it into `env_var.sh`, which is
versioned and would carry the token into a commit:

```bash
export EL_GITHUB_TOKEN="<token>"
./todo.sh
```

Without an exported token, TODO › Execute › Git repository › Check the GitHub token offers an assistant, also
offered when a GitHub action is refused. It shows both kinds of token — classic, on a page pre-filled with `repo`,
`workflow` and `read:org`; fine-grained, with the rights to tick — reads the token without echo, checks it, and stores
it in the ERPLibre KeePass vault (`kdbx.path` in `script/todo/todo.json`), under the title given by
`kdbx_config.github.kdbx_key`, `GitHub token` by default. The token is read from `EL_GITHUB_TOKEN`, then the vault,
then `env_var.sh`.

Choose the repository among those of the manifests of the active version, and name the organisation. The tool asks
which upstream an already forked repository keeps, whether to copy the active branch only or every branch, then whether
the manifest takes the fork and in which versions. Commit `manifest/`, then synchronise the repositories so the clone
follows the fork. The details are in [GIT_REPO.md](./GIT_REPO.md#fork-a-repository-for-an-organisation). Repositories
are forked one at a time.

<!-- [fr] -->
## Forker un dépôt pour votre organisation

Pour pousser vos propres commits sur un dépôt d'addons, forkez-le dans votre organisation (ou votre propre compte
GitHub) et faites prendre le fork au manifeste. Il faut un jeton GitHub autorisé à créer des dépôts dans cette
organisation (jeton classique : `public_repo`, ou `repo` pour un dépôt privé). Exportez-le dans le shell qui ouvre
TODO › Exécution › Répertoire git › Forker un dépôt pour une organisation, plutôt que de l'écrire dans `env_var.sh`,
qui est versionné et emporterait le jeton dans un commit :

```bash
export EL_GITHUB_TOKEN="<jeton>"
./todo.sh
```

Sans jeton exporté, TODO › Exécution › Répertoire git › Vérifier le jeton GitHub propose un assistant, aussi proposé
quand une action GitHub est refusée. Il présente les deux sortes de jeton — classique, sur une page préremplie avec
`repo`, `workflow` et `read:org` ; à granularité fine, avec les droits à cocher —, lit le jeton sans écho, le vérifie,
et le range dans le coffre KeePass d'ERPLibre (`kdbx.path` dans `script/todo/todo.json`), sous le titre que donne
`kdbx_config.github.kdbx_key`, `GitHub token` par défaut. Le jeton se lit dans `EL_GITHUB_TOKEN`, puis le coffre, puis
`env_var.sh`.

Choisissez le dépôt parmi ceux des manifestes de la version active, et nommez l'organisation. L'outil demande quel
amont garde un dépôt déjà forké, s'il faut copier la branche active seulement ou toutes les branches, puis si le
manifeste prend le fork et dans quelles versions. Committez `manifest/`, puis synchronisez les dépôts pour que le clone
suive le fork. Le détail est dans [GIT_REPO.fr.md](./GIT_REPO.fr.md#forker-un-dépôt-pour-une-organisation). Les
dépôts se forkent un à la fois.

<!-- [en] -->
## Move database from prod to dev

Keep a client's backup **outside the checkout**: `image_db/` is a clone of a public repository. A restore REPLACES the
target database: list them first with `./odoo_bin.sh db list`, and never name a copy `test_*`, which `make db_drop_test`
deletes.

TODO › Execute › Database › Restore from backup (.zip), given a path (choice `[2]`), does this: it restores with Odoo's
neutralization (Odoo 16 and later), without a `_cache_` copy, then `update_prod_to_dev.sh` installs `user_test` (admin
becomes test/test), `disable_mail_server`, `disable_payment_provider`, and `disable_auto_backup` when `auto_backup` is
installed, then uninstalls them: their effect stays. Those modules live in
`odoo<version>/addons/MathBenTech_development`, which must be in `addons_path`: an `addons_path` reduced to a backup's
repositories keeps it with
`git_repo_update_group.py --from_backup_path <zip> --add_repo odoo<version>/addons/MathBenTech_development`.

<!-- [fr] -->
## Déplacer une base de données de la prod vers le dev

Gardez la sauvegarde d'un client **hors du checkout** : `image_db/` est le clone d'un dépôt public. Une restauration
REMPLACE la base cible : listez-les d'abord par `./odoo_bin.sh db list`, et ne nommez jamais une copie `test_*`, que
`make db_drop_test` supprime.

TODO › Exécution › Database › Restaurer à partir d'une sauvegarde (.zip), avec un chemin (choix `[2]`), fait ceci : il
restaure avec la neutralisation d'Odoo (Odoo 16 et suivants), sans copie `_cache_`, puis `update_prod_to_dev.sh`
installe `user_test` (admin devient test/test), `disable_mail_server`, `disable_payment_provider`, et
`disable_auto_backup` quand `auto_backup` est installé, puis les désinstalle : leur effet reste. Ces modules vivent dans
`odoo<version>/addons/MathBenTech_development`, qui doit être dans `addons_path` : un `addons_path` réduit aux dépôts
d'une sauvegarde le garde par
`git_repo_update_group.py --from_backup_path <zip> --add_repo odoo<version>/addons/MathBenTech_development`.

<!-- [common] -->
```bash
make db_restore_prod_client BACKUP=~/backups/client.zip DB=client   # creates client_neutralize
# or step by step:
./script/database/db_restore.py -d client_neutralize --image ~/backups/client.zip --neutralize --ignore_cache
./script/addons/update_prod_to_dev.sh client_neutralize
```

<!-- [en] -->
## Change git url https to Git

This will update all urls in Git format:

<!-- [fr] -->
## Changer les urls git de https vers Git

Cela va mettre à jour toutes les urls au format Git :

<!-- [common] -->
```bash
./script/git/git_change_remote_https_to_git.py
```

<!-- [en] -->
## Showing repo differences between projects

Tools to display the differences between the repo and another project.

<!-- [fr] -->
## Afficher les différences de dépôts entre les projets

Outils pour afficher les différences entre le dépôt et un autre projet.

<!-- [common] -->
```bash
./script/git/git_change_remote.py --sync_to /path/to/project/erplibre --dry_sync
```

<!-- [en] -->
## Showing repo differences with the dev manifest

To understand the divergences with the dev manifest.

<!-- [fr] -->
## Afficher les différences de dépôts avec le manifeste de développement

Pour comprendre les divergences avec le manifeste de dev.

<!-- [common] -->
```bash
./script/git/git_show_code_diff_repo_manifest.py
```

<!-- [en] -->
## Sync repo with another project

Tools to synchronise the repo with another project. This will show differences and try to checkout on the same commit in
all repos.

<!-- [fr] -->
## Synchroniser les dépôts avec un autre projet

Outils pour synchroniser le dépôt avec un autre projet. Cela va afficher les différences et essayer de se positionner sur le même commit dans
tous les dépôts.

<!-- [common] -->
```bash
./script/git/git_change_remote.py --sync_to /path/to/project/erplibre
```

<!-- [en] -->
## Compare two files manifests

To show differences between commits in different manifests

<!-- [fr] -->
## Comparer deux fichiers manifestes

Pour afficher les différences entre les commits dans différents manifestes

<!-- [common] -->
```bash
./script/git/git_diff_repo_manifest.py --input1 ./manifest/MANIFEST1.xml --input2 ./manifest/MANIFEST2.xml
```

<!-- [en] -->
## Differences between code and manifest

To show differences between actual code and manifest

<!-- [fr] -->
## Différences entre le code et le manifeste

Pour afficher les différences entre le code actuel et le manifeste

<!-- [common] -->
```bash
./script/git/git_show_code_diff_repo_manifest.py --manifest ./manifest/MANIFEST1.xml
```

<!-- [en] -->
## Add repo

TODO › Execute › Git repository › Add a repository to a manifest asks for the repository URL, then the Odoo version
only when several are installed (`.repo/installed_odoo_version.txt`): a single installed version is taken without a
question, and versions that are not installed are never offered. It then asks, with no default, whether the repository
goes to the public manifest, `./manifest/git_manifest_odoo<version>.xml`, published with ERPLibre, or to the private
one, `./private/manifest/git_manifest_private_odoo<version>.xml`, created when missing and listed in
`./private/default_git_manifest.csv` so the merge reads it. One `git ls-remote --symref <url> HEAD 'refs/heads/*'`, with
no clone and no GitHub token, reads the branches and the host's default branch: the branch offered is the version when
the host has it, its default branch otherwise (`main`, for instance). A private repository git cannot read without
credentials can still be added, unchecked and unfrozen. The project is declared with its organisation's remote, at
`odoo<version>/addons/<organisation>_<repository>`, frozen on the head of the branch when the manifest is frozen; a
public GitHub repository is then offered for a fork. A repository already in either manifest is refused. Commit
`manifest/`, or `private/` on a private repository only, then synchronise the repositories to clone it.

Add a repository from an existing directory lists the git clones under the installed `odoo<version>/` that no manifest
declares, takes a typed path, or opens the file browser on Enter. Without network, it reads in the clone its URL, the branch it tracks and its HEAD,
asks public or private, and declares it at its own path, frozen on HEAD only when HEAD is pushed. `repo sync` refuses a
clone it did not make (`unsupported checkout state`): the tool offers to rename it aside, as
`.<name>.avant_repo`, kept and never deleted, then lets repo clone it again. It refuses to move a clone with
uncommitted work or an unpushed HEAD.

The same tools run without the menu:

```bash
# Declare a GitHub repository in the manifest of an Odoo version, frozen on the branch head if the manifest is frozen
./.venv.erplibre/bin/python ./script/git/manifest_repo.py add https://github.com/OCA/l10n-switzerland --version 18.0

# Same, in the private manifest; without --branch, the version if the host has it, else its default branch
./.venv.erplibre/bin/python ./script/git/manifest_repo.py add https://github.com/MyOrg/my-addons --private

# Declare a clone that already exists, at its path and on its tracked branch, then set it aside for repo to reclone
./.venv.erplibre/bin/python ./script/git/manifest_repo.py add-local odoo18.0/addons/MyOrg_my-addons --private --set-aside

# Fork the repository into an organisation through the API, then make the active version's manifest take the fork
./.venv.erplibre/bin/python ./script/git/manifest_repo.py fork OCA_l10n-switzerland --organisation MyOrg

# Create a branch in the clone, switch to it, and push it with tracking to the named remote
./.venv.erplibre/bin/python ./script/git/manifest_repo.py branch OCA_l10n-switzerland 18.0_my_feature --push origin

# Add the upstream remote the manifest declares for a fork, and fetch its branch
./.venv.erplibre/bin/python ./script/git/manifest_repo.py upstream OCA_l10n-switzerland

# List the open pull requests, in an organisation, of every repository of the manifest
./.venv.erplibre/bin/python ./script/git/manifest_repo.py pulls --organisation MyOrg

# Open a pull request from the clone's current branch, once pushed, towards the declared upstream
./.venv.erplibre/bin/python ./script/git/manifest_repo.py pr OCA_l10n-switzerland --title "Fix the invoice report" --target amont

# Remove the project from its manifest, its remote too if unused; --apply also syncs, deleting a clean clone
./.venv.erplibre/bin/python ./script/git/manifest_repo.py remove OCA_l10n-switzerland --apply

# Regenerate the local manifest and synchronise this clone only
./.venv.erplibre/bin/python ./script/git/manifest_repo.py sync OCA_l10n-switzerland

# Freeze the project on its clone's HEAD (or --commit) in the manifest, with its upstream base
./.venv.erplibre/bin/python ./script/git/manifest_repo.py refreeze OCA_l10n-switzerland

# Create the same branch in several clones in parallel, pushed to each project's remote
./.venv.erplibre/bin/python ./script/git/manifest_repo.py branches 18.0_my_feature OCA_web OCA_server-tools --push

# Status of the token account's pull requests: review, CI, merged or closed
./.venv.erplibre/bin/python ./script/git/manifest_repo.py mine

# Delete the merged branches of the clone, on the fork remotes too, squash-merged ones included
./.venv.erplibre/bin/python ./script/git/manifest_repo.py prune OCA_web --fetch --github --apply --remote

# Update every fork of the active version from its upstream on GitHub (merge-upstream)
./.venv.erplibre/bin/python ./script/git/manifest_repo.py fork-sync

# Check the token's scopes and its account's membership of the organisation
./.venv.erplibre/bin/python ./script/git/manifest_repo.py token --organisation MyOrg

# List the organisation's forks that no manifest clones any more
./.venv.erplibre/bin/python ./script/git/manifest_repo.py orphans MyOrg
```

`pulls` lists the open pull requests, in an organisation, of every repository of the manifest; `pr` opens one from the
current branch of the clone, once pushed, towards the upstream (`amont`) or the repository of the manifest
(`manifeste`). `branch` creates a branch in the clone and switches to it, then pushes it with tracking when `--push` names a remote;
`upstream` adds the upstream remote the manifest declares for a fork, and fetches its branch. Both are also in TODO ›
Execute › Git repository.

`remove` takes the project out of its manifest file; `--apply` also regenerates the local manifest and synchronises, which deletes a clean clone; `sync` synchronises one clone, and `refreeze` writes its
head, or `--commit`, into the manifest with the upstream base. `branches` creates the same branch in several clones in
parallel. `mine` shows the token account's pull requests with their review and CI state. `prune` lists the merged
branches of a clone and deletes them with `--apply`, on the fork remotes too with `--remote`; `--github` adds those
merged by squash. `fork-sync` updates the manifest's forks from their upstream on GitHub, when the fork's GitHub parent
is the declared upstream. `token` reports the token's scopes and membership; `orphans` lists the forks of an
organisation that no manifest clones any more. Each is also in TODO › Execute › Git repository.

<!-- [fr] -->
## Ajouter un dépôt

TODO › Exécution › Répertoire git › Ajouter un dépôt à un manifeste demande l'URL du dépôt, puis la version d'Odoo
seulement quand plusieurs sont installées (`.repo/installed_odoo_version.txt`) : une seule version installée est prise
sans question, et une version non installée n'est jamais proposée. Il demande ensuite, sans défaut, si le dépôt va au
manifeste public, `./manifest/git_manifest_odoo<version>.xml`, publié avec ERPLibre, ou au privé,
`./private/manifest/git_manifest_private_odoo<version>.xml`, créé s'il manque et inscrit dans
`./private/default_git_manifest.csv` pour que la fusion le lise. Un seul `git ls-remote --symref <url> HEAD
'refs/heads/*'`, sans clone ni jeton GitHub, lit les branches et la branche par défaut de l'hôte : la branche proposée est
la version quand l'hôte l'a, sinon sa branche par défaut (`main`, par exemple). Un dépôt privé que git ne sait pas lire
sans identifiants s'ajoute quand même, sans vérification ni gel. Le projet est déclaré avec le remote de son
organisation, à `odoo<version>/addons/<organisation>_<dépôt>`, gelé sur la tête de la branche quand le manifeste est
gelé ; un dépôt GitHub public se voit ensuite proposer un fork. Un dépôt déjà dans l'un ou l'autre manifeste est refusé.
Committez `manifest/`, ou `private/` sur un dépôt privé seulement, puis synchronisez les dépôts pour le cloner.

Ajouter un dépôt depuis un répertoire existant liste les clones git sous les `odoo<version>/` installés qu'aucun
manifeste ne déclare, prend un chemin tapé, ou ouvre le navigateur de fichiers sur Entrée. Sans réseau, il lit dans le clone son URL, la branche qu'il suit et son
HEAD, demande public ou privé, et le déclare à son propre chemin, gelé sur HEAD seulement quand HEAD est poussé. `repo
sync` refuse un clone qu'il n'a pas fait (`unsupported checkout state`) : l'outil propose de le renommer de côté, en
`.<nom>.avant_repo`, gardé et jamais supprimé, puis laisse repo le recloner. Il refuse de déplacer un clone au travail
non commité ou au HEAD non poussé.

Les mêmes outils tournent sans le menu :

```bash
# Déclarer un dépôt GitHub dans le manifeste d'une version d'Odoo, gelé sur la tête de branche si le manifeste l'est
./.venv.erplibre/bin/python ./script/git/manifest_repo.py add https://github.com/OCA/l10n-switzerland --version 18.0

# Pareil, dans le manifeste privé ; sans --branch, la version si l'hôte l'a, sinon sa branche par défaut
./.venv.erplibre/bin/python ./script/git/manifest_repo.py add https://github.com/MonOrg/mes-addons --private

# Déclarer un clone qui existe déjà, à son chemin et sur sa branche suivie, puis le mettre de côté pour que repo le reclone
./.venv.erplibre/bin/python ./script/git/manifest_repo.py add-local odoo18.0/addons/MonOrg_mes-addons --private --set-aside

# Forker le dépôt dans une organisation par l'API, puis faire prendre le fork au manifeste de la version active
./.venv.erplibre/bin/python ./script/git/manifest_repo.py fork OCA_l10n-switzerland --organisation MonOrg

# Créer une branche dans le clone, s'y placer, et la pousser en la faisant suivre vers le remote nommé
./.venv.erplibre/bin/python ./script/git/manifest_repo.py branch OCA_l10n-switzerland 18.0_ma_fonction --push origin

# Poser le remote amont que le manifeste déclare pour un fork, et récupérer sa branche
./.venv.erplibre/bin/python ./script/git/manifest_repo.py upstream OCA_l10n-switzerland

# Lister les pull requests ouvertes, dans une organisation, de chaque dépôt du manifeste
./.venv.erplibre/bin/python ./script/git/manifest_repo.py pulls --organisation MonOrg

# Ouvrir une pull request depuis la branche courante du clone, une fois poussée, vers l'amont déclaré
./.venv.erplibre/bin/python ./script/git/manifest_repo.py pr OCA_l10n-switzerland --title "Corriger le rapport de facture" --target amont

# Retirer le projet de son manifeste, et son remote s'il ne sert plus ; --apply synchronise aussi, ce qui supprime un clone propre
./.venv.erplibre/bin/python ./script/git/manifest_repo.py remove OCA_l10n-switzerland --apply

# Régénérer le manifeste local et synchroniser ce seul clone
./.venv.erplibre/bin/python ./script/git/manifest_repo.py sync OCA_l10n-switzerland

# Geler le projet sur la tête de son clone (ou --commit) dans le manifeste, avec sa base amont
./.venv.erplibre/bin/python ./script/git/manifest_repo.py refreeze OCA_l10n-switzerland

# Créer la même branche dans plusieurs clones en parallèle, poussée vers le remote de chaque projet
./.venv.erplibre/bin/python ./script/git/manifest_repo.py branches 18.0_ma_fonction OCA_web OCA_server-tools --push

# État des pull requests du compte du jeton : revue, CI, fusionnée ou fermée
./.venv.erplibre/bin/python ./script/git/manifest_repo.py mine

# Supprimer les branches fusionnées du clone, sur les remotes de fork aussi, celles fusionnées par squash comprises
./.venv.erplibre/bin/python ./script/git/manifest_repo.py prune OCA_web --fetch --github --apply --remote

# Mettre à jour chaque fork de la version active depuis son amont sur GitHub (merge-upstream)
./.venv.erplibre/bin/python ./script/git/manifest_repo.py fork-sync

# Vérifier les portées du jeton et l'adhésion de son compte à l'organisation
./.venv.erplibre/bin/python ./script/git/manifest_repo.py token --organisation MonOrg

# Lister les forks de l'organisation qu'aucun manifeste ne clone plus
./.venv.erplibre/bin/python ./script/git/manifest_repo.py orphans MonOrg
```

`pulls` liste les pull requests ouvertes, dans une organisation, de chaque dépôt du manifeste ; `pr` en ouvre une depuis
la branche courante du clone, une fois poussée, vers l'amont (`amont`) ou le dépôt du manifeste (`manifeste`). `branch`
crée une branche dans le clone et s'y place, puis la pousse en la faisant suivre quand `--push` nomme un
remote ; `upstream` pose le remote amont que le manifeste déclare pour un fork, et récupère sa branche. Les deux sont
aussi dans TODO › Exécution › Répertoire git.

`remove` sort le projet de son fichier manifeste ; `--apply` régénère aussi le manifeste local et synchronise, ce qui supprime un clone propre ; `sync` synchronise un seul clone, et `refreeze` écrit
sa tête, ou `--commit`, dans le manifeste avec la base amont. `branches` crée la même branche dans plusieurs clones, en
parallèle. `mine` montre les pull requests du compte du jeton avec leur revue et l'état de leur CI. `prune` liste les
branches fusionnées d'un clone et les supprime avec `--apply`, sur les remotes de fork aussi avec `--remote` ;
`--github` ajoute celles fusionnées par squash. `fork-sync` met les forks du manifeste à jour depuis leur amont sur
GitHub, quand le parent GitHub du fork est l'amont déclaré. `token` donne les portées et l'adhésion du jeton ;
`orphans` liste les forks d'une organisation qu'aucun manifeste ne clone plus. Chacun est aussi dans TODO › Exécution ›
Répertoire git.

<!-- [en] -->
## A customer's modules: from odoo<V>/addons/addons to the private manifest

A customer's addons live in one of two places. `odoo<version>/addons/addons` is always in `addons_path` (the
`addons_path` line of `script/generate_config.sh`), ignored by ERPLibre's `.gitignore` and mounted by
`docker-compose.yml` (`make docker_run_daemon`): a project starts there. It moves to the private manifest once it has to
live on another machine, be frozen, or count more than one repository. The private manifest is versioned in `private/`,
frozen like the public ones and cloned by `repo sync`, but `docker-compose.yml` does not mount it.

1. Give the repository a private remote and push it: `manifest_repo.py add-local` (step 3) reads its URL from the clone,
   and freezes only a HEAD that the remote branch contains.
2. Move it to the path `manifest_repo.py add` would give, `odoo<version>/addons/<organisation>_<repository>`, and
   recreate an empty `addons/addons`, which stays in `addons_path`. Do not declare `odoo<version>/addons/addons` itself:
   repo would then own it, and the next project would have no free place to start in.
3. Declare it with `add-local --private`. It writes `private/manifest/git_manifest_private_odoo<version>.xml`, the only
   private file whose frozen revisions the manifest merge applies, with `groups="addons,odoo<version>"` on the project,
   and lists that file in `private/default_git_manifest.csv`, without which the merge ignores it. `--set-aside` renames
   the clone `.<name>.avant_repo`, kept, then lets repo clone it again; delete the kept copy once the new clone is
   checked.
4. Regenerate the configuration. `make config_gen_all` reads the MERGED manifest,
   `.repo/local_manifests/erplibre_manifest.xml`: `--set-aside` regenerates it, a plain `add-local` does not. Without
   `--set-aside`, run `manifest_repo.py sync <path>` (or `make repo_configure_all FREEZE=1` on a frozen checkout)
   first; otherwise the repository leaves `addons_path` and the generation names it in a WARNING. A repository that only
   a private manifest declares is written to `private/conf/addons_path_private.txt`, ignored by git, which
   `script/generate_config.sh` reads after its own list: the tracked `generate_config.sh` never names it.
5. Freeze it later with `make repo_freeze`, which writes the private manifest too, or with `manifest_repo.py refreeze
   <path>`. The `manifest_repo.py` commands that look a project up by its path, `refreeze`, `remove`, `sync`, `branch`,
   `upstream`, `prune` and `pr` among them, read the private manifest after the public ones.
6. Commit the private manifest and the CSV on a private repository only: they name the customer's organisation and its
   URL. `make ssh_push`, which copies the ERPLibre files to a host with rsync, leaves `private/` and `.git/` out; copy
   `private/` to a deployed host that already holds a git clone of ERPLibre, before its `make repo_configure_all`.

A private manifest written by hand needs `groups` with `odoo<version>` on every `<project>`: without it, the project is
left out of `addons_path`, and the configuration generation names it in a WARNING.

<!-- [fr] -->
## Les modules d'un client : de odoo<V>/addons/addons au manifeste privé

Les addons d'un client vivent à l'un de deux endroits. `odoo<version>/addons/addons` est toujours dans `addons_path` (la
ligne `addons_path` de `script/generate_config.sh`), ignoré par le `.gitignore` d'ERPLibre et monté par
`docker-compose.yml` (`make docker_run_daemon`) : un projet y démarre. Il passe au manifeste privé dès qu'il doit vivre
sur une autre machine, être gelé, ou compter plus d'un dépôt. Le manifeste privé est versionné dans `private/`, gelé
comme les manifestes publics et cloné par `repo sync`, mais `docker-compose.yml` ne le monte pas.

1. Donnez au dépôt un remote privé et poussez-le : `manifest_repo.py add-local` (étape 3) lit son URL dans le clone, et
   ne gèle qu'un HEAD que la branche distante contient.
2. Déplacez-le au chemin que donnerait `manifest_repo.py add`, `odoo<version>/addons/<organisation>_<dépôt>`, et recréez
   un `addons/addons` vide, qui reste dans `addons_path`. Ne déclarez pas `odoo<version>/addons/addons` lui-même : repo
   le prendrait en charge, et le prochain projet n'aurait plus d'endroit libre où démarrer.
3. Déclarez-le par `add-local --private`. Il écrit `private/manifest/git_manifest_private_odoo<version>.xml`, le seul
   fichier privé dont la fusion des manifestes applique les révisions gelées, avec `groups="addons,odoo<version>"` sur
   le projet, et inscrit ce fichier dans `private/default_git_manifest.csv`, sans quoi la fusion l'ignore. `--set-aside`
   renomme le clone en `.<nom>.avant_repo`, gardé, puis laisse repo le recloner ; supprimez la copie gardée une fois le
   nouveau clone vérifié.
4. Régénérez la configuration. `make config_gen_all` lit le manifeste FUSIONNÉ,
   `.repo/local_manifests/erplibre_manifest.xml` : `--set-aside` le régénère, un `add-local` seul non. Sans
   `--set-aside`, lancez d'abord `manifest_repo.py sync <chemin>` (ou `make repo_configure_all FREEZE=1` sur un checkout
   gelé) ; sinon le dépôt sort d'`addons_path` et la génération le nomme dans un WARNING. Un dépôt que seul un manifeste
   privé déclare est écrit dans `private/conf/addons_path_private.txt`, ignoré par git, que `script/generate_config.sh`
   lit après sa propre liste : le `generate_config.sh` suivi ne le nomme jamais.
5. Gelez-le plus tard par `make repo_freeze`, qui écrit aussi le manifeste privé, ou par `manifest_repo.py refreeze
   <chemin>`. Les commandes de `manifest_repo.py` qui cherchent un projet par son chemin, dont `refreeze`, `remove`,
   `sync`, `branch`, `upstream`, `prune` et `pr`, lisent le manifeste privé après les manifestes publics.
6. Committez le manifeste privé et le CSV sur un dépôt privé seulement : ils nomment l'organisation du client et son
   URL. `make ssh_push`, qui copie les fichiers d'ERPLibre vers un hôte par rsync, laisse `private/` et `.git/` de
   côté ; copiez `private/` sur un hôte déployé qui porte déjà un clone git d'ERPLibre, avant son
   `make repo_configure_all`.

Un manifeste privé écrit à la main exige `groups` avec `odoo<version>` sur chaque `<project>` : sans lui, le projet est
écarté de `addons_path`, et la génération de la configuration le nomme dans un WARNING.

<!-- [common] -->
```bash
git -C odoo18.0/addons/addons remote add origin <private URL>
git -C odoo18.0/addons/addons push -u origin 18.0
mv odoo18.0/addons/addons odoo18.0/addons/MyOrg_my-addons && mkdir odoo18.0/addons/addons
./.venv.erplibre/bin/python ./script/git/manifest_repo.py add-local odoo18.0/addons/MyOrg_my-addons --private --version 18.0 --set-aside
make config_gen_all
git status --short script/generate_config.sh   # stays empty
git remote -v                                  # a private remote, before committing private/
```

<!-- [en] -->
## Putting an ERPLibre on another machine

TODO › Execute › Deploy › [1] Install ERPLibre - this machine or a host of ~/.ssh/config puts a new ERPLibre on a FREE
path: a path of this machine, or a host of `~/.ssh/config` reached with ssh in `BatchMode`, so that host must accept a
key without asking anything. Three methods: clone at a chosen branch then install (`make install_os`, then
`make install_odoo_18`), copy this checkout then install, or clone only. The copy carries `.git`, unlike
`make ssh_push`: the install runs `update_manifest_local_dev.sh`, which serves the local repository over `git daemon`
and resolves its revision with `git symbolic-ref`, and a tree without a repository stops there. It is therefore refused
from a linked git worktree, whose `.git` is a file pointing to a repository of this machine. A local copy into this
checkout itself, its root or a path below it, is refused too: rsync would copy the tree into itself. The screen lists
what the copy does not send (`EXCLUS` in `script/todo/erplibre_target.py`): the virtual environments, the Odoo sources
and the Google Repo checkouts listed in `.repo/project.list`, which the install rebuilds, `private/`, the database
backups of `image_db/`, `tasks/`, `.repo/`, `node_modules/`, `cache/`, the `.aider*` files,
`.claude/settings.local.json`, `.erplibre.error.txt`, `config.conf` and `.erplibre-state.json`, which describe this
machine, `docker-compose.override.yml`, `screenshots/`, `screencasts/`, `artifacts/` and `.erplibre-mise-refus`, which
belong to this machine and are ignored by git, the Python caches (`__pycache__/`, `*.pyc`) and the `*.log` logs. Each
pattern is anchored to the root of the tree, so that `script/addons/` is sent, except the Python caches and the logs,
excluded at any depth. `.git` itself goes with every branch and its whole history: what was ever committed under
`private/` reaches the target with it, even when removed from the working tree. The screen says so, and counts those
files beyond the ones the public repository versions itself (`prive_en_historique`); cloning sends none of them.
`.git/config` goes too, with the remotes it names, whose URLs may embed credentials, and the screen says so as well.

On a remote host, the blocks go through `sh -c` on a single line, without newline or backslash, so the account's login
shell can be fish or tcsh; the AI configuration copy sends its Python programs, the server merge and the git identity of
`/commit`, base64-encoded for the same reason. The install runs with a terminal (`ssh -t`): `make install_os` calls
sudo, which can then ask for its password on the operator's screen. A marker in the target's `.git`
(`erplibre-deploy-pending`), which names the method, is written before the copy or right after the clone, and removed by
the last `make`. A failed copy or install leaves it: [1] on the same path then recognises its own tree and offers to
resume instead of refusing the path. A copy is pushed again by rsync, which completes it without deleting anything, then
installed; a clone only runs the `make` again. The resume checks again on the target, before writing, that the marker is
still there, and exits with 3 otherwise. After a failure, the path is read again, and the way to resume is shown only
when the marker is still there.

The path is probed before anything is written, and what was not read counts as occupied: an unreachable host, a refused
key and a broken link all return an empty output. A non-empty directory is refused, marker or not, and so is a directory
that exists but cannot be listed. Six markers name an ERPLibre occupant — `.git`, `.repo`, `.erplibre-version`,
`.odoo-version`, `.erplibre-state.json`, `script/todo/todo.py` — because a tree pushed by rsync has no repository and a
fresh clone has no version files. The command is shown, the path must be retyped in full, and the guard is replayed
where the write happens.

An ERPLibre already there is not touched by [1]. Deploy › SSH (remote host) › SSH - Install ERPLibre
(`make ssh_install`) reinstalls in the existing checkout of `SSH_PATH`, and SSH - Sync files (`make ssh_push`) updates
it with rsync, without `.git/` and `private/`. Once an install is ready, Assistant › IA › LLM › [7] Copy this AI
configuration to another installation merges this machine's known servers, forbidden-names list and Claude Code commands
into it; the install itself never carries them. The forbidden-names list travels only when chosen by its number, never
with Everything. The screen never shows a server's address, and an IP address on the line of a failed item is masked.

<!-- [fr] -->
## Poser un ERPLibre sur une autre machine

TODO › Exécution › Déployer › [1] Installer ERPLibre - cette machine ou un hôte de ~/.ssh/config pose un ERPLibre neuf
sur un chemin LIBRE : un chemin de cette machine, ou un hôte de `~/.ssh/config` atteint par ssh en `BatchMode`, si bien
que cet hôte doit accepter une clé sans rien demander. Trois méthodes : cloner à la branche voulue puis installer
(`make install_os`, puis `make install_odoo_18`), copier ce checkout puis installer, ou cloner seulement. La copie
emporte `.git`, contrairement à `make ssh_push` : l'installation lance `update_manifest_local_dev.sh`, qui sert le dépôt
local par `git daemon` et résout sa révision par `git symbolic-ref`, et un arbre sans dépôt s'y arrête. Elle est donc
refusée depuis un worktree git lié, dont le `.git` est un fichier qui désigne un dépôt de cette machine. Une copie
locale dans ce checkout lui-même, sa racine ou un chemin sous elle, est refusée aussi : rsync recopierait l'arbre en
lui-même. L'écran liste ce que la copie n'envoie pas (`EXCLUS` dans `script/todo/erplibre_target.py`) : les
environnements virtuels, les sources d'Odoo et les checkouts de Google Repo listés dans `.repo/project.list`, que
l'installation reconstruit, `private/`, les sauvegardes de bases de `image_db/`, `tasks/`, `.repo/`, `node_modules/`,
`cache/`, les fichiers `.aider*`, `.claude/settings.local.json`, `.erplibre.error.txt`, `config.conf` et
`.erplibre-state.json`, qui décrivent cette machine, `docker-compose.override.yml`, `screenshots/`, `screencasts/`,
`artifacts/` et `.erplibre-mise-refus`, propres à cette machine et ignorés par git, les caches de Python
(`__pycache__/`, `*.pyc`) et les journaux `*.log`. Chaque motif est ancré à la racine de l'arbre, pour que
`script/addons/` parte, sauf les caches de Python et les journaux, exclus à toute profondeur. `.git` lui-même part avec
toutes ses branches et tout son historique : ce qui a jamais été commité sous `private/` arrive avec lui chez la cible,
même retiré de l'arbre de travail. L'écran le dit, et compte ces fichiers hors de ceux que le dépôt public versionne
lui-même (`prive_en_historique`) ; le clone n'en envoie aucun. `.git/config` part aussi, avec les dépôts distants qu'il
nomme, dont les adresses peuvent porter des identifiants, et l'écran le dit également.

Sur un hôte distant, les blocs passent par `sh -c` sur une seule ligne, sans saut de ligne ni barre oblique inverse, si
bien que le shell de connexion du compte peut être fish ou tcsh ; la copie de la configuration IA envoie pour la même
raison ses programmes Python, la fusion des serveurs et l'identité git de `/commit`, encodés en base64. L'installation
tourne avec un terminal (`ssh -t`) : `make install_os` appelle sudo, qui peut alors demander son mot de passe à l'écran
de l'opérateur. Un témoin dans le `.git` de la cible (`erplibre-deploy-pending`), qui nomme la méthode, s'écrit avant la
copie ou dès le clone fini, et part avec le dernier `make`. Une copie ou une installation ratée le laisse : [1] sur le
même chemin reconnaît alors son propre arbre et propose de reprendre au lieu de refuser le chemin. Une copie est
repoussée par rsync, qui la complète sans rien effacer, puis installée ; un clone ne relance que les `make`. La reprise
revérifie chez la cible, avant d'écrire, que le témoin est toujours là, et sort en 3 sinon. Après un échec, le chemin
est relu, et la façon de reprendre ne s'affiche que si le témoin y est encore.

Le chemin est sondé avant toute écriture, et ce qui n'a pas été lu compte pour occupé : un hôte injoignable, une clé
refusée et un lien coupé rendent tous une sortie vide. Un répertoire non vide est refusé, marqueur ou non, de même qu'un
répertoire qui existe mais ne se laisse pas lister. Six marqueurs nomment un occupant ERPLibre — `.git`, `.repo`,
`.erplibre-version`, `.odoo-version`, `.erplibre-state.json`, `script/todo/todo.py` — parce qu'un arbre poussé par rsync
n'a pas de dépôt et qu'un clone frais n'a pas les fichiers de version. La commande s'affiche, le chemin doit être retapé
en entier, et la garde est rejouée là où l'écriture a lieu.

Un ERPLibre déjà là n'est pas touché par [1]. Déployer › SSH (hôte distant) › SSH - Installer ERPLibre
(`make ssh_install`) réinstalle dans le checkout existant de `SSH_PATH`, et SSH - Synchroniser les fichiers
(`make ssh_push`) le met à jour par rsync, sans `.git/` ni `private/`. Une fois une installation prête, Assistant › IA ›
LLM › [7] Copier cette configuration IA vers une autre installation y fusionne les serveurs connus, la liste des noms
interdits et les commandes Claude Code d'ici ; la pose elle-même ne les emporte jamais. La liste des noms interdits ne
voyage que choisie par son numéro, jamais avec Tout. L'écran ne montre jamais l'adresse d'un serveur, et une adresse IP
sur la ligne d'un article raté est masquée.

<!-- [en] -->
## Remove auto_install from an addons repository

Set every `auto_install` to False in the modules of addons repositories. TODO › Execute › Analyse module › Disable
auto_install in repositories of the manifest lists the cloned repositories of the active version's manifest; check
several and they are handled in parallel, with an optional commit of the changed manifests only, on the current
branch, and an optional push. The script does the same for the repositories given, repeating `--addons_dir`; it
commits and pushes unless `--ignore_commit` or `--ignore_push`.

<!-- [fr] -->
## Retirer auto_install d'un dépôt d'addons

Passer à False chaque `auto_install` des modules de dépôts d'addons. TODO › Exécution › Analyse module › Désactiver
auto_install dans des dépôts du manifeste liste les dépôts clonés du manifeste de la version active ; cochez-en
plusieurs et ils sont traités en parallèle, avec un commit facultatif des seuls manifestes modifiés, sur la branche
courante, et un push facultatif. Le script fait de même pour les dépôts donnés, en répétant `--addons_dir` ; il
committe et pousse sauf `--ignore_commit` ou `--ignore_push`.

<!-- [common] -->
```bash
./script/git/repo_remove_auto_install.py --addons_dir PATH1 --addons_dir PATH2 --ignore_push
```

<!-- [en] -->
## Filter repo by group

Only keep repo tagged by group 'base' and 'code_generator'

<!-- [fr] -->
## Filtrer les dépôts par groupe

Garder uniquement les dépôts étiquetés par le groupe 'base' et 'code_generator'

<!-- [common] -->
```bash
./script/manifest/update_manifest_local_dev_code_generator.sh
```

<!-- [en] -->
# Execution

## Config file

You can limit your addons in ERPlibre config file depending on a group of your actual manifest.

<!-- [fr] -->
# Exécution

## Fichier de configuration

Vous pouvez limiter vos addons dans le fichier de configuration ERPLibre en fonction d'un groupe de votre manifeste actuel.

<!-- [common] -->
```bash
./script/git/git_repo_update_group.py --group base,code_generator
./script/generate_config.sh
```

<!-- [en] -->
Or go back to normal

<!-- [fr] -->
Ou revenir à la normale

<!-- [common] -->
```bash
./script/git/git_repo_update_group.py
./script/generate_config.sh
```

<!-- [en] -->
# Database

## Clean database PostgreSQL

Sometime, it's not possible to delete a database from the database manager `http://127.0.0.1:8069/web/database/manager`,
so you can do it manually. Replace `database_name` by your database name:

<!-- [fr] -->
# Base de données

## Nettoyer une base de données PostgreSQL

Parfois, il n'est pas possible de supprimer une base de données depuis le gestionnaire de base de données `http://127.0.0.1:8069/web/database/manager`,
vous pouvez donc le faire manuellement. Remplacez `database_name` par le nom de votre base de données :

<!-- [common] -->
```bash
sudo -iu postgres
psql
```

<!-- [en] -->
And run:

<!-- [fr] -->
Et exécutez :

<!-- [common] -->
```postgres-sql
DROP DATABASE database_name;
```

<!-- [en] -->
Exit and delete filestore:

<!-- [fr] -->
Quittez et supprimez le filestore :

<!-- [common] -->
```bash
rm -r ~/.local/share/Odoo/filestore/database_name
```

<!-- [en] -->
# Coding

## Create module scaffold

<!-- [fr] -->
# Développement

## Créer un squelette de module

<!-- [common] -->
```bash
source ./.venv.erplibre/bin/activate
python odoo/odoo-bin scaffold MODULE_NAME addons/REPO_NAME/
```

<!-- [en] -->
## Use Code generator

Read CODE_GENERATOR.md.

# Version

Read GIT_REPO.md to understand how changer version.

## Python version

Your actual version is in file .python-odoo-version. Use script `./script/version/change_python_version.sh 3.7.16` to change
to version 3.7.16 .

Run the installation, `make install_dev`.

Update poetry, `./script/poetry/poetry_update.py`.

Create docker, `make docker_build`.

### Python version major change

When you need to change python 3.7.17 to 3.8.10, do :

<!-- [fr] -->
## Utiliser le générateur de code

Lisez CODE_GENERATOR.md.

# Version

Lisez GIT_REPO.md pour comprendre comment changer de version.

## Version Python

Votre version actuelle est dans le fichier .python-odoo-version. Utilisez le script `./script/version/change_python_version.sh 3.7.16` pour changer
à la version 3.7.16 .

Lancez l'installation, `make install_dev`.

Mettez à jour poetry, `./script/poetry/poetry_update.py`.

Créez le docker, `make docker_build`.

### Changement majeur de version Python

Lorsque vous devez changer de python 3.7.17 à 3.8.10, faites :

<!-- [common] -->
```bash
rm -r .venv
make install_dev
./.venv.$(cat ".erplibre-version" | xargs)/bin/poetry lock --no-update
```

<!-- [en] -->
# Branches and commits

The work goes on a `dev/<name>` branch created from `master`, then merged into `master` with `git merge --no-ff`.
Install the hooks of `script/git/hooks` once per clone with `git config core.hooksPath script/git/hooks`: `pre-commit`
refuses a commit written directly on `master`, though concluding a merge, a cherry-pick, a revert or a rebase passes;
`commit-msg` refuses a message off the convention. `git commit --no-verify` is the override for a legitimate case.

The message is `[TAG] scope: subject`, in English, 72 characters at most. The rule is in
`.claude/rules/04-code-conventions.md`, the manual in `conf/template_claude_commands_commit.md`.

<!-- [fr] -->
# Branches et commits

Le travail se fait sur une branche `dev/<nom>` tirée de `master`, puis fusionnée dans `master` par `git merge --no-ff`.
Installez les hooks de `script/git/hooks` une fois par clone avec `git config core.hooksPath script/git/hooks` :
`pre-commit` refuse un commit écrit directement sur `master`, mais conclure une fusion, un cherry-pick, un revert ou un
rebase passe ; `commit-msg` refuse un message hors convention. `git commit --no-verify` est le contournement d'un cas
légitime.

Le message est `[TAG] scope: subject` (portée : sujet), sujet en anglais, 72 caractères au plus. La règle est dans
`.claude/rules/04-code-conventions.md`, le mode d'emploi dans `conf/template_claude_commands_commit.md`.

<!-- [common] -->
```bash
git config core.hooksPath script/git/hooks
git switch -c dev/my_change master
git add path/of/the/file
git commit -m "[FIX] scope: short sentence in English"
git switch master
git merge --no-ff dev/my_change
```

<!-- [en] -->
# Format code

## Python

An addons repository is formatted by the norm it declares (`.pre-commit-config.yaml`,
ruff configuration), at the tool version it pins. A repository that declares none only
has its modified lines formatted, with the OCA profile `conf/ruff.addons.toml`.
`--explain` says which rule applies, `--check` writes nothing.

<!-- [fr] -->
# Formatage du code

## Python

Un dépôt d'addons est formaté selon la norme qu'il déclare (`.pre-commit-config.yaml`,
configuration ruff), à la version d'outil qu'il fige. Un dépôt qui n'en déclare aucune
n'est formaté que sur ses lignes modifiées, par le profil OCA `conf/ruff.addons.toml`.
`--explain` dit quelle règle s'applique, `--check` n'écrit rien.

<!-- [common] -->
```bash
./.venv.erplibre/bin/python ./script/maintenance/format_addon.py --explain ./addons/TechnoLibre_odoo-code-generator
./.venv.erplibre/bin/python ./script/maintenance/format_addon.py ./addons/TechnoLibre_odoo-code-generator
```

<!-- [en] -->
## HTML and css

Use [prettier](https://github.com/prettier/prettier)

<!-- [fr] -->
## HTML et css

Utilisez [prettier](https://github.com/prettier/prettier)

<!-- [common] -->
```bash
./script/maintenance/prettier.sh ./addons/TechnoLibre_odoo-code-generator
```

<!-- [en] -->
## Javascript

Use [prettier](https://github.com/prettier/prettier)

<!-- [fr] -->
## Javascript

Utilisez [prettier](https://github.com/prettier/prettier)

<!-- [common] -->
```bash
./script/maintenance/prettier.sh --tab-width 4 ./addons/TechnoLibre_odoo-code-generator
```

<!-- [en] -->
# Pre-commit

You can install pre-commit to auto-format and check lint with OCA configuration. This
will run before commit with git.

Check https://github.com/OCA/maintainer-tools/wiki/Install-pre-commit

<!-- [fr] -->
# Pre-commit

Vous pouvez installer pre-commit pour auto-formater et vérifier le lint avec la configuration OCA. Cela
s'exécutera avant chaque commit avec git.

Consultez https://github.com/OCA/maintainer-tools/wiki/Install-pre-commit
