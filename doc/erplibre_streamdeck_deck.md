
# The Stream Deck deck program in ERPLibre

The deck program of ERPLibre Home is a repository of its own,
[erplibre_streamdeck](https://github.com/TechnoLibre/erplibre_streamdeck):
the `erplibre_streamdeck` package and its plugins, the classic controller
`erplibre_controller.py`, the deck lock `deck_lock.py`, the speech-to-text
translator, `requirements.txt` and its tests. It runs without ERPLibre; its
`README.md` says how. This page covers what ERPLibre adds: where the deck
program lives in a checkout, how it arrives and follows new commits, what
ERPLibre runs of it, and how to change it. `CONTRACT.md`, at the root of
the deck repository, states what each side relies on.

## In a checkout

The deck program is a Google Repo project at `script/stream_deck/deck/`,
which ERPLibre's git ignores.
`manifest/git_manifest_erplibre_streamdeck_deck.xml` points at its `main`
branch: a checkout gets the latest deck program at each update.
`script/stream_deck/deck_contract` holds the contract version ERPLibre is
written against, and `test/test_streamdeck_deck_repo.py` fails when the
MAJOR of the checkout's `CONTRACT.md` differs or its MINOR is lower: such
a checkout lacks something ERPLibre uses. ERPLibre's tests that read the
checkout go through `test/streamdeck_deck.py`, and are skipped, naming the
install command, when it is missing.

Google Repo brings it two ways:

- **The manifest update.** `conf/git_manifest_streamdeck.csv` names the
  manifest, in the group `streamdeck`, apart from the extension's
  `erplibre_home`: the base of ERPLibre Home installs without the deck.
  `git_merge_repo_manifest.py` adds it when `script/stream_deck/deck`
  exists, or with `--with_streamdeck`; an Odoo server never gets it. Every
  `script/manifest/update_manifest_*.sh` then syncs it to `main`.
- **The installer**, at the Stream Deck level:

```
make erplibre_home_streamdeck_install
```

  As for the extension (see
  [the extension in ERPLibre](erplibre_home_gnome_extension.md)), it
  takes `repo` from `.venv.erplibre`, so
  `./script/install/install_erplibre.sh` comes first, adds the deck's
  project to `.repo/local_manifests/erplibre_manifest.xml`, removing
  nothing from that file, and runs `repo sync` on that path alone at each
  run, then installs its `requirements.txt` in `.venv.streamdeck`. A base
  install run afterwards keeps the deck in the local manifest. A directory
  there that is not a repo checkout, a plain git clone or a copy, is moved
  aside whole to `script/stream_deck/deck.avant-repo-<date>/`, named in
  the summary, and put back when the sync fails: the directory the service
  runs from is never left missing or empty. On a repo checkout, a failed
  sync leaves the deck program as it is, and the summary says "NOT
  updated". `--uninstall` removes neither the checkout, nor `.repo`, nor
  the local manifest.

## What ERPLibre runs of it

`DECK_PROGRAM` of `streamdeck.conf` picks what the service
`erplibre-home-streamdeck.service` runs, through
`script/install/erplibre_home_deck.sh`: `tiler`, the package
`script/stream_deck/deck/erplibre_streamdeck`, or `controller`,
`script/stream_deck/deck/erplibre_controller.py`, both under
`.venv.streamdeck`. Without the checkout, the service's start check and the
entry point stop on one line naming `make erplibre_home_streamdeck_install`.
The make targets `streamdeck_erplibre`, `streamdeck`, `streamdeck_tiler`,
`streamdeck_translator_*`, `streamdeck_tiler_unittest` (the deck's whole
suite) and `streamdeck_translator_unittest` run a file of the checkout and
stop the same way. TODO › ERPLibre Home reads the deck lock through the
checkout's `deck_lock.py`, lists the plugins of
`erplibre_streamdeck/plugins/`, and says "Deck program: not installed"
without it. The hand-over from the service to a game,
`script/install/erplibre_home_streamdeck_handover.sh`, runs
`python3 -I script/stream_deck/deck/deck_lock.py game <command>`, the
command line of contract 1.1; on a checkout whose contract has another
MAJOR or a lower MINOR than `deck_contract`, it exits 5 before stopping
anything, naming both versions. The GNOME extension looks for the deck
program in `script/stream_deck/deck/` first (its contract 1.5).

## What the deck runs of ERPLibre

Contract 1.2 adds two files of the checkout that the deck program uses.

`script/todo/erplibre_home_doctor.py` is the catalogue of known problems of
ERPLibre Home, with their probes and repairs, shared with TODO › ERPLibre
Home › Diagnosis. Its problem and repair ids are stable: the deck keeps them
in its alert history. The deck runs it with `.venv.erplibre/bin/python`,
from the root of the checkout:

```
.venv.erplibre/bin/python script/todo/erplibre_home_doctor.py
.venv.erplibre/bin/python script/todo/erplibre_home_doctor.py --json
.venv.erplibre/bin/python script/todo/erplibre_home_doctor.py --repair-command <repair_id>
.venv.erplibre/bin/python script/todo/erplibre_home_doctor.py --run-repair <repair_id>
```

Without option, it prints each open problem and its repairs, as TODO does.
`--json` prints the whole catalogue, each problem with `probe_ok` true,
false, or null when it is not probed or only the deck sees it, and its
repairs with their `kind`. `--repair-command` prints the exact command of a
repair of kind `terminal`; `--run-repair` shows it, asks for confirmation,
then runs it with bash from the root, in the terminal the deck opened: a
sudo password is typed there and nowhere else. Both refuse, with exit code
2, an id that is not a `terminal` repair of the catalogue; nothing goes
through pkexec.

`script/todo/system_resources.py` reads the workstation's metrics (CPU,
memory, disks, network, IO, temperatures, graphics card) from `/proc` and
`/sys`, standard library only. The deck's Resources page imports it from
the checkout, and `todo_telemetry` uses it for TODO. Each metric carries its
value and the bounds of its gauge; `fraction()` and `level()` give the
filled share and the colour, green below 60 %, orange below 85 %, red
beyond, unless the metric carries its own `warn` / `crit` thresholds; a
temperature is measured against its critical limit, kept even once the
value has passed it. The FD gauge is the highest share of open file
descriptors against the soft limit among the processes of the current
account, the only ones readable without sudo, read at most every 10
seconds; it turns red from 80 %. Only then does its key take a press,
marked by a white corner like every gauge that opens something: it opens
`todo.py fd-limit <pid>`, TODO's Limit of a process for that process, in
a terminal, by the tooling venv's python. Run by hand under 80 %,
`fd-limit` says there is nothing to change and asks before going on. The two reads that run a command,
`nvidia_metrics()` (nvidia-smi) and `internet_metric()` (nmcli), are meant
for a slow thread of their own.

