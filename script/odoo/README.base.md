<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->

<!-- [en] -->
# Odoo instance tools

| File | What it does |
|------|--------------|
| `update_module.py` | updates installed modules of an instance run by systemd: stop, back up, update, restart, check |
| `log_check.py` | reads the journal of an instance: tracebacks, errors, refused SQL queries, mail sending failures, to review (read-only) |
| `mail_retry.py` | lists the failed outgoing mails of an instance (read-only), then requeues the chosen ones through the Odoo shell |
| `health_check.py` | checks that an instance answers and exposes nothing it should not: login page, `/web/health`, TLS, HTTPS redirect, HSTS, database manager, bus, robots.txt, mail DNS (read-only) |
| `warmup_http.py` | wakes the registry up as soon as the server listens; launched by `run.sh`. `--deep` warms up public pages, asset bundles and, with an API key, views |
| `odoo_conf_check.py` | checks an Odoo configuration file the way Odoo reads it at its next start: repeated keys, comment after a value, types per version, memory limits; workers and memory advice (read-only); `--preload` and `--trim` write `server_wide_modules` and `addons_path` after a `.bak` copy |
| `migration/` | migration tools, see [migration/README.md](migration/README.md) |

## update_module.py

```bash
./script/odoo/update_module.py --module my_module_a --dry-run
sudo ./script/odoo/update_module.py --module 'my_module_*' --db demo_db
sudo ./script/odoo/update_module.py --module my_module_a --i18n-overwrite
sudo ./script/odoo/update_module.py --restart-only --warmup-deep
sudo ./script/odoo/update_module.py --update-list
sudo ./script/odoo/update_module.py --remove-missing
sudo ./script/odoo/update_module.py --restart-only --restart-postgresql
sudo ./script/odoo/update_module.py --zip /var/tmp/modules.zip
sudo ./script/odoo/update_module.py --module my_module_a --rollback git
sudo ./script/odoo/update_module.py --module my_module_a --wait-quiet 1800
./script/odoo/update_module.py --check-activity
```

It is also reachable from `make todo`: `TODO › Execute › Production ›
Update`, which runs the simulation first and asks before the real run;
its entries 3 to 5 are the restart only, the apps list update and the
removal of the modules without code, 6 to 8 the restart of Odoo with
PostgreSQL, the update from a zip archive and the update with git
rollback, 9 the site activity check (`--check-activity`, read-only).

What it does, in order:

