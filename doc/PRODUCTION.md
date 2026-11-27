
# ERPLibre production guide

## Requirement

- 5Go of disk space

## Production installation procedure

### 1. Clone the project:

```bash
git clone https://github.com/ERPLibre/ERPLibre.git
cd ERPLibre
```

### 2. Modify the parameters

Modify the file env_var.sh for production installation. Enable nginx if you need a proxy with `EL_INSTALL_NGINX` at
True. Redirect your DNS to the proxy's ip and add your A and AAAA into `EL_WEBSITE_NAME` with space between.

### 3. Execute the scripts:

#### With proxy nginx production, install certbot before for SSL

```bash
# Snap installation
# https://snapcraft.io/docs/installing-snap-on-debian
sudo apt install -y snapd
sudo snap install core
sudo snap refresh core

# https://certbot.eff.org/lets-encrypt/debianbuster-nginx
# Certbot
sudo snap install --classic certbot
sudo ln -s /snap/bin/certbot /usr/bin/certbot
```

#### Ubuntu server (24.04, 25.10, 26.04)

```bash
./script/install/install_dev.sh
./script/install/install_production.sh
```

A service is running by SystemD, you can access it with the DNS name found in `env_var.sh`

### 4. SSL:

Generate a ssl certificate

```bash
sudo certbot --nginx
```

## Watch log

```bash
sudo systemctl -feu [EL_USER]
```

## Run by address ip

Comment the following line in `/[EL_USER]/erplibre/config.conf`

```
xmlrpc_interface = 0.0.0.0
proxy_mode = True
```

Add your address ip server_name in nginx config `/etc/nginx/sites-available/[EL_WEBSITE_NAME]`

Restart daemon:

```bash
sudo systemctl restart nginx
sudo systemctl restart [EL_USER]
```

## Production execution

```bash
cd /[EL_USER]/erplibre
./run.sh -d [DATABASE] --no-database-list
```

## Move prod database to dev

When moving prod database to your dev environment, you want to remove email servers and install user test to test the
database. WARNING, this is not safe for production, you will expose all data.

1. Copy your database image to directory image_db, exemple the image name is `my_db.zip`
1. Run

```bash
./script/database/db_restore.py --clean_cache --database test_my_db --image my_db
./script/addons/update_prod_to_dev.sh test_my_db
```

## Update production

Update all features.

```bash
./run.sh --limit-time-real 99999 --no-http --stop-after-init -u all -d DATABASE
```

### Update modules of an instance run by systemd

`script/odoo/update_module.py` stops the unit, backs the database up,
updates the modules, restarts the unit and checks its log. The unit is only
read, never modified, and a unit that was running is restarted whatever
happens. Always simulate first:

```bash
./script/odoo/update_module.py --module 'my_module_*' --db DATABASE --dry-run
sudo ./script/odoo/update_module.py --module 'my_module_*' --db DATABASE
```

Before anything is stopped, the tool reads the Odoo configuration file the
way Odoo will read it at the restart: a key given twice, a comment after a
number (`workers = 4 # four`) or a memory limit written in MB instead of
bytes refuses the update (code 2), since the stopped unit would not come
back. See "Validate odoo.conf" below.

After a verified restart, the tool checks the health of the local instance
(see below; findings are warnings, never a failure of the update), and
`--warmup-deep` first warms up the public pages and their asset bundles.

With `--warmup-login` and `--warmup-key-file`, or the `login` and
`api_key_file` of the profile group `warmup`, the deep warm-up also loads
the read-only views; the key is read before anything is stopped, and the
production menu hands a KeePass key over as a 0600 file. The menu proposes
the deep warm-up by default. `--i18n-overwrite` lets the translations of
the modules' `.po` files replace those of the database, edited ones
included; the menu asks for it, No by default. After a success, the report
compares the versions of the installed modules before and after the
update.

`--restart-only` restarts the unit with the same guards, without `-u` or
backup, for example after a change to `odoo.conf`. `--update-list` updates
the apps list through an `odoo shell` built from the unit's `ExecStart`
(its `--addons-path` included), Odoo left running, and lists the modules
not installed whose code is missing; `--remove-missing` then removes them
from the list, after a backup and a confirmation on the terminal (or
`--yes`).

