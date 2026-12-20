
# Development guide

Setup your environment to develop modules and debug the platform.

## Local installation procedure

### 1. Clone the project:

```bash
git clone https://github.com/ERPLibre/ERPLibre.git
```

### 2. Execute the script:

```bash
cd ERPLibre
./script/install/install_dev.sh
./script/install/install_locally_dev.sh
```

### 3. Run ERPLibre

```bash
./run.sh
```

## Develop in Odoo repository

The Odoo core is a shallow clone, at the `clone-depth` of its project in `./manifest/git_manifest_odoo<version>.xml`.
Complete its history before committing and pushing in it:

```bash
git -C odoo<version>/odoo fetch --unshallow ERPLibre_origin_odoo ERPLibre/<version>
```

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

```bash
make db_restore_prod_client BACKUP=~/backups/client.zip DB=client   # creates client_neutralize
# or step by step:
./script/database/db_restore.py -d client_neutralize --image ~/backups/client.zip --neutralize --ignore_cache
./script/addons/update_prod_to_dev.sh client_neutralize
```

## Change git url https to Git

This will update all urls in Git format:

```bash
./script/git/git_change_remote_https_to_git.py
```

## Showing repo differences between projects

Tools to display the differences between the repo and another project.

```bash
./script/git/git_change_remote.py --sync_to /path/to/project/erplibre --dry_sync
```

## Showing repo differences with the dev manifest

To understand the divergences with the dev manifest.

```bash
./script/git/git_show_code_diff_repo_manifest.py
```

## Sync repo with another project

Tools to synchronise the repo with another project. This will show differences and try to checkout on the same commit in
all repos.

```bash
./script/git/git_change_remote.py --sync_to /path/to/project/erplibre
```

## Compare two files manifests

To show differences between commits in different manifests

```bash
./script/git/git_diff_repo_manifest.py --input1 ./manifest/MANIFEST1.xml --input2 ./manifest/MANIFEST2.xml
```

## Differences between code and manifest

To show differences between actual code and manifest

```bash
./script/git/git_show_code_diff_repo_manifest.py --manifest ./manifest/MANIFEST1.xml
```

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

```bash
git -C odoo18.0/addons/addons remote add origin <private URL>
git -C odoo18.0/addons/addons push -u origin 18.0
mv odoo18.0/addons/addons odoo18.0/addons/MyOrg_my-addons && mkdir odoo18.0/addons/addons
./.venv.erplibre/bin/python ./script/git/manifest_repo.py add-local odoo18.0/addons/MyOrg_my-addons --private --version 18.0 --set-aside
make config_gen_all
git status --short script/generate_config.sh   # stays empty
git remote -v                                  # a private remote, before committing private/
```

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

## Remove auto_install from an addons repository

Set every `auto_install` to False in the modules of addons repositories. TODO › Execute › Analyse module › Disable
auto_install in repositories of the manifest lists the cloned repositories of the active version's manifest; check
several and they are handled in parallel, with an optional commit of the changed manifests only, on the current
branch, and an optional push. The script does the same for the repositories given, repeating `--addons_dir`; it
commits and pushes unless `--ignore_commit` or `--ignore_push`.

```bash
./script/git/repo_remove_auto_install.py --addons_dir PATH1 --addons_dir PATH2 --ignore_push
```

## Filter repo by group

Only keep repo tagged by group 'base' and 'code_generator'

```bash
./script/manifest/update_manifest_local_dev_code_generator.sh
```

# Execution

## Config file

You can limit your addons in ERPlibre config file depending on a group of your actual manifest.

```bash
./script/git/git_repo_update_group.py --group base,code_generator
./script/generate_config.sh
```

Or go back to normal

```bash
./script/git/git_repo_update_group.py
./script/generate_config.sh
```

# Database

## Clean database PostgreSQL

Sometime, it's not possible to delete a database from the database manager `http://127.0.0.1:8069/web/database/manager`,
so you can do it manually. Replace `database_name` by your database name:

```bash
sudo -iu postgres
psql
```

And run:

```postgres-sql
DROP DATABASE database_name;
```

Exit and delete filestore:

```bash
rm -r ~/.local/share/Odoo/filestore/database_name
```

# Coding

## Create module scaffold

```bash
source ./.venv.erplibre/bin/activate
python odoo/odoo-bin scaffold MODULE_NAME addons/REPO_NAME/
```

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

```bash
rm -r .venv
make install_dev
./.venv.$(cat ".erplibre-version" | xargs)/bin/poetry lock --no-update
```

# Branches and commits

The work goes on a `dev/<name>` branch created from `master`, then merged into `master` with `git merge --no-ff`.
Install the hooks of `script/git/hooks` once per clone with `git config core.hooksPath script/git/hooks`: `pre-commit`
refuses a commit written directly on `master`, though concluding a merge, a cherry-pick, a revert or a rebase passes;
`commit-msg` refuses a message off the convention. `git commit --no-verify` is the override for a legitimate case.

The message is `[TAG] scope: subject`, in English, 72 characters at most. The rule is in
`.claude/rules/04-code-conventions.md`, the manual in `conf/template_claude_commands_commit.md`.

```bash
git config core.hooksPath script/git/hooks
git switch -c dev/my_change master
git add path/of/the/file
git commit -m "[FIX] scope: short sentence in English"
git switch master
git merge --no-ff dev/my_change
```

# Format code

## Python

An addons repository is formatted by the norm it declares (`.pre-commit-config.yaml`,
ruff configuration), at the tool version it pins. A repository that declares none only
has its modified lines formatted, with the OCA profile `conf/ruff.addons.toml`.
`--explain` says which rule applies, `--check` writes nothing.

```bash
./.venv.erplibre/bin/python ./script/maintenance/format_addon.py --explain ./addons/TechnoLibre_odoo-code-generator
./.venv.erplibre/bin/python ./script/maintenance/format_addon.py ./addons/TechnoLibre_odoo-code-generator
```

## HTML and css

Use [prettier](https://github.com/prettier/prettier)

```bash
./script/maintenance/prettier.sh ./addons/TechnoLibre_odoo-code-generator
```

## Javascript

Use [prettier](https://github.com/prettier/prettier)

```bash
./script/maintenance/prettier.sh --tab-width 4 ./addons/TechnoLibre_odoo-code-generator
```

# Pre-commit

You can install pre-commit to auto-format and check lint with OCA configuration. This
will run before commit with git.

Check https://github.com/OCA/maintainer-tools/wiki/Install-pre-commit