1. **Detection, nothing stopped.** The unit is `--service`, else the
   `erplibre…`/`odoo…` unit whose `WorkingDirectory` is this checkout, else
   the only active one; a unit whose `ExecStart` does not launch Odoo
   (`run.sh`, `odoo-bin`, `odoo_bin.sh`, `odoo`), such as the backup
   timer's `erplibre-backup-<db>.service`, is never a candidate. Its account, directory, command line and
   environment come from `systemctl show`. The Odoo configuration, the
   database (`--db`, else `-d` of the unit, else `db_name`), the HTTP port
   and the modules (patterns expanded over `addons_path`, only folders with
   a `__manifest__.py`) are deduced from them. Anything missing refuses
   with code 2. The configuration is read again the way Odoo will read it
   at the restart (see `odoo_conf_check.py` below, types of the Odoo
   version of the unit's `.odoo-version`), before the database is looked
   up: a repeated key, a comment after a typed or connection value, a value
   optparse refuses or a memory limit written in MB refuses with code 2,
   since the stopped unit would not come back, or not serve. With
   `--odoo-conf`, the unit's own file, the one of the restart, is checked
   too. The warnings are listed in the plan. The installed modules of the
   database come from the backup's read, or from a read-only query with
   `--no-backup`: `-u` silently ignores a module the database has not
   installed, so each one is an ATTN, and the update is refused (code 2)
   when none of the requested modules is installed. A module in state
   `to upgrade` counts as installed: `-u` updates it. A state that cannot
   be read is shown as unknown and removes nothing. A server-wide module
   given to `-m` (`--load` of the unit or `server_wide_modules`, except
   `base` and `web`, and always `erplibre_preload_statics`) that the
   database has not installed is refused too (code 2): Odoo loads it at
   its start, `-u` does nothing for it, and `--restart-only` takes its
   code.
2. **Root and lock.** Root is required (except `--dry-run`); one lock per
   database, shared with the backup tool, code 75 when another update or
   backup holds it.
3. **Quiet site, then stop.** The state before is read from
   `ActiveState`; without an answer from systemctl nothing is stopped
   (code 2). A running unit is stopped only on a quiet site, judged from
   PostgreSQL alone, under the unit's account, its own session excluded:
   no session of the database whose state is not `idle` (a query running,
   a transaction open), and no session of the instance's role back to
   `idle` within the last 15 s (a transaction just ended, which is all an
   HTTP request served by Odoo's connection pool leaves behind). No HTTP
   request is made. `pg_stat_activity` is read every 10 s, `--wait-quiet`
   seconds at most (600 by default, 0 reads once); a site still busy then
   is refused with code 2, nothing stopped, unless `--force`, which goes
   on with an ATTN. An unreadable activity counts as busy, never as
   quiet, and so does a session of another role whose state the role
   cannot read: it may hold a query or a transaction, and it would refuse
   the update after the stop anyway. The state of the unit is read again
   after the wait: a unit stopped meanwhile, or whose state no longer
   reads, refuses with code 2, nothing stopped nor restarted. Ctrl-C during the wait stops nothing (code 130). After `systemctl
   stop`, the unit must be `inactive` or `failed` (not `deactivating`).
   If the port still answers, if an Odoo process runs on the same database
   outside the unit — through its `-d`, or, for an `odoo-bin` server of
   root or of the unit's account, without `-d` with a configuration (`-c`)
   whose `db_name` is this database, or is empty without a `db_user` set to
   another role than this instance's (Odoo lists only the databases its
   role owns) —, or if PostgreSQL sessions are still connected
   to the database in `pg_stat_activity` after 10 s, the update is refused
   unless `--force`.
4. **Backup** (unless `--no-backup`), after the stop so that it is
   consistent: the verified backup of
   [script/database/odoo_backup.py](../database/README.md), called while
   the update already holds the database lock. It is written to
   `--backup-dest/<db>/` (default `/var/backups/erplibre`) and recorded in
   `--state-dir` (default `/var/lib/erplibre-backup`). Before anything is
   stopped, the detection checks that the unit's account can write there
   (missing folders are created for it), that the database can be read and
   that there is enough disk space; otherwise it refuses with code 2. It
   neither copies off-site nor applies retention: the scheduled backup
   does.
5. **Update**: the unit's command line followed by `-c CONFIG -d DB -u
   MODULES --stop-after-init --no-http --workers=0 --max-cron-threads=0
   --limit-memory-hard=0 --log-level=info`, then `--i18n-overwrite` when
   given (the translations of the modules' `.po` files
   replace those of the database, edited ones included), as the unit's
   account — the
   repeated `-c` keeps the update on the file the detection and the
   backup read (`--odoo-conf` included). Odoo keeps the last value of an
   option: the server's memory limit (2560 MiB by default) cannot stop a
   heavy update half-way, and its log keeps the INFO lines. It fails
   on a non-zero code, on `--timeout`, or on an
   `ERROR`/`CRITICAL` record in its output or in what was appended to the
   configured `logfile`. A record is the header line and its continuation
   lines (a traceback); the report groups tracebacks by their final
   exception, like `log_check.py`. `--ignore-error REGEX`, searched in the
   header line and in the final exception, excludes known records.
6. **Restart**, if the unit was running: wait for `active` and the port
   (`--start-wait`), one HTTP request, then the unit's journal and the
   `logfile` are read since the start.
7. **After a verified restart**, lock released: with `--warmup-deep`, the
   deep warm-up of `warmup_http.py` (public pages and asset bundles; with
   `--warmup-login` and `--warmup-key-file`, the read-only views too, the
   key read before anything is stopped — an unreadable file refuses with
   code 2 — and sent only to the loopback address, when root or the
   unit's account alone listens on the port), then the health check of the local instance (`health_check.py`),
   then a second read of the unit's journal and of the `logfile` since the
   same start, after 2 s for journald: an error raised by the first
   rendering of an updated view shows only then. Their findings are
   printed as ATTN at most and never change the exit code; Ctrl-C there
   only stops that step.
8. **End of the report**: the duration of each phase (quiet wait, stop,
   backup, update, start, first answer, warm-up, health check), then how
   long the site stayed down, from the stop to the first HTTP answer below
   500,
   then, after a success, the version table: the installed modules read
   before the update (by the detection, else just before `-u`) and again
   after the restart, with one line per module updated, newly installed
   or no longer installed, and the count of unchanged ones.

**Restart only.** `--restart-only` (no `--module`) restarts the unit with
the guards of an update: lock, quiet site, verified stop, refusal when an
Odoo still holds the database or the port outside the unit (unless
`--force`), verified start, warm-up, health check and journal. No `-u`, no
backup, no update log; the PostgreSQL sessions left after the stop are not
waited for, they only matter to a `-u`. A unit that was stopped is
started.

**Site activity.** `--check-activity` (no `--module`) makes the reading of
step 3 once and exits: no root and no lock when run under the unit's
account, nothing stopped or written. Code 0 for a quiet site, 3 for a busy
one or an activity that cannot be read, 2 when the current account cannot
run `psql` as the unit's account (`sudo` can). `--dry-run` shows one
reading too, without waiting.

**Apps list.** `--update-list` (no `--module`) does what Apps › Update Apps
List does, Odoo left running: an `odoo shell` built from the unit's
`ExecStart` — `./odoo_bin.sh shell` behind `run.sh`, `shell` right after
`odoo-bin` otherwise, the unit's options such as `--addons-path` kept and
its database removed, then `-c CONFIG -d DB --no-http --workers=0
--max-cron-threads=0` — runs as the unit's account and reads a script on
its standard input: `update_list()`, commit, then the modules not
installed whose code is missing from that addons_path, and the installed
ones in that case (an ATTN, never removed). The database lock is held,
`--timeout` bounds each shell, and the shell's output goes to the update
log. An `ExecStart` that names no launcher, or a missing `odoo_bin.sh`,
refuses with code 2. `--remove-missing` implies it: after a backup (unless
`--no-backup`) and a `[y/N]` question on the terminal, or `--yes`, a
second shell removes the modules of the first pass that are still
`uninstalled` or `uninstallable` and still without code, with their
`base.module_<name>` record, then commits. Without a terminal and without
`--yes`, nothing is removed (code 1). `--dry-run` shows the shell, its
script and the planned steps without running any shell.

**PostgreSQL restart.** `--restart-postgresql`, with an update or
`--restart-only` (not with the apps list, Odoo keeps running there), also
restarts the PostgreSQL server while Odoo is stopped: after the checks
of the stop, before the backup. The unit is `--pg-service`, else the only
active unit of a cluster or version (`postgresql@<version>-<cluster>`,
`postgresql-<version>`), else `postgresql.service`; several active
clusters, or a `db_host` on another host, refuse with code 2. Every
database of the server loses its sessions: before anything is stopped
their sessions are read and listed, then a `[y/N]` question on the
terminal recalls them (`--yes` skips it). Without a terminal and without
`--yes`, another database with sessions, or sessions that cannot be read,
refuse with code 2; the instance's own sessions alone do not, and they
are read again just before the restart: another database connected
meanwhile skips it (code 1). `--pg-service`, from the command line or the
profile, must name a PostgreSQL unit, never the instance's: any other
name refuses with code 2. After `systemctl restart`, the tool waits for
`pg_isready` (else `SELECT 1`), `--start-wait` seconds at most; a restart
or a wait that fails and leaves the unit `inactive` or `failed` gets one
`systemctl start` and the same wait. A PostgreSQL failure gives code 1,
no `-u`, and the Odoo unit is restarted all the same.

**Zip archive.** `--zip ARCHIVE` brings the code, for servers without
git. The archive is inspected before anything is stopped: an absolute
path, `..`, a backslash, a symbolic link, a special file, a name used
twice, a file at its root or a root folder that is not a module (technical
name and `__manifest__.py`) refuse with code 2. Each module folder of the
archive replaces, as a whole, the one of the addons directory:
`--addons-dir`, else the first `addons_path` directory that already holds
one of its modules; a module of the archive found earlier in the
`addons_path` refuses (Odoo would load that code). The space for the
extraction and for the copy is checked before the stop, with the backup
and the rollback, summed by file system. After the backup,
a tar.gz copy of the replaced folders is written next to it
(`code-<db>-<timestamp>.tar.gz`), then the archive is extracted, both as
the unit's account. Without `--module`, the modules of the archive are
updated.

**Git rollback.** `--rollback git` notes HEAD of each git repository that
holds an `addons_path` directory under the unit's working directory (that
directory itself excluded: it carries the tools). The reference to come
back to is the one of the last successful update with `--rollback git`,
recorded in `<state-dir>/<db>/git_heads.json` with a stamp of the
modules of the database (`ir_module_module`); without it, or when the
modules changed since (another update, the apps list), the HEAD read
before the stop, and a rollback then restores the database only. A
repository that must move back and has modified tracked files, or lacks
the reference commit, refuses before the stop.

**Rollback.** With `--zip` or `--rollback git`, when `-u` fails
(interruption included), or when the restart after a successful `-u`
fails (the unit is then stopped again), the database is restored from
the verified backup of this run: loaded into a copy
`<db>_rollback_<timestamp>` (the checksum, the space and the load checked
as by `odoo_backup.py --restore`), which then takes the place of the
database by renaming, filestore included. Before the renaming, the
database is closed to connections and its sessions are ended. Then only
the code is put back — the tar copy, or `git checkout --detach` of the
reference in each repository that moved, branches left where they are:
when the database cannot be restored, the code of the update stays, the
one that matches the database it left. The database left by the update
stays as `<db>_failed_<timestamp>`, closed to connections (Odoo does not
list it, its crons do not run), to drop once examined. What the rollback
needs is checked before the stop: the space for the copy in the data
directory of PostgreSQL, which must be readable, and the CREATEDB right
of the role; a lack refuses with code 2. The exit code stays 1.
`--no-backup` is refused with both options.

The unit is never modified: the tool only reads it and runs `systemctl
stop` / `start` (and `restart` of the PostgreSQL unit with
`--restart-postgresql`). Whatever happens after the stop — failure,
exception, Ctrl-C, SIGTERM — a unit that was running is restarted.
Without `--zip` or `--rollback git`, nothing is restored: the backup is
there for a restore decided by a person.

| Code | Meaning |
|------|---------|
| 0 | success (or simulation) |
| 1 | update, restart or apps list failed, service restarted |
| 2 | refused before anything was stopped (a site still busy included) |
| 3 | `--check-activity`: site busy, or its activity unreadable |
| 75 | another update or backup of this database is running |
| 130 | interrupted, service restarted |

The update log goes to `--log-dir` (default `/var/log/erplibre`, falling
back to the temporary directory). After each real run, the logs `update-<db>-<timestamp>.log` of the database older than
`--log-keep-days` days (default 180, 0 keeps them all) are removed from
that folder; the 10 most recent always stay, and a symbolic link is never
removed.

**Profile.** The lasting settings of an instance come from its production
profile: `--profile FILE`, else `private/production/<unit>.json` of this
checkout (the unit given by `--service`, else the detected one). The tool
reads its group `update_module` (`timeout`, `start_wait`, `ignore_error`,
`log_dir`, `log_keep_days`, `warmup_deep`, `verbose`, `rollback`,
`pg_service`, `wait_quiet`), plus `instance.db`, `backup.dest`,
`backup.state_dir`, `warmup.login` and `warmup.api_key_file` (for
`--warmup-login` and `--warmup-key-file`). Paths must be absolute, and an `ignore_error` pattern
that matches any error line or any traceback title (`ValueError: …`) is
refused (code 2). The command line wins over every value,
`--profile-unset NAME` drops one, `--no-profile` ignores the file. A
profile found through the unit that this account cannot open is ignored
with an ATTN; given by `--profile`, or with `--profile-required`, it is
refused. The modules, the unit, the account, the configuration, the
actions (`--restart-only`, `--update-list`, `--remove-missing`,
`--i18n-overwrite`, `--restart-postgresql`, `--check-activity`), the
archive and its folder
(`--zip`, `--addons-dir`), `--force`, `--no-backup`, `--yes` and
`--dry-run` are never read from it: such a key is ignored with an ATTN.
A `rollback` from the profile is set aside, with an ATTN, under
`--restart-only`, `--update-list`, `--remove-missing`,
`--check-activity`, `--zip` and `--no-backup`. The plan lists each value
taken from the profile, one line per `--ignore-error` pattern, before any
simulated command.

`--no-profile` makes the abbreviation `--no` ambiguous: argparse refuses
it, so spell `--no-backup` in full.

Of the profile group `warmup`, `--warmup-deep` reads only the login and
the API key: the key is a KeePass reference that `TODO › Execute ›
Production` hands over as a 0600 file, an absolute path, or the unit's
`warmup.api_key` credential; a KeePass reference unreachable here drops
the login with it. The lanes follow the prefork workers of the unit (half
of them, at least 2), the pages and the other warm-up settings keep their
defaults, and the health check does not read `health_check.timeout`.

## log_check.py

```bash
./script/odoo/log_check.py --since-last
./script/odoo/log_check.py --last 6
./script/odoo/log_check.py --since "2026-03-01 08:00" --until "2026-03-01 12:00"
./script/odoo/log_check.py --by-hour --days 7
./script/odoo/log_check.py --file /var/log/odoo/odoo.log --json
```

**Source.** The unit is `--service`, else detected like `update_module.py`.
When its configuration sets a `logfile`, Odoo writes there and that file is
read; otherwise `journalctl -u UNIT -o short-iso`, streamed with an overall
`--timeout`. A unit with `LogNamespace=` writes to the journal of that
namespace, which `journalctl -u` alone does not see: the property is read
from `systemctl show` and passed as `--namespace=NAME`; `--namespace NAME`
replaces it. `--file` reads a given file without a unit. When the account
cannot read the configuration, a `--logfile` on ExecStart is read if there
is one, otherwise the journal; a journal read that yields no Odoo record then
refuses (code 2, advising sudo) instead of reporting nothing to review.

**Window.** `--since-last` resumes after the last read: the journal cursor
(`--after-cursor`), or the byte offset of a file that kept its inode and did
not shrink (otherwise it is read from the start, and the report says so);
the first run reads the last 24 h. `--last HOURS`, `--since`/`--until`
(local time) and `--by-hour --days N` (default 7, adds the hour × day
matrix) never touch the state. Without a window option: the last 24 h. A
complete read of the history the journal keeps is `--since` with an old
date, such as `--since 2000-01-01`, with a `--timeout` sized for it: the
default 300 s stops a journal of several days at hundreds of thousands of
lines per day, and the read is refused with code 2.

**Read time.** `--timeout` (300 s) bounds the whole read. With `--by-hour`
and no `--timeout` typed, the bound grows with the days read: 120 s per
day, never below the default or the profile value; `TODO › Execute ›
Production` passes that bound. On a terminal, the lines read and the
elapsed seconds are written on stderr every 500,000 lines.

**State.** `--state-dir/<unit>.json` (default `/var/lib/erplibre-logcheck`),
`<unit>+<namespace>.json` for the journal of a namespace, so that two
journals never share a cursor; a cursor saved for another namespace is not
used. It is written only after a complete and successful read, through a temporary file
and a rename; a state that is a symbolic link is neither read nor replaced.
When the folder is not writable the report is still printed and says
"position not saved".

**Report.** A summary of one line per category, then: (1) Python
tracebacks grouped by their final exception line, with count, first and
last time, one sample (`--full-trace` shows all of it) and a hint for the
class of exception (access, deleted record, validation, concurrency,
PostgreSQL connection, memory, time limit, client request, programming
error); (2) other `ERROR`/`CRITICAL` records grouped by logger and
normalised message; (3) refused SQL queries (`odoo.sql_db: bad query`) by
table and PostgreSQL reason; (4) mail sending failures classified as
transient or PERMANENT with the Odoo setting to check, the databases, the
From / envelope sender pair a refusing server quotes; (5)
known noise counted apart: outdated asset source maps, serialization
conflicts that Odoo retries, outdated VAPID push subscriptions, OAuth
`invalid_request`, duplicate push subscriptions, the Odoo 18 `web_editor`
`AccessDenied` on the websocket (Odoo 18 only), plus `--ignore REGEX`
(searched in the header line and the final exception, never in traceback
frames); known warnings (`dbfilter`, "called ignoring args", CSRF) are
listed below it; (6) the `--by-hour` matrix; (7) requests outside the HTTP
protocol that gevent (logger `longpolling`) or werkzeug refuse ("Invalid
HTTP method", "code 400, message Bad request version"), grouped by source
address whatever bytes were received, with the advice to reach the Odoo
ports through the reverse proxy only (`health_check.py`,
[doc/PRODUCTION.md](../../doc/PRODUCTION.md)); (8) ACL refusals, logged at
`INFO`, by database, operation, uid and model, never to review; (9) the
database state with `--with-db`. Only `ERROR` and `CRITICAL` are "to
review", plus a PERMANENT mail failure logged at `WARNING`. A group whose
last occurrence precedes the last start of the unit
(`ActiveEnterTimestamp`) is marked "ended before the last restart".
`--errors-only` keeps what counts in the verdict ((1) to (4), (6), (7))
and (9). A raw line outside the Odoo format (`traceback.print_exc`
output, a `print` to stderr) has no header: it joins the previous record
and is never counted on its own. Every mail address of the report, text
or JSON, is masked as `j***@example.org` unless `--details`: the From /
envelope sender pair, and the titles and samples of tracebacks and errors.
Times are local. `--json` prints a
summary with stable English keys (`protocol`, `known_warnings`,
`acl_denied`, `database`, a `hint` and a `before_restart` per group);
`update_module.py` uses the same parser.

**Database, opt-in.** `--with-db` also reads the database of the
instance (`--db`, else the unit's) with psql as the unit's account, in a
read-only transaction: mails by state, `mail.session.batch.size` and the
outgoing mail servers (host, port, encryption, From filter, active). It
needs root or that account. The name and login of a server, and the From
filter in clear, need `--details`, which is never read from a profile.
Odoo picks an outgoing server among the active ones only: with none
active, it sends with the `smtp_*` options of its configuration file, and
the report says so. The journal cannot tell: the failure Odoo logs names
`SMTP server 'None'` even when a registered server was used.
A database that cannot be read changes neither the verdict nor the exit
code: the report says why.

**Profile.** The `log_check` group of a production profile
(`private/production/<unit>.json`, or `--profile FILE`) gives the defaults of
`--namespace`, `--days`, `--ignore`, `--state-dir` (absolute path),
`--full-trace`, `--top`, `--timeout`, `--verbose` and `--with-db`, and
`--db` from the database of the instance. The profile of the
unit named by `--service`, or of the detected unit, is read; `--file` reads
no unit profile, and sets aside the `namespace` of an explicit one. The
command line always wins: an `--ignore` typed replaces the profile patterns
instead of adding to them. `--no-profile` ignores the profile,
`--profile-unset top` drops one value. The window, `--file`, `--until`,
`--json`, `--errors-only` and `--details` are never read from a profile. The text report names the profile
and lists each value it took, marked "(profile)"; `--json` adds a `profile`
key (`path`, `values`, `ignored`) and prints the warnings on stderr.

It never writes anything but its state file and reads no database
without `--with-db`. Root is
not required when the account belongs to `systemd-journal` (or `adm`);
otherwise journalctl only shows the account's own messages, which is
detected and reported with code 2 and the advice to use sudo.

| Code | Meaning |
|------|---------|
| 0 | nothing to review |
| 1 | something to review |
| 2 | could not read (rights, unit, file, options) |
| 130 | interrupted |

## mail_retry.py

```bash
./script/odoo/mail_retry.py --dry-run
sudo ./script/odoo/mail_retry.py
sudo ./script/odoo/mail_retry.py --resend oldest 10 --yes
sudo ./script/odoo/mail_retry.py --resend ids 7404,7405 --yes --json
sudo ./script/odoo/mail_retry.py --resend all --yes --interval 30
./script/odoo/mail_retry.py --list --all-databases --sent 20
```

**List, read-only.** One `psql` query as the unit's account, with the
connection settings of its Odoo configuration passed through the
environment and a read-only transaction forced by `PGOPTIONS`: the
`mail.mail` in state `exception` created in the last `--days` (30), oldest
first, with date, subject, recipients masked by default (`j***@example.org`,
a display name reduced to its initial; `--details` shows everything) and the
failure cause, transient or PERMANENT, whose addresses are masked the same
way, in the text as in `--json`. Then totals by subject, cause and
day, and the warnings: a PERMANENT cause fails again until the named setting
is fixed. A refusal by the SMTP server's per-session message limit (452
4.4.5, then 503 Multiple MAIL) gives the largest recipient group of those
mails ("at least N" when a 300-character recipient list is cut) and the
value of `mail.session.batch.size`: one session carries up to that many
mails (1000 when unset) and one message per recipient of each, so the server
counts the sum. Lower `mail.session.batch.size` so that it times the largest
group stays under the limit, or raise the server limit when one mail's group
alone exceeds it; a resend before that fails again and may deliver twice to
the first recipients. More than 10 mails selected for the resend with
`mail.session.batch.size` unset or above 20 may hit the same limit (the
whole list when no resend is possible; after the choice in the menu).

The list also shows the outgoing mail servers (host, port, encryption, From
filter, inactive; name and account only with `--details`, never the
password) and warns when none is active: Odoo then sends with the `smtp_*`
options of its configuration file. Each recipient address is checked
offline (`script/lib_ops/email_check.py`): a broken syntax, or a domain one
or two letters away from a large mailbox provider, turns the cause into
"invalid address" with the suggested correction, masked like the address
(`c***@gmial.com` → `c***@gmail.com`), and the linked document
(`event.registration #42`) where the address is corrected in Odoo. A
recipient list cut at 300 characters never accuses its last address.
`--sent N` adds the N latest sent mails still in the database (mails
deleted once sent, `auto_delete`, never appear); subjects only with
`--details`. `--all-databases` adds, read-only, the failed and queued mails
of every database of the server that has a `mail_mail` table, and works
when no database is found for the instance; it never resends.

**Resend, through the ORM.** `--resend all | oldest N | ids LIST` with
`--yes` (without a terminal, nothing is resent without it); on a terminal
without `--resend`, a menu: `[a]ll`, `[o]ldest batch`, `[i]ds`, `[c]hoose
one by one` (id, date, masked recipients and cause, `y/N/q`), `[n]one`
(default). `[c]` asks a last confirmation before anything is resent;
Ctrl-C or the end of input there cancels the whole choice. The menu is only offered when the shell can be built and its
program exists; otherwise the list says why. `--list` only lists. The unit's Odoo shell, built from its
`ExecStart` as `update_module.py --update-list` builds it (its options,
`--addons-path` included, kept), runs as its account in its working
directory with a short script on its standard input:
it re-reads the mails still in `exception`, calls `action_retry()` when the
method exists, else `write({'state': 'outgoing'})`, commits, and prints its
result as JSON. The scheduled action "Mail: Email Queue Manager" then sends
the queue at its next run, every hour by default in Odoo 18; the report says
how to run it by hand. `--send-now` calls `process_email_queue(ids=…)` on
the requeued mails in the same shell. `--interval S` (0 to 3600) sends the
mails one by one: `mark_outgoing()` without a commit, then
`send(auto_commit=True)`, which opens its own SMTP session and commits each
mail, then S seconds before the next one; the scheduled action never sees
them queued, and the spacing does not depend on its period. The shell ends
its transaction before each wait and reads the next mail again after it:
a mail resent from Odoo meanwhile is skipped. `--send-now` with
`--interval` above 0 is refused. With either,
each mail is reported sent, handled then deleted by Odoo (`auto_delete`),
failed again, or still queued, and the shell's time limit grows by the
interval plus 60 s per mail. No SQL write is ever made. `--dry-run` shows the selection and
the exact command and script. Beyond `--timeout`, the shell's whole process
group is stopped; a commit may have happened just before, so the tool says
the outcome is unknown and the list must be read again.

**Trace.** Each resend started is noted through `logger -t
erplibre-mail-retry` (who, account, unit, database, mode, method, ids and
outcome per mail, exit code; never an address, a subject or a body), else
in `/var/lib/erplibre-mail-retry/resend.log`; when neither can be written,
an ATTN says so.

**Profile.** `--days`, `--timeout`, `--interval`, `--verbose` and the database can come
from the instance's JSON profile, `private/production/<service>.json`
(group `mail_retry`, database in `instance.db`), or from `--profile FILE`;
the command line always wins, `--profile-unset days` drops one value and
`--no-profile` ignores the file. `--details`, `--resend`, `--yes`,
`--list`, `--send-now`, `--sent`, `--all-databases`, `--dry-run` and
`--json` are never read from it: a profile key
naming one of them is ignored with an ATTN. With `--resend`, the profile's
`days` is set aside: a resend selects from the list of the default window
or of a `--days` typed on the command line. With `--send-now`, the
profile's `interval` is set aside. The text output lists each value
taken from the profile (`--days 14 (profile)`) before any command; `--json`
adds a `"profile"` key (path, raw values, ignored keys) and prints the
warnings on stderr.

```json
{"version": 1, "service": "odoo-exemple.service",
 "instance": {"db": "exemple_db"}, "mail_retry": {"days": 14}}
```

Root is only needed to become the unit's account. An operator account that
a sudoers `NOPASSWD` rule lets run commands as that account works too
(`sudo -n -u ACCOUNT --`, never a password prompt): the shell goes through
it, and psql only when the configuration has no database password, which
would otherwise show on the command line. The rule is probed without a
terminal, as the shell runs: a cached sudo ticket is not enough. The
unit's working directory must be reachable by that operator account,
otherwise the resend asks for root.

| Code | Meaning |
|------|---------|
| 0 | no failed mail, or every chosen mail requeued (or sent) |
| 1 | failed mails listed and not resent, part of the selection skipped, or a mail failed again |
| 2 | refused or impossible (detection, rights, psql, no answer from the shell) |
| 130 | interrupted |

### Odoo 12 to 18

| Point | Variation |
|-------|-----------|
| Log line | `date time,ms pid LEVEL db logger: message`, with a trailing `perf_info` from 13; db `?` outside a request; header time in UTC |
| `mail.mail.failure_type` | present in 18; not checked in 12 to 17; read without branching (`to_jsonb(m)->>'failure_type'`), the text decides when it is missing |
| `mail.mail.action_retry()` | checked in 18 only; fallback `write({'state': 'outgoing'})` |
| `process_email_queue(ids=…)`, `send(auto_commit=True)`, `mark_outgoing()` | checked in 18 only (the queue action runs hourly by default there); `mark_outgoing` falls back to `write` |
| From filter (`from_filter`) | 15+; named in the sender advice from 15 |
| Alias domains (default from, catchall) | 17+; `mail.default.from` and `mail.catchall.domain` system parameters up to 16 |
| `mail.session.batch.size` | present in 18; not checked in 12 to 14 |

## health_check.py

```bash
./script/odoo/health_check.py --url https://odoo.example.org
./script/odoo/health_check.py --url odoo.example.org --mail-domain example.org --dkim-selector s1
./script/odoo/health_check.py --local --json
./script/odoo/health_check.py --local --assets
```

It checks one Odoo instance, served by systemd or published at a URL. It
is not the TODO **Healthcheck** (its own main-menu entry, `TODO ›
Healthcheck`), which checks the ERPLibre checkout — repositories, venvs, hooks — and touches no
instance. In `make todo`: `TODO › Execute › Production › Health and
warm-up`, whose entry [8] adds `--assets` to the check of this instance.

`--url` (repeatable; a bare host means `https://host`) probes through the
reverse proxy; `--local` (with `--service`, else the detected unit) probes
the address the unit's configuration gives, with `?db=` when the database is
known. Without root, a configuration that is found but cannot be read
(file refused, or hidden by a directory this account cannot enter) no
longer stops `--local` when the unit's ExecStart names the port: it comes
from `--http-port`, the database from `-d`, and `odoo_conf`, `list_db`,
`mail_session_limit` and `addons_path` give a SKIP that names the file.
Without a port in the ExecStart (8069 could be another instance), as root,
or with `--strict-config` (what the TODO menu passes, then offering sudo),
it still refuses (code 2). A URL with
credentials (`user:pw@`) or a scheme other than http(s) is
refused. Read-only: GET requests, plus one unauthenticated JSON-RPC call to
`/web/webclient/version_info` for the version. No cookie, no
`Authorization` header, no proxy from the environment, bodies read up to
1 MiB, `--timeout` (10 s) on every request, TLS connection and DNS lookup.
With `--url`, `--connect-to HOST[:PORT]` opens every connection to the
URL's name at that address (the local reverse proxy, when the server
cannot reach its own public name: no internal DNS, NAT without hairpin);
the Host header, TLS SNI and certificate check keep the name of the URL.
`PORT` replaces the port of the URL; `http://host/`, checked for the
redirect, keeps port 80. It is the `connect_to` field of the profile,
taken only with a URL.

