---
name: git_prepare_merge
description: "ERPLibre merge preparation: changelog entry, then the merge message for the current branch."
disable-model-invocation: true
allowed-tools:
  - Bash(git status:*)
  - Bash(git branch:*)
  - Bash(git log:*)
  - Bash(git diff:*)
  - Bash(git merge-base:*)
  - Bash(git fetch:*)
  - Bash(sed:*)
  - Bash(make doc_markdown:*)
  - Bash(python3:*)
  - Read
  - Edit
  - Write
---

## Context

- Current branch: !`git branch --show-current`
- Branch commits: !`git log --oneline $(git merge-base HEAD master)..HEAD`
- Files touched: !`git diff --stat $(git merge-base HEAD master)..HEAD`
- Working tree: !`git status --porcelain`
- Contains the last fetched master: !`git merge-base --is-ancestor origin/master HEAD 2>/dev/null && echo yes || echo "NO — see step 0"`
- Changelog head: !`sed -n '24,45p' "$(git rev-parse --show-toplevel)/CHANGELOG.base.md" 2>/dev/null || echo "(no CHANGELOG.base.md at the root of this repository)"`

## Task

Prepare the merge of the CURRENT branch into `master`. Two deliverables, in
this order: the changelog entry, then the merge message. Nothing is merged
here — `/git_prepare_merge` prepares, the human merges.

### 0. The branch sits on the current `master`

The work lives on a `dev/<name>` branch forked from `master` and lands there
through `git merge --no-ff`. On `master` itself there is no branch to merge:
say so and stop.

A branch prepared on a stale base conflicts at the last moment, first in
`CHANGELOG.base.md`, where every branch adds its lines at the same place.
Before reading anything, make sure the branch contains the latest `master`:

```bash
git fetch origin master
git merge-base --is-ancestor origin/master HEAD && echo "up to date" || echo "rebase needed"
```

When it does not, stop and write nothing. Give the human the commands:
`git rebase origin/master`, with `--update-refs` when another branch is
stacked on this one, the tests again, then `git push --force-with-lease` if
the branch was already pushed. Rewriting the branch is the human's call.
Resume once the check answers `up to date`.

From here on the base is `git merge-base HEAD origin/master`. A local
`master` behind `origin/master` gives an older base, and the commit list of
the Context above then carries work merged by others. When `git fetch`
cannot reach the remote, use the local `master` and say in the report that
it was not refreshed.

### 1. Read the branch

Read the WHOLE branch before writing a word — `git log -p <base>..HEAD` for
the commits, `git diff <base>..HEAD` for the net result. A merge message
summarises what the branch delivers, which is rarely the concatenation of its
subjects: commits that undo each other cancel, and a fix to a feature added on
the same branch is part of the feature, not a separate line.

Stop and say so, rather than inventing, when the branch is empty, when it is
already merged, or when the working tree carries changes not yet committed —
uncommitted work is not part of the merge and must not be described as if it
were.

### 2. What the branch makes stale for agents

The skills, rules and command templates are read by agents that execute
what they say. A branch that renames a script, adds a tool or changes a
command's usage leaves them teaching the old way, and nothing fails until an
agent follows them. Run:

```bash
python3 script/claude/claude_impact.py
```

It compares `<base>..HEAD` — committed work only — with the agent
documentation tracked at HEAD (`.claude/` with the hooks of
`settings.json`, `CLAUDE.md`, `conf/template_claude_commands_*.md`). Exit
0: nothing to report. Exit 1: passages to read, below. Add `--base master`
when step 0 fell back to the local `master`.

The script lives at the root of ERPLibre. In any other repository, an
addons repository for one, python3 answers `can't open file`: skip this
step and say in the final report that the check did not run, and why. Any
other exit 2 is a usage or git error whose message says what to type: type
it, or name the base with `--base <ref>`. If it still fails, stop and show
the message to the human; the step has not passed.

Read each passage it lists against the branch diff:

- **a. stale**: a deleted or renamed path still cited. The passage is wrong.
- **b. changed and cited**: reread the passage against the diff of that
  file. A renamed option, a new default or a new refusal makes it wrong.
- **c. new, cited nowhere**: an entry point no agent will find. The skill
  of its area should name it, all the more when the passages quoted with it
  still chain by hand what the new tool does.
- **d. make targets**: a removed target still cited is stale; an added one
  deserves a line next to its neighbours.
- **e.** the agent documentation the branch already edits: part of what
  step 1 reads.

A stale passage, or a new tool missing from the skill that covers its area,
means stop and write nothing, as in step 0: propose the edit — file, passage,
new wording — to the human as a commit on this branch. Committing it is the
human's call. Once it is committed, resume at step 1: the new commit is part
of the branch, absent from the Context above, so list the commits again with
`git log --oneline <base>..HEAD` and read it, then run this step again; the
finding fixed must be gone. Once it is declined, resume at step 3. A finding
judged harmless is named in the final report, with its reason, in a line.

### 3. The changelog entry