A card that publishes no VRAM, Intel integrated graphics (i915, xe), gets a
GPU MEM gauge: the memory of the DRM clients of the readable processes, from
`/proc/<pid>/fdinfo`, against the workstation's RAM, re-read at most every 5
seconds. A client held by several descriptors or processes counts once.

The keys of the kinds in `DETAIL_KINDS` (CPU, RAM, temperatures, swap,
graphics card, GPU memory, disks) open a detail page, one gauge per line,
from `Details.read()`: every detected temperature, hottest first; each swap
and each zram device (data stored against its size, plus compressed size,
RAM taken and algorithm), a zram used as swap shown once; every mounted
filesystem; the 24 processes of all accounts taking the most CPU or memory,
the sort switching between the two (CPU per process is the time used since
the previous read, 100 % being one full core, so the first read shows N/A);
the processes using the graphics card with their memory, plus those
nvidia-smi lists when it is present, read through a job. These reads use
`/proc` and `/sys` only. A line press does nothing.

The POWER key shows the power-profiles-daemon profile, ECO, BAL or PERF,
read by `power_profile_metric()` (`powerprofilesctl list`) in the slow
thread; its press opens one key per profile, and a press on one runs
`set_power_profile()` (`powerprofilesctl set`, allowed by polkit for the
active session, without sudo) as a job.

## Changing the deck program

A commit pushed to `main` of erplibre_streamdeck reaches every checkout at
its next update. Run the deck's tests first, in its directory:

```
cd script/stream_deck/deck
../../../.venv.streamdeck/bin/python -m unittest discover -s tests
git push TechnoLibre HEAD:main
```

`make streamdeck_tiler_unittest`, from the ERPLibre root, runs the same
suite. A change the other side can see bumps the contract version in
`CONTRACT.md`, as `CONTRACT.md` says. A MINOR bump needs nothing else;
record it in ERPLibre's `deck_contract` once ERPLibre relies on what it
adds, since a clone below it then fails ERPLibre's tests. A MAJOR bump
breaks the checkouts until ERPLibre follows: push the ERPLibre side, with
`deck_contract` set to the new version, together with it.

`script/stream_deck/deck/` is a Google Repo project of erplibre_streamdeck:
its `.git` links into `.repo/`, and its remote is named after the
manifest's, `TechnoLibre`, over https. Work on a branch that
`repo start <branch> script/stream_deck/deck` starts, commit, and push it
(`git push TechnoLibre <branch>`; for SSH, set
`url.git@github.com:.pushInsteadOf https://github.com/` in git's config).
Each installer run and each manifest update syncs it by repo's own rules:
a branch started by `repo start` keeps its commits, rebased on the new
`main`; a detached HEAD moves to `main`, leaving the commits made on it
(`git reflog` still finds them); a sync repo refuses, uncommitted changes
in the way or a rebase conflict, leaves the checkout as it is, and the
installer says "NOT updated". A running deck program keeps the code it
loaded: restart the service
(`systemctl --user restart erplibre-home-streamdeck.service`).