| Check | OK | ATTN | FAIL | SKIP |
|-------|----|------|------|------|
| `http_login` | 200 within 5 s | slow, redirect to the database selector, to plain HTTP or another host | no answer, 5xx, other status | |
| `web_health` | 200 `pass` | unexpected answer | no answer, 5xx, `fail` | 404 (route absent) |
| `tls_certificate` | 21 days or more | under 21 days | under 7 days, expired, refused (name, chain, self-signed) | http URL, `--local` |
| `http_redirect` | `http://host/` redirects to https on the same host | other host, port 80 closed, other status | served in clear text | http URL, `--local` |
| `hsts` | `max-age` ≥ 1 day | missing, shorter | | no 200 on `/web/login`, http URL, `--local` |
| `frame_headers` | X-Frame-Options or CSP `frame-ancestors` on the 200 of `/web/login` | neither: Odoo sends them, the proxy strips them | | no 200 on `/web/login`, `--local` |
| `oauth_redirect` (`--url`, when `/web/login` has an `auth_oauth` link) | each `redirect_uri` on the scheme, host and port of the URL that served the page (after a same-host http to https redirect) | | another one: `proxy_mode` or `X-Forwarded-Host`/`-Proto` missing behind the proxy | |
| `db_manager`, `db_selector` | blocked (401/403/404/3xx), disabled page (`list_db = False`) | undetermined (5xx); exposed on `--local`; selector listing databases | manager reachable, or master password not set, on `--url` | |
| `list_db` (`--local`) | `False` | absent or true | | |
| `odoo_conf` (`--local`) | read without error | a warning (comment after a text value, soft above hard limit, old name) | Odoo refuses the file at its next start, or cannot serve with it | |
| `websocket` (`--url`) | forwarded (400/426) | 404, no answer | 502/503/504 | `--local` |
| `robots` (`--url`) | served, or `Disallow: /` without a `Sitemap:` line (no public website) | `Disallow: /` with a `Sitemap:` line (the URL used is not the website domain) | | 404 |
| `mail_spf` | one record ending in `-all`/`~all` | other ending | none, several, `+all` | no dig/host, lookup failed |
| `mail_dmarc` | present (policy shown) | absent | | no dig/host, lookup failed |
| `mail_dkim` (`--dkim-selector`) | key found | | absent, empty key | no dig/host, lookup failed |
| `mail_mx` | MX listed by preference | none, or null MX (RFC 7505): replies and bounces lost | | no dig/host, lookup failed |
| `mail_session_limit` (`--local`, `--mail-days`, 7, 0 disables) | no mail refused by the per-session limit of the SMTP server | | some refused: count, largest recipient group (`≥N` when cut), `mail.session.batch.size` | unknown database, PostgreSQL not readable (neither root, nor the unit's account, nor `sudo -n`) |
| `addons_path` (`--local`, when the unit or its configuration declares one) | each directory holds an installed module, `base`, `web` or a server-wide module | directories without any installed module (count, modules; hint `odoo_conf_check.py --trim`, and `--preload` from Odoo 16 without `erplibre_preload_statics`, or the unit's ExecStart when it passes `--addons-path` or `--load`); an installed module in no directory | | a database of the instance not readable |
| `certbot_renewal` (`--local`) | `certbot.timer` or `snap.certbot.renew.timer` active (`systemctl is-active`), or `/etc/cron.d/certbot` when it runs (the Debian package's line skips itself under systemd) | certbot installed (binary, or `/etc/letsencrypt/renewal`) without any of them | | certbot absent |
| `assets` (`--assets`) | each bundle cited by `/web/login` (10 at most, redirects followed on the same host) answers 200 | | one does not answer 200: blank page | no 200 on `/web/login`, no bundle cited, database selector |

The certificate is judged by `tls_certificate` only: the other HTTPS
requests do not verify it, so that a refused certificate gives one FAIL and
the other checks still answer. A plain-HTTP `--url` adds an `https` ATTN.
DNS goes through `dig` or `host` (the standard library has no MX or TXT
lookup), the domain and selector validated first (no leading `-`); a failed lookup is a SKIP, never "record absent". dig
exits 0 on any answer, SERVFAIL and REFUSED included: the status of its
answer header decides, and only NOERROR and NXDOMAIN are definite. No
third-party web service is contacted.

A default deployment gets FAIL on `db_manager` through `--url`: Odoo keeps
`list_db = True` when the configuration does not set it, and the nginx
templates do not block `/web/database`. Set `list_db = False`, or deny
`/web/database` in nginx.

The `hsts` hint points to `script/nginx/template_nginx_ssl_odoo_18.0.txt`,
the repository's nginx template for Odoo 18, whose locations send the
header.

`--json` keys (English, stable): `tool`, `odoo_version`, `targets` (`kind`,
`url`, `odoo_version`), `checks` (`id`, `target`, `status`, `message`,
`hint`, `data`), `summary` (`ok`, `attn`, `fail`, `skip`), `exit_code`.

`mail_session_limit` reads the failed mails with the read-only query of
`mail_retry.py`, as the unit's account; it never prints an address.

**Profile.** The `health_check` group of a production profile gives
`--url` (a list), `--mail-domain`, `--dkim-selector`, `--mail-days`,
`--assets`, `--timeout`, `--verbose` and `--connect-to`. With `--local`, the profile of the unit named by `--service`,
or of the detected unit, is read; without `--local`, only `--profile FILE`
brings one, whose URLs are probed without naming a service. A
`dkim_selector` without an effective `mail_domain` is set aside with an
ATTN. The command line always wins: a `--url` typed replaces the whole list
of the profile. `--no-profile` ignores the profile, `--profile-unset url`
drops one value. `--local`, `--service`, `--strict-config` and `--json` are
never read from a profile. The text report names the profile and lists each value it took,
marked "(profile)", before the first probe; `--json` adds a `profile` key
(`path`, `values`, `ignored`) and prints the warnings on stderr.

| Code | Meaning |
|------|---------|
| 0 | no FAIL (ATTN are listed) |
| 1 | at least one FAIL |
| 2 | could not check (usage, detection, configuration not found, or unreadable and not worked around) |
| 130 | interrupted |

## odoo_conf_check.py

```bash
./script/odoo/odoo_conf_check.py
./script/odoo/odoo_conf_check.py --file /etc/odoo/odoo.conf --odoo-version 16
./script/odoo/odoo_conf_check.py --service odoo-exemple --json
./script/odoo/odoo_conf_check.py --trim --dry-run
sudo ./script/odoo/odoo_conf_check.py --preload --trim
```

Odoo has no command that only checks its configuration file: an error
shows when it starts, that is after a `systemctl stop`. This tool reads
the file of `--file`, else the one the systemd unit reads (`--service`,
else the detected unit, as `update_module.py` finds it), with Odoo's own
rules, and changes nothing without `--preload` or `--trim`. In `make
todo`: `TODO › Execute › Production › Health and warm-up › Validate
odoo.conf`.

| Level | Finding |
|-------|---------|
| error | key or section given twice, line outside any section or without `=` (strict `configparser` refuses the whole file); a typed option (`workers`, ports, `limit_*`…) or a choice option (`log_level`, `db_sslmode`) whose value optparse refuses, a comment after it included (`workers = 4 # four` keeps `# four` in the value); a comment after a connection or listening value (`db_host`, `db_user`, `db_name`, `db_replica_host`, `http_interface`), passed as is to PostgreSQL or to the socket; a memory limit under 100000 (bytes, meant as MB) |
| warning | no `[options]` section (Odoo starts with its defaults); comment after another text value; `limit_memory_soft` above `limit_memory_hard`; `limit_memory_soft` under 1024 MB with workers (16 and later); `longpolling_port` from 17 (ignored, the bus listens on `gevent_port`); an old name (`xmlrpc_port`) and its new name both set to different values; too many workers for the processors, or for the memory |
| info | old name (`xmlrpc_port`, read as `http_port`); `gevent` limits unset (18); `workers = 0`; suggested `limit_memory_soft`/`limit_memory_hard` |

Only a line that STARTS with `#` or `;` is a comment. `True`/`true` and
`False`/`false` are booleans; any other value of a typed option goes
through optparse (`0x10` and `-1` pass, `08` and `2048MB` do not). The
value of a key that looks like a secret (`admin_passwd`, `db_password`,
`sentry_dsn`…) is never quoted, nor the account and password of an
address (`scheme://account:password@host`) whatever the key.

The types follow the Odoo version: `--odoo-version`, else the
`.odoo-version` of the unit's directory (or of the file's directory with
`--file`), else an `odooNN.0` path in the unit's command line; unknown,
only the types common to 12 to 18 are checked. The workers and memory
advice follows the Odoo deployment guide — at most (2 × CPU) + 1 workers,
150 MB per light worker and 1 GiB per heavy one — with the processors and
memory of `--cpus` and `--memory-mb`, else of this machine (cgroup limits
are not read). The suggested limits keep 15 % of the memory for the rest
of the machine and a 10 % margin, and never put `limit_memory_soft` under
1050 MB.

The same validation runs in `update_module.py` before anything is stopped
(errors refuse, code 2) and in `health_check.py --local` (result
`odoo_conf`).

**Writing `server_wide_modules` and `addons_path`.** From Odoo 16, each
worker builds the list of the `static/` folders of `addons_path` the first
time it serves a static file. `--preload` adds `erplibre_preload_statics`
(from `ERPLibre_erplibre_addons`) to `server_wide_modules`, `base` and
`web` kept first: the main process builds the list once, before the
workers start. It refuses before Odoo 16, when the module is in no
`addons_path` directory, and when the unit passes `--load`. `--trim`
removes from `addons_path` the directories that hold no installed module,
read read-only in the databases of the unit (its database, else, with a
`dbfilter` or no single database, every Odoo database of the server); a
module marked to upgrade, to remove or to install counts as installed,
since Odoo loads its code. A missing directory and those of `base`,
`web`, a server-wide module or the preload module are always kept. It
refuses with `--file`, when the installed modules cannot be read, when an
installed module is in no directory, and when the unit passes
`--addons-path`. Both need a file without error, in strict UTF-8. The
changes are listed first; on a terminal a question decides (`--yes` skips
it), `--dry-run` never writes, and without a terminal nothing is written
without `--yes`. A symlinked file is written at its target. The file is
copied to `FILE.bak-YYYYMMDD-HHMMSS` (same mode, a new name that never
follows a link) before the new text replaces it at once, owner and mode
kept; only the lines of these keys change (indented keys included), every
other key must keep its value, and a file changed since it was read is
not overwritten.
Odoo reads it at its next start (`update_module.py --restart-only`). In
`make todo`: `TODO › Execute › Production › Health and warm-up › Preload
the static folders` and `› Trim addons_path` (simulation, confirmation,
then the tool under sudo, which asks again).

**Profile.** The `odoo_conf` group gives `--cpus`, `--memory-mb` and
`--verbose`. `--file`, `--service`, `--odoo-version`, `--json`,
`--dry-run`, `--preload`, `--trim` and `--yes` are never read from a
profile. With `--file`, the unit is not guessed: only `--profile` brings
a profile.

`--json` keys (English, stable): `tool`, `service`, `path`,
`odoo_version`, `findings` (`level`, `line`, `key`, `code`, `message`),
`summary` (`error`, `warning`, `info`), `host` (`cpus`, `memory_mb`),
with `--preload` or `--trim` `changes` (`addons_path` analysis,
`removed_paths`, `server_wide_before`, `server_wide_after`, `changed`,
`written`, `backup`), `exit_code`.

| Code | Meaning |
|------|---------|
| 0 | no error (warnings are listed); with `--preload` or `--trim`, written, already up to date, or left as is without agreement |
| 1 | at least one error: Odoo refuses the file at its next start, or cannot serve with it; nothing is written |
| 2 | could not check or write (usage, detection, unreadable file or database, unwritable file: run with sudo) |
| 3 | writing refused for a reason sudo does not change (Odoo version, `--load` or `--addons-path` of the unit, `addons_path`, file changed or not in UTF-8); nothing is written |
| 130 | interrupted |

## warmup_http.py --deep

```bash
./script/odoo/warmup_http.py --deep --local
./script/odoo/warmup_http.py --deep --url https://odoo.example.org -d DATABASE --max-pages 50
./script/odoo/warmup_http.py --deep --local --login admin --api-key-file ~/.odoo_key --models res.partner,sale.order
./script/odoo/warmup_http.py --deep --url https://odoo.example.org --connect-to 127.0.0.1 --workers 8 --page /shop --verbose
```

Without `--deep`, nothing changes: one line, silent with `--quiet`, always
exit 0, unknown options passed to Odoo; `--deep` after `--` belongs to Odoo.
Each probe of the default mode, one per prefork worker, also asks
`/web/static/img/favicon.ico` once Odoo answers: from Odoo 16, a worker
builds at its first static file the list of the `static/` folders of the
whole addons_path, which takes seconds with a large addons_path. When
Odoo loads the server-wide module `erplibre_preload_statics` (`--load` of
the command line, else `server_wide_modules`), the main process has
already built it for every worker: a single static file is asked after
the probes, as a control; `--deep` prints its duration, with an ATTN from
2 s on (the module did not list the folders: see the Odoo log at its
start).
With `--deep`: wait for the first answer of each worker (`--timeout`,
120 s; 502, 503 and 504, the answers of a reverse proxy while Odoo starts,
mean "not ready yet", while 500 is an answer), with the same static
request towards the Odoo port only, never towards `--url`, which a cache
may serve. The workers come from `--workers`, else from the unit
(`--local`) or the configuration (default-mode address); they are unknown
behind `--url`. Then work through `--repeat` lanes — by default half the
workers, at least 2, at most the workers and 16, one when threaded or
unknown; the banner shows `×N` —, each with its own cookies and its
own session opened on `/web/login?db=BASE`: two requests of one session
never run at once (Odoo 16+ keys an anonymous visitor on the IP, the
User-Agent and the session, and simultaneous requests of one session would
upsert the same `website_visitor` row, logged as ERROR). Fetch
`/web/login`, `/`, each `--page PATH` (repeatable), and up to
`--max-pages` (20) HTML pages of `/sitemap.xml` (an index is followed one
level; only the path of each `<loc>` is kept, the request goes to the
target). Then the language variants those pages announce (`<link
rel="alternate" hreflang>`, without `x-default` nor the page itself),
relative or on the host of the target or of the page's canonical link,
at most `--max-pages` more: the sitemap of Odoo lists the default language
only. Then each asset bundle those pages reference (`/web/assets/…`, and
`/web/content/…assets_…` in older versions), and from Odoo 17 (version
read from `/web/webclient/version_info`) the web client bundles
`web.assets_web.min.js` and `.min.css` through
`/web/assets/pxwrmup/<file>`, an identifier no stored bundle carries
(`any` would serve a bundle left outdated by a module update): the public
route builds the current bundle and redirects to it;
up to Odoo 16 these routes serve an existing bundle only, which a web
session builds, and the summary says so. Each page or bundle is fetched
once alone by the first lane — that first render compiles the templates or
builds the bundle —, then once by each other lane, at the same time. A 5xx
answer is asked again, up to 4 requests 1 s apart, the last answer
counting (a worker building its template cache may fail its first
render); a 4xx or no answer never is. What still fails on the first
request is not repeated by the other lanes. `--verbose` prints one line
per request (code, duration, path) and the summary names the slowest
request, the language variants, the backend bundles and the retries.
`--connect-to HOST[:PORT]`, with `--url` only, opens the connections at
that address while Host, SNI and certificate keep the name of the URL, as
in `health_check.py`. With `--login` and `--api-key-file`:
`common.login` through `/jsonrpc` with the API key (Odoo accepts a key only
outside an interactive login), then `execute_kw` of a closed list of
read-only methods, each once per lane at the same time:
`res.users.context_get`, `ir.ui.menu.load_menus` and, for each model of
`--models` (`res.partner`), `get_views` (16+) or `load_views` (15 and
before). The key file is read without following a link; a file readable by
other accounts gets a warning. The key leaves only over https, or over
http to the loopback (`--local`, the default-mode address): `--login` with
an `http://` URL on another host is refused (code 2). The target is
`--url`, `--local` (detected unit) or the default-mode address. A sitemap
`<loc>` that is neither an absolute URL nor a path starting with `/` is
ignored: only its path is sent, to the target.

**Profile** (`--deep` only). The `warmup` group of a production profile
(`private/production/<unit>.json`, or `--profile FILE`) gives the defaults
of `--timeout`, `--max-pages`, `--repeat`, `--login`, `--api-key-file`
(absolute path; a KeePass reference `{"kdbx": …}` is never read by the
tool), `--models` (commas, as on the command line), `--strict`, `--page`
(a list) and `--verbose`; the database comes from `instance.db`.
`--workers` (read from the unit) and `--connect-to` (it goes with `--url`,
asked each time) never come from it. The profile of the unit is read with
`--local` only: named by `--service`, or the detected unit, guessed once
for both the profile and the target. With an explicit `--profile` and
`--local`, the unit is the profile's `service`; `--url` and the
default-mode address read no unit profile. `--login` and
`--api-key-file` go together: one without the other is set aside, as is
`--login` when the API key is a KeePass reference. The target (`--url`, `--local`),
`--service` and the options of the default mode (`-c`, `--log`,
`--quiet`, Odoo arguments) never come from a profile. The command line
always wins, `--profile-unset repeat` drops one value, `--no-profile`
ignores the file. A line `🔧 profile: <path> (<n>)` comes first, then
each value taken, marked "(profile)", and one `[ATTN]` per value set
aside. **The default mode (the one of `run.sh`) never reads a profile**:
it stays silent and always exits 0, even next to an invalid profile.

A request fails on no answer or a code ≥ 500, and on a JSON-RPC error; a
4xx is counted apart as "not public". No request, the default-mode probe
included, goes through the proxy of the environment (`http_proxy`).

| Code | Meaning |
|------|---------|
| 0 | done, failures included |
| 1 | with `--strict`, at least one failure |
| 2 | invalid option, unreadable key file, no database with `--login`, invalid profile |
| 130 | interrupted |

### Odoo 12 to 18 (health check, warm-up)

| Point | Variation |
|-------|-----------|
| `/web/health` | 18: present, `db_server_status=1` checks PostgreSQL; 16 and 17: present (not checked); 12 to 15: absent, SKIP |
| Bus path behind the proxy | `/websocket` from 16 (checked in 18); `/longpolling/poll` up to 15; an unknown version tries both |
| Web client URL | `/odoo` in 18, `/web` redirects to it; `/web` up to 17 |
| View loading by RPC | `get_views` from 16, `load_views` up to 15; list view type `list` in 18, `tree` before |
| API key with `common.login` | 14+ (non-interactive only); none in 12 and 13 |
| `/robots.txt` | without website, 18: `Disallow: /` plus `Allow:` lines, 404 up to 17 (not checked); with website: a `Sitemap:` line, and `Disallow: /` when the URL is not the website domain (checked in 18) |
| Database manager with `list_db = False` | 18: 200 with the "disabled" page (read, not just the status); not checked in 12 to 17, a 403 is handled too |
| Framing headers of `/web/login` | 18: `X-Frame-Options: SAMEORIGIN` and CSP `frame-ancestors 'self'` (checked in 18); earlier versions send `X-Frame-Options` (not checked) |
| `auth_oauth` link on `/web/login` | `redirect_uri` built from the root URL of the request received, `proxy_mode` deciding whether `X-Forwarded-*` count (checked in 18) |
| ERPLibre nginx templates | no HSTS for 12 to 15; HSTS in `location /` from 16; none blocks `/web/database` |
| Typed options of `odoo.conf` (`odoo_conf_check.py`) | common to 12 to 18: `http_port`, `db_port`, `smtp_port`, `workers`, `max_cron_threads`, `limit_memory_soft`/`hard`, `limit_time_*`, `limit_request`, `db_maxconn`; `longpolling_port` 12 to 16, ignored from 17; `gevent_port` from 16; `osv_memory_age_limit` up to 17; `transient_age_limit` from 14; the `gevent` memory limits, `db_replica_port`, `db_maxconn_gevent` and `limit_time_worker_cron` in 18 |
| Static folders (`erplibre_preload_statics`, `--preload`, warm-up control request) | 16 to 18: `Application.statics` is built lazily by each worker, the module builds it in the main process (checked in 18); 12 to 15: no lazy list, the module does nothing and `--preload` refuses |

<!-- [fr] -->
# Outils d'instance Odoo

| Fichier | Ce qu'il fait |
|---------|---------------|
| `update_module.py` | met à jour des modules installés d'une instance servie par systemd : arrêter, sauvegarder, mettre à jour, relancer, vérifier |
| `log_check.py` | lit le journal d'une instance : traces, erreurs, requêtes SQL refusées, échecs d'envoi de courriel, à revoir (lecture seule) |
| `mail_retry.py` | liste les courriels sortants en échec d'une instance (lecture seule), puis remet en file ceux qu'on choisit par le shell d'Odoo |
| `health_check.py` | vérifie qu'une instance répond et n'expose rien de trop : page de connexion, `/web/health`, TLS, redirection HTTPS, HSTS, gestionnaire de bases, bus, robots.txt, DNS du courriel (lecture seule) |
| `warmup_http.py` | réveille le registre dès que le serveur écoute ; lancé par `run.sh`. `--deep` préchauffe les pages publiques, les paquets d'assets et, avec une clé d'API, les vues |
| `odoo_conf_check.py` | vérifie un fichier de configuration d'Odoo comme Odoo le lit à son prochain démarrage : clés répétées, commentaire après une valeur, types selon la version, limites de mémoire ; conseils de workers et de mémoire (lecture seule) ; `--preload` et `--trim` écrivent `server_wide_modules` et `addons_path` après une copie `.bak` |
| `migration/` | outils de migration, voir [migration/README.fr.md](migration/README.fr.md) |

## update_module.py

```bash
./script/odoo/update_module.py --module my_module_a --dry-run
sudo ./script/odoo/update_module.py --module 'my_module_*' --db demo_db
sudo ./script/odoo/update_module.py --module my_module_a --i18n-overwrite
sudo ./script/odoo/update_module.py --restart-only --warmup-deep
sudo ./script/odoo/update_module.py --update-list
sudo ./script/odoo/update_module.py --remove-missing
sudo ./script/odoo/update_module.py --restart-only --restart-postgresql
sudo ./script/odoo/update_module.py --zip /var/tmp/modules.zip
sudo ./script/odoo/update_module.py --module my_module_a --rollback git
sudo ./script/odoo/update_module.py --module my_module_a --wait-quiet 1800
./script/odoo/update_module.py --check-activity
```

Aussi accessible depuis `make todo` : `TODO › Exécution › Production › Mise
à jour`, qui lance d'abord la simulation et demande avant l'exécution
réelle ; ses entrées 3 à 5 sont la relance seule, la mise à jour de la
liste des applications et le retrait des modules sans code, 6 à 8 la
relance d'Odoo avec PostgreSQL, la mise à jour depuis une archive zip et
la mise à jour avec retour git, 9 la lecture de l'activité du site
(`--check-activity`, lecture seule).

Ce qu'il fait, dans l'ordre :

1. **Détection, rien d'arrêté.** L'unité est `--service`, sinon l'unité
   `erplibre…`/`odoo…` dont `WorkingDirectory` est ce checkout, sinon la
   seule active ; une unité dont l'`ExecStart` ne lance pas Odoo
   (`run.sh`, `odoo-bin`, `odoo_bin.sh`, `odoo`), comme
   `erplibre-backup-<base>.service` de la sauvegarde planifiée, n'est
   jamais candidate. Son compte, son dossier, sa ligne de commande et son
   environnement viennent de `systemctl show`. La configuration Odoo, la
   base (`--db`, sinon le `-d` de l'unité, sinon `db_name`), le port HTTP et
   les modules (motifs développés sur l'`addons_path`, seuls les dossiers
   portant un `__manifest__.py`) en sont déduits. Tout manque refuse avec
   le code 2. La configuration est relue comme Odoo la lira au redémarrage
   (voir `odoo_conf_check.py` plus bas, types de la version d'Odoo du
   `.odoo-version` de l'unité), avant de chercher la base : une clé
   répétée, un commentaire après une valeur typée ou de connexion, une
   valeur qu'optparse refuse ou une limite de mémoire écrite en Mo refusent
   avec le code 2, puisque l'unité arrêtée ne repartirait pas, ou ne
   servirait pas. Avec `--odoo-conf`, le fichier de l'unité, celui de la
   relance, est vérifié aussi. Les avertissements sont listés dans le plan.
   Les modules installés de la base viennent de la lecture de la
   sauvegarde, ou d'une requête en lecture seule avec `--no-backup` : `-u`
   ignore en silence un module que la base n'a pas installé, d'où un ATTN
   pour chacun, et un refus (code 2) quand aucun module demandé ne l'est.
   Un module à l'état `to upgrade` compte comme installé : `-u` le met à
   jour. Un état illisible est dit inconnu et ne retire rien. Un module
   server-wide passé à `-m` (`--load` de l'unité ou `server_wide_modules`,
   hors `base` et `web`, et toujours `erplibre_preload_statics`) que la
   base n'a pas installé refuse aussi (code 2) : Odoo le charge à son
   démarrage, `-u` n'en fait rien, et `--restart-only` prend son code.
2. **Root et verrou.** Root est exigé (sauf `--dry-run`) ; un verrou par
   base, partagé avec l'outil de sauvegarde, code 75 quand une autre mise à
   jour ou une sauvegarde le détient.
3. **Site calme, puis arrêt.** L'état d'avant se lit dans `ActiveState` ;
   sans réponse de systemctl, rien n'est arrêté (code 2). Une unité qui
   tourne ne s'arrête que sur un site calme, jugé par PostgreSQL seul, sous
   le compte de l'unité, sa propre session exclue : aucune session de la
   base dont l'état n'est pas `idle` (une requête en cours, une transaction
   ouverte), et aucune session du rôle de l'instance revenue à `idle` dans
   les 15 dernières secondes (une transaction qui vient de finir, seule
   trace d'une requête HTTP servie par le pool de connexions d'Odoo).
   Aucune requête HTTP n'est faite. `pg_stat_activity` est lu toutes les
   10 s, `--wait-quiet` secondes au plus (600 par défaut, 0 lit une seule
   fois) ; un site encore occupé ensuite est refusé en code 2, rien
   d'arrêté, sauf `--force`, qui continue avec un ATTN. Une activité
   illisible compte comme occupée, jamais comme calme, tout comme une
   session d'un autre rôle dont le rôle ne lit pas l'état : elle peut
   tenir une requête ou une transaction, et elle refuserait de toute façon
   la mise à jour après l'arrêt. L'état de l'unité se relit après
   l'attente : une unité arrêtée entre-temps, ou dont l'état ne se lit
   plus, refuse en code 2, rien d'arrêté ni de relancé. Un Ctrl-C pendant l'attente n'arrête rien (code 130). Après
   `systemctl stop`, l'unité
   doit être `inactive` ou `failed` (pas `deactivating`). Si le port répond
   encore, si un processus Odoo tourne sur la même base hors de l'unité —
   par son `-d`, ou, pour un serveur `odoo-bin` de root ou du compte de
   l'unité, sans `-d` avec une configuration (`-c`) dont `db_name` est
   cette base, ou vide sans un `db_user` qui nomme un autre rôle que celui
   de l'instance (Odoo ne liste que les bases de son rôle) —, ou
   si des sessions PostgreSQL restent connectées à la base dans
   `pg_stat_activity` après 10 s, la mise à jour est refusée, sauf
   `--force`.
4. **Sauvegarde** (sauf `--no-backup`), après l'arrêt pour être cohérente :
   la sauvegarde vérifiée de
   [script/database/odoo_backup.py](../database/README.fr.md), appelée
   alors que la mise à jour tient déjà le verrou de la base. Elle s'écrit
   dans `--backup-dest/<base>/` (par défaut `/var/backups/erplibre`) et se
   note dans `--state-dir` (par défaut `/var/lib/erplibre-backup`). Avant
   tout arrêt, la détection vérifie que le compte de l'unité peut y écrire
   (les dossiers manquants sont créés pour lui), que la base se lit et que
   l'espace disque suffit ; sinon elle refuse avec le code 2. Elle ne copie
   pas hors site et n'applique pas de rétention : la sauvegarde planifiée
   s'en charge.
5. **Mise à jour** : la ligne de commande de l'unité suivie de `-c CONFIG
   -d BASE -u MODULES --stop-after-init --no-http --workers=0
   --max-cron-threads=0 --limit-memory-hard=0 --log-level=info`, puis
   `--i18n-overwrite` quand l'option est donnée (les traductions des
   fichiers `.po` des modules remplacent celles de la base, modifiées
   comprises), sous le compte de l'unité — le `-c` répété garde la mise à jour sur le fichier
   lu par la détection et la sauvegarde (`--odoo-conf` compris). Odoo
   retient la dernière valeur d'une option : la limite de mémoire du
   serveur (2560 Mio par défaut) n'arrête pas une mise à jour lourde en
   cours de route, et son journal garde les lignes INFO. Échec sur un
   code non nul, sur `--timeout`, ou sur un enregistrement `ERROR`/`CRITICAL` dans sa sortie ou dans ce qui
   s'est ajouté au `logfile` configuré. Un enregistrement est la ligne
   d'en-tête et ses lignes de continuation (une trace) ; le rapport groupe
   les traces par leur exception finale, comme `log_check.py`.
   `--ignore-error REGEX`, cherché dans la ligne d'en-tête et dans
   l'exception finale, écarte des enregistrements connus.
6. **Relance**, si l'unité tournait : attente de `active` et du port
   (`--start-wait`), une requête HTTP, puis lecture du journal de l'unité et
   du `logfile` depuis le démarrage.
7. **Après une relance vérifiée**, verrou relâché : avec `--warmup-deep`,
   le préchauffage profond de `warmup_http.py` (pages publiques et paquets
   d'assets ; avec `--warmup-login` et `--warmup-key-file`, les vues en
   lecture seule aussi, la clé lue avant tout arrêt — un fichier illisible
   refuse en code 2 — et envoyée seulement vers la boucle locale, quand
   root ou le compte de l'unité seuls écoutent sur le port), puis la
   vérification de santé de l'instance locale
   (`health_check.py`), puis une seconde lecture du journal de l'unité et
   du `logfile` depuis le même démarrage, après 2 s pour journald : une
   erreur levée au premier rendu d'une vue mise à jour n'apparaît qu'alors.
   Leurs constats s'affichent en ATTN au plus et ne changent jamais le code
   de sortie ; un Ctrl-C n'y arrête que l'étape.
8. **Fin du rapport** : la durée de chaque phase (attente du calme, arrêt,
   sauvegarde, mise à jour, démarrage, première réponse, préchauffage,
   santé), puis le
   temps où le site est resté coupé, de l'arrêt à la première réponse HTTP
   sous 500, puis, après une réussite, le tableau des versions : les
   modules installés lus avant la mise à jour (par la détection, sinon
   juste avant `-u`) et de nouveau après la relance, une ligne par module
   mis à jour, nouvellement installé ou désinstallé, et le nombre de ceux
   qui n'ont pas changé.

**Relance seule.** `--restart-only` (sans `--module`) relance l'unité avec
les garde-fous d'une mise à jour : verrou, site calme, arrêt vérifié,
refus quand un Odoo tient encore la base ou le port hors de l'unité (sauf
`--force`), démarrage vérifié, préchauffage, santé et journal. Ni `-u`, ni
sauvegarde, ni journal de mise à jour ; les sessions PostgreSQL restées
après l'arrêt ne sont pas attendues, elles ne gênent qu'un `-u`. Une unité
arrêtée est démarrée.

**Activité du site.** `--check-activity` (sans `--module`) fait une fois la
lecture de l'étape 3 et sort : ni root ni verrou sous le compte de
l'unité, rien d'arrêté ni d'écrit. Code 0 pour un site calme, 3 pour un
site occupé ou une activité qui ne se lit pas, 2 quand le compte courant
ne peut pas lancer `psql` au nom de l'unité (`sudo` le peut). `--dry-run`
montre aussi une lecture, sans attendre.

**Liste des applications.** `--update-list` (sans `--module`) fait ce que
fait Applications › Mettre à jour la liste des applications, Odoo laissé
en marche : un `odoo shell` construit à partir de l'`ExecStart` de l'unité
— `./odoo_bin.sh shell` derrière `run.sh`, sinon `shell` juste après
`odoo-bin`, les options de l'unité comme `--addons-path` gardées et sa
base retirée, puis `-c CONFIG -d BASE --no-http --workers=0
--max-cron-threads=0` — tourne sous le compte de l'unité et lit un script
sur son entrée standard : `update_list()`, validation, puis les modules
non installés dont le code manque à cet addons_path, et les modules
installés dans ce cas (un ATTN, jamais retirés). Le verrou de la base est
tenu, `--timeout` borne chaque shell, et la sortie du shell va au journal
de la mise à jour. Un `ExecStart` qui ne nomme aucun lanceur, ou un
`odoo_bin.sh` absent, refuse en code 2. `--remove-missing` l'implique :
après une sauvegarde (sauf `--no-backup`) et une question `[o/N]` au
terminal, ou `--yes`, un second shell retire les modules de la première
passe encore `uninstalled` ou `uninstallable` et toujours sans code, avec
leur enregistrement `base.module_<nom>`, puis valide. Sans terminal ni
`--yes`, rien n'est retiré (code 1). `--dry-run` montre le shell, son
script et les étapes prévues sans lancer aucun shell.

**Redémarrage de PostgreSQL.** `--restart-postgresql`, avec une mise à
jour ou `--restart-only` (pas avec la liste des applications, Odoo y reste
en marche), redémarre aussi le serveur PostgreSQL pendant qu'Odoo est
arrêté : après les contrôles de l'arrêt, avant la sauvegarde. L'unité est
`--pg-service`, sinon la seule unité active d'une grappe ou d'une version
(`postgresql@<version>-<grappe>`, `postgresql-<version>`), sinon
`postgresql.service` ; plusieurs grappes actives, ou un `db_host` sur un
autre hôte, refusent en code 2. Chaque base du serveur perd ses sessions :
avant tout arrêt, elles sont lues et listées, puis une question `[o/N]` au
terminal les rappelle (`--yes` la saute). Sans terminal ni `--yes`, une
autre base qui a des sessions, ou des sessions illisibles, refusent en
code 2 ; les seules sessions de l'instance, non, et elles sont relues
juste avant le redémarrage : une autre base connectée entre-temps le
saute (code 1). `--pg-service`, en ligne de commande ou dans le profil,
doit nommer une unité PostgreSQL, jamais celle de l'instance : tout autre
nom refuse en code 2. Après `systemctl restart`, l'outil attend
`pg_isready` (sinon `SELECT 1`), `--start-wait` secondes au plus ; un
redémarrage ou une attente en échec qui laisse l'unité `inactive` ou
`failed` reçoit un `systemctl start` et la même attente. Un échec de
PostgreSQL rend le code 1, sans `-u`, et l'unité Odoo est relancée quand
même.

**Archive zip.** `--zip ARCHIVE` apporte le code, pour les serveurs sans
git. L'archive est inspectée avant tout arrêt : un chemin absolu, `..`,
une barre oblique inverse, un lien symbolique, un fichier spécial, un nom
en double, un fichier à sa racine ou un dossier de la racine qui n'est pas
un module (nom technique et `__manifest__.py`) refusent en code 2. Chaque
dossier de module de l'archive remplace en entier celui du dossier
d'addons : `--addons-dir`, sinon le premier dossier de l'`addons_path` qui
porte déjà un de ses modules ; un module de l'archive présent plus tôt
dans l'`addons_path` refuse (Odoo chargerait ce code-là). L'espace pour
l'extraction et pour la copie est vérifié avant l'arrêt, avec celui de la
sauvegarde et du retour arrière, en somme par système de fichiers. Après la
sauvegarde, une copie tar.gz des dossiers remplacés est écrite à côté
d'elle (`code-<base>-<horodatage>.tar.gz`), puis l'archive est extraite,
toutes deux sous le compte de l'unité. Sans `--module`, les modules de
l'archive sont mis à jour.

**Retour git.** `--rollback git` note HEAD de chaque dépôt git qui porte
un dossier de l'`addons_path` sous le dossier de travail de l'unité (ce
dossier lui-même exclu : il porte les outils). La référence où revenir est
celle de la dernière mise à jour réussie avec `--rollback git`, notée dans
`<state-dir>/<base>/git_heads.json` avec une empreinte des modules de la
base (`ir_module_module`) ; sans elle, ou quand les modules ont changé
depuis (une autre mise à jour, la liste des applications), HEAD lu avant
l'arrêt, et un retour arrière ne restaure alors que la base. Un dépôt
qui doit revenir et dont un fichier suivi est modifié, ou à qui manque le
commit de référence, refuse avant l'arrêt.

**Retour arrière.** Avec `--zip` ou `--rollback git`, quand `-u` échoue
(interruption comprise), ou quand la relance qui suit un `-u` réussi
échoue (l'unité est alors arrêtée de nouveau), la base est restaurée
depuis la sauvegarde vérifiée de cette exécution : chargée dans une copie
`<base>_rollback_<horodatage>` (empreinte, espace et chargement contrôlés
comme par `odoo_backup.py --restore`), qui prend ensuite la place de la
base par renommage, filestore compris. Avant le renommage, la base est
fermée aux connexions et ses sessions sont coupées. Le code n'est remis
qu'ensuite — la copie tar, ou `git checkout --detach` de la référence
dans chaque dépôt qui a bougé, les branches laissées où elles sont :
quand la base ne peut pas être restaurée, le code de la mise à jour
reste, celui qui correspond à la base qu'elle a laissée. La base laissée
par la mise à jour reste sous `<base>_failed_<horodatage>`, fermée aux
connexions (Odoo ne la liste pas, ses crons ne tournent pas), à supprimer
une fois examinée. Ce dont le retour arrière a besoin est vérifié avant
l'arrêt : l'espace de la copie dans le dossier de données de PostgreSQL,
qui doit se lire, et le droit CREATEDB du rôle ; un manque refuse en
code 2. Le code de sortie reste 1. `--no-backup` est refusé avec ces deux
options.

L'unité n'est jamais modifiée : l'outil la lit et lance seulement
`systemctl stop` / `start` (et `restart` de l'unité PostgreSQL avec
`--restart-postgresql`). Quoi qu'il arrive après l'arrêt — échec,
exception, Ctrl-C, SIGTERM —, une unité qui tournait est relancée. Sans
`--zip` ni `--rollback git`, rien n'est restauré : la sauvegarde sert à
une restauration décidée par une personne.

| Code | Sens |
|------|------|
| 0 | réussi (ou simulation) |
| 1 | mise à jour, relance ou liste en échec, service relancé |
| 2 | refusé avant tout arrêt (site encore occupé compris) |
| 3 | `--check-activity` : site occupé, ou activité illisible |
| 75 | une autre mise à jour ou sauvegarde de cette base est en cours |
| 130 | interrompu, service relancé |

Le journal de la mise à jour va dans `--log-dir` (par défaut
`/var/log/erplibre`, avec repli sur le dossier temporaire). Après chaque
exécution réelle, les journaux
`update-<base>-<horodatage>.log` de la base de plus de `--log-keep-days`
jours (180 par défaut, 0 les garde tous) sont retirés de ce dossier ; les
10 plus récents restent toujours, et un lien symbolique n'est jamais
retiré.

**Profil.** Les réglages durables d'une instance viennent de son profil de
production : `--profile FICHIER`, sinon `private/production/<unité>.json`
de ce checkout (l'unité de `--service`, sinon celle qui est détectée).
L'outil lit son groupe `update_module` (`timeout`, `start_wait`,
`ignore_error`, `log_dir`, `log_keep_days`, `warmup_deep`, `verbose`,
`rollback`, `pg_service`, `wait_quiet`), plus `instance.db`,
`backup.dest`, `backup.state_dir`, `warmup.login` et `warmup.api_key_file`
(pour `--warmup-login` et `--warmup-key-file`). Les chemins doivent être absolus, et
un motif `ignore_error` qui trouve n'importe quelle ligne d'erreur ou
n'importe quel titre de trace (`ValueError: …`) est refusé (code 2). La
ligne de commande l'emporte sur chaque valeur, `--profile-unset NOM` en
retire une, `--no-profile` ignore le fichier. Un profil trouvé par l'unité
que ce compte ne peut pas ouvrir est ignoré avec un ATTN ; donné par
`--profile`, ou avec `--profile-required`, il est refusé. Les
modules, l'unité, le compte, la configuration, les gestes
(`--restart-only`, `--update-list`, `--remove-missing`,
`--i18n-overwrite`, `--restart-postgresql`, `--check-activity`),
l'archive et son dossier
(`--zip`, `--addons-dir`), `--force`, `--no-backup`, `--yes` et
`--dry-run` ne s'y lisent jamais : une telle clé est ignorée avec un ATTN.
Un `rollback` du profil est écarté, avec un ATTN, sous `--restart-only`,
`--update-list`, `--remove-missing`, `--check-activity`, `--zip` et
`--no-backup`.
Le plan liste chaque valeur venue du profil, un motif `--ignore-error` par
ligne, avant toute commande simulée.

`--no-profile` rend l'abréviation `--no` ambiguë : argparse la refuse, il
faut écrire `--no-backup` en entier.

Du groupe `warmup` du profil, `--warmup-deep` ne lit que l'identifiant et
la clé d'API : la clé est une référence KeePass que `TODO › Exécution ›
Production` transmet par un fichier 0600, un chemin absolu, ou le
credential `warmup.api_key` de l'unité ; une référence KeePass
inaccessible ici écarte l'identifiant avec elle. Les voies suivent les
workers prefork de l'unité (la moitié, au moins 2), les pages et les
autres réglages du préchauffage gardent leurs défauts, et la vérification
de santé ne lit pas `health_check.timeout`.

## log_check.py

```bash
./script/odoo/log_check.py --since-last
./script/odoo/log_check.py --last 6
./script/odoo/log_check.py --since "2026-03-01 08:00" --until "2026-03-01 12:00"
./script/odoo/log_check.py --by-hour --days 7
./script/odoo/log_check.py --file /var/log/odoo/odoo.log --json
```

**Source.** L'unité est `--service`, sinon détectée comme pour
`update_module.py`. Quand sa configuration pose un `logfile`, Odoo y écrit
et c'est ce fichier qui est lu ; sinon `journalctl -u UNITÉ -o short-iso`,
lu au fil de l'eau avec un délai total `--timeout`. Une unité qui pose
`LogNamespace=` écrit dans le journal de ce namespace, que `journalctl -u`
seul ne voit pas : la propriété est lue par `systemctl show` et passe en
`--namespace=NOM` ; `--namespace NOM` la remplace. `--file` lit un fichier
donné, sans unité. Quand le compte ne peut pas lire la configuration, un
`--logfile` d'ExecStart est lu s'il y en a un, sinon le journal ; une lecture
du journal qui ne rend aucun enregistrement d'Odoo refuse alors (code 2,
conseil sudo) au lieu de dire qu'il n'y a rien à revoir.

**Fenêtre.** `--since-last` reprend après la dernière lecture : le curseur
du journal (`--after-cursor`), ou l'octet d'un fichier qui garde son inode et
n'a pas raccourci (sinon il est relu depuis le début, et le rapport le dit) ;
la première fois, les dernières 24 h. `--last HEURES`, `--since`/`--until`
(heure locale) et `--by-hour --days N` (7 par défaut, ajoute la matrice
heure × jour) ne touchent jamais l'état. Sans option de fenêtre : les
dernières 24 h. Une lecture complète de l'historique que garde le journal
est `--since` avec une date ancienne, par exemple `--since 2000-01-01`,
avec un `--timeout` à sa mesure : les 300 s par défaut arrêtent un journal
de plusieurs jours à des centaines de milliers de lignes par jour, et la
lecture est refusée avec le code 2.

**Durée de lecture.** `--timeout` (300 s) borne toute la lecture. Avec
`--by-hour` et sans `--timeout` tapé, la borne grandit avec les jours lus :
120 s par jour, jamais moins que le défaut ou la valeur du profil ;
`TODO › Exécution › Production` transmet cette borne. Sur un terminal, les
lignes lues et les secondes écoulées s'écrivent sur stderr toutes les
500 000 lignes.

**État.** `--state-dir/<unité>.json` (par défaut
`/var/lib/erplibre-logcheck`), `<unité>+<namespace>.json` pour le journal
d'un namespace, pour que deux journaux ne partagent jamais un curseur ; un
curseur retenu pour un autre namespace ne sert pas. Il est écrit seulement
après une lecture complète et
réussie, par un fichier temporaire puis un renommage ; un état qui est un
lien symbolique n'est ni lu ni remplacé. Quand le dossier n'est pas
inscriptible, le rapport s'affiche quand même et dit « position non
retenue ».

**Rapport.** Un sommaire d'une ligne par catégorie, puis : (1) traces
Python groupées par leur ligne d'exception finale, avec nombre, première
et dernière heure, un exemple (`--full-trace` le montre en entier) et une
indication selon la classe d'exception (accès, enregistrement supprimé,
validation, concurrence, connexion PostgreSQL, mémoire, délai, requête
d'un client, erreur de programmation) ; (2) autres enregistrements
`ERROR`/`CRITICAL` groupés par logger et message normalisé ; (3) requêtes
SQL refusées (`odoo.sql_db: bad query`) par table et raison PostgreSQL ;
(4) échecs d'envoi de courriel classés passagers ou PERMANENTS, avec le
réglage d'Odoo à vérifier, les bases, la paire From / expéditeur
d'enveloppe que cite un serveur qui refuse ; (5) bruit
connu compté à part : cartes source d'assets périmés, conflits de
sérialisation qu'Odoo rejoue, abonnements push à clé VAPID périmée,
`invalid_request` d'OAuth, abonnements push en double, `AccessDenied` du
`web_editor` d'Odoo 18 sur le websocket (Odoo 18 seulement), plus
`--ignore REGEX` (cherché dans la ligne d'en-tête et l'exception finale,
jamais dans les cadres de la trace) ; les avertissements connus
(`dbfilter`, « called ignoring args », CSRF) sont listés dessous ; (6) la
matrice de `--by-hour` ; (7) requêtes hors du protocole HTTP que gevent
(logger `longpolling`) ou werkzeug refusent (« Invalid HTTP method »,
« code 400, message Bad request version »), groupées par adresse source
quels que soient les octets reçus, avec le conseil de ne joindre les ports
d'Odoo que par le proxy inverse (`health_check.py`,
[doc/PRODUCTION.fr.md](../../doc/PRODUCTION.fr.md)) ; (8) refus d'ACL,
journalisés en `INFO`, par base, opération, uid et modèle, jamais à
revoir ; (9) l'état de la base avec `--with-db`. Seuls `ERROR` et
`CRITICAL` sont « à revoir », plus un échec d'envoi PERMANENT journalisé en
`WARNING`. Un groupe dont la dernière occurrence précède le dernier
démarrage de l'unité (`ActiveEnterTimestamp`) porte « fini avant le
dernier démarrage ». `--errors-only` garde ce qui compte au verdict ((1) à
(4), (6), (7)) et (9). Une ligne brute hors du format d'Odoo (sortie de
`traceback.print_exc`, `print` sur stderr) n'a pas d'en-tête : elle
rejoint l'enregistrement précédent et ne compte jamais seule. Toute
adresse de courriel du rapport, en texte comme en JSON, est masquée en
`j***@example.org` sans `--details` : la paire From / expéditeur
d'enveloppe, et les titres et échantillons des traces et des erreurs. Les
heures sont locales. `--json` donne un résumé aux clés anglaises stables
(`protocol`, `known_warnings`, `acl_denied`, `database`, un `hint` et un
`before_restart` par groupe) ; `update_module.py` emploie le même
analyseur.

**Base, sur demande.** `--with-db` lit aussi la base de l'instance
(`--db`, sinon celle de l'unité) par psql sous le compte de l'unité, en
transaction en lecture seule : courriels par état,
`mail.session.batch.size` et serveurs de courriel sortant (hôte, port,
chiffrement, filtre « De », actif). Il faut root ou ce compte. Le nom et
l'identifiant d'un serveur, et le filtre « De » en clair, demandent
`--details`, qui ne vient jamais d'un profil. Odoo ne choisit un serveur
sortant que parmi les actifs : sans aucun actif, il envoie avec les
options `smtp_*` de son fichier de configuration, et le rapport le dit. Le
journal ne le prouve pas : l'échec qu'Odoo journalise cite
`SMTP server 'None'` même quand un serveur enregistré a servi. Une base illisible ne change
ni le verdict ni le code de sortie : le rapport dit pourquoi.

**Profil.** Le groupe `log_check` d'un profil de production
(`private/production/<unité>.json`, ou `--profile FICHIER`) donne les
valeurs par défaut de `--namespace`, `--days`, `--ignore`, `--state-dir`
(chemin absolu), `--full-trace`, `--top`, `--timeout`, `--verbose` et
`--with-db`, et de `--db` par la base de l'instance. Le
profil lu est celui de l'unité nommée par `--service` ou de l'unité
détectée ; `--file` ne lit aucun profil d'unité et écarte le `namespace`
d'un profil explicite. La ligne de commande gagne toujours : un `--ignore`
tapé remplace les motifs du profil au lieu de s'y ajouter. `--no-profile`
ignore le profil, `--profile-unset top` en retire une valeur. La fenêtre,
`--file`, `--until`, `--json`, `--errors-only` et `--details` ne viennent
jamais d'un profil. Le rapport
texte nomme le profil et liste chaque valeur reprise, marquée « (profil) » ;
`--json` ajoute une clé `profile` (`path`, `values`, `ignored`) et écrit les
avertissements sur stderr.

Il n'écrit rien d'autre que son fichier d'état et ne lit aucune base sans
`--with-db`. Root n'est pas exigé quand le compte est membre de `systemd-journal` (ou `adm`) ;
sinon journalctl ne montre que les messages du compte, ce qui est détecté et
signalé en code 2 avec le conseil de passer par sudo.

| Code | Sens |
|------|------|
| 0 | rien à revoir |
| 1 | quelque chose à revoir |
| 2 | lecture impossible (droits, unité, fichier, options) |
| 130 | interrompu |

## mail_retry.py

```bash
./script/odoo/mail_retry.py --dry-run
sudo ./script/odoo/mail_retry.py
sudo ./script/odoo/mail_retry.py --resend oldest 10 --yes
sudo ./script/odoo/mail_retry.py --resend ids 7404,7405 --yes --json
sudo ./script/odoo/mail_retry.py --resend all --yes --interval 30
./script/odoo/mail_retry.py --list --all-databases --sent 20
```

**Liste, en lecture seule.** Une requête `psql` sous le compte de l'unité,
les paramètres de connexion de sa configuration Odoo passés par
l'environnement et une transaction en lecture seule forcée par
`PGOPTIONS` : les `mail.mail` à l'état `exception` créés dans les `--days`
derniers jours (30), du plus ancien au plus récent, avec date, sujet,
destinataires masqués par défaut (`j***@example.org`, un nom affiché réduit
à son initiale ; `--details` montre tout) et la cause de l'échec, passagère
ou PERMANENTE, dont les adresses sont masquées de même, au texte comme en
`--json`. Puis les totaux par sujet, cause et jour, et les
avertissements : une cause PERMANENTE échoue de nouveau tant que le réglage
nommé n'est pas corrigé. Un refus par la limite de messages par session du
serveur SMTP (452 4.4.5, puis 503 Multiple MAIL) donne le plus grand groupe
de destinataires de ces courriels (« au moins N » quand une liste de
destinataires est coupée à 300 caractères) et la valeur de
`mail.session.batch.size` : une session porte jusqu'à autant de courriels
(1000 sans le paramètre) et un message par destinataire de chacun, donc le
serveur en compte la somme. Baisser `mail.session.batch.size` pour que,
multiplié par le plus grand groupe, il reste sous la limite, ou relever la
limite du serveur quand le groupe d'un seul courriel la dépasse ; un renvoi
fait avant échoue de nouveau et peut envoyer deux fois aux premiers
destinataires. Plus de 10 courriels choisis pour le renvoi avec
`mail.session.batch.size` absent ou au-dessus de 20 risquent la même limite
(toute la liste quand aucun renvoi n'est possible ; après le choix au menu).

La liste montre aussi les serveurs de courriel sortant (hôte, port,
chiffrement, filtre « De », inactif ; nom et compte seulement avec
`--details`, jamais le mot de passe) et avertit quand aucun n'est actif :
Odoo envoie alors par les options `smtp_*` de son fichier de configuration.
Chaque adresse de destinataire est contrôlée hors ligne
(`script/lib_ops/email_check.py`) : une syntaxe cassée, ou un domaine à une
ou deux lettres d'un grand fournisseur de boîtes aux lettres, fait passer la
cause à « adresse invalide » avec la correction proposée, masquée comme
l'adresse (`c***@gmial.com` → `c***@gmail.com`), et le document lié
(`event.registration #42`) où corriger l'adresse dans Odoo. Une liste de
destinataires coupée à 300 caractères n'accuse jamais sa dernière adresse.
`--sent N` ajoute les N derniers courriels envoyés encore en base (les
courriels supprimés une fois envoyés, `auto_delete`, n'y figurent jamais) ;
sujets seulement avec `--details`. `--all-databases` ajoute, en lecture
seule, les courriels en échec et en file de chaque base du serveur qui a
une table `mail_mail`, et fonctionne quand aucune base n'est trouvée pour
l'instance ; il ne renvoie jamais rien.

**Renvoi, par l'ORM.** `--resend all | oldest N | ids LISTE` avec `--yes`
(sans terminal, rien n'est renvoyé sans lui) ; sur un terminal sans
`--resend`, un menu : `[a]` tous, `[o]` les plus anciens, `[i]` des ids,
`[c]` un par un (id, date, destinataires masqués et cause, `o/N/q`), `[n]`
aucun (par défaut). `[c]` demande un dernier accord avant tout renvoi ;
Ctrl-C ou la fin de l'entrée y annulent tout le choix. Le menu n'est offert que si le shell se construit et
que son programme existe ; sinon la liste dit pourquoi. `--list` ne fait
que lister. Le shell d'Odoo de
l'unité, construit à partir de son `ExecStart` comme le construit
`update_module.py --update-list` (ses options, `--addons-path` compris,
gardées), tourne sous son compte dans son dossier de travail, avec un court script sur son entrée standard : il relit les
courriels encore en `exception`, appelle `action_retry()` quand la méthode
existe, sinon `write({'state': 'outgoing'})`, valide, et rend son bilan en
JSON. L'action planifiée « Mail: Email Queue Manager » envoie ensuite la
file à son prochain passage, toutes les heures par défaut en Odoo 18 ; le
rapport dit comment la lancer à la main. `--send-now` appelle
`process_email_queue(ids=…)` sur les courriels remis en file, dans le même
shell. `--interval S` (0 à 3600) envoie les courriels un par un :
`mark_outgoing()` sans validation, puis `send(auto_commit=True)`, qui ouvre
sa propre session SMTP et valide chaque courriel, puis S secondes avant le
suivant ; l'action planifiée ne les voit jamais en file, et l'espacement ne
dépend pas de sa période. Le shell termine sa transaction avant chaque
attente et relit le courriel suivant après elle : un courriel renvoyé
depuis Odoo entre-temps est ignoré. `--send-now` avec un `--interval`
supérieur à 0 est refusé. Avec l'un ou l'autre, chaque courriel est rapporté
envoyé, traité puis supprimé par Odoo (`auto_delete`), de nouveau en échec,
ou encore en file, et le délai du shell grandit de l'intervalle plus 60 s
par courriel. Aucune écriture SQL n'est jamais faite. `--dry-run` montre la
sélection, la commande et le script exacts. Au-delà de `--timeout`, tout le
groupe de processus du shell est arrêté ; une validation a pu précéder
l'arrêt, l'outil dit donc que l'issue est inconnue et qu'il faut relister.

**Trace.** Chaque renvoi lancé est noté par `logger -t erplibre-mail-retry`
(qui, compte, unité, base, mode, méthode, ids et issue de chaque courriel,
code de sortie ; jamais d'adresse, de sujet ni de corps), sinon dans
`/var/lib/erplibre-mail-retry/resend.log` ; quand ni l'un ni l'autre ne
s'écrit, un ATTN le dit.

**Profil.** `--days`, `--timeout`, `--interval`, `--verbose` et la base peuvent venir du
profil JSON de l'instance, `private/production/<service>.json` (groupe
`mail_retry`, base dans `instance.db`), ou de `--profile FICHIER` ; la ligne
de commande gagne toujours, `--profile-unset days` retire une valeur et
`--no-profile` ignore le fichier. `--details`, `--resend`, `--yes`,
`--list`, `--send-now`, `--sent`, `--all-databases`, `--dry-run` et
`--json` n'y sont jamais lus : une clé du profil
qui en nomme un est ignorée avec un ATTN. Avec `--resend`, le `days` du
profil est écarté : un renvoi choisit dans la liste de la fenêtre par
défaut ou d'un `--days` tapé sur la ligne de commande. Avec `--send-now`,
l'`interval` du profil est écarté. La sortie texte liste chaque
valeur tirée du profil (`--days 14 (profile)`) avant toute commande ;
`--json` ajoute une clé `"profile"` (chemin, valeurs brutes, clés ignorées)
et écrit les avertissements sur stderr.

```json
{"version": 1, "service": "odoo-exemple.service",
 "instance": {"db": "exemple_db"}, "mail_retry": {"days": 14}}
```

Root n'est nécessaire que pour devenir le compte de l'unité. Un compte
d'opérateur qu'une règle sudoers `NOPASSWD` laisse lancer des commandes
sous ce compte convient aussi (`sudo -n -u COMPTE --`, jamais de mot de
passe demandé) : le shell passe par lui, et psql seulement quand la
configuration ne porte pas de mot de passe de base, qui se verrait sinon
sur la ligne de commande. La règle est sondée sans terminal, comme tourne
le shell : un ticket sudo en cache ne suffit pas. Le dossier de travail de
l'unité doit être accessible à ce compte d'opérateur, sinon le renvoi
demande root.

| Code | Sens |
|------|------|
| 0 | aucun courriel en échec, ou tous les courriels choisis remis en file (ou envoyés) |
| 1 | des échecs listés et non renvoyés, une partie de la sélection ignorée, ou un courriel de nouveau en échec |
| 2 | refusé ou impossible (détection, droits, psql, shell sans réponse) |
| 130 | interrompu |

### Odoo 12 à 18

| Point | Variation |
|-------|-----------|
| Ligne de journal | `date heure,ms pid NIVEAU base logger: message`, suivie de `perf_info` depuis 13 ; base `?` hors requête ; heure de l'en-tête en UTC |
| `mail.mail.failure_type` | présent en 18 ; non vérifié de 12 à 17 ; lu sans branchement (`to_jsonb(m)->>'failure_type'`), le texte décide quand il manque |
| `mail.mail.action_retry()` | vérifié en 18 seulement ; repli `write({'state': 'outgoing'})` |
| `process_email_queue(ids=…)`, `send(auto_commit=True)`, `mark_outgoing()` | vérifiés en 18 seulement (l'action de la file y tourne toutes les heures par défaut) ; `mark_outgoing` se replie sur `write` |
| Filtre « De » (`from_filter`) | 15+ ; nommé dans le conseil sur l'expéditeur à partir de 15 |
| Domaines d'alias (expéditeur par défaut, catchall) | 17+ ; paramètres système `mail.default.from` et `mail.catchall.domain` jusqu'à 16 |
| `mail.session.batch.size` | présent en 18 ; non vérifié de 12 à 14 |

## health_check.py

```bash
./script/odoo/health_check.py --url https://odoo.example.org
./script/odoo/health_check.py --url odoo.example.org --mail-domain example.org --dkim-selector s1
./script/odoo/health_check.py --local --json
./script/odoo/health_check.py --local --assets
```

Il vérifie une instance Odoo, servie par systemd ou publiée à une URL. Ce
n'est pas le **Bilan de santé** (Healthcheck) de TODO, entrée propre du
menu principal (`TODO › Bilan de santé`), qui vérifie le checkout ERPLibre — dépôts, venvs, hooks —
et ne touche à aucune instance. Dans `make todo` : `TODO › Exécution ›
Production › Santé et préchauffage`, dont l'entrée [8] ajoute `--assets` à
la vérification de cette instance.

`--url` (répétable ; un hôte nu veut dire `https://hote`) sonde à travers
le proxy inverse ; `--local` (avec `--service`, sinon l'unité détectée)
sonde l'adresse que donne la configuration de l'unité, avec `?db=` quand la
base est connue. Sans root, une configuration trouvée mais illisible
(fichier refusé, ou caché par un dossier que ce compte ne traverse pas)
n'arrête plus `--local` quand l'ExecStart de l'unité nomme le port : il
vient du `--http-port`, la base de `-d`, et `odoo_conf`, `list_db`,
`mail_session_limit` et `addons_path` rendent un SKIP qui nomme le
fichier. Sans port dans l'ExecStart (8069 pourrait être une autre
instance), sous root, ou avec `--strict-config` (ce que passe le menu
TODO, qui propose alors sudo), elle refuse toujours (code 2). Une URL qui
porte un identifiant (`compte:mdp@`) ou un
autre schéma que http(s) est refusée. Lecture seule : des GET, et un appel
JSON-RPC sans authentification à `/web/webclient/version_info` pour la
version. Aucun cookie, aucun en-tête `Authorization`, aucun proxy de
l'environnement, corps lus jusqu'à 1 Mio, `--timeout` (10 s) sur chaque
requête, connexion TLS et recherche DNS. Avec `--url`, `--connect-to
HOTE[:PORT]` ouvre chaque connexion vers le nom de l'URL à cette adresse
(le proxy inverse local, quand le serveur ne joint pas son propre nom
public : pas de DNS interne, NAT sans retour en épingle) ; l'en-tête Host,
le SNI de TLS et la vérification du certificat gardent le nom de l'URL.
`PORT` remplace le port de l'URL ; `http://hote/`, sondé pour la
redirection, garde le port 80. C'est le champ `connect_to` du profil,
retenu seulement avec une URL.

| Vérification | OK | ATTN | FAIL | SKIP |
|--------------|----|------|------|------|
| `http_login` | 200 en moins de 5 s | lente, redirection vers le sélecteur de bases, vers HTTP clair ou un autre hôte | aucune réponse, 5xx, autre statut | |
| `web_health` | 200 `pass` | réponse inattendue | aucune réponse, 5xx, `fail` | 404 (route absente) |
| `tls_certificate` | 21 jours ou plus | moins de 21 jours | moins de 7 jours, expiré, refusé (nom, chaîne, autosigné) | URL http, `--local` |
| `http_redirect` | `http://hote/` redirige vers https sur le même hôte | autre hôte, port 80 fermé, autre statut | servi en clair | URL http, `--local` |
| `hsts` | `max-age` ≥ 1 jour | absent, plus court | | pas de 200 sur `/web/login`, URL http, `--local` |
| `frame_headers` | X-Frame-Options ou `frame-ancestors` de CSP sur le 200 de `/web/login` | ni l'un ni l'autre : Odoo les envoie, le proxy les retire | | pas de 200 sur `/web/login`, `--local` |
| `oauth_redirect` (`--url`, quand `/web/login` porte un lien `auth_oauth`) | chaque `redirect_uri` sur le schéma, l'hôte et le port de l'URL qui a servi la page (après une redirection de http vers https sur le même hôte) | | un autre : `proxy_mode` ou `X-Forwarded-Host`/`-Proto` manquent derrière le proxy | |
| `db_manager`, `db_selector` | bloqué (401/403/404/3xx), page « disabled » (`list_db = False`) | indéterminé (5xx) ; exposé en `--local` ; sélecteur qui liste les bases | gestionnaire joignable, ou mot de passe maître absent, en `--url` | |
| `list_db` (`--local`) | `False` | absent ou vrai | | |
| `odoo_conf` (`--local`) | lu sans erreur | un avertissement (commentaire après une valeur texte, limite douce au-dessus de la dure, ancien nom) | Odoo refuse le fichier à son prochain démarrage, ou ne peut pas servir avec lui | |
| `websocket` (`--url`) | relayé (400/426) | 404, aucune réponse | 502/503/504 | `--local` |
| `robots` (`--url`) | servi, ou `Disallow: /` sans ligne `Sitemap:` (pas de site public) | `Disallow: /` avec une ligne `Sitemap:` (l'URL employée n'est pas le domaine du site) | | 404 |
| `mail_spf` | un enregistrement fini par `-all`/`~all` | autre fin | aucun, plusieurs, `+all` | ni dig ni host, recherche en échec |
| `mail_dmarc` | présent (politique affichée) | absent | | ni dig ni host, recherche en échec |
| `mail_dkim` (`--dkim-selector`) | clé trouvée | | absente, clé vide | ni dig ni host, recherche en échec |
| `mail_mx` | MX listés par préférence | aucun, ou MX nul (RFC 7505) : réponses et rebonds perdus | | ni dig ni host, recherche en échec |
| `mail_session_limit` (`--local`, `--mail-days`, 7, 0 désactive) | aucun courriel refusé par la limite par session du serveur SMTP | | des refus : nombre, plus grand groupe de destinataires (`≥N` quand coupé), `mail.session.batch.size` | base inconnue, PostgreSQL illisible (ni root, ni le compte de l'unité, ni `sudo -n`) |
| `addons_path` (`--local`, quand l'unité ou sa configuration en déclare un) | chaque dossier porte un module installé, `base`, `web` ou un module server-wide | des dossiers sans aucun module installé (nombre, modules ; conseil `odoo_conf_check.py --trim`, et `--preload` dès Odoo 16 sans `erplibre_preload_statics`, ou l'ExecStart de l'unité quand elle passe `--addons-path` ou `--load`) ; un module installé dans aucun dossier | | une base de l'instance illisible |
| `certbot_renewal` (`--local`) | `certbot.timer` ou `snap.certbot.renew.timer` actif (`systemctl is-active`), ou `/etc/cron.d/certbot` quand il s'exécute (la ligne du paquet Debian se saute sous systemd) | certbot installé (binaire, ou `/etc/letsencrypt/renewal`) sans aucun des trois | | certbot absent |
| `assets` (`--assets`) | chaque paquet cité par `/web/login` (10 au plus, redirections suivies sur le même hôte) répond 200 | | l'un ne répond pas 200 : page blanche | pas de 200 sur `/web/login`, aucun paquet cité, sélecteur de bases |

Le certificat n'est jugé que par `tls_certificate` : les autres requêtes
HTTPS ne le vérifient pas, pour qu'un certificat refusé donne un seul FAIL
et que les autres vérifications répondent encore. Une `--url` en HTTP clair
ajoute un ATTN `https`. Le DNS passe par `dig` ou `host` (la bibliothèque standard ne cherche ni MX
ni TXT), domaine et sélecteur validés d'abord (pas de `-` en tête) ; une recherche en échec est
un SKIP, jamais « enregistrement absent ». dig rend 0 pour toute réponse,
SERVFAIL et REFUSED compris : le statut de l'en-tête de sa réponse
tranche, et seuls NOERROR et NXDOMAIN sont définitifs. Aucun service web
tiers n'est contacté.

Un déploiement par défaut obtient un FAIL sur `db_manager` par `--url` :
Odoo garde `list_db = True` quand la configuration ne le pose pas, et les
gabarits nginx ne bloquent pas `/web/database`. Poser `list_db = False`, ou
refuser `/web/database` dans nginx.

Le conseil de `hsts` renvoie à `script/nginx/template_nginx_ssl_odoo_18.0.txt`,
le gabarit nginx du dépôt pour Odoo 18, dont les blocs `location` envoient
l'en-tête.

Clés de `--json` (anglais, stables) : `tool`, `odoo_version`, `targets`
(`kind`, `url`, `odoo_version`), `checks` (`id`, `target`, `status`,
`message`, `hint`, `data`), `summary` (`ok`, `attn`, `fail`, `skip`),
`exit_code`.

`mail_session_limit` lit les courriels en échec par la requête en lecture
seule de `mail_retry.py`, sous le compte de l'unité ; il n'affiche jamais
d'adresse.

**Profil.** Le groupe `health_check` d'un profil de production donne
`--url` (une liste), `--mail-domain`, `--dkim-selector`, `--mail-days`,
`--assets`, `--timeout`, `--verbose` et `--connect-to`. Avec `--local`, le profil lu est celui de l'unité que nomme
`--service`, ou de l'unité détectée ; sans `--local`, seul `--profile
FICHIER` en apporte un, dont les URL sont sondées sans nommer de service.
Un `dkim_selector` sans `mail_domain` effectif est écarté avec un ATTN. La
ligne de commande gagne toujours : une `--url` tapée remplace toute la
liste du profil. `--no-profile` ignore le profil, `--profile-unset url` en
retire une valeur. `--local`, `--service`, `--strict-config` et `--json` ne viennent jamais
d'un profil. Le rapport texte nomme le profil et liste chaque valeur qu'il
en a prise, marquée « (profil) », avant la première sonde ; `--json` ajoute
une clé `profile` (`path`, `values`, `ignored`) et écrit les
avertissements sur stderr.

| Code | Sens |
|------|------|
| 0 | aucun FAIL (les ATTN sont listés) |
| 1 | au moins un FAIL |
| 2 | vérification impossible (usage, détection, configuration introuvable, ou illisible et non contournée) |
| 130 | interrompu |

## odoo_conf_check.py

```bash
./script/odoo/odoo_conf_check.py
./script/odoo/odoo_conf_check.py --file /etc/odoo/odoo.conf --odoo-version 16
./script/odoo/odoo_conf_check.py --service odoo-exemple --json
./script/odoo/odoo_conf_check.py --trim --dry-run
sudo ./script/odoo/odoo_conf_check.py --preload --trim
```

Odoo n'a pas de commande qui vérifie seulement son fichier de
configuration : une erreur se voit au démarrage, c'est-à-dire après un
`systemctl stop`. Cet outil lit le fichier de `--file`, sinon celui que lit
l'unité systemd (`--service`, sinon l'unité détectée, comme la trouve
`update_module.py`), avec les règles d'Odoo lui-même, et ne change rien
sans `--preload` ni `--trim`. Dans `make todo` : `TODO › Exécution ›
Production › Santé et préchauffage › Valider odoo.conf`.

| Niveau | Constat |
|--------|---------|
| erreur | clé ou section donnée deux fois, ligne hors de toute section ou sans `=` (`configparser` strict refuse tout le fichier) ; une option typée (`workers`, ports, `limit_*`…) ou à choix (`log_level`, `db_sslmode`) dont optparse refuse la valeur, commentaire après elle compris (`workers = 4 # quatre` garde `# quatre` dans la valeur) ; un commentaire après une valeur de connexion ou d'écoute (`db_host`, `db_user`, `db_name`, `db_replica_host`, `http_interface`), passée telle quelle à PostgreSQL ou au socket ; une limite de mémoire sous 100000 (des octets, voulus en Mo) |
| avertissement | aucune section `[options]` (Odoo démarre avec ses valeurs par défaut) ; commentaire après une autre valeur texte ; `limit_memory_soft` au-dessus de `limit_memory_hard` ; `limit_memory_soft` sous 1024 Mo avec des workers (16 et suivantes) ; `longpolling_port` dès la 17 (ignoré, le bus écoute sur `gevent_port`) ; un ancien nom (`xmlrpc_port`) et son nouveau nom posés tous les deux à des valeurs différentes ; trop de workers pour les processeurs, ou pour la mémoire |
| info | ancien nom (`xmlrpc_port`, lu comme `http_port`) ; limites `gevent` non posées (18) ; `workers = 0` ; `limit_memory_soft`/`limit_memory_hard` conseillés |

Seule une ligne qui COMMENCE par `#` ou `;` est un commentaire.
`True`/`true` et `False`/`false` sont des booléens ; toute autre valeur
d'une option typée passe par optparse (`0x10` et `-1` passent, `08` et
`2048MB` non). La valeur d'une clé qui ressemble à un secret
(`admin_passwd`, `db_password`, `sentry_dsn`…) n'est jamais citée, ni le
compte et le mot de passe d'une adresse (`schéma://compte:mot@hôte`),
quelle que soit la clé.

Les types suivent la version d'Odoo : `--odoo-version`, sinon le
`.odoo-version` du dossier de l'unité (ou du dossier du fichier avec
`--file`), sinon un chemin `odooNN.0` de la ligne de commande de l'unité ;
inconnue, seuls les types communs aux versions 12 à 18 sont vérifiés. Les
conseils de workers et de mémoire suivent le guide de déploiement d'Odoo —
au plus (2 × CPU) + 1 workers, 150 Mo par worker léger et 1 Gio par lourd
— avec les processeurs et la mémoire de `--cpus` et `--memory-mb`, sinon
de ce poste (les limites d'un cgroup ne sont pas lues). Les limites
conseillées gardent 15 % de la mémoire pour le reste du poste et une marge
de 10 %, et ne mettent jamais `limit_memory_soft` sous 1050 Mo.

La même validation tourne dans `update_module.py` avant tout arrêt (une
erreur refuse, code 2) et dans `health_check.py --local` (résultat
`odoo_conf`).

**Écrire `server_wide_modules` et l'`addons_path`.** Dès Odoo 16, chaque
worker bâtit la liste des dossiers `static/` de l'`addons_path` au premier
fichier statique qu'il sert. `--preload` ajoute `erplibre_preload_statics`
(d'`ERPLibre_erplibre_addons`) à `server_wide_modules`, `base` et `web`
gardés en tête : le processus maître bâtit la liste une seule fois, avant
le démarrage des workers. Il refuse avant Odoo 16, quand le module n'est
dans aucun dossier de l'`addons_path`, et quand l'unité passe `--load`.
`--trim` retire de l'`addons_path` les dossiers qui ne portent aucun
module installé, lus en lecture seule dans les bases de l'unité (sa base,
sinon, avec un `dbfilter` ou sans base seule, chaque base d'Odoo du
serveur) ; un module à mettre à jour, à désinstaller ou à installer compte
comme installé, puisqu'Odoo en charge le code. Un dossier absent et ceux de
`base`, de `web`, d'un module server-wide ou du module de préchargement
sont toujours gardés. Il refuse avec `--file`, quand les modules installés
ne se lisent pas, quand un module installé n'est dans aucun dossier, et
quand l'unité passe `--addons-path`. Les deux veulent un fichier sans
erreur, en UTF-8 strict. Les changements sont listés d'abord ; au
terminal, une question décide (`--yes` la saute), `--dry-run` n'écrit
jamais, et sans terminal rien n'est écrit sans `--yes`. Un fichier en lien
symbolique s'écrit à sa cible. Le fichier est copié en
`FICHIER.bak-AAAAMMJJ-HHMMSS` (mêmes droits, un nom neuf qui ne suit
jamais un lien) avant que le nouveau texte le remplace d'un coup,
propriétaire et droits gardés ; seules les lignes de ces clés changent
(clés indentées comprises), toute autre clé doit garder sa valeur, et un
fichier modifié depuis sa lecture n'est pas écrasé. Odoo le lit à son prochain démarrage (`update_module.py
--restart-only`). Dans `make todo` : `TODO › Exécution › Production › Santé
et préchauffage › Précharger les dossiers statiques` et `› Réduire
l'addons_path` (simulation, confirmation, puis l'outil sous sudo, qui
redemande).

**Profil.** Le groupe `odoo_conf` donne `--cpus`, `--memory-mb` et
`--verbose`. `--file`, `--service`, `--odoo-version`, `--json`,
`--dry-run`, `--preload`, `--trim` et `--yes` ne viennent jamais d'un
profil. Avec `--file`, l'unité n'est pas devinée : seul `--profile`
apporte un profil.

Clés de `--json` (anglais, stables) : `tool`, `service`, `path`,
`odoo_version`, `findings` (`level`, `line`, `key`, `code`, `message`),
`summary` (`error`, `warning`, `info`), `host` (`cpus`, `memory_mb`),
avec `--preload` ou `--trim` `changes` (analyse `addons_path`,
`removed_paths`, `server_wide_before`, `server_wide_after`, `changed`,
`written`, `backup`), `exit_code`.

| Code | Sens |
|------|------|
| 0 | aucune erreur (les avertissements sont listés) ; avec `--preload` ou `--trim`, écrit, déjà à jour, ou laissé tel quel faute d'accord |
| 1 | au moins une erreur : Odoo refuse le fichier à son prochain démarrage, ou ne peut pas servir avec lui ; rien n'est écrit |
| 2 | vérification ou écriture impossible (usage, détection, fichier ou base illisible, fichier non inscriptible : lancer avec sudo) |
| 3 | écriture refusée pour une raison que sudo ne change pas (version d'Odoo, `--load` ou `--addons-path` de l'unité, `addons_path`, fichier modifié ou pas en UTF-8) ; rien n'est écrit |
| 130 | interrompu |

## warmup_http.py --deep

```bash
./script/odoo/warmup_http.py --deep --local
./script/odoo/warmup_http.py --deep --url https://odoo.example.org -d BASE --max-pages 50
./script/odoo/warmup_http.py --deep --local --login admin --api-key-file ~/.odoo_key --models res.partner,sale.order
./script/odoo/warmup_http.py --deep --url https://odoo.example.org --connect-to 127.0.0.1 --workers 8 --page /shop --verbose
```

Sans `--deep`, rien ne change : une ligne, muet avec `--quiet`, toujours le
code 0, options inconnues transmises à Odoo ; un `--deep` placé après `--`
appartient à Odoo. Chaque sonde du mode par défaut, une par worker
prefork, demande aussi `/web/static/img/favicon.ico` dès qu'Odoo répond :
dès Odoo 16, un worker bâtit à son premier fichier statique la liste des
dossiers `static/` de tout l'addons_path, ce qui prend des secondes avec un
addons_path chargé. Quand Odoo charge le module server-wide
`erplibre_preload_statics` (`--load` de la ligne de commande, sinon
`server_wide_modules`), le processus maître l'a déjà bâtie pour chaque
worker : un seul fichier statique est demandé après les sondes, comme
contrôle ; `--deep` donne sa durée, avec un ATTN dès 2 s (le module n'a
pas listé les dossiers : voir le journal d'Odoo à son démarrage). Avec
`--deep` : attente de la première réponse de
chaque worker (`--timeout`, 120 s ; 502, 503 et 504, les réponses d'un
proxy inverse tant qu'Odoo démarre, veulent dire « pas encore prêt », 500
reste une réponse), avec la même requête statique vers le port d'Odoo
seulement, jamais vers `--url`, qu'un cache peut servir. Les workers
viennent de `--workers`, sinon de l'unité (`--local`) ou de la
configuration (adresse du mode par défaut) ; ils sont inconnus derrière
`--url`. Puis travail par `--repeat` voies — par défaut la moitié des
workers, au moins 2, au plus les workers et 16, une seule en mode threadé
ou inconnu ; la bannière affiche `×N` —, chacune avec ses cookies et sa
propre session ouverte sur
`/web/login?db=BASE` : deux requêtes d'une même session ne partent jamais
en même temps (Odoo 16+ tire le visiteur anonyme de l'IP, de l'User-Agent
et de la session, et des requêtes simultanées d'une même session
upserteraient la même ligne `website_visitor`, journalisé en ERROR).
`/web/login`, `/`, chaque `--page CHEMIN` (répétable) et au plus
`--max-pages` (20) pages HTML de `/sitemap.xml` (un index est suivi d'un
cran ; seul le chemin de chaque `<loc>` est gardé, la requête part vers la
cible). Puis les variantes de langue que ces pages annoncent (`<link
rel="alternate" hreflang>`, sans `x-default` ni la page elle-même),
relatives ou sur l'hôte de la cible ou du lien canonique de la page, au
plus `--max-pages` de plus : le sitemap d'Odoo ne liste que la langue par
défaut. Puis chaque paquet d'assets que ces pages citent
(`/web/assets/…`, et `/web/content/…assets_…` des versions anciennes), et
dès Odoo 17 (version lue par `/web/webclient/version_info`) les paquets du
client web `web.assets_web.min.js` et `.min.css` par
`/web/assets/pxwrmup/<fichier>`, un identifiant qu'aucun paquet
enregistré ne porte (`any` servirait un paquet périmé par une mise à jour
de module) : la route publique construit le paquet courant et y redirige ; jusqu'à Odoo 16, ces routes ne servent qu'un paquet déjà
construit, ce que fait une session web, et le bilan le dit. Chaque page
ou paquet est demandé une fois seul par la première voie — ce premier
rendu compile les gabarits ou construit le paquet —, puis une fois par
chacune des autres voies, à la fois. Une réponse 5xx est redemandée,
jusqu'à 4 requêtes à 1 s d'intervalle, la dernière faisant foi (un worker
qui bâtit son cache de gabarits peut rater son premier rendu) ; jamais un
4xx ni une absence de réponse. Ce qui échoue encore à la première requête
n'est pas répété par les autres voies. `--verbose` écrit une ligne par
requête (code, durée, chemin) et le bilan nomme la requête la plus lente,
les variantes de langue, les paquets du client web et les nouveaux essais.
`--connect-to HOTE[:PORT]`, avec `--url` seulement, ouvre les connexions
à cette adresse, Host, SNI et certificat gardant le nom de l'URL, comme
dans `health_check.py`. Avec `--login` et
`--api-key-file` : `common.login` par `/jsonrpc` avec la clé d'API (Odoo
n'accepte une clé que hors d'une connexion interactive), puis
`execute_kw` d'une liste fermée de méthodes de lecture, chacune une fois
par voie, à la fois : `res.users.context_get`, `ir.ui.menu.load_menus` et, pour chaque modèle de
`--models` (`res.partner`), `get_views` (16+) ou `load_views` (15 et avant).
Le fichier de la clé est lu sans suivre de lien ; un fichier lisible par
d'autres comptes reçoit un avertissement. La clé ne part qu'en https, ou
en http vers la boucle locale (`--local`, l'adresse du mode par défaut) :
`--login` avec une URL `http://` sur un autre hôte est refusé (code 2). La
cible est `--url`, `--local` (unité détectée) ou l'adresse du mode par
défaut. Un `<loc>` du sitemap qui n'est ni une URL absolue ni un chemin
commençant par `/` est ignoré : seul son chemin part, vers la cible.

**Profil** (`--deep` seulement). Le groupe `warmup` d'un profil de
production (`private/production/<unité>.json`, ou `--profile FICHIER`)
donne les valeurs par défaut de `--timeout`, `--max-pages`, `--repeat`,
`--login`, `--api-key-file` (chemin absolu ; une référence KeePass
`{"kdbx": …}` n'est jamais lue par l'outil), `--models` (virgules, comme
sur la ligne de commande), `--strict`, `--page` (une liste) et
`--verbose` ; la base vient de `instance.db`. `--workers` (lu dans
l'unité) et `--connect-to` (il va avec `--url`, demandée à chaque fois)
n'en viennent jamais.
Le profil de l'unité n'est lu qu'avec `--local` : celle que nomme
`--service`, ou l'unité détectée, devinée une seule fois pour le profil
et pour la cible. Avec un `--profile` explicite et `--local`, l'unité est
le `service` du profil ; `--url` et l'adresse du mode par défaut ne lisent
aucun profil d'unité. `--login` et `--api-key-file` vont ensemble : l'un
sans l'autre est écarté, comme `--login` quand la clé d'API est une
référence KeePass. La cible (`--url`, `--local`), `--service` et les options
du mode par défaut (`-c`, `--log`, `--quiet`, arguments d'Odoo) ne
viennent jamais d'un profil. La ligne de commande gagne toujours,
`--profile-unset repeat` retire une valeur, `--no-profile` ignore le
fichier. Une ligne `🔧 profile: <chemin> (<n>)` vient d'abord, puis
chaque valeur retenue, marquée « (profil) », et un `[ATTN]` par valeur
écartée. **Le mode par défaut (celui de `run.sh`) ne lit jamais de
profil** : il reste muet et rend toujours 0, même à côté d'un profil
invalide.

Une requête échoue sur une absence de réponse ou un code ≥ 500, et sur une
erreur JSON-RPC ; un 4xx est compté à part (« non public »). Aucune
requête, la sonde du mode par défaut comprise, ne passe par le proxy de
l'environnement (`http_proxy`).

| Code | Sens |
|------|------|
| 0 | fait, échecs compris |
| 1 | avec `--strict`, au moins un échec |
| 2 | option invalide, fichier de clé illisible, pas de base avec `--login`, profil invalide |
| 130 | interrompu |

### Odoo 12 à 18 (santé, préchauffage)

| Point | Variation |
|-------|-----------|
| `/web/health` | 18 : présent, `db_server_status=1` vérifie PostgreSQL ; 16 et 17 : présent (non vérifié) ; 12 à 15 : absent, SKIP |
| Chemin du bus derrière le proxy | `/websocket` dès 16 (vérifié en 18) ; `/longpolling/poll` jusqu'à 15 ; une version inconnue essaie les deux |
| URL du client web | `/odoo` en 18, `/web` y redirige ; `/web` jusqu'à 17 |
| Chargement des vues par RPC | `get_views` dès 16, `load_views` jusqu'à 15 ; type de vue liste `list` en 18, `tree` avant |
| Clé d'API avec `common.login` | 14+ (hors connexion interactive seulement) ; aucune en 12 et 13 |
| `/robots.txt` | sans website, 18 : `Disallow: /` et des lignes `Allow:`, 404 jusqu'à 17 (non vérifié) ; avec website : une ligne `Sitemap:`, et `Disallow: /` quand l'URL n'est pas le domaine du site (vérifié en 18) |
| Gestionnaire de bases avec `list_db = False` | 18 : 200 avec la page « disabled » (le corps est lu, pas seulement le statut) ; non vérifié de 12 à 17, un 403 est traité aussi |
| En-têtes de cadre de `/web/login` | 18 : `X-Frame-Options: SAMEORIGIN` et `frame-ancestors 'self'` de CSP (vérifié en 18) ; les versions antérieures envoient `X-Frame-Options` (non vérifié) |
| Lien `auth_oauth` sur `/web/login` | `redirect_uri` bâti sur l'URL racine de la requête reçue, `proxy_mode` décidant si les `X-Forwarded-*` comptent (vérifié en 18) |
| Gabarits nginx d'ERPLibre | pas de HSTS de 12 à 15 ; HSTS dans `location /` dès 16 ; aucun ne bloque `/web/database` |
| Options typées d'`odoo.conf` (`odoo_conf_check.py`) | communes de 12 à 18 : `http_port`, `db_port`, `smtp_port`, `workers`, `max_cron_threads`, `limit_memory_soft`/`hard`, `limit_time_*`, `limit_request`, `db_maxconn` ; `longpolling_port` de 12 à 16, ignoré dès 17 ; `gevent_port` dès 16 ; `osv_memory_age_limit` jusqu'à 17 ; `transient_age_limit` dès 14 ; les limites de mémoire `gevent`, `db_replica_port`, `db_maxconn_gevent` et `limit_time_worker_cron` en 18 |
| Dossiers statiques (`erplibre_preload_statics`, `--preload`, requête de contrôle du préchauffage) | 16 à 18 : `Application.statics` est bâti paresseusement par chaque worker, le module le bâtit dans le processus maître (vérifié en 18) ; 12 à 15 : pas de liste paresseuse, le module ne fait rien et `--preload` refuse |
