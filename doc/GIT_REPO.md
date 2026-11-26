
# git-repo

This is a guide to understand git-repo. Scripts in ERPLibre use git-repo automatically.

[git-repo of Google](https://code.google.com/archive/p/git-repo) is used to manage all git repositories under
licence [Apache-2.0](https://www.apache.org/licenses/LICENSE-2.0.html).

## Setup repo

```bash
curl https://storage.googleapis.com/git-repo-downloads/repo > .venv.erplibre/bin/repo
```

## prod

```bash
.venv.erplibre/bin/repo init -u https://github.com/ERPLibre/ERPLibre -b master
.venv.erplibre/bin/repo sync -c -j $(nproc --all)
```

## dev

```bash
./script/manifest/update_manifest_dev.sh
```

## local dev

[Guide to setup locally git](https://railsware.com/blog/taming-the-git-daemon-to-quickly-share-git-repository/).

The script serves this checkout with `git daemon`, merges the manifests, and passes a branch to `repo init -b`,
never a bare commit: `repo init` refuses a commit on a new workspace.

```bash
./script/manifest/update_manifest_local_dev.sh
```

# Create Manifest

A [Manifest](https://gerrit.googlesource.com/git-repo/+/master/docs/manifest-format.md), is an XML file managed by
git-repo to generate a repo.

## Source files and the local manifest

The manifests to edit are the files of `manifest/`: `git_manifest_odoo18.0.xml` for the projects of an Odoo version,
`git_manifest_extra_odoo18.0.xml` for its extra modules, `git_manifest_mobile_home.xml` for the mobile application.
git-repo reads none of them. Each reconfiguration merges them into `.repo/local_manifests/erplibre_manifest.xml`, the
only manifest git-repo reads:

```bash
make repo_configure_all
```

That file is written again at every reconfiguration: never edit it, an edit made there is lost at the next one. Edit
the source file. When two source files define the same project, the last one in the merge order wins.

To merge chosen files only, `--input` takes a list separated by `;`, in merge order:

```bash
.venv.erplibre/bin/python script/git/git_merge_repo_manifest.py --input "./manifest/git_manifest_odoo18.0.xml;./manifest/git_manifest_odoo18.0_dev.xml" --output /tmp/erplibre_manifest.xml
```

## Make a new version of prod

It freezes the repos of the active Odoo version, from dev to prod: every project receives the commit of its clone
in its source file, next to its branch. [Freeze the versions](#freeze-the-versions) says what is written and what is skipped.

```bash
make repo_freeze
git add manifest/
git commit -m "[UPD] manifest: freeze the versions of v#.#.#"
```

## Create a dev version

There is nothing to generate: the source files carry the branches, and a reconfiguration without `FREEZE=1` follows
them.

## Useful commands

### Search all repos with a specific branch name

```bash
.venv.erplibre/bin/repo forall -pc "git branch -a|grep BRANCH"
```

### Search missing branch in all repos

```bash
.venv.erplibre/bin/repo forall -pc 'git branch -a|(grep /BRANCH$||echo "no match")|grep "no match"'
```

### Search changed file in all repos

```bash
.venv.erplibre/bin/repo forall -pc "git status -s"
```

### Clean all

Before cleaning, check changed file in all repos.

```bash
.venv.erplibre/bin/repo forall -pc "git status -s"
```

Check the changed branch, and push changed if needed.

```bash
./script/git/git_show_code_diff_repo_manifest.py
```

Maybe, some version diverge from your manifest. Simply clean all and relaunch your installation.

```bash
./script/git/clean_repo_manifest.sh
```

## Update or upgrade

Two gestures the word "update" used to cover. TODO › Execute › Git repository › Repo
separates them.

An **update** moves every project to the tip of the branch its manifest gives
it. It asks nothing, cannot conflict, and runs every morning.

An **upgrade** fetches the upstream a fork DESCENDS from — another repository,
at another organisation — and replays the commits the fork carries of its own.
It can conflict and it rewrites history, so it is observed before it is
applied.

A **pull** is the update of a deployed checkout that carries commits or changes
of its own: each repository integrates its target with `git pull`'s gestures
(fast-forward, rebase or merge), after a backup branch, and only what its dry
run showed. Entry 3 of TODO › Execute › Git repository › Repo, and the Odoo module
`erplibre_info_git_fetch`.

Every git command these tools send, reads included, is printed before it
runs, as `$ git -C <path> …` with the path relative to the ERPLibre root: the
command to copy from the root. The lines go to standard error, so the JSON of
`script/git/repo_state.py` on standard output stays intact. They are printed
when standard error is a terminal, as in TODO; `ERPLIBRE_GIT_ECHO=1` forces
them, `ERPLIBRE_GIT_ECHO=0` silences them. A URL loses its user and token
before it is printed.

### Pull the repositories

Two modes. **manifest** (the default) pulls the ERPLibre root on its tracked
branch, regenerates `.repo/local_manifests/erplibre_manifest.xml` with
`git_merge_repo_manifest.py` — frozen when the local manifest already is — then
each clone integrates the target of its new entry, detached HEAD included. A
detached clone with no commit of its own — none that a remote-tracking ref
lacks — switches to its target with `checkout --detach`, as `repo sync` does
(`bascule`), whatever the strategy; when the manifest moves a clone with local
commits to another upstream line, the rebase replays only those commits.
**branches** pulls each clone on the branch it tracks (`@{u}`), or on the remote
and branch its manifest entry gives; a detached HEAD is skipped. The root is a
repository like the others in both modes.

The strategy is `rebase` (the default), `ff` (fast-forward only: a diverged
repository is left as is) or `merge`. A repository behind its target
fast-forwards whatever the strategy.

The dry run only fetches: no local branch, HEAD or work tree moves. For each
repository it shows the target, the incoming commits, the commits of its own,
whether its tracked files are modified (they will be stashed, then reapplied),
whether it is shallow, the ignored local files that the target starts tracking
(git would overwrite them silently: the pull copies them into its pass first,
and puts them back when the repository returns to its start), plus the
regenerated manifest, the new and the retired repositories, and the Python
dependency files that change. A tag of the manifest is fetched under
`refs/repo_pull/tags/`, so a local tag of the same name never moves.

The pull itself runs the dry run again and writes nothing if a repository, its
target or its HEAD changed since the one shown. Before moving HEAD, it creates
the branch `<branch>_avant_pull_<YYYYMMDDTHHMM>` on it — a reference only. A
rebase or merge that conflicts is aborted and the repository goes back to its
start commit, its stash reapplied (`conflit_annule`); the others go on. A
`stash pop` that conflicts leaves the tree on the pulled commit and keeps the
stash, with the command that applies it again (`stash_garde`). A tree that
stays modified after a `stash push` that saved nothing — a submodule moved to
another commit — is refused; the content changed inside a submodule does not
count as modified. Nothing is pushed. The pass is recorded under
`tasks/git_repo_pull/<stamp>/`, after each repository.

`--budget SECONDS` bounds a pass: past it, no repository, deepening step, clone
or install starts any more (`saute_delai`), and the pass still answers.
`erplibre_info_git_fetch` gives it a budget below the timeout of its call. A
call killed anyway takes its whole process group with it, and the backups of its
pass are read back by their stamp; the restart then waits for a new dry run.

A shallow clone is fetched with `--shallow-since`, never `--depth`, which would
shorten the history of HEAD. The bound is the oldest boundary of HEAD's history
minus an hour. A boundary that a fetch puts inside HEAD's history (a commit
dated before its parent) is removed again, and a new boundary of the target
newer than the bound — the merge of an old branch, which hides HEAD — is pushed
back by `--deepen=1`, four times at most: such a fast-forward stays one. When
no safe common base appears, the dry run says so and the pull deepens that
clone only when asked (network): `--deepen` by doubling steps, up to 1600
commits.

A repository of the regenerated manifest that is not cloned yet is cloned only
when asked, by a `repo sync` restricted to its path: a plain `git clone` would
break the next `repo sync`. It is refused when `.repo/project.list` names a
project the manifest drops, since `repo sync` would delete its work tree. A
project retired from the manifest stays on disk, untouched.

When `poetry.lock` or the `pyproject.toml` of the active couple changes, the
pull offers `poetry install --no-root` in the Odoo virtual environment; it can
also be run later, or skipped before a restart. A retargeted `pyproject.toml`
or `poetry.lock` link is a new Python/Odoo couple: that takes `make install`.

Each backup can be restored (the repository moves back to it; its tree must
have no tracked change, and be on the same branch, or detached as it was, and
at the commit where the pass left it: a commit made after the pull is never
dropped, `head_deplacee`) or deleted, restored or not. Restoring the root also
puts back the local manifest the pass replaced.

#### Pull without the menu

`script/git/repo_pull.py` prints one JSON object, for a caller that shows the
dry run and collects consent, such as `erplibre_info_git_fetch`. `--dry-run`
lists in `attendus` the `<path>=<target sha>:<HEAD sha>` pins of the
repositories it would pull; `--apply` takes them back with `--expect`, and
`--confirm` must be the active Odoo version (exit code 2 otherwise). A plan that
changed writes nothing (exit code 4). Shallow clones need `--approve-deepen` and
the pins of `attendus_superficiel`, new repositories `--approve-clone` and one
`--expect-clone` per path of `plan_nouveaux`; `--approve-deps` runs `poetry
install` at the end. `--path` restricts the pass to one repository (`.` is the
root), `--pass` gives its stamp and `--budget` its time budget. Exit code 5
means another pass holds the lock of the checkout.

```bash
.venv.erplibre/bin/python script/git/repo_pull.py --dry-run --pretty
.venv.erplibre/bin/python script/git/repo_pull.py --dry-run --mode branche --strategy ff
.venv.erplibre/bin/python script/git/repo_pull.py --apply --confirm 18.0 --expect odoo18.0/addons/OCA_web=TARGET_SHA:HEAD_SHA
.venv.erplibre/bin/python script/git/repo_pull.py --list-backups
.venv.erplibre/bin/python script/git/repo_pull.py --restore-backup odoo18.0/addons/OCA_web=18.0_avant_pull_20260101T0800 --confirm 18.0
.venv.erplibre/bin/python script/git/repo_pull.py --delete-backup odoo18.0/addons/OCA_web=18.0_avant_pull_20260101T0800 --confirm 18.0
.venv.erplibre/bin/python script/git/repo_pull.py --install-deps --confirm 18.0 --pass 20260101T0800
```

### Where a fork comes from

git-repo only knows the remote used to CLONE, and for a fork that is the
fork's own. Three attributes carry what it cannot express:

```xml
<project name="web.git" path="odoo18.0/addons/OCA_web"
         remote="ERPLibre_origin_OCA" revision="18.0_dev"
         fork-upstream-remote="OCA" fork-upstream="18.0" />
```

`fork-upstream-remote` names the upstream `<remote>`, whose `fetch` gives the
URL. `fork-upstream-name` appears only on a RENAMED fork, where the upstream
repository name differs. `fork-upstream` names the upstream branch; its
ABSENCE, while the remote is declared, says the upstream carries nothing for
this Odoo version — which is not the same thing as an unknown upstream.

The upstream lives in the clone under a remote named after
`fork-upstream-remote` — `OCA` above, at `https://github.com/OCA/web.git` —
so its branch reads `OCA/18.0`, in tig, in `git log` and in the reflog of the
rebase, and on a full clone a plain `git fetch OCA` refreshes it by hand. The dry run adds that
remote when it is missing, fetches the upstream branch into its tracking
branch `refs/remotes/OCA/18.0`, then predicts the merge in memory. Nothing else
is written: no local branch is created or moved, HEAD and the work tree stay
put.

```bash
PYTHONPATH=. ./.venv.erplibre/bin/python script/git/repo_upgrade.py --diagnostic
PYTHONPATH=. ./.venv.erplibre/bin/python script/git/repo_upgrade.py --upstream
PYTHONPATH=. ./.venv.erplibre/bin/python script/git/repo_upgrade.py --add-remotes
```

When the freeze wrote the upstream base of a fork (`fork-upstream-freeze-revision`, see
[Freeze the upstream base](#freeze-the-upstream-base)), the dry run also counts the upstream commits since the freeze,
or flags in red an upstream rewritten since then: the frozen base is no longer in its history.

`Fork and upstream status` (TODO › Execute › Git repository › Repo) then lists, numbered from 1, the forks that carry both a
frozen commit and a frozen upstream base: `<base>..<frozen>` and `+N ours`, the commits of the fork between the two,
read in the clone without network. A fork that is not cloned, whose clone lacks one of the two commits, or whose
shallow history no longer links the base to the frozen commit, shows its reason instead; nothing is fetched. `N` opens that range in tig — `git log --oneline --graph` without tig — and `a`
opens each one in turn, stopping at a tig that does not exit with `q`.

### Add the upstream remotes

`Add the upstream remotes`, entry 4 of TODO › Execute › Git repository › Repo, or
`--add-remotes`, does only that, on every fork, without diagnosing: add the
named upstream remote, then fetch its branch. The menu entry covers every Odoo
version of the checkout, each `odoo<V>/` tree that has a manifest, in
ascending order and not only the active one; on the command line,
`--add-remotes --all-versions` does the same, and `--version` alone picks one.
The remote is added with
`--no-tags`, and every fetch passes it too, so the upstream tags never mix with
those of the clone. It is added with `-t <branch>`: its refspec follows only the
declared upstream branch, so `git fetch OCA` brings `OCA/18.0` and not every
branch of the upstream. An existing remote of that name at the same URL, read
raw from the git config without `insteadOf` rewriting, is reused as is, with
its own refspec; the https and ssh spellings of the same repository,
`https://github.com/OCA/web.git` and `git@github.com:OCA/web.git`, count as the
same URL, so `make repo_use_all_ssh` does not turn the remote into a
collision. One at another repository is never touched: the report shows the URL in place and the
command that corrects it, `git -C <path> remote set-url <remote> <url>`, and
the dry run marks that fork as not comparable.

A shallow clone — the Odoo core fork, cloned with `clone-depth` — receives the
remote but no fetch: fetching a full upstream into it would bring its whole
history. The remote is marked `skipFetchAll`, so `git fetch --all`, and the
fetch of missing commits by the freeze comparison, leave it out. The report
gives the command that fetches it at the depth of the manifest,
`git -C <path> fetch --depth=<clone-depth> <remote> <branch>`: on that clone it
is the only fetch of the remote that keeps it shallow, and a plain
`git fetch OCA` would bring the whole history of the branch. The
dry run neither adds a remote nor fetches on a shallow clone. A fork whose
upstream is guessed, without `fork-upstream-remote`, or that has no
`fork-upstream` branch, receives nothing and is listed among the skipped forks
with its reason; a guessed upstream keeps being fetched by URL in the dry run,
into `FETCH_HEAD` only.

Without history, a shallow clone has no merge base with its upstream, and the
diagnosis leaves it out of the upgrade. The dry run and the apply entry then
offer to deepen it, after the report, with no as the default answer: the whole
branch the fork follows comes first, `git fetch --unshallow <remote> <branch>`,
then its upstream branch in full, one clone after the other. Neither a local
branch nor the working tree moves. The diagnosis then runs again, and the fork
can be rebased like any complete clone. A clone that could not be completed
shows the same commands, to run by hand.

A remote added to the clone is not part of git-repo's state: a
`repo sync --force-sync` that rewrites the git directory loses it, and the next
dry run or `Add the upstream remotes` adds it again. The freeze does not count
the tracking branches of that remote as proof that the fork holds a commit.

### Apply the upgrade

`Apply the upgrade` (TODO › Execute › Git repository › Repo) asks for a confirmation (`y/N`), then handles each fork
the dry run marks to rebase, conflicting, absorbed upstream or behind upstream. Nothing is pushed. Each fork receives
a dated branch `<branch>_maj_<YYYYMMDD>`, created on HEAD, where:

- a fork with commits of its own replays them on the upstream branch of its named remote: `rebase OCA/18.0`
  (`FETCH_HEAD` for an upstream fetched by URL), where git drops by itself our
  commits the upstream already took. Only when the upstream was rewritten since the freeze — the frozen base is no
  longer in its history — the frozen commit is in HEAD's history and the base under the frozen commit, are only the
  commits laid since the base replayed: `rebase --onto OCA/18.0 <base>`, so that the old upstream is not replayed
  as ours. A base the fork outgrew would replay as ours the upstream commits between it and HEAD: it falls back to the
  plain rebase. The chosen mode and its reason are recorded in the pass;
- a fork without commits of its own, behind upstream, fast-forwards: `merge --ff-only OCA/18.0`.

Two refusals come before anything is written: a work tree whose tracked files are modified, on which git would refuse
the rebase, and a fork branch whose tip known to the clone is not an ancestor of HEAD — the remote carries commits HEAD
lacks, and publishing the result would lose them. A rebase git refuses to start is reported as such, not as a
conflict, and so is a refused fast-forward. Either can leave the work tree half written — a checkout interrupted by a
symbolic link that a remote file system such as sshfs refuses, or a directory without write permission — so the
repository is put back where the pass found it: `checkout -f` to its starting branch or commit, the upstream files that
appeared untracked since are removed, and the dated branch is deleted. Should that return fail, the dated branch stays
and the report prints the command to run by hand. Each pass is recorded under `tasks/git_repo_upgrade/`, which is not versioned.

#### Conflict queue

A rebase stopped on a conflict is left in place: that is where it gets resolved. The conflict queue lists the
repositories with a rebase in progress, read from the clones themselves, so a rebase finished by hand leaves the
queue. On each one: open a shell, show the conflicting diff, keep ours, take upstream, continue the rebase, skip the
commit, abort the rebase, or return to the state managed by repo. "Keep ours" keeps the fork's version, although git
calls it `theirs` during a rebase. A gesture that ends the rebase writes its outcome into the pass, which the
publication reads. A rebase finished outside the menu is picked up when entering the queue, the report or the
publication: a repository whose dated branch contains the upstream of the pass counts as rebased, wherever HEAD is,
since that branch is what the publication pushes; one detached on its starting commit as back to repo; any other is
listed and left as is.

#### Publish the updated forks

`Publish the updated forks` pushes the dated branches of the last pass, rebased or fast-forwarded, onto the branch of
their fork. A choice of numbers, or `all`, picks them; each repository shows its remote, the dated branch and the fork
branch, the old and the new tip, and whether the push is forced, and nothing leaves without a confirmation.

Every push carries `--force-with-lease` on the remote tip recorded in the pass, empty when the branch did not exist on
the remote: a fast-forward is not forced, a rewritten history is. A remote that moved since the pass refuses the
publication: a tracking tip that left the recorded one stops it before anything is sent, so does, before a forced
push, the tip the remote announces through `git ls-remote`, and git refuses the push if the remote itself moved; the
pass is to be run again. Before a forced push, the old remote tip, and the frozen commit when
it is part of it, must stay reachable through a tag or another branch that the fork remote carries, read with
`git ls-remote` at publish time: a local ref or a stale tracking ref does not say what the remote keeps. Otherwise the
menu asks for a tag or a branch, with an editable proposed name — `ERPLibre/v<version>_odoo<Odoo version>`, suffixed
with `_<YYYYMMDD>` when taken, or `<branch>_avant_maj_<YYYYMMDD>` — and pushes it BEFORE the forced push. A branch is
only created, never moved over an existing one. Once the push is accepted, the clone is detached on the pushed commit,
as git-repo expects, and the dated branch stays.

The manifest still holds the old frozen commits: the menu offers to freeze again right away. Then commit
`manifest/`:

```bash
make repo_freeze UPSTREAM=1
git add manifest/
git commit -m "[UPD] manifest: freeze the forks rebased on upstream"
```

### Fork a repository for an organisation

`Fork a repository for an organisation` (TODO › Execute › Git repository) lists the GitHub projects of the
manifests of the active version, filtered by part of their path or name. Choose one and name the organisation, or
your own account, that receives the fork. Three questions follow, each with its default:

- For a project that is already a fork, which upstream the new fork keeps: the original one (default), so the remote
  becomes `<Organisation>_origin_OCA` and the `fork-upstream-*` attributes stay; or the current fork, so the remote
  becomes `<Organisation>_origin_ERPLibre`, `fork-upstream-remote` names the old remote, `fork-upstream` its branch
  and `fork-upstream-freeze-revision` its frozen commit. A project that is not a fork takes its old source as upstream.
- Which branches to copy: the active branch only (default), created in the fork on the frozen commit, or every branch
  of the source.
- Once forked, whether the manifest takes the fork, and in which versions: the active one by default, others by their
  number. `revision` and `freeze-revision` do not change, as the fork holds the same commits.

The GitHub token is `EL_GITHUB_TOKEN`, exported in the shell that opens TODO, or the one the token assistant stores in the ERPLibre KeePass vault; `env_var.sh` is read last, but it is versioned and would carry the token into a commit. A repository of the same name already in
the organisation is reused when it belongs to the same fork network, and refused otherwise. Commit `manifest/`, then
synchronise the repositories so the clone follows the fork.

### Freeze the versions

Each `<project>` of a source file keeps its BRANCH in `revision`. The freeze writes the commit of its clone next to
it, in `freeze-revision`:

```xml
<project name="web.git" path="odoo18.0/addons/OCA_web"
         remote="ERPLibre_origin_OCA" revision="18.0_dev"
         freeze-revision="0123456789abcdef0123456789abcdef01234567" />
```

ONE file therefore carries both readings. Which one applies is an argument of the installation or the
reconfiguration, stored nowhere: the same checkout follows the commits or the branches depending on how it is
reconfigured.

#### Write the freeze

The freeze writes into the three files of the active Odoo version (`.odoo-version`), for 18.0
`manifest/git_manifest_odoo18.0.xml`, `manifest/git_manifest_odoo18.0_dev.xml` and
`manifest/git_manifest_extra_odoo18.0.xml`, then into the private manifest of that version,
`private/manifest/git_manifest_private_odoo18.0.xml`, when it exists, and touches no clone. Each project is frozen in
the file that declares it: a repository of the private manifest never reaches `manifest/`, and the reverse. The other
merged files and the common `git_manifest_erplibre*.xml` fragments are read but never written. The versions listed in
`.repo/installed_odoo_version.txt`, those of a multi-version checkout such as a migration needs, have their freeze
applied by the merge too: `--all-versions`, or `make repo_freeze ALL_VERSIONS=1`, also writes the same files of each
of them, so that the checkout is pinned as a whole; each version has its own paths (`odoo<V>/…`). Without it, only the
active version is written; in TODO, Freeze the versions asks it, No by default, only when other versions are installed,
and the freeze line of the Repo menu then names the versions it counts. `--dry-run` shows what would change, `--source` writes only some of these files, those of
the active version or of an installed one, and may be repeated; a file outside them is refused, since the
reconfiguration would ignore its freeze:

```bash
.venv.erplibre/bin/python script/git/git_freeze_manifest.py --dry-run
make repo_freeze
git add manifest/
git commit -m "[UPD] manifest: freeze the versions of v#.#.#"
```

Not frozen, and listed:

- a project that is not cloned, left as it is;
- a project that another merged file also defines: the merge keeps one of the definitions depending on the order of
  the files, and the freeze writes only one;
- a clone whose commit no remote branch contains, since a new installation could not fetch it: push it first.

A clone with uncommitted changes is frozen on its commit, with a warning: its changes are not part of the freeze. The
command exits with 1 when nothing was frozen. A freeze written into the private manifest is committed with `private/`,
which only a private repository carries.

#### Freeze the upstream base

The frozen commit of a fork does not say which upstream commit it rests on. `--upstream`, or
`make repo_freeze UPSTREAM=1`, also writes it beside the fork attributes, in `fork-upstream-freeze-revision`: the merge
base of the frozen commit and the upstream branch.

```xml
<project name="web.git" path="odoo18.0/addons/OCA_web"
         remote="ERPLibre_origin_OCA" revision="18.0_dev"
         freeze-revision="0123456789abcdef0123456789abcdef01234567"
         fork-upstream-remote="OCA" fork-upstream="18.0"
         fork-upstream-freeze-revision="fedcba9876543210fedcba9876543210fedcba98" />
```

```bash
.venv.erplibre/bin/python script/git/git_freeze_manifest.py --dry-run --upstream
make repo_freeze UPSTREAM=1
```

It is the only part of the freeze that uses the network, so it is asked for: in TODO, the freeze first asks whether to
freeze the upstream base too, No by default, and the answer holds for the dry run and for the write. Only a fork whose
upstream is DECLARED is queried, `fork-upstream-remote` naming a `<remote>` of the merged files and `fork-upstream` its
branch: a URL guessed from the name of the remote could point to another repository. The upstream branch is fetched
into `FETCH_HEAD`, four forks at a time, and the base is computed right after. That fetch stores objects in the clone;
it moves no branch or ref and does not touch the work tree.

A shallow clone is deepened until a base appears: the fork side along its branch, from the URL of its remote, then
the upstream at the same depth, doubling from 50 to 1600 commits. Only history is added. A base is accepted only when
no shallow boundary is reachable from the frozen commit or the upstream without going through it: behind a boundary
may lie a better base, while an older common commit stays reachable through the second parent of a merge.

For each fork the report gives the frozen commit, its base, the commits of the fork since that base and how far it
lags behind upstream; that delay is shown, never written. A fork without a base is listed with its reason, and its
commit is frozen all the same:

- `upstream not declared`;
- `no upstream branch`: the upstream carries nothing for this Odoo version;
- `upstream unreachable`, or `fork unreachable` when a shallow clone needs the fork's remote to deepen;
- `shallow: no base within 1600`: no safe base within 1600 commits;
- `no merge base`: the histories share no commit;
- `ambiguous merge base`: several merge bases, and none to pick.

The base only holds for the frozen commit beside it: a freeze that changes `freeze-revision` without computing a base
removes it, and a freeze without `--upstream` keeps it only while the commit does not change. `make repo_unfreeze`
removes both attributes. Like `freeze-revision`, it never reaches git-repo: the merge consumes it, and drops it from
the files the freeze does not write. The header of TODO › Execute › Git repository › Repo counts the forks with an upstream
base, read from the files without network.

#### Freeze the branches

`--branches`, or `make repo_freeze BRANCHES=1`, also writes in `revision` the branch each clone is on, when it differs
from the manifest: a clone left by the fork upgrade on its dated branch `<branch>_maj_<YYYYMMDD>` makes the
reconfiguration follow that branch, while `freeze-revision` pins its commit. A detached HEAD changes nothing, and a
`revision` that is already a commit is never replaced by a branch.

Only a branch that the project's remote carries, its tracking branch containing the frozen commit, is written; the
others are listed, and their project keeps its branch: `branch not on the remote`, `branch ahead of the remote`,
`branch diverged from the remote`. The script pushes nothing. In TODO, the freeze asks after the upstream base whether
to freeze the branches too, No by default; before the dry run, it lists the branches missing from their remote or
ahead of it and offers to push them, all, one by one or none, none by default. Each push puts the local branch on the
branch of the same name, never forced: a diverged branch stays listed. `make repo_unfreeze` keeps `revision`.

A dated `revision` returns to its base branch, with or without `--branches`, once the remote's base branch contains the
frozen commit: that is the state the publication of a pass leaves, the dated branch pushed onto the fork's branch and
the clone detached on it. The fork upgrade always works on the base branch: a pass names `<branch>_maj_<YYYYMMDD>` and
publishes onto `<branch>`, never onto a dated branch, and the cleanup of merged branches never offers the branch the
manifest follows.

#### Push the repositories to a remote

TODO › Execute › Git repository › Repo › Push the repositories to a remote, or `make repo_push_remote REMOTE=<name>`,
pushes every cloned repository of the active Odoo version to a remote of the clones, eight at a time, never forced:
a remote that holds commits the clone lacks refuses the update, and the refusal is reported. The remote is one the
clones already carry, or a new one set from the base URL of a forge (`URL=`): each clone receives
`<base>/<owner>/<repo>.git`, the owner being the last segment of the `fetch` URL of its manifest remote, so the forge
gets the same tree as the original host. A new remote cannot take the name of a manifest remote, whose URL git-repo
rewrites at every sync; it fetches no tags and `skipFetchAll` keeps it out of `git fetch --all`. A clone where the
name already points to another repository keeps it and is left out.

The content is asked for, the lightest by default: `manifest`, the checked-out commit on the branch the manifest
follows, without a dated suffix; or `all` (`MODE=all`), every local branch, every tracking branch of the manifest
remote and every tag. A shallow clone is pushed as is unless its full history is fetched first, which TODO asks for
and `UNSHALLOW=1` requests: many servers refuse a truncated history. `DRY_RUN=1` shows the refspecs and pushes nothing.

When the freeze offers to push the branches it cannot write, it pushes them the same way, in parallel, and can target
another remote of the clones; the freeze still writes a branch only when the manifest remote carries it.

TODO first asks whether to push the ERPLibre repository too, the one that holds `manifest/`, Yes by default: its
checked-out branch goes under the same name to `<base>/<owner>/<repo>.git`, the owner and the name read from its
`origin` URL, so a new installation can start from the forge.

Instead of a URL, `qemu` creates the forge in a local QEMU VM (Ubuntu 24.04, 4 vCPU, 4 GB, 60 GB; 15 to 40 minutes,
`sudo` to create the VM). Once cloud-init has finished, which trusts the host's download cache, the VM receives the
code of this checkout through a git bundle, `.venv.erplibre` only, no Odoo, then Forgejo with push-to-create, registration closed, private repositories by default and shallow pushes
accepted. The administrator account must not share a name with an owner of the repositories, case aside. Its
password, drawn at random and passed on standard input, and the token created with it are stored in the KeePass vault
(`Forgejo admin <host:port>`, `Forgejo token <host:port>`); without a vault, the password is shown once. Your SSH
public key is added to that account, and the forge's host key replaces any older one for the same address in
`~/.ssh/known_hosts`. The forge's web URL and token stay known for the session: preparing the forge asks neither for
a token nor for consent to plain HTTP, which only crosses the host's libvirt bridge. A failed step leaves the VM in
place with its log, `~/.erplibre/forge/<vm>.log`.

#### Sync from a forge: a private manifest overlay

After a push to a forge remote, TODO offers, No by default, to write `private/manifest/git_manifest_forge_<remote>.xml`;
TODO › Repo › Sync from a forge writes or removes it at any time. The overlay holds only `<remote>` elements: each
manifest remote of the pushed repositories keeps its name and gets `<base>/<owner>/` as `fetch`. The file is listed
last in `private/default_git_manifest.csv`, and the merge gives the last file that defines a remote the last word, so
projects, revisions and freezes are unchanged and the forge's address stays out of `manifest/`; the upstream base of
the freeze (`UPSTREAM=1`) ignores the overlay, since the forge does not hold the forks' upstreams. A remote is
redirected whole: the projects of the merged manifests that it serves but that are not on the forge, those of the
fragments common to every version for instance, are listed, and the choice is then `partial` (by default: only the
remotes whose every project is on the forge), `all` or `cancel`. From the menu, a clone counts as on the forge when
its remote points to `<base>/<owner>/<repo>.git` and `git ls-remote` finds its manifest branch there. It takes effect
at the next reconfiguration, which TODO offers in the checkout's current mode, No by default; removing the file and
reconfiguring brings back the original URLs. The remote's name must suit a file name: letters, digits, `.`, `-`,
`_`.

#### Open pull requests on a forge

TODO › Repo › Open pull requests on a forge takes a forge remote of the clones and every clone whose checked-out
branch is not its manifest branch. After one confirmation, each branch is pushed under its own name, in parallel and
never forced, then a pull request goes from it to the manifest branch in the same forge repository, titled with the
subject of its last commit. A clone is skipped when the manifest branch is missing on the forge, or when it already
holds the branch's commit. An open pull request for the same pair is reused, never duplicated.

When the ERPLibre checkout carries the same remote, TODO also offers, Yes by default, a pull request for ERPLibre
itself, from its checked-out branch to a base asked for: the default branch of the forge repository when it differs
from the checked-out branch, otherwise `develop`, or `master` when the checked-out branch is `develop`. The ERPLibre
repository must already be on the forge. A base missing from the forge is offered for a push, No by default, from the
local branch or from its `origin` tracking branch, never forced. Actions is then enabled on that repository (see CI on
the forge below), before the pull request opens; a forge that does not report Actions on the repository is flagged. A
forge that refuses to enable Actions (repository admins only), or keeps it off, is reported as a warning, and the pull
request still opens.

#### Follow the pull requests of a forge

TODO › Repo › Follow the pull requests of a forge takes a forge remote of the clones and reads, through the API, the
forge repository of every clone that carries it, plus the ERPLibre repository when it carries the same remote. A pull
request concerns a clone when its head is one of the clone's local branches, from the same forge repository and not
from a fork of the same name, or when its base is the clone's manifest branch. Every open one is read; among the
closed ones, only the five most recently updated. Each line gives the state (open, draft, merged, closed), the number
of comments (💬, the `comments` field of the pull request), then, for an open one, the review — the last decisive
review of each reviewer: one request for changes outweighs the approvals — and the CI, the combined status of the head
commit, which Forgejo Actions fills in. A merged one says whether its merge commit is already in the local branch of
its base. Titles and URLs come from the forge: their control characters are shown as `?`. A repository missing from
the forge is reported and the others go on.

The merged work that the local branches lack is then offered, one line per repository and base, by numbers, `all`, or
Enter for none. Fetching it runs under the lock of the pull passes, ERPLibre first, then the clones in parallel. The
fetch moves the tracking ref `<remote>/<base>` only. A missing local branch is created, without upstream
configuration, so `repo sync` and `repo prune` leave it alone; an existing one only moves by fast-forward: when
checked out, on a work tree without tracked changes; otherwise git refuses a non-fast-forward and a branch checked out
in another worktree. A local branch that is ahead, diverged, or that a shallow clone cannot compare is left as is and
reported, as is a clone in the middle of a rebase or a merge. No checked-out branch changes outside a fast-forward,
no branch is deleted, nothing is pushed and nothing is written on the forge. A merged commit that the tracking branch
of the manifest remote lacks is flagged: the next sync would bring back the upstream tip; push it (Push the
repositories to a remote, mode `all`) or sync through an overlay of that remote.

When the checkout has a freeze, the freeze of the projects that are already frozen then moves to the fetched commit,
only forward: the merged commit must descend from the frozen one, and the project must be declared with a `path` and
merged into its manifest branch. The commit must also be published at the manifest URL — a commit on the forge only
would break every installation without the private overlay, since `manifest/` is tracked; the command to push it is
shown otherwise. TODO previews each file and project, then writes after a confirmation, No by default. Changing the
freeze removes `fork-upstream-freeze-revision`, and the files of other Odoo versions that carry the same freeze
move too. The token needs no `issue` scope: everything is read from the pull request and repository endpoints.

#### Prepare a Forgejo forge

A new remote set from a forge URL offers, before pushing, to check the forge through its API (Forgejo, `/api/v1`)
and to create the missing organisations, private: push-to-create never creates the owner of a repository, so each
organisation must exist before the first push. Names are compared without case, as Forgejo does, and a name Forgejo
refuses (letters, digits, `-`, `_`, `.`, 40 characters at most) is reported, not sent. The repositories are created
through the API only on request, private and empty: a forge set for push-to-create creates them on the first push.
Anything that already exists is reused, never changed. An owner that is the account of the token gets its
repositories on that account; another user account is reported and left out.

The API lives at the web URL of the forge, asked for when the remote is an SSH URL. The access token, with the
`write:organization`, `write:repository` and `write:user` scopes, comes from `EL_FORGEJO_TOKEN`, then from the
ERPLibre KeePass vault, one entry per forge (host and port) in the `ERPLibre Forgejo` group. Otherwise TODO offers
three ways, the first by default: paste it without echo; create it through the API with the account name and
password, which over plain HTTP to another host asks its own confirmation, No by default; or create it on the forge host over SSH with the Forgejo admin CLI, at the paths of the repository's
installer and with `sudo` without a password (`sudo -n -u git /usr/local/bin/forgejo admin user generate-access-token
… --raw`). It may then be stored in the vault; when no vault is configured, TODO offers to create one, through the
same flow as the VPN secrets: a path, a master password typed twice, a file in mode 0600, and `kdbx.path` written to
the private configuration, which git does not track. A refused token can be typed again, and the new one replaces
the stored entry. It travels only in the `Authorization` header, never in a URL nor in `env_var.sh`, which the repository
tracks, and an error message that would carry it masks it. The client ignores `~/.netrc`, which would otherwise
replace the token with a password, and follows no redirect, which would turn a creation into a read. Plain HTTP to
another host than this machine asks for confirmation, No by default. Without a menu, `make forge_prepare URL=<web
URL>` does the same (`CREATE_REPOS=1`, `DRY_RUN=1`), and refuses plain HTTP unless `--allow-http`.

#### Follow the origins: mirrors on the forge

TODO › Repo › Follow the origins: mirrors on the forge gives each forge repository `<owner>/<repo>` a native Forgejo
pull mirror `<owner>-mirror/<repo>`: a private organisation per owner, the repository name unchanged. A mirror is
read-only, it accepts neither push nor pull request, hence a separate namespace; a mirror organisation whose name
matches a known owner, without regard to case, is left out, as is an owner whose name already ends in `-mirror`. The
forge refreshes each mirror every interval chosen at creation (`1h` by default, `10m` at least, the Forgejo `[mirror]
MIN_INTERVAL`). The origin is the manifest remote of the project, the fork on GitHub, not the fork's upstream;
ERPLibre itself follows on the branches typed, `develop` and `master` by default when they exist under
`refs/remotes/origin`, never a branch that heads an open pull request on the forge. Only an origin that reads
anonymously over https is followed: a private origin is reported and left out, and no GitHub token ever enters the
forge. Names, collisions and the configuration are checked before the first API call; an existing repository is never
changed, and one that is not a mirror is reported as a failure. A repository that is not the mirror of the manifest
origin is not followed, and any pair the host already holds for its working repository is removed.

A systemd timer on the forge host (`erplibre-forge-sync.timer`, hourly, `Persistent`) then moves each working branch
to the tip of its mirror, by fast-forward only. It reads the bare repositories of the forge on disk and pushes from
the mirror to the working repository through the forge over local HTTP, so hooks run and the base of every pull
request updates. The push is never forced: git refuses, on the client side, a tip that is not an ancestor of the
mirror tip. A working repository missing on disk receives nothing, since the forge creates repositories on push.

| State | Meaning |
|---|---|
| `a_jour` | the working branch is the mirror tip |
| `avance` | fast-forwarded to the mirror tip |
| `creee` | branch created from the mirror (ERPLibre branches only) |
| `en_avance` | the working branch is ahead of the origin: merged work not published yet |
| `divergent` | both moved; left as is, with the date it was first seen |
| `absente`, `absente_miroir` | the branch is missing from the working repository, or from the mirror |
| `depot_absent` | the working repository is missing from the forge |
| `refuse`, `erreur` | the forge or git refused the push; the pass fails |

A pull request merged on the forge makes its base `en_avance`; once the origin moves too, it becomes `divergent`.
Resolve it in a clone: merge or rebase the origin, then push, or publish the change upstream so that the origin
catches up. The entry also shows the last pass (`s`) or runs one now (`n`).

On the forge host, the configuration lives in `/etc/erplibre-forge-sync/config.json`, the forge URL, the repository
root and the account in `/etc/erplibre-forge-sync/environment`, and the state of the last pass in
`/var/lib/erplibre-forge-sync/etat.json`. The token, with the `write:repository` scope, is created on the host by the
Forgejo admin CLI, stored in `/etc/erplibre-forge-sync/token` (root, 0600), and reaches the service only through
systemd `LoadCredential=`; it never leaves the host and is never shown. TODO sends the configuration over standard
input and nothing secret.

```bash
sudo systemctl start erplibre-forge-sync.service     # one pass now
journalctl -u erplibre-forge-sync                    # its log
sudo systemctl disable --now erplibre-forge-sync.timer
FORGE_SYNC_ACCOUNT=<account> FORGE_SYNC_NEW_TOKEN=1 bash ~/.erplibre-forge-sync/install_forge_sync.sh
```

The last line replaces the token; an older one stays valid until it is revoked in the web interface (Settings ›
Applications). This needs a forge installed by `install_forgejo.sh` and `sudo` without a password on its host. The
installer refuses a `[repository] ROOT` under `/home`, `/root` or `/run/user`: the unit sets `ProtectHome=true`, and
every repository there would read as `depot_absent`.

#### CI on the forge: Forgejo Actions with a host runner

Creating a forge VM (`qemu` as the remote URL) also offers, Yes by default, a CI runner: `forgejo-runner` in HOST
mode, installed by `script/forgejo/install_forgejo_runner.sh` under the `forgejo-runner` system account, with the label
`erplibre-host`. There is no Docker: jobs run directly on the VM, which keeps the VM small and needs neither images
nor a registry. A runner that fails to install leaves a working forge, and the log says why. The checksum of the
runner binary is mandatory, and the shared registration secret never appears on a command line.

The jobs call host tools directly, without a container: `make`, `psql`, `openssl` and `git`. The installer adds the
missing ones with the package manager it finds (`apt-get`, `dnf`, `zypper` or `pacman`; `postgresql-client` on Debian
and Ubuntu, `postgresql` elsewhere) and calls none when all are present, so replaying it changes nothing.
`FORGEJO_RUNNER_PACKAGES` replaces this list (space-separated package names); set empty, no package is installed. A
host without a known package manager stops the installer, unless this variable is empty. Without these tools, the
tests that call them fail, not the installation. The tests that commit set their own git identity: the
`forgejo-runner` account needs no global one.

Actions is enabled in `app.ini`, key by key, never by rewriting the file, and the repositories created afterwards get
no Actions unit (`[repository] DEFAULT_REPO_UNITS` without `repo.actions`). Only the ERPLibre repository runs jobs: its
Actions unit is turned on when TODO opens its pull request. The addon repositories, which may carry
`.github/workflows` that Forgejo would read, and the read-only mirrors never create a run. A pull request opened
before Actions was enabled gets its CI on its next push.

The workflow, `.forgejo/workflows/unit_test.yml`, runs `script/test/run_unit_test.sh` on every pull request (`opened`,
`synchronize`, `reopened`), and on no push. A push to the head branch of an open pull request is a `synchronize`,
including a fast-forward by the mirror timer, and runs the CI on code that came from the origin: the mirror entry
therefore follows neither the checked-out branch nor a branch that heads an open pull request. This is checked when the
entry runs: a pull request opened later from a followed branch gets a run at each advance of the timer. The job fetches
the head of the pull request and its base into a persistent bare repository, with the job token passed to git through
`GIT_CONFIG_*` only, then checks out the head on a branch of its name, with `origin` on the token-free forge URL.
`script/forgejo/ci_venv.sh` links `.venv.erplibre` to a persistent venv under
`/var/lib/forgejo-runner/cache/venv/<python version>-<key>`, the key being a digest of `conf/python-erplibre-version`
and `requirement/erplibre_require-ments.txt`: it is rebuilt only when one of them changes, and the `EL_CI_VENV_KEEP`
most recent venvs are kept (3 by default). The forge creation builds this venv ahead, so the first pull request does not
wait for it. The runner takes one job at a time: the installer refuses a `FORGEJO_RUNNER_CAPACITY` other than 1, since
pruning would remove a venv that a concurrent job still uses.

The trust model of host mode: the code of a pull request runs as `forgejo-runner`, without a container. It can read
the runner token and alter the venv and git caches for the next jobs. `ProtectHome` hides the operator's checkout and
SSH keys from it, `NoNewPrivileges` keeps it away from any setuid, and the account is in neither `sudo` nor the
Forgejo group. This is acceptable on a private, disposable forge with closed registration whose only pull request
authors are its operators; do not open such a forge to outside contributors.

On another Forgejo without a runner of this label, the jobs stay pending; GitHub ignores `.forgejo/`. The CI state of
a pull request shows in TODO › Repo › Follow the pull requests of a forge. To install or upgrade the runner again, in
the VM:

```bash
cd ~/git/erplibre && ./script/forgejo/install_forgejo_runner.sh
sudo systemctl status forgejo-runner
sudo journalctl -u forgejo-runner -f
```

A forge created before this runner keeps Actions on its existing repositories: `DEFAULT_REPO_UNITS` only applies to
repositories created afterwards.

#### Install or reconfigure on the commits

```bash
make repo_configure_all FREEZE=1
# same, from the script
./script/manifest/update_manifest_local_dev.sh --freeze
```

`.repo/local_manifests/erplibre_manifest.xml` then carries the commit in `revision`, and the branch in `upstream` and
`dest-branch`: `repo sync -c` fetches the commit, and a branch opened by `repo start` follows the branch rather than
the commit. `freeze-revision` never reaches that file, git-repo does not know it. A project without `freeze-revision`,
added after the freeze or skipped by it, follows its branch, and the reconfiguration lists it under a WARNING; a file
that freezes none of its projects, such as an installed version never frozen, gives a single WARNING line instead of
one per project. The projects of the files the freeze does not write are only counted. A `freeze-revision` found in one of those files is
ignored and listed under a WARNING: `make repo_unfreeze` removes it.

In TODO, `Installation` asks for the environment once an Odoo version is chosen, before the extra modules:
`Development` follows the branches, `Production` installs on the frozen commits of that version. It shows how many
projects are frozen, and falls back to development, saying so, when no manifest of that version carries a freeze.

In TODO › Git repository › Repo, Synchronize, Reconfigure and Switch to production, like Switch to production in the
health check, first read the clones and run nothing when `repo sync` would discard local commits: a detached HEAD off
its target whose commit no reference holds and the manifest URL does not publish, or a branch tracking an upstream
that git-repo would reset — its local commits older than the oldest one whose committer is the user (`git var
GIT_COMMITTER_IDENT`), all of them when none is, unless another reference holds them. Each such repository is listed with the command that keeps its
commits, `git -C <path> switch -c <branch>`.

#### Follow the branches again

A reconfiguration without the argument follows the branches, whether the files carry a freeze or not: the freeze
stays written, ready for the next `FREEZE=1`. `make repo_unfreeze` removes it from every source file, the private
manifest of every Odoo version included:

```bash
# follow the branches, the freeze stays written
make repo_configure_all
# remove the freeze from every source file, then commit
make repo_unfreeze
```

#### Compare two freezes

A side of the comparison is an ERPLibre revision (`HEAD`, a tag, a commit), `worktree` for the files of `manifest/` on
disk, or `clones` for the commit each clone is on. Without argument, the committed freeze is compared to the clones:
what moved since the last freeze. The report also says which commit ERPLibre is on, whether `manifest/` holds a freeze
not committed yet — a `freeze-revision` or a `fork-upstream-freeze-revision` that differs from HEAD, the base alone
being enough —, and which clones carry uncommitted changes.

```bash
make repo_freeze_diff                                # HEAD -> clones
make repo_freeze_diff TO=worktree                    # what the last freeze wrote
make repo_freeze_diff ARGS=--previous                # previous freeze -> last freeze
make repo_freeze_diff FROM=v1.8.0 TO=HEAD ARGS="--log --group-by module"
.venv.erplibre/bin/python script/git/git_freeze_diff.py --list   # commits that changed a freeze
```

A compact table lists each changed project: old and new commit, commits gained and lost (`rollback` when the new
commit only goes back), files and lines changed. A line above it gives the totals of all changed projects: commits
gained and lost, files, lines added and removed, and how many projects a missing commit or a shallow clone leaves
out. Below it, each project's diffstat is shown whole when the total is
short, and limited to 10 files beyond 60 changed files; `--stat-count N` decides, 0 shows everything. The changed lines
are then grouped by file type, Odoo module or folder (`--group-by`), per project and for all of them. `--log` adds the
`git log --oneline` of each project, `--tig N` opens the history of project N in tig, or of each in turn without N.

Commits are compared inside the local clone, without network. A commit the clone lacks is listed with its full SHA;
`--fetch` fetches those commits from every remote of the clone, in parallel, before counting. In a shallow clone, two
commits without a known common ancestor are not counted (`? shallow`): the cut history would show a divergence that
does not exist. `--previous` and `--list` keep the commits that pin at least one project to a new commit; a commit that
only unfreezes, or only edits another part of a frozen line, is not a freeze.

The `vs branch` column places both commits on the branch the manifest names: `18.0 -12->tip` means the old commit was
12 commits behind the tip of `18.0`, and the new one is the tip; `+2 off` counts commits that are not on that branch.
Below it, each project names the refs of the clone that point to or contain each commit (branches, remote branches,
tags, git-repo's `m/`), the ERPLibre branches and tags whose `manifest/` freezes that same commit, and the date of the
clone's last fetch: remote branches are as fresh as that fetch, and a clone not fetched for over 7 days is listed.
`--fetch` refreshes the branches and tags of every changed clone and fetches the commits it lacks, in parallel.
`--graph N` opens the decorated graph of both commits and the tip of their branch, from their common ancestor.

Between two freezes, a fork whose `fork-upstream-freeze-revision` changed carries `upstream <old> -> <new> +N -M` in
its notes: the upstream commits of the new base missing from the old one, then the reverse, `-` standing for a side
without a base. The counts are left out when a base is missing from the clone, or when a shallow clone does not know
their common ancestor. The base can change under a frozen commit that does not: such projects are listed under
`Upstream base changed, same frozen commit`. The `clones` side has no base, and shows no such line.

A side may be any ERPLibre branch or tag: `--list-refs` lists those holding a freeze. `--matrix` shows, project by
project, the frozen commit in several sides at once, by default those branches and tags, `worktree` and `clones`;
only the projects where they differ, `=` standing for the commit of the column to its left:

```bash
.venv.erplibre/bin/python script/git/git_freeze_diff.py --list-refs
make repo_freeze_diff ARGS="--matrix v1.8.0,origin/master,clones"
make repo_freeze_diff ARGS="--graph 1"
```

In TODO › Execute › Git repository › Repo, entry 15 offers the usual comparisons, a choice of two revisions among the freeze commits and the
ERPLibre branches and tags, and the matrix. On the report: a number opens tig on that project, `a` on each in turn,
`b N` the graph with the branches, `l` the log, `d` and `s N` the diffstats, `g` the next grouping, `f` the refresh,
`w` the command that opens an old commit in a git worktree beside the clone, without moving it.

#### Read the state of the code as JSON

`script/git/repo_state.py` writes on its standard output a JSON object, versioned by its `schema` field (1), meant for a
program rather than a person, such as an Odoo module that stores it in the database. It only reads — no
fetch, no checkout, no index written — and every git call runs with `-c safe.directory=*`, `GIT_TERMINAL_PROMPT=0`,
`GIT_OPTIONAL_LOCKS=0` and a timeout (`--timeout`, 30 s by default), so that the account of an Odoo service can run
it on clones it does not own.

`snapshot`, the default command, gives the ERPLibre version and commit, the Odoo version, the mode (`branches` or
`frozen`, read in the local manifest as the menu header does), and for each repository of the local manifest: its
HEAD, the commit its `revision` asks for, `freeze-revision`, the upstream of a fork, the Odoo modules it holds with
the version of their `__manifest__.py` (read with `ast.literal_eval`, never imported), and a state: `conforme` (HEAD
is the requested commit), `en_avance` (HEAD descends from it), `decale` (any other case), `absent` (not cloned),
`hors_manifeste` (a clone under `odoo<V>/` the manifest does not name), `erreur`, and with `--dirty`, which also runs
`git status` in every clone, `sale`: a modified tracked file or an untracked file that no `.gitignore` covers, such as
a module copied into the clone; ignored files (`.pyc`, `__pycache__`) do not count.
That state compares HEAD with the local manifest only, which follows a branch outside a frozen checkout; `freeze`
compares HEAD with the `freeze-revision` that the merge applies — from the files of the active Odoo version, of the
installed ones and from the common fragments listed in `conf/` — and gives `ahead`, `behind` and an alignment: `conforme`, `en_avance` (the
freeze needs redoing), `en_retard` (the clone needs to move forward), `decale`, `introuvable` (the frozen commit is
not in the clone), `indetermine` (a shallow clone where both sides seem to hold commits) or `erreur`. `fingerprint` hashes everything
but the date: two snapshots of the same state share it. About 250 repositories take a second or two without `--dirty`.

`between` lists the commits between two revisions of a clone, bounded by `--max` (200), and says when the list is
cut or when the old commit is unknown to the clone; `--paths` adds the modules whose files differ between the two
commits (`changed_modules`) and the changed files, bounded by `--max-paths` (1000). `cross-version` compares a
repository with the same path under the other `odoo<V>/` trees of the checkout: presence and version of each module,
our commits of the other version's fork that have no equivalent here, matched by `git patch-id --stable` on the
module directory then by subject, the recent history of each module on both sides, and the diffstat of the modules
both sides hold; `--full` adds the whole diff, bounded by `--max-bytes`. Our commits start at the newer of two
upstream bases: the merge base with the upstream tracking branch, or `fork-upstream-freeze-revision` when it descends
from that merge base, since only the upgrade diagnostic advances the tracking branch. The output stays bounded on a
repository as large as the Odoo core: the diffstat counts every file but lists at most `--max-paths` (100) per module
and `--max-paths-total` (1000) in all, and without `--module` only `--history-modules` (100) modules get a history,
those that differ first. A repository that fails is reported in its entry, never as a traceback. Exit codes: 0 done, 1 internal
error, 2 usage, 3 target not found.

```bash
.venv.erplibre/bin/python script/git/repo_state.py --pretty
.venv.erplibre/bin/python script/git/repo_state.py snapshot --dirty --repo odoo18.0/addons/OCA_web
.venv.erplibre/bin/python script/git/repo_state.py between odoo18.0/addons/OCA_web OLD_SHA NEW_SHA --max 50
.venv.erplibre/bin/python script/git/repo_state.py cross-version odoo18.0/addons/OCA_web --module web_responsive --full
```

#### Apply an upgrade pass without the menu

`script/git/repo_apply.py --apply --confirm <Odoo version> --expect <path>...` applies a pass for a caller that has
already shown the dry run and collected consent, such as the Odoo module `erplibre_info_git_fetch`; it prints JSON. It runs the
diagnostic again and refuses to write anything (exit code 4) unless the forks without predicted conflict
(`a_rebaser`, `en_retard`) are exactly the `--expect` paths. `--expect <path>=<upstream sha>:<HEAD sha>` also pins
the state the dry run showed, from the `cible_sha` and `head` of its diagnostic: a pinned fork whose upstream or
HEAD moved since refuses the pass the same way, listed under `derives`, so the rebase never lands on commits nobody
reviewed. `--confirm` must be the active Odoo version
(exit code 2 otherwise). The forks with a predicted conflict (`en_conflit`, `absorbe`) are left
to the menu and listed under `laisses`. A fork that conflicts anyway has its rebase aborted and returns to its start
commit, state `conflit_annule`: no tree is left with conflicts. The pass is recorded under `tasks/git_repo_upgrade/`
like a pass of the menu, and nothing is pushed.

```bash
.venv.erplibre/bin/python script/git/repo_apply.py --apply --confirm 18.0 --expect odoo18.0/addons/OCA_web
.venv.erplibre/bin/python script/git/repo_apply.py --apply --confirm 18.0 --expect odoo18.0/addons/OCA_web=UPSTREAM_SHA:HEAD_SHA
```