`--restart-postgresql` also restarts the PostgreSQL server while Odoo is
stopped, then waits until it accepts connections. Every database of the
server loses its sessions: they are listed before anything is stopped and
confirmed on the terminal (or `--yes`); without either, another database
with sessions refuses (code 2). `--zip ARCHIVE` brings the code of the
modules for a server without git: the archive is checked before the stop
(no path leaving the addons directory, no symbolic link), and each module
folder replaces the one of the addons directory after a tar copy of it.
`--rollback git` notes the commits of the repositories of the
`addons_path` instead. With either, a failure of `-u` or of the restart
puts the code back and restores the database from the backup taken
before; the database left by the update is kept aside. `--no-backup` is
refused with them.

Before stopping a running unit, for an update as for `--restart-only`,
the tool waits for a quiet site, judged from PostgreSQL only: no session
of the database running a query or holding a transaction open, and no
transaction of the instance's role ended in the last 15 seconds. It reads
`pg_stat_activity` every 10 seconds, `--wait-quiet` seconds at most (600
by default, 0 reads once, field `wait_quiet` of the profile); a site still
busy then refuses the update (code 2), the unit never stopped, unless
`--force`. An activity that cannot be read counts as busy, and so does a
session of another role whose state the instance's role cannot read.
`--check-activity` reads it once and exits, read-only, without root when
run under the unit's account: 0 quiet, 3 busy or unreadable. It is
`TODO › Execute › Production › Update › Check site activity`.

A requested module that the database has not installed is listed as a
warning, since `-u` ignores it; the update is refused before the stop when
none is installed. After the stop, an Odoo without `-d` whose configuration
serves this database, or a PostgreSQL session still connected to it,
refuses the update unless `--force`. The journal is read a second time
after the warm-up and the health check. The report ends with the duration
of each phase and how long the site stayed down. Old update logs of the
database are removed after each real run (`--log-keep-days`, 180 days by
default, the 10 most recent kept), a value also editable in `TODO ›
Execute › Production › Settings`.

The same is reachable from `make todo`: `TODO › Execute › Production ›
Update`. Options, detection order and exit codes:
[script/odoo/README.md](../script/odoo/README.md).

### Verified backups

`script/database/odoo_backup.py` backs a database up in Odoo's own zip
format, verifies the file, keeps a daily, weekly and monthly retention,
reports the age of the last success, test-restores into a temporary
database and restores into a new database only. `update_module.py` uses it
for its backup before an update, under the same database lock.

```bash
./script/database/odoo_backup.py --db DATABASE --dry-run
sudo ./script/database/odoo_backup.py --db DATABASE
./script/database/odoo_backup.py --status
sudo ./script/database/odoo_backup.py --test-restore --db DATABASE
```

The scheduled backup is a systemd service and timer written by
`script/systemd/install_backup_timer.py`. The service runs the backup as
the account of the Odoo unit, never as root, with every option in its
`ExecStart`; the timer runs daily at 03:00 by default (`--on-calendar`),
with `RandomizedDelaySec` and `Persistent=true`. A tmpfiles.d entry
creates the shared lock file `/run/lock/erplibre-db-DATABASE.lock` at
boot, so the account can take the lock where `/run/lock` belongs to root.
Before writing anything, the script checks as that account that it can
run the interpreter and read the tool and the Odoo configuration. It
refuses to replace a file it did not write, and `--uninstall` keeps the
backups:

```bash
sudo ./script/systemd/install_backup_timer.py --db DATABASE --dry-run
sudo ./script/systemd/install_backup_timer.py --db DATABASE --copy-to backup@backup.example.org:/srv/backups
sudo ./script/systemd/install_backup_timer.py --db DATABASE --copy-to backup@backup.example.org:/srv/backups --copy-prune
sudo ./script/database/odoo_backup.py --test-restore --db DATABASE --file /var/backups/odoo/DATABASE/DATABASE_2031-03-09_030000.tar.xz
systemctl list-timers 'erplibre-backup-*'
sudo ./script/systemd/install_backup_timer.py --db DATABASE --uninstall
```

