
# ERPNext

ERPLibre installs and runs [ERPNext](https://erpnext.com/) on the
[Frappe](https://frappe.io/framework) framework, next to Odoo. The supported
series is **v16**. Everything is pinned in
`conf/supported_version_erpnext.json`: the `frappe` and `erpnext` tags with
the commit each one names, the tags of the optional apps (`hrms`, `crm`,
`payments`), the `frappe-bench` release, the Python, Node and yarn versions,
the MariaDB version Frappe tests the series on, the git repositories the
install clones besides the apps, the archives yarn downloads from GitHub,
and the `uv` and `nvm` tools with their sha256. Adding a series later is one
more entry under `series`.

From TODO:

- **Install › ERPNext** installs an instance: native development, native
  production behind a reverse proxy or direct, or the pinned compose file of
  docker/ (see `docker/README.md`); the optional apps are asked for;
- **Execute › ERPNext** groups the instance tools by section:
  - **Instances**: install, start, stop, restart, status, logs, open the
    web page, show the admin login and password;
  - **Maintenance**: move the pin, upgrade an instance to it, health and
    security, integrity against the pin, back up, restore a backup;
  - **Inventory**: list the instances, remove one, find installations here
    or over SSH;
  - **Containers**: start, stop, status and last log lines of the compose
    stack.

Each TODO entry runs a script of this directory with its parameters; every
script also runs on its own. A production instance behind a reverse proxy
answers on 127.0.0.1 only: once it is installed, the menu prints the
`script/nginx/deploy_nginx_and_certbot.py` line that writes its nginx site,
to complete with the domain and the site file.

With Podman, the compose stack starts through docker-compose when it
is installed (podman compose prefers it). podman-compose reads the
passwords of the compose file as environment secrets, from its own
environment, which the menu fills from the `.env`: releases up to
1.6.0 do not support them, and sudo clears that environment, so the
menu refuses both and names docker-compose.

## Scripts

| Script | Role |
|--------|------|
| `install_native.py` | Installs a development instance: MariaDB, Python by uv, frappe-bench, Node and yarn by nvm, a bench on the pinned tags, the site, demo data, a systemd user unit running `bench start`; with `--mode prod`, a production instance |
| `native_prod.py` | The production steps: system account, directories under `/opt`, production assets, scheduler, seven system units |
| `run.py` | `start`, `restart`, `stop`, `status`, `logs` of an instance; `start` leaves a server that already answers alone, `restart` always replaces the processes |
| `pin.py` | `show` the pin, `update` frappe, erpnext and the optional apps to their latest compatible tags of the series (dry run unless `--apply`) |
| `backup.py` | `create` an archive of an instance (`bench backup --with-files`: database dump, public and private files, `site_config.json`, manifest with commits and sha256), `list` them, `restore` one (see `restore.py`) |
| `restore.py` | Restores an archive on a registered instance, the same or another, after a safety backup, then `bench migrate` |
| `upgrade.py` | Upgrades an instance to the pinned tags of its series, backup first, rolled back on failure |
| `doctor.py` | Health check: services, redis, MariaDB, ping, default site, apps and commits, secrets, disk, scheduler and nginx in production |
| `fleet.py` | `list` the instances, `remove` one (units, database and accounts, files) after confirmation |
| `detect.py` | Finds frappe benches on this machine or over SSH, and those missing from the registry |
| `integrity.py` | Bench apps, the commit of each clone against the pin, tracked files modified in the clones |
| `ops.py` | Shared by the tools above: Frappe context of a registered instance, bench and git commands under the right account, MariaDB queries, services stopped with the bench's redis kept up |
| `demo_data.py` | Demo data through Frappe's API, run by the bench's own Python |
| `lib_erpnext.py` | Pure decisions: pin, accepted systems, ports, MariaDB SQL and configuration |
| `units.py` | Pure rendering of the systemd user unit, of the production system units and of the WSGI module gunicorn serves |

## Install

```bash
python3 script/erpnext/install_native.py --instance erpnext --yes
python3 script/erpnext/run.py status
```


The installer only needs the system's `python3`: it is a light bootstrap,
without `make install_os` nor ERPLibre's virtualenv. Accepted systems are
**Debian 13** and **Ubuntu 24.04 and later**, on amd64, the systems Frappe
v16 asks for; Debian 12, Ubuntu 22.04, Fedora, Arch, NixOS and arm64 are
refused before anything is written, with the reason. MariaDB comes from the
distribution: Debian 13 ships 11.8, the version Frappe v16 states and runs
its CI on; Ubuntu 24.04 ships 10.11, below it. Frappe itself only warns
under 10.6, so the installer reads the server's version and prints a
warning below the `mariadb` version of the pin, without refusing.

Steps, each checked before it acts (running again resumes where an install
stopped, and does nothing on a finished one):

1. checks: system, systemd, a regular account (bench refuses root), instance
   registry, the five ports of the bench
   free on `127.0.0.1` (unless the instance's own unit holds them), the
   registry ignored by git through `/private/erpnext/` in the root
   `.gitignore`; under 6 GB of RAM, a warning;
2. apt packages: MariaDB, `redis-server`, git, curl, the build headers of
   `mysqlclient` (`build-essential`, `pkg-config`, `libmariadb-dev`),
   `libatomic1` for Node, and the shared libraries Chromium loads;
3. MariaDB started, `utf8mb4` and `utf8mb4_unicode_ci` set in
   `/etc/mysql/mariadb.conf.d/99-erplibre-frappe.cnf`, with
   `innodb_snapshot_isolation` turned off as frappe_docker does (on by
   default since MariaDB 11.6.2, it makes concurrent saves fail with
   « Record has changed since last read »; the `loose-` prefix lets
   MariaDB 10.11 ignore it), and a MariaDB account
   `erpnext_<instance>_admin` with every privilege, created or realigned on
   `secrets.env` (the SQL goes through `sudo mariadb`'s standard input).
   `root` is left untouched. A server older than the pin's `mariadb`
   version gets a warning. On a finished install the step asks no `sudo`:
   the file, readable by all, already matches, and the account connects with
   its own password from `secrets.env` (through an options file, 0600, never
   the command line) over the socket and over `127.0.0.1` and holds every
   privilege;
4. `uv`, checked by sha256, then Python 3.14 by `uv python install`;
5. `nvm.sh` checked by sha256, Node 24 by `nvm install`, then yarn by
   `npm install -g`;
6. `frappe-bench` in its own virtualenv;
7. `bench init` on the pinned frappe tag, `bench get-app` of erpnext and of
   the apps chosen by `--apps`, each on its tag, and each clone checked
   against the pinned commit: a moved tag is refused;
8. the five ports of the bench (web, socketio, file watcher, the two redis):
   `--port` shifts them together, `bench setup redis` and
   `bench setup procfile` follow. `webserver_host` is `127.0.0.1`: socketio
   authenticates each connection by asking frappe over the loopback instead
   of the address of the page, which the VM cannot reach behind a tunnel, a
   self-signed certificate or an upstream TLS proxy;
9. Chromium, which Frappe downloads to render PDFs, set up by
   `bench setup-chrome` then run once: a missing shared library is named
   here instead of failing at the first PDF;
10. a systemd user unit running `bench start`, enabled, with linger, so the
    server starts with the machine; it starts now, as `bench new-site`
    needs the bench's redis;
11. the site `<instance>.localhost` on the database `erpnext_<instance>`,
    its apps, and `bench use` so that `127.0.0.1:<port>` serves it without a
    `Host` header; the choice is read back from `common_site_config.json`,
    as `bench use` exits 0 on a site it does not find;
12. demo data (`--no-demo` skips it): the setup wizard completed through its
    API (Canada, CAD, the language of `--lang`, the French Canadian chart of
    accounts, the fiscal year of the current calendar year), the accounts
    « TPS à payer » and « TVP/TVQ à payer » marked as tax accounts, and a
    default sales taxes template « TPS et TVQ (Québec) »: TPS 5 % and TVQ
    9.975 % on the net total, each on its own account. The wizard answers
    « ok » without doing anything while another process holds its lock: it
    is judged done only when Frappe says the setup is complete, and tried
    again for up to 5 minutes before failing with a message that names the
    lock;
13. the server restarted when a step changed what it loaded, then
    `/api/method/ping` awaited.

Options: `--instance`, `--port` (8000), `--series`, `--apps` (any of `hrms`,
`crm`, `payments`, comma separated), `--lang` (`fr` or `en`), `--no-demo`,
`--mode` (`dev` or `prod`), `--web` (`proxy` or `direct`, production only),
`--yes`, `--dry-run`.

The admin login is `Administrator`. Its password comes from
`EL_ERPNEXT_ADMIN_PASSWORD`, or is generated; it stays in
`~/.local/share/ERPLibre/erpnext/<instance>/secrets.env` (0600) with the
MariaDB account's password. No secret goes through a command line:
`bench new-site` reads them from `common_site_config.json`, set to 0600 for
the duration of the command and stripped of them right after, even when it
fails. A password typed at a re-run is set through the bench's Python on its
standard input.

## Where things live

| Path | Content |
|------|---------|
| `~/.local/share/ERPLibre/erpnext/<instance>/` | `frappe-bench/`, `secrets.env`, `site.json`, `bench.log` |
| `~/.local/share/ERPLibre/erpnext/.tools/` | `uv`, `nvm` and Node, `frappe-bench`, downloaded archives |
| `~/.config/systemd/user/erplibre-erpnext-<instance>.service` | the server unit |
| `private/erpnext/instances.json` | the instance registry, which git must ignore |
| `/opt/erplibre-erpnext/<instance>/frappe-bench/` | production: the bench, owned by the account `erpnext_<instance>` |
| `/opt/erplibre-erpnext/.tools/`, `/opt/erplibre-erpnext/.python/` | production: the shared tools and uv's Python, owned by the installing account, readable by all |
| `/var/lib/erplibre-erpnext/<instance>/` | production: home of the instance account (uv, yarn and Chromium caches), 0700 |
| `/etc/systemd/system/erplibre-erpnext-<instance>*.service` | production: the seven units |

`bench start`'s web server listens on every interface, on port 8000 by default,
with Werkzeug's interactive debugger turned on: it is protected by a PIN, which
the server writes to `bench.log`. socketio also listens on every interface, on
9000; the desk of `bench start` joins it on port 9000 of the page's host name,
so a tunnel must forward that port to the same local port, `ssh -L
8000:127.0.0.1:8000 -L 9000:127.0.0.1:9000 <vm>`, and real-time updates then
work at `http://127.0.0.1:8000`. At the VM's address they do not: socketio
names the site after the page's host and refuses it. Unlike Tryton's
development server, bound to `127.0.0.1`, a development instance therefore
belongs on a private or NATed machine only.

## Production

```bash
python3 script/erpnext/install_native.py --instance erpnext --mode prod --web proxy --yes
python3 script/erpnext/run.py status
```


`--mode prod` installs the same instance for production, with the same
checks, packages, MariaDB, pinned tags, site and demo data, and these
differences:

- a system account `erpnext_<instance>`, without a shell, owns the bench in
  `/opt/erplibre-erpnext/<instance>/frappe-bench`, and every `bench`
  command, the site's Python probes and the demo data run under it (frappe
  writes into `sites/`, `logs/` and `config/`). uv, its Python, nvm, Node,
  yarn and frappe-bench live in `/opt/erplibre-erpnext/.tools` and
  `.python`, owned by the installing account and readable by all;
- `bench init` and `bench get-app` run with `--skip-assets`, then
  `bench build --production --force` builds the assets once, in place
  (`--force` builds frappe's assets instead of downloading them from
  GitHub); they are rebuilt only when the apps or their tags change;
- the site's scheduler is enabled (a new site has it off);
- seven system units replace `bench start`, enabled at boot:
  `erplibre-erpnext-<instance>.service` (gunicorn, 2 `gthread` workers of 4
  threads, 120 s timeout, `--preload`, as frappe_docker runs it), `-socketio`
  (`node apps/frappe/socketio.js`, held to the loopback, see below),
  `-worker-short` (`short,default` queues), `-worker-long`
  (`long,default,short`), `-schedule`, and the bench's two redis, `-redis-cache` and `-redis-queue`, which run the
  distribution's `redis-server` on the bench's own `config/redis_*.conf`
  (ports 13000 and 11000, bound to `127.0.0.1`) rather than the system
  redis, so that two benches never share a cache or a queue;
- gunicorn serves `frappe-bench/config/erplibre_wsgi.py`, which fixes the
  site: any `Host` (the VM's address, a tunnel, a domain) reaches it;
- a stop is a warm shutdown, as under bench's supervisor: gunicorn and the
  workers carry `KillMode=mixed`, so only their main process gets SIGTERM
  and a worker finishes its running job (rq's work horse would die on its
  own SIGTERM), within `TimeoutStopSec` (40 s for gunicorn, 360 s and
  1560 s for the workers, bench's `stopwaitsecs`) before the rest of the
  group gets SIGKILL.

`--web proxy` (default) binds gunicorn to `127.0.0.1:8000`, behind nginx,
which serves `/assets` and the site's public files straight from `sites/`,
proxies `/socket.io` to socketio with the websocket upgrade, and sends
everything else to gunicorn with `X-Frappe-Site-Name`, `Host`,
`X-Forwarded-Proto` (from which frappe builds its absolute URLs, and gunicorn,
trusting it from `127.0.0.1`, marks the session cookie `Secure` over https)
and `X-Forwarded-For` set to the client address, never appended to: frappe
takes the first entry. In the `http` web access mode, behind a proxy that
terminates TLS, nginx forwards the `X-Forwarded-Proto` the proxy sends and,
as `X-Forwarded-For`, the last entry of the one it sends, the client address
the proxy saw. `/assets` and the html files, which set their own headers,
repeat the security headers of the server (`X-Frame-Options`,
`X-Content-Type-Options`, and `Strict-Transport-Security` over https), which
nginx does not inherit there. Private files stay with gunicorn, which checks
permissions, and the site's private and log directories are 0700. The site
comes from `script/nginx/deploy_nginx_and_certbot.py --erp erpnext
--sites_path <bench>/sites --frappe_site <site>`. `--web direct` binds
gunicorn to every interface, serving `/assets` and `/files` itself, without
real-time updates: the production desk asks the page's origin for
`/socket.io`, which gunicorn does not serve. With no nginx to read whole
requests first, gunicorn then also gets `--enable-adaptive-queueing`, an
option of frappe's gunicorn fork: without it, its `gthread` worker hands a
connection to a thread on accept and the thread waits for the request with
no deadline, so four silent clients per worker stop the site. With it, a
connection waits in the selector until its request line has arrived and is
closed after the keep-alive delay otherwise; the threads are split into a
fast lane and a slow lane. A client that trickles its headers or body after
the request line still holds a thread: only `--web proxy`, where nginx reads
whole requests, fully protects against slow clients.

frappe's socketio server listens on every interface (`server.listen` is
given a port and no address). In both web modes its unit carries
`IPAddressDeny=any` and `IPAddressAllow=localhost`: systemd drops every
packet to or from an address outside `127.0.0.0/8` and `::1`, so port 9000
only answers on the loopback, where nginx reaches it, and socketio still
reaches its redis and gunicorn there. The filter relies on the cgroup v2
eBPF support of the Debian 13 and Ubuntu 24.04 kernels; where it is missing,
systemd ignores it and the port stays open.

`host_name` stays unset in `site_config.json`. frappe then builds a link
from the request (`Host` and `X-Forwarded-Proto`), and a link built outside
any request (an email or a notification sent by a worker, a scheduled job)
from the site name, `http://<instance>.localhost`. The installer knows no
public name; with letsencrypt, set it as the instance account, which has no
shell, with the full path of `bench` (sudo's `secure_path` does not hold it),
from the bench directory, then restart the services:

```bash
cd /opt/erplibre-erpnext/<instance>/frappe-bench
sudo -u erpnext_<instance> env HOME=/var/lib/erplibre-erpnext/<instance> \
  /opt/erplibre-erpnext/.tools/bench-<bench>/bin/bench \
  --site <instance>.localhost set-config host_name https://<domain>
cd /opt/erplibre && python3 script/erpnext/run.py restart --instance <instance>
```

`<bench>` is the `bench` version of the pin.

`run.py` drives the seven units together through `sudo systemctl`; `status`
reads each one, and `logs` reads gunicorn's journal.

## Offline

Every download goes over HTTPS to its public address (GitHub, PyPI, the npm
registry for yarn itself, `registry.yarnpkg.com` where the `yarn.lock` files
of the apps resolve, `nodejs.org`, `raw.githubusercontent.com`, the Chromium
builds of `storage.googleapis.com`), and ERPLibre's download cache stores it
and serves it again when the network is cut. The git repositories are served
from the cache's git mirror: the apps, and the ones listed under
`git_dependencies` (a yarn dependency of frappe and two Python dependencies
of frappe, all on GitHub), and those an optional app lists under its own
`git_dependencies`, mirrored only when the app is chosen: building crm's
frontend clones `frappe/whatsapp`, at the tag `WHATSAPP_TAG` names in
`crm/frontend/whatsapp-ui.js` (`v1.9.0` for crm `v16.10.0`). A yarn
dependency written `github:<org>/<name>#<commit>` is not a git clone: yarn
downloads it as an archive from `codeload.github.com`, and the cache keeps
it like any other download. `tarball_dependencies` lists them (frappe-ui,
which frappe's island toolchain and the islands of hrms ask for, at the same
commit). The installer makes uv (`UV_SYSTEM_CERTS`), Node
(`NODE_EXTRA_CA_CERTS`) and Python's `requests` (`REQUESTS_CA_BUNDLE`) trust
the system certificate store, where a deployment puts the cache's authority;
npm's audit, which no cache can replay, is turned off.

After every command, `frappe-bench` asks
`https://pypi.org/pypi/frappe-bench/json` whether a newer release exists.
Only a `dev` build of bench or `FRAPPE_DOCKER_BUILD` skip it, and the latter
also changes how assets are built, so the request stays: an online install
fills the cache with it, which serves it again offline, and the offline
pre-flight names it among the files the cache must hold.

## Operations

```bash
python3 script/erpnext/backup.py create --instance erpnext [--keep 7]
python3 script/erpnext/backup.py create --instance erpnext --with-secrets
python3 script/erpnext/backup.py list
python3 script/erpnext/backup.py restore --instance erpnext \
    --archive private/erpnext/backups/erpnext/erpnext-<date>.tar.gz \
    --confirm erpnext --force [--with-encryption-key]
python3 script/erpnext/pin.py update --dry-run
python3 script/erpnext/upgrade.py --instance erpnext [--refresh-pin]
python3 script/erpnext/doctor.py --all
python3 script/erpnext/integrity.py --instance erpnext
python3 script/erpnext/fleet.py list
python3 script/erpnext/fleet.py remove --instance erpnext --dry-run
python3 script/erpnext/detect.py --local
```

These tools mirror `script/dolibarr/` and `script/tryton/` and share
`script/erp_common/`: atomic archive writing, safe extraction, registry,
removal driver, probe, report. Each one reads the instance from
`private/erpnext/instances.json`, works on development and production
instances alike, and runs bench and git in the instance's bench under the
account that owns it (`sudo -u <account>` in production).

**Backup.** Frappe's own: `bench --site <site> backup --with-files
--ignore-backup-conf`, each file written to a work folder by
`--backup-path-db`, `--backup-path-files`, `--backup-path-private-files`
and `--backup-path-conf`. An archive `<instance>-<date>.tar.gz` holds
`database.sql.gz`, `public-files.tar`, `private-files.tar`,
`site_config.json` and `manifest.json` (series, frappe and erpnext tags,
apps, the commit of each clone, sha256 of each member). Without
`--with-secrets`, every key of `site_config.json` whose name says password,
secret, token or key (`db_password`, `encryption_key`…) is removed and
`secrets.env` is left out; `--with-secrets` keeps both, to rebuild a lost
instance (`encryption_key` decrypts the passwords Frappe stores encrypted;
`restore --with-encryption-key` sets it on the target).
Archives go to `private/erpnext/backups/<instance>/` (0600 in a 0700
folder, ignored by git); a folder git could commit is refused. `--keep N`
keeps the N latest ordinary archives; safety archives (`pre-upgrade`,
`pre-restore`) stay. The two file archives are checked before the archive
is written, as the restore will check them: a backup it would refuse is
not written. Encrypted backups are not supported: with **Encrypt Backups**
on in System Settings, Frappe passes the dump and both file archives
through gpg, which the restore cannot check; the backup is refused and the
message asks to turn the setting off.

**Restore.** `--confirm` must repeat the instance name, and an existing
database is only replaced with `--force`, after a safety backup. The
archive is checked first: its members, their sha256, then each file
archive where Frappe extracts it, `tar xf … --strip 2` in the site folder:
every member must land under `public/files` (or `private/files`), with no
link and no special file, otherwise the archive is refused (a crafted
archive could overwrite `site_config.json` or serve the bench's
configuration under `/files`; the sha256 prove integrity, not origin); a
backup of another series, newer than the
instance's frappe or erpnext, or holding an app the bench does not have, is
refused, as is a host without the `file` command that `bench restore` runs.
Then: Frappe services stopped while the bench's two redis keep running
(`bench migrate` needs redis cache), the site's `public/files` and
`private/files` emptied, `bench --site <site> restore <dump>
--with-public-files … --with-private-files … --non-interactive` (plus
`--install-app` for each bench app the backup lacks), `bench migrate`, the
Administrator password of the target's `secrets.env` set again, services
started and ping awaited. The instance's MariaDB admin account and its
password reach `bench restore` through `common_site_config.json` for the
duration of the command, never through a command line; that file is read
before anything stops, and an unreadable one stops the restore untouched.
Both keys leave it afterwards even when it does not read back: the content
read before the command is written back. An answer of MariaDB that does not
say whether the database exists stops the restore instead of passing for an
absent database, which would skip `--force` and the safety backup. Any
error, expected or not, restarts the stopped services and names the
safety backup. The target keeps its own `site_config.json`, secrets and
code. Frappe encrypts Password fields (email accounts, API keys,
integrations) in the `__Auth` table with the `encryption_key` of
`site_config.json`: under another key, reading them fails with
"Encryption key is invalid". A backup of another instance is therefore
announced by a warning. `--with-encryption-key` sets on the target the
`encryption_key` of the archive's `site_config.json`, which requires a
backup made with `--with-secrets` and a Fernet key; it is the case of a
lost instance reinstalled, even under its old name, whose new key does not
read the saved database. The safety backup then keeps its secrets, the
target's old key included.

**Upgrade.** Within the series only: another `--series` is refused, since
Frappe migrates the schema between major versions with patches no rollback
undoes; a downgrade is refused too. The target is the pin of the
instance's series; `--refresh-pin` runs `pin.py update --apply` first.
Steps: backup, the commit of each clone kept, services stopped, each clone
that changes fetches its tag (`git fetch --depth 1 upstream tag <tag>`) and
checks out its commit, which `HEAD` must then carry, `bench setup
requirements`, `bench --site <site> migrate`, `bench build --force`
(`--production` in production), services started. On any failure, the
clones go back to their kept commits, `bench setup requirements` and
`bench build` run again, the old pin comes back, and the backup is restored
once `bench migrate` has touched the database. When a clone cannot go
back, the database is not restored and the services stay stopped: the
message names the kept commits and the backup. When the rollback restore
itself fails, the services stay stopped too, since the database may still
carry the new code's schema, and the message names the backup to restore
by hand. On both paths, Frappe units that a restart started without the
ping answering are stopped as well.

**Pin.** `pin.py update` reads the tags with `git ls-remote --tags`
(annotated tags through their peeled `^{}` line, pre-releases skipped):
frappe takes its latest tag of the series; erpnext and each optional app
the latest tag, never older than the pin, whose
`[tool.bench.frappe-dependencies]` accepts the chosen frappe and erpnext.
The git repositories and yarn archives the install fetches are read again
from the manifests at those tags. Without `--apply` it prints the diff and
writes nothing (exit code 3). frappe is never held back for the other
apps: while no release of erpnext or of an optional app accepts its latest
tag yet, `update` exits 1, and so does `upgrade --refresh-pin`, until they
catch up.

**Doctor, integrity.** `doctor.py` reports ok, warn or fail per check and
exits 1 on any fail; it never asks for a password (`sudo -n` for the
production `site_config.json`, MariaDB through an options file 0600).
`integrity.py` checks `sites/apps.txt` against the registry, the `HEAD` of
each clone against the pinned commit (behind the pin: warn, anything else:
fail) and `git status` of each clone for modified tracked files.

**Fleet, detect.** `fleet.py remove` undoes the install: units, database,
the site's account and the instance's MariaDB admin account on every host,
state folder; in production also the code and home folders and the system
account. Shared tools, the shared uv Python, backups and an nginx site that
led to the instance are kept and named. `detect.py` probes with a POSIX
`sh` script sent on stdin, reads only `default_site` and `webserver_port`
of `common_site_config.json`, never prints a password, and with `--local`
marks the benches the registry does not know; reports go to
`private/erpnext/inventory/`.