`CHANGELOG.base.md` at the repository root is the SOURCE. `CHANGELOG.md` and
`CHANGELOG.fr.md` are generated by mmg and every direct edit to them is lost
at the next `make doc_markdown` — never open them to write.

The entry goes under `## [Unreleased]`, in the section that fits: Added /
Ajouté, Changed / Modifié, Fixed / Corrigé, Removed / Retiré, Security /
Sécurité. Create the pair of headings if the section does not exist yet, in
the file's own order.

The file alternates language blocks with markers. Within one section the
English bullets sit under `<!-- [en] -->` and the French translation under
`<!-- [fr] -->`, in the SAME order: the two lists are read side by side, and a
bullet added to one language only leaves the other half wrong. Nothing goes
under `<!-- [common] -->` but the version headings.

What a bullet says: what the software now DOES or REFUSES, in the present, for
someone who was not on this branch. It is longer than a commit subject and
shorter than the commit body — the reader is choosing whether to upgrade, not
reviewing the diff. Keep the failure mode removed, the figure that bounds it,
the flag or the file a user has to know. Drop the internals nobody outside
calls.

The two rules of `.claude/rules/04-code-conventions.md` hold here as
everywhere: nothing identifying — no customer, no real database, no host, no
address, no account path — and the code as the subject, never the session
that produced it.

Regenerate afterwards, and stage the three files together, the generated pair
being what most readers actually open:

```bash
make doc_markdown
git status --porcelain CHANGELOG.base.md CHANGELOG.md CHANGELOG.fr.md
```

### 4. The merge message

Resolve `{MODEL}` exactly as `/commit` does — the trailer is required here
too, a merge message being as AI-assisted as any other. Run:

```bash
python3 -c "
import glob, json, os, sys
sid = os.environ.get('CLAUDE_CODE_SESSION_ID', '')
hits = glob.glob(os.path.expanduser('~/.claude/projects/*/%s.jsonl' % sid)) if sid else []
mid = ''
for path in hits[:1]:
    with open(path) as fh:
        for line in fh:
            try:
                m = json.loads(line).get('message', {}).get('model', '')
            except Exception:
                continue
            if m and not m.startswith('<'):
                mid = m
if not mid:
    sys.exit('UNKNOWN')
mid = mid.removeprefix('claude-')
parts = [p for p in mid.split('-') if not (len(p) == 8 and p.isdigit())]
print('Claude %s %s' % (parts[0].capitalize(), '.'.join(parts[1:])))
"
```

The shape, as this repository writes it:

```
Merge branch '<branch>'

[TAG] scope: what the branch delivers, in English, 72 characters maximum

<N> commits. Why the branch existed: the failure mode it removes, the
figure that bounds it, what was verified and how. Wrap at 80 characters.

--- FR ---

[TAG] portée : ce que livre la branche, traduit en français

The same body, translated.

Assisted-by: {MODEL}
```

The first line stays `Merge branch '<branch>'` — git writes it, tools read it,
and a merge whose first line says something else no longer looks like a merge
in `git log --oneline`. The tagged line beneath it is what a reader gets from
`--oneline` on the second row and from a release note, so it carries the same
duty as a commit subject: name the part of the system, then what is now
different about it. The evidence — the symptom, the quoted error, the
metaphor — belongs in the body.

The body: the same budget as a commit, per language, and here a merge covers
several commits, so it is a SUMMARY and not a list. Open by stating how many
commits the branch carries, then say what they add up to. No bullet list, no
per-commit rundown: `git log <base>..HEAD` already gives that, and a body
repeating it teaches nothing.

The bilingual rule holds as for a commit — the tagged line and the body in
English, then `--- FR ---`, then the tagged line translated under the same
tag, then the translated body — as does the ban on naming an AI in
`Co-authored-by:`, and on any `Claude-Session:` trailer: `Assisted-by:` is
the only AI trailer.

**The hook does not check this one.** `script/git/hooks/commit-msg` skips any
message beginning with `Merge `, along with `Revert `, `fixup!` and `squash!`.
Length, addresses, account paths and the order of the languages pass
unchallenged here, so the discipline is entirely yours.

### 5. Hand it over

Write the message to `tasks/merge_message.txt` — `tasks/` is not versioned,
which is why the repository sends working material there — and print the
commands the human runs, with `--no-ff` so the branch keeps a merge commit and
its history stays readable:

```bash
git switch master
git pull --rebase=merges origin master
git merge --no-ff <branch> -F tasks/merge_message.txt
```

A pull rebases, a merge keeps its merge commit. `--rebase=merges`, not a
bare `--rebase`: a merge made on the local `master` and not yet pushed is
replayed as a merge, where a bare rebase would flatten it into the branch's
commits and lose the `--no-ff` it was made with.

A merge without conflict does not call the `pre-commit` hook, and one
concluded after a conflict passes it: only a commit written on `master`
outside a merge is refused.

Do not run them. Do not switch branch, do not merge, do not push: the merge is
the human's decision and the last chance to read the message before it is
permanent. Report, in a sentence each, the changelog section written to, the
number of commits summarised, and the step 2 findings judged harmless.