`--copy-to` adds an off-site copy, after the retention: rsync over ssh
with the account's key, which also sends again a copy missed or cut short
before, and never leaves a partial file under a final name. Without
`--copy-prune` the remote side has no retention and grows; with it, the
same retention applies to the backups listed at the destination, never to
one still present locally, at most `--copy-prune-max` per run, and nothing
else: a rebuilt server or a new destination does not empty the remote
history. Monitor `--status`: it exits with code 1 when the last success is
older than `--max-age` (or the profile's `max_age`) when given, else the
threshold derived from the schedule while the timer is installed, else
26 h, or when the last test restore failed; it warns about a missing or
stopped timer, a backup service without `--copy-to`, active `auto_backup`
crons that have a backup configuration, and a test restore older than 7
days. Archives of the older backup tool (`.zip` or `.tar.xz`, named
`DATABASE_YYYY-MM-DD_HHMMSS`) are not pruned nor seen by `--status`: test
or restore them with `--file`, then delete them by hand. All of it is also
in `make todo`: `TODO › Execute › Production › Backups` and `› systemd
timers`, which asks for the off-site copy and the calendar. Details,
retention rules and exit codes:
[script/database/README.md](../script/database/README.md).

### Orphan tables

`script/database/orphan_tables.py` lists the tables no installed model
owns, which every backup copies, then exports one and drops it:
simulation first, the table name typed on the terminal (`--yes` skips
it), the lock of the database, and never a table of the `base` namespace
or one that a non-orphan table references. The export is verified before
the `DROP`, and the drop fails if a row was written since the export. In
`make todo`: `TODO › Execute › Production › Backups › Database
maintenance`. Details and exit codes:
[script/database/README.md](../script/database/README.md).

### Per-instance settings (profile)

Every production tool reads the lasting settings of an instance from one
JSON profile, `private/production/<unit>.json` of the tool's checkout
(`--profile FILE` names another one). It holds, per tool, the values its
command line would receive: `instance` (the database, shared),
`update_module`, `backup`, `backup_timer`, `log_check`, `mail_retry`,
`health_check` and `warmup`. The performance audit has a profile per
host, `private/production/host/local.json` or `host/pve-<target>.json`.
The directory is not versioned (`private/.gitignore`), and the file holds
no secret: a secret is a KeePass reference or an absolute path.

- The command line always wins: `--profile-unset NAME` drops one value,
  `--no-profile` ignores the file, `--profile-required` refuses to run
  without it. `--no-profile` makes the abbreviation `--no` ambiguous:
  spell options in full.
- Paths are absolute; the retention keeps at least one daily backup and
  two in all, `--max-age` stays at most 168 h; a journal pattern that
  matches any error line is refused.
- Under root, a profile that is a symbolic link, writable by its group or
  by all, or owned by another account, is refused (code 2).
- A value in conflict with the command line (`--namespace` with `--file`)
  is set aside with an ATTN, never an error.

`TODO › Execute › Production › Settings` edits it, as a Textual form or
line by line (`Production settings interface` in `TODO › Configuration`),
shows each value with its default and origin, checks it with this
checkout's tools before saving, previews how many backups a retention
change would delete, and offers to reinstall a timer whose unit uses the
profile when a value fixed at installation changes. A refused save returns
to the editor with every change kept; removing a secret deletes its
KeePass entry only when asked, once the profile is written.

Each command of the menu carries `--service` when the tool targets a unit
and `--profile <absolute path>`: the tool applies the profile itself, and
the simulation lists the values that come from it. Before a gesture that
writes, the question names the instance, the database and the profile
values that decide what is deleted, copied or ignored; the real run
carries `--profile-sha256`, refused when the profile changed since the
simulation.

```text
TODO › Execute › Production
🏭 Instance: <unit> · profile: private/production/<unit>.json (n value(s))
[1] Choose the instance
── Operate ──
[2] Update              update, simulate only, restart (with PostgreSQL),
                        apps list, modules without code, zip archive,
                        git rollback, site activity
[3] Backups             now, status, test restore, restore into a new database,
                        test restore of a file (.zip or older .tar.xz);
                        database maintenance: orphan tables, export then drop
[4] Journal and mail    Odoo errors (since the last check, last hours, per hour),
                        failed outgoing mail (list, retry), errors only,
                        mail diagnosis with the database, mail overview
[5] Health and warm-up  this instance, public URLs, deep warm-up,
                        odoo.conf (validate, preload, trim), deep warm-up
                        of a public URL, this instance with its asset
                        bundles
[6] Host audit          audit of this machine, its settings, JSON report,
                        modes, reversible tunings with an undo script
── Configure ──
[7] systemd timers      status and credentials, backup: install or update,
                        remove; warm-up after each start: install or
                        update, remove; scheduled health check: install
                        or update, remove
[8] Settings            edit, show, check, KeePass secrets, delete,
                        host audit settings
```

### Secrets and timers

A scheduled unit receives its secrets as systemd credentials, never on a
command line nor in the environment. The deployer (`--credential
NAME=PATH` of `install_backup_timer.py`) reads the file as root and
stores it according to the systemd version, checked before anything is
written. From the menu, todo checks this version itself, without sudo,
before asking for a secret:

- 250 and later, with `systemd-creds`: encrypted by `systemd-creds encrypt
  --with-key=host` (the secret on its standard input) into
  `/etc/credstore.encrypted/<unit>.<NAME>`, unit line
  `LoadCredentialEncrypted=`. A host key rather than the TPM, so that the
  file survives the migration or the restore of a VM; it is only readable
  with the host's `/var/lib/systemd/credential.secret`, so restoring
  `/etc` alone leaves the unit unable to start;
- 247 to 249, or without `systemd-creds`: in clear at rest, 0600 root in
  `/etc/credstore/<unit>.<NAME>`, unit line `LoadCredential=`, with a
  warning. Only a missing `systemd-creds` (code 127) leads here: any other
  failure of `systemd-creds --version` on 250+ is refused (code 2);
- before 247: refused (code 2).

The tool reads `$CREDENTIALS_DIRECTORY/<NAME>` first: inside the unit, the
credential wins over the file option and over the profile, the one
exception to "the command line wins". `warmup_http.py --deep` takes its
API key from the `warmup.api_key` credential this way, says where the key
comes from, and then also keeps the profile's `login`, even when the
profile only holds a KeePass reference.

A secret of the profile lives in KeePass, under
`ERPLibre/Production/<unit>/<name>`: `TODO › Execute › Production ›
Settings › Secrets in KeePass` asks for it with a hidden prompt, never in
the Textual form. For a run from the menu, todo writes it to a 0600 file
of a tmpfs (`$XDG_RUNTIME_DIR`, else `/dev/shm`; without either, the
secret is left out) and passes only its path. The file is removed when the
gesture ends, Ctrl-C and the retry under sudo included, and the leftovers
of a todo that no longer runs are purged when the Production menu opens. Without a KeePass file, todo asks
whether to continue without the authenticated warm-up, and the tool sets
the `login` aside.

The scheduled backup reads the instance profile at each run ("profile
mode": `--profile <path> --profile-required` in `ExecStart`) when its
account can read it and its checkout's tool supports it; otherwise every
value is written in `ExecStart` ("frozen mode") and a warning says that an
edit of the profile needs a reinstall. The database, the backup and state
directories, `--copy-to`, the calendar and the random delay are fixed at
installation either way: reinstall after changing them. Details:
[script/database/README.md](../script/database/README.md).

### Odoo journal

`script/odoo/log_check.py` reads the journal of the instance and says what
needs a look: Python tracebacks grouped by their final exception, other
`ERROR`/`CRITICAL` records, refused SQL queries, and mail sending failures
classified as transient or PERMANENT with the Odoo setting to check. It
reads the unit's `logfile` when its configuration sets one, otherwise
`journalctl` for the unit; `--file` reads any Odoo log file. Known harmless
messages are counted apart, and `--ignore REGEX` adds local ones. A
summary opens the report; each traceback carries a hint for its class of
exception, and a group that ended before the last restart of the unit
says so. Requests that a client sends straight to an Odoo port, bypassing
the reverse proxy (TLS to the plain HTTP port, scanners), are grouped by
source address: the HTTP and gevent ports must be reachable from the proxy
only. ACL refusals logged at `INFO` are counted apart, never to review.
`--with-db` adds, read-only and as the unit's account, the mails by state
and the outgoing mail servers, without personal data unless `--details`.

```bash
./script/odoo/log_check.py --since-last
./script/odoo/log_check.py --last 6
./script/odoo/log_check.py --by-hour --days 7
./script/odoo/log_check.py --since-last --json
./script/odoo/log_check.py --last 24 --errors-only
sudo ./script/odoo/log_check.py --last 24 --with-db
```

`--since-last` remembers where it stopped (journal cursor, or file inode
and offset) in `/var/lib/erplibre-logcheck/<unit>.json` (`--state-dir`),
only after a complete read; the first run covers the last 24 h. Without a
window option it reads the last 24 h. If the state folder is not writable
the report is still printed and says that the position was not saved; run
it with sudo, or point `--state-dir` to a folder the account can write. An
account in the `systemd-journal` (or `adm`) group reads the journal without
sudo; otherwise the tool exits with code 2 instead of reporting nothing.
Exit codes: 0 nothing to review, 1 something to review, 2 could not read.
It writes nothing but its state file. Details:
[script/odoo/README.md](../script/odoo/README.md).

### Failed outgoing mail

`script/odoo/mail_retry.py` lists the mails Odoo could not send in the last
`--days` (30), read-only, as the unit's account: date, subject, recipients
masked unless `--details`, and the cause, transient or PERMANENT. A
PERMANENT cause (authentication, sender, relay, TLS, invalid address) fails
again on resend until the named setting is fixed. Resending puts the chosen
mails back in the queue through the unit's Odoo shell and the ORM
(`action_retry`, or `state = outgoing` where that method does not exist);
the scheduled action "Mail: Email Queue Manager" sends them at its next
run, every hour by default in Odoo 18. `--send-now` sends them right away
in the same shell; `--interval S` sends them one by one, each in its own
SMTP session, S seconds apart, for a server that limits messages per
connection. Both report each mail: sent, deleted by Odoo after handling,
failed again or still queued. Each resend is traced by `logger -t
erplibre-mail-retry` (ids and outcome, never an address), else in
`/var/lib/erplibre-mail-retry/`. The list also shows the outgoing mail
servers, flags an address that is invalid or probably misspelled with a
masked correction and its linked document, `--sent N` adds the latest sent
mails and `--all-databases` counts failed and queued mails in every
database of the server, read-only.

```bash
./script/odoo/mail_retry.py --dry-run
sudo ./script/odoo/mail_retry.py
sudo ./script/odoo/mail_retry.py --resend oldest 10 --yes
sudo ./script/odoo/mail_retry.py --resend all --yes --interval 30
./script/odoo/mail_retry.py --list --all-databases --sent 20
```

On a terminal, without `--resend`, a menu asks which ones to resend (all,
the oldest batch, chosen ids, one by one, none — the default); it is only
offered when the unit's Odoo shell can be run. Without a terminal,
`--resend all | oldest N | ids LIST` needs `--yes`. Exit codes: 0 nothing
failed or every chosen mail requeued, 1 failures left or part of the
selection skipped, 2 refused or impossible. Both tools are in `make todo`:
`TODO › Execute › Production › Journal and mail`. Details and the Odoo 12
to 18 matrix:
[script/odoo/README.md](../script/odoo/README.md).

### Health check and cache warm-up

`script/odoo/health_check.py` checks, read-only, that an instance answers
and exposes nothing it should not. `--url https://host` probes through the
reverse proxy, as a browser would; `--local` probes the instance of the
detected systemd unit where Odoo listens. Each check says OK, ATTN, FAIL or
SKIP with a one-line hint: login page, `/web/health` (SKIP where the route
does not exist), TLS certificate (ATTN under 21 days, FAIL under 7),
HTTP to HTTPS redirect, HSTS, database manager and selector, bus path
behind the proxy (`/websocket` from Odoo 16, `/longpolling/poll` before),
robots.txt, the framing headers of the login page (ATTN when the proxy
strips both X-Frame-Options and CSP `frame-ancestors`), the
`redirect_uri` of each OAuth link of the login page (FAIL when its scheme,
host or port is not the URL's: `proxy_mode` or `X-Forwarded-*` missing),
and with `--mail-domain` the SPF, DMARC (and `--dkim-selector` DKIM) and
MX records, read by `dig` or `host` (ATTN without MX or with a null MX).
With `--local`, `mail_session_limit` reads the failed mails of the last
`--mail-days` (7, 0 disables) read-only as the unit's account and fails
when the SMTP server's per-session limit refused some, with the largest
recipient group and `mail.session.batch.size`; never an address.
`certbot_renewal` checks that `certbot.timer`, `snap.certbot.renew.timer`
or `/etc/cron.d/certbot` renews the certificates (ATTN when certbot is
installed without any; the Debian package's cron does not run under
systemd). Without root, an unreadable configuration no longer stops
`--local` when the unit's ExecStart names the port: port and database come
from it and the checks that read the file give a SKIP naming it; the TODO
menu passes `--strict-config` instead, and offers sudo. `--assets` fetches each
asset bundle the login page cites and fails on one that does not answer
200 (a blank page after an update). No credential, no cookie, no
third-party service.

```bash
./script/odoo/health_check.py --url https://odoo.example.org --mail-domain example.org
./script/odoo/health_check.py --local --json
./script/odoo/warmup_http.py --deep --local
./script/odoo/warmup_http.py --deep --url https://odoo.example.org --connect-to 127.0.0.1 --workers 4
./script/systemd/install_warmup_unit.py
sudo ./script/systemd/install_warmup_unit.py --apply --credential warmup.api_key=/root/warmup.key
./script/systemd/install_health_timer.py --on-failure notify-admin@%n
sudo ./script/systemd/install_health_timer.py --host --apply
systemctl --failed 'erplibre-*'
```

A default deployment exposes the database manager: Odoo keeps
`list_db = True` when the configuration does not set it, and the nginx
templates do not block `/web/database`. The check rightly reports FAIL on
`--url`; set `list_db = False` in the Odoo configuration, or deny
`/web/database` in nginx. Exit codes: 0 no FAIL (ATTN are listed), 1 at
least one FAIL, 2 could not check (usage, detection, configuration not
found, or unreadable and not worked around).

`script/odoo/warmup_http.py --deep` first waits for an answer from each
prefork worker (502, 503 and 504 from a reverse proxy mean "not ready
yet"), each probe also asking a static file on the Odoo port. It then
fetches `/web/login`, `/`, the `--page PATH` given, up to `--max-pages`
(20) pages of `/sitemap.xml` and the language variants they announce
(`hreflang`), the asset bundles they reference and, from Odoo 17, the web
client bundles. Each item is built once alone, then by the other lanes at
the same time: the lanes default to half the workers read from the unit
(at least 2, at most the workers, one when threaded or unknown behind
`--url`; `--workers` or `--repeat` set them). A 5xx answer is asked again
up to 4 times, never a 4xx. With `--login` and `--api-key-file` (an Odoo
API key read from a file, never on the command line), it also loads menus
and views through read-only RPC calls. `--verbose` prints one line per
request and the summary names the slowest one. It exits 0, or 1 with
`--strict` when a request failed. `update_module.py --warmup-deep` uses the
same lanes. With `--url`, both tools accept `--connect-to HOST[:PORT]`:
the connections go to that address (the local proxy, when the server
cannot reach its own public name) while the Host header, TLS SNI and
certificate keep the name of the URL. All of it is in `make todo`: `TODO ›
Execute › Production › Health and warm-up`. Details and the Odoo 12 to 18
matrix: [script/odoo/README.md](../script/odoo/README.md).

`script/systemd/install_warmup_unit.py` installs a deep warm-up run after
each start of the Odoo unit: a separate oneshot unit,
`erplibre-warmup-<unit>.service`, wanted by the Odoo unit, ordered after
it, never starting it, run as its account after `--delay` seconds (120).
It never runs as root: an Odoo unit without `User=` runs as root, so it
needs `--user` with an unprivileged account. It simulates by default; `--apply` writes (root, confirmation, `--yes`
skips it) and `--remove` takes it away. The API key reaches it only as the
systemd credential `warmup.api_key` (`--credential` or the absolute path
of the profile), never in the unit text. It is in `TODO › Execute ›
Production › systemd timers`.

`script/systemd/install_health_timer.py` schedules the health check: a
service and a timer, `erplibre-health-<unit>.service` and `.timer`, run
`health_check.py --local` as the account of the Odoo unit (never root),
`hourly` by default (`--on-calendar`, `--randomized-delay`), without
catching up a run missed while the machine was off. On a Proxmox VE host,
`--host` schedules `host_perf_audit.py --health` as root instead
(`erplibre-host-health.*`, run by `/usr/bin/python3 -I`); it is refused
when the audit file or one of its folders can be changed by an account
other than root, and its code 1 ("something to watch") is not a failure.
The report goes to the journal (`journalctl -u <service>`). A failed check
(a FAIL, a host problem, a check that could not run, or 30 minutes
exceeded) leaves the service `failed`, listed by `systemctl --failed`
until the next success; `--on-failure UNIT` adds `OnFailure=UNIT`, a
service systemd starts at each failure, for instance one that mails the
administrator (`%n` in its name becomes the failed unit); any other unit
type, such as `poweroff.target`, is refused. The health
settings come from the `health_check` group of the profile, read again at
each run when the unit's account can read it; the calendar, the random
delay and `--on-failure` are fixed at installation. Neither tool reads a
secret, and a URL carrying credentials is refused, so the unit text holds
none. Like the warm-up deployer it simulates by default; `--apply` writes
(root, confirmation, `--yes` skips it) and `--remove` takes both units
away. It is in `TODO › Execute › Production › systemd timers`, which asks
for the target on a Proxmox VE host.

**Validate odoo.conf.** Odoo has no command that only checks its
configuration file, and configparser keeps a comment written after a value
inside the value: only a line that starts with `#` or `;` is a comment.
`script/odoo/odoo_conf_check.py` reads the file the unit uses (or
`--file PATH`) the way Odoo will read it at its next start, without
starting anything: repeated keys and sections, lines outside a section,
values of typed and choice options refused by optparse, comments after a
connection value, memory limits in bytes, soft
limit above the hard one, `gevent` limits, old option names, with the
types of the Odoo version of the checkout. It adds workers and memory
advice from the processors and memory of the machine. Exit codes: 0 no
error, 1 Odoo would refuse the file, 2 could not check. `health_check.py
--local` reports the same as `odoo_conf`, and it is in `make todo`: `TODO ›
Execute › Production › Health and warm-up › Validate odoo.conf`.

**Static folders and addons_path.** From Odoo 16, each worker reads the
manifest of every module of every `addons_path` directory the first time
it serves a static file, in the order of ten seconds with a full ERPLibre
`addons_path`, paid by a visitor or by the first PDF report of the worker.
The server-wide module `erplibre_preload_statics` (in
`ERPLibre_erplibre_addons`) builds that list once in the main Odoo
process, before the workers start; every worker, recycled ones included,
inherits it. It is never installed in a database: it goes in
`server_wide_modules`, `base,web` kept. It does nothing before Odoo 16
nor in the gevent process, and a failure is only logged.
`health_check.py --local` reports `addons_path`: the directories that hold
no installed module (read-only, in the databases of the instance), never
the ones of `base`, `web` or a server-wide module. `odoo_conf_check.py
--preload` adds the module to `server_wide_modules`, `--trim` removes
those directories from `addons_path`; both write `odoo.conf` only after a
copy `odoo.conf.bak-YYYYMMDD-HHMMSS`, list the changes first and ask on
the terminal (`--yes` skips the question, `--dry-run` writes nothing,
without a terminal nothing is written). `--trim` refuses when the
installed modules cannot be read or one of them is in no directory; both
refuse when the unit passes `--load` or `--addons-path`, which win over
the file. Odoo reads the change at its next start (`update_module.py
--restart-only`). `warmup_http.py` detects the module and then asks a
single static file, as a control. `update_module.py` refuses (code 2,
nothing stopped) a server-wide module given to `-m` that the database has
not installed: `-u` does nothing for it. Both writes are in `TODO ›
Execute › Production › Health and warm-up`.

### Host performance audit

`script/proxmox/host_perf_audit.py` measures, read-only, what limits the
performance of the host — processor, memory, disks, network, ZFS and, on
Proxmox VE, each guest — over a chosen duration, and prints a verdict per
resource, the answer to "are SSD disks justified?" and the settings to
consider as commands. Without `--apply` none is run; `--apply` (root)
applies only the reversible ones — `vm.swappiness`, the ARC maximum and
the I/O scheduler as running values, ZFS `compression`, `atime`, `sync`
and `recordsize` — after listing each with its current value and asking
once, and writes an undo script before the first change; never on the
disk of a running guest. It is in `make todo`:
`TODO › Execute › Production › Host audit` for this host, and the Proxmox
VE menu for the remembered hypervisor. The target is chosen first, then
its host profile (`private/production/host/local.json` or
`host/pve-<target>.json`) gives the default duration and the other
settings; a remote host does not have the file, so its values are sent as
validated options. `TODO › Execute › System › Performance audit of this
machine` runs the same audit of this host, with the same profile; next to
it, `TODO › Execute › System › System diagnostic` describes the machine at
one instant, pending security updates (apt simulation, without root) and
a required reboot included, and `TODO › Execute › System › Swap memory` applies the swap
and `vm.swappiness` settings with their boot file, which the audit only
prints. Details:
[script/proxmox/README.md](../script/proxmox/README.md).

# Postgresql

To show config files:
> psql -U postgres -c 'SHOW config_file'

Edit this file to accept interface from all networks:
> /var/lib/postgres/data/postgresql.conf

# Delete an instance in production

CAUTION, this will delete user's home, it's irrevocable.

```bash
./script/database/delete_production.sh
```

# Update ip when public ip change with CloudFlare and crontab

First you need a valid python3 interpreter running with cloudflare module installed: (make sure your pip3 pointing the right python3)

```bash
pip3 install cloudflare==2.20.0
```

Then you need to create the cfg files with credentials for your cloudflare account.

```bash
mkdir ~/.cloudflare
```

Edit ~/.cloudflare/cloudflare.cfg

```
[PROFILE_NAME]
email=EMAIL
token=TOKEN (Use the global API key so that it works)
```

Add your cron and specify the python3 you want to use with it.
- USER is the local user with permissions to execute the script
- PATH is path to inside of ERPLibre/deployment/ folder
- PROFILE_NAME must match the PROFILE_NAME in cloudflare.cfg
- CLOUDFLARE_ZONE_NAME is the name of the website zone on cloudflare
- DNS_NAME is the name of one DNS A record name available on that zone

Notes:
- Only one crontab is required because the script will automatically research all available zones with outdated ip and update them on all A records.
- For each crontab run, if public IP did not change compared to what is on cloudflare, the script will not do unnecessary changes and let everything as is.

```bash
vim /etc/crontab
# Add
*/5 * * * * USER cd PATH && python3 script/deployment/update_dns_cloudflare.py --profile PROFILE_NAME --zone_name CLOUDFLARE_ZONE_NAME --dns_name DNS_NAME --auto_sync
```

Check log with

```bash
sudo journalctl -feu cron
```

If you want to log what is happening and when the script is run, like logging when ip changes, you can add a logging part to your cron

```bash
vim /etc/crontab
# Add
*/5 * * * * USER cd PATH && python3 script/deployment/update_dns_cloudflare.py --profile PROFILE_NAME --zone_name CLOUDFLARE_ZONE_NAME --dns_name DNS_NAME --auto_sync > /home/USER/logs/update_dns_ZONE_NAME.log 2>&1

```

You can then read all logs with this command (Need to have ts installed: sudo apt install moreutils)

```bash
tail -f /home/USER/logs/update_dns_ZONE_NAME.log | ts
```

# Docker

## Update

When update a docker, you need to update the list of module.

Run script to update configuration :

```bash
./script/docker/docker_gen_config.sh
```

Edit the docker-compose.yml and update the command line (change DATABASE) to :

```yaml
    command: odoo --workers 2 -u erplibre_info -d DATABASE
```

Note, the goal is to call `env['ir.module.module'].update_list()`.

Restart the docker :

```bash
docker compose down
docker compose up -d
```

Revert the command in docker-compose.yml.

You can validate in log the update, you need to find `odoo.modules.loading: updating modules list`, check

```bash
docker compose logs -f
```

## Update all

Do a backup on url https://HOST/web/database/manager

Edit the docker-compose.yml and update the command line (change DATABASE) to :

```yaml
    command: odoo --workers 2 -u all -d DATABASE
```

Watch log to see error, if you got error, you need to do some code to migrate your data, depend the case.

```bash
make docker_show_logs_live
```