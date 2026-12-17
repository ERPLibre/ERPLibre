
# Automatic deployment (deploy_local)

`script/deploy_local` deploys and configures ERPLibre workspaces on this
machine or on an SSH host: Docker or git clone, ports, workers and
queue_job, database filter, nginx vhost, SSL certificate and Cloudflare DNS
record. The same engine serves three front ends:

- **TODO › Execute › Deploy › Automatic deployment**: a click menu that
  first asks which machine to run on, then offers one action per entry,
  questions with defaults;
- the **Assistant** entry of that menu: a Textual form, all questions on
  tabs, then the plan before anything runs;
- the command line `python3 -m script.deploy_local`.

Every action first builds a **plan**: a numbered list of steps, each with
its command, shown with secrets masked, then confirmed. The same plan runs
locally (`LocalRunner`) or on an SSH host (`SshRunner`): nothing is
installed on the remote host to drive it, the engine only needs its system
`python3` (3.8 or newer) when run there directly.

## Workspaces

A workspace is a directory, `~/erplibre_<n>` by default. **View workspaces**
discovers them without any registry, by reading real files under the search
roots (`~/erplibre*` by default; another root can be added for the session):
mode, Odoo and ERPLibre versions, image, ports, workers, queue_job,
dbfilter, nginx domains, certificate and its expiry, systemd service, and
live state (listening ports, containers). The file `.erplibre-deploy.json`
written in each deployed workspace only tells the mode, configuration
method and service apart; it never holds a secret. From the detail of a
workspace: start, stop, restart, status, logs, ports, workers, dbfilter,
nginx, SSL, renewal, or reconfigure in the assistant.

Ports are checked against the ports already listening on the target and
those declared by the other workspaces. A directory that already holds a
workspace of the other mode (a git checkout for a Docker deployment, or the
reverse) is refused: choose another directory.

## Deployment modes

**Docker** — the published image by default (the tag of the checkout's
`docker-compose.yml`); **Docker image** lists the tags of
`technolibre/erplibre` on Docker Hub, newest first, a tag of another
architecture being marked. A local build from the checkout's
`docker/Dockerfile` is also offered; on an SSH host it asks for an existing
ERPLibre checkout on that host, which is not the workspace directory. The
build talks to Docker like the compose steps: through sudo when the user is
not allowed on the Docker socket, with `DOCKER_HOST` when the probe found one.
Docker and podman (rootless included) are detected.

**git clone** — clones ERPLibre, runs `make install_odoo_<version>`, then
Odoo runs either under a systemd unit per workspace or in the foreground.
**Install the system build dependencies (make install_os)** adds a step
between the clone and the install that runs the `make install_os` command
(`script/version/update_env_version.py --install`) through `python3`, without
make, which it sets up itself: the distribution's scripts of `script/install/` set up the compiler, the Python
headers and the libraries pip builds against, which an arch without
prebuilt wheels (s390x) cannot do without. The step runs in the terminal,
sudo asking its password there. The box is ticked by default when the
probes find gcc, make or the Python headers missing, or cannot tell, and
unticked when all three are present; unticked with a tool missing, the
overview keeps a 🔶 naming it. The terminal menu asks the same question,
its default read from the target by a short probe.
Deploying again over an existing workspace restarts its systemd unit, so
that Odoo reads the new `config.conf` (ports, tuning, `proxy_mode`).

### Two configuration methods (Docker)

The generated `docker-compose.yml` is **static**: it only depends on
structural choices and starts with a managed header. Every setting lives in
the workspace's `.env` (mode 0600, it holds the database password), so a
reconfiguration only edits `.env` and runs `compose up -d`; hand edits of the
compose file survive. A compose file without the managed header is never
rewritten.

- **docker-compose flags**: Odoo options go to `ERPLIBRE_ODOO_ARGS` in
  `.env`, queue_job channels to `ODOO_QUEUE_JOB_CHANNELS`. This method
  cannot set a master password: with it the database manager is hidden
  (`--no-database-list`).
- **odoo.conf mounted**: the image's `odoo.conf` is copied into the
  workspace and mounted on `/etc/odoo/odoo.conf`; the options are written
  there. Required for a master password of your own and for a database
  filter outside the characters a command line accepts.

A new Docker workspace whose database manager is hidden, with no database
name and no database filter, gets the name of its directory as `db_name`
(`--database`, or `db_name` of `odoo.conf`): its PostgreSQL container starts
empty, and Odoo creates that database at its first start, without demo data
(`--without-demo=all`, or `without_demo = all`). Its login is `admin` with
the password `admin`: change it at the first login, before the domain is
public. The plan's warnings name the database and say so. A redeployment over an existing workspace keeps its databases and
imposes no name.

In git mode the file is the workspace's `config.conf`. Container ports never
change (8069/8072): only the published host ports move. Odoo 16 and newer get
`gevent_port` in git mode.

## Workers

Either typed freely (workers, max_cron_threads, limit_memory_soft/hard,
limit_time_cpu/real, limit_request, all validated), or computed from a
questionnaire: concurrent users, CPU, RAM, database on the same host, other
Odoo instances on the host, share of heavy requests, long requests. The
computation follows the Odoo documentation (*Deploying Odoo › Builtin
server*: `workers = 2 × CPU + 1`, about 6 concurrent users per worker, 80 %
light requests of ~150 MB and 20 % heavy ones of ~1 GB) and the Odoo
defaults (`limit_memory_hard = 1.25 × soft`, `limit_request` 65536 from
Odoo 17, 8192 before). The result shows why it was limited (CPU, RAM or
users).

```
workers   = max(2, min(ceil(users / 6), min(2·CPU + 1, RAM_available / per_worker) − cron))
cron      = 1 up to 50 users, else 2
soft      = clamp(RAM_available / (workers + cron), 1 GiB, 2 GiB) ; hard = min(1.25 × soft, 2.5 GiB)
```


### queue_job

Enabling it adds `queue_job` to `server_wide_modules` and writes the
`[queue_job]` channels (`root:N`, N about half the workers). The jobrunner
host and port are left to Odoo by default, so it always reaches the Odoo it
runs in (port 8069 of the container, or the git workspace's own
`http_port`); they are only set under an explicit "advanced" answer. The
jobrunner watches every database of its PostgreSQL whatever `dbfilter` says:
when several git workspaces share one PostgreSQL, set `db_name`.

## Web: nginx, database filter

The vhost is generated with the workspace's upstream ports, `proxy_mode` on,
and names prefixed `erplibre_dl_` (upstream, map, file) so several
workspaces coexist with each other and with the vhosts of
`script/nginx`. `nginx -t` runs before the reload; on failure the previous
vhost is restored and tested again. A **wildcard** domain proposes
`dbfilter = ^%d$` (one database per subdomain) and
`server_name *.example.test example.test`; otherwise the database filter is
free and the database list on or off. With the list on, a master password
is asked and stored as a pbkdf2-sha512 hash.

A host where nginx is missing gets it from the plan, before the first
`nginx -t`: apt (after `apt-get update`, without questions), dnf, pacman or
zypper, then `systemctl enable nginx`. The assistant's **Web** tab shows
**Install nginx** only when the probes find nginx missing, ticked by
default; unticked, the plan leaves nginx out and the overview keeps a 🔶.
Arch's packaged `nginx.conf` includes no vhost directory: the plan says to
add the include line. With no known package manager, the overview blocks
and the plan is refused.

## SSL certificates

| Mode | How |
|---|---|
| certbot DNS Cloudflare | DNS-01 challenge, supports the wildcard `*.domain` |
| certbot nginx | HTTP-01 challenge through nginx's authenticator, `nginx -t` before and after |
| Existing certificate | paths of `fullchain` and `privkey`, pair checked |
| Self-signed | `openssl`, 397 days |
| Internal authority | local CA from `script/reverse_proxy/local_cert.py`; its public certificate is published to import in browsers |

certbot only **obtains** certificates (`certbot certonly`, deploy hook
`systemctl reload nginx`): the vhost template alone writes the TLS lines, so
a later re-render never loses them. HSTS stays off for self-signed and
internal-authority certificates. A missing certbot or plugin of the chosen
mode is installed by the plan before the first certbot step (the snap
certbot receives the Cloudflare plugin by snap; the RHEL family takes them
from EPEL), and a certbot the plan installs gets its renewal timer enabled.
A missing renewal timer of a certbot already there is reported with its
command, offered to run.
**Renew certificates** runs `certbot renew`.
In certbot nginx mode, until the certificate exists, a port-80 vhost serves
the challenge and answers 503 everywhere else. When it replaced the vhost of
a site already served over HTTP, a failed certbot puts that vhost back and
reloads nginx; a new challenge vhost stays.

The Cloudflare DNS record entry creates or updates the A (and optionally
AAAA) record of each domain to the target's public address.

### Cloudflare API key

Three sources, the first one by default:

1. **`.ini` file**, `/etc/letsencrypt/erplibre/cloudflare.ini`, root:root
   0600, in the format of `certbot-dns-cloudflare`, read again by certbot at
   each renewal. It holds one line, `dns_cloudflare_api_token = <token>`,
   for an API token with the Zone › DNS › Edit permission. A token typed in
   the assistant (hidden field) or in the terminal when the file is missing,
   or given to the command line in `EL_DEPLOY_CF_TOKEN`, makes the plan
   write it; empty, the plan checks that it exists;
2. **KeePass**: an entry of the TODO's vault (`cloudflare_api_token` by
   default), written into the `.ini` when the certificate is requested;
3. **environment variable** `CLOUDFLARE_API_TOKEN`, removed from the
   environment once read.

The token is never in a command line, a log, a displayed plan or a file whose
mode is not 0600; it reaches a process only through its standard input.

## Command line

```bash
python3 -m script.deploy_local facts
python3 -m script.deploy_local workspaces --root ~/deploiements
python3 -m script.deploy_local tags --odoo 18.0
python3 -m script.deploy_local tune --users 40 --cpu 4 --ram-mb 8192 --json
python3 -m script.deploy_local plan deploy --config cfg.json
python3 -m script.deploy_local apply deploy --config cfg.json
python3 -m script.deploy_local service restart ~/erplibre_1
python3 -m script.deploy_local ports ~/erplibre_1 --http 8169 --longpolling 8172
python3 -m script.deploy_local renew --dry-run-cert
```


Global options: `--ssh-host/--ssh-user/--ssh-port/--ssh-key` (SSH target),
`--dry-run`, `--json`, `--yes`, `--sudo-mode`. Plan kinds: `deploy`,
`configure`, `nginx`, `ssl`, `dns`, `service`, `renew`. Secrets come only
from the environment: `EL_DEPLOY_CF_TOKEN` (Cloudflare token),
`EL_DEPLOY_ADMIN_PASSWD` (master password). With the `ini` source of a DNS
certificate, `EL_DEPLOY_CF_TOKEN` makes the plan write the `.ini` (created
or replaced, as for a token typed in the assistant); without it, the plan
checks the file, and a DNS record update reads its token there with sudo,
after taking the sudo ticket in the terminal in `cached` mode on this
machine (not on an SSH target). Exit codes:
0 success, 1 failed step, 2 invalid input, 3 missing dependency, 4 network
unavailable.

A configuration file is the JSON of the answers; missing fields take their
defaults. The assistant saves it in `private/deploy_local/<workspace>.json`
(mode 0600, without secrets).

```json
{
  "workspace": "/home/exemple/erplibre_demo",
  "mode": "docker",
  "ports": {"http": 8169, "longpolling": 8172},
  "nginx": true,
  "domains": ["*.example.test", "example.test"],
  "ssl_mode": "certbot_dns",
  "cert_email": "admin@example.test",
  "cloudflare": {"source": "ini"},
  "dbfilter": "^%d$"
}
```


## SSH host

On entry, the menu asks which machine to run on: this machine or a remote
host (SSH), typed by hand or picked among the aliases of `~/.ssh/config`
(the default when the file declares one), plus the current SSH target when
the session has one. The SSH master connection opens there, in the
terminal; a refused connection asks again, Ctrl+C returns to the Deploy
menu. **Change target** (entry 3) asks the same question without leaving the
menu; there, Ctrl+C keeps the current target. Choosing the host asks for no
path. With make:

```bash
make ssh_deploy_local_workspaces SSH_HOST=hote.example.test
make ssh_deploy_local_plan  SSH_HOST=hote.example.test SSH_DEPLOY_CONFIG=cfg.json
make ssh_deploy_local_apply SSH_HOST=hote.example.test SSH_DEPLOY_CONFIG=cfg.json
make ssh_deploy_local SSH_HOST=hote.example.test DEPLOY_LOCAL_ARGS="service status /home/exemple/erplibre_1"
make ssh_deploy_local_remote SSH_HOST=hote.example.test DEPLOY_LOCAL_ARGS="workspaces"
make deploy_local_workspaces
make deploy_local_tags DEPLOY_LOCAL_ODOO=18.0
```


`ssh_deploy_local_remote` runs the engine of the remote checkout
(`SSH_PATH`) with the host's `python3`; the other `ssh_deploy_local_*`
targets run this checkout's engine against the host.

Sudo, by `--sudo-mode` (or `SSH_SUDO_MODE`):

- `nopasswd`: the host allows sudo without a password, `sudo -n` everywhere;
- `cached` (local default): `sudo -v` runs once in the terminal, the steps
  share its ticket. While the plan runs, `sudo -n -v` extends it every
  minute without ever asking anything, so a long step without sudo
  (`make install_odoo_*`, `docker build`) does not let it expire before
  the next sudo steps;
- `tty` (SSH without passwordless sudo): each sudo step runs through
  `ssh -t` and asks for the password on the remote terminal, with no time
  limit while it is typed (Ctrl-C stops it); a secret file is first
  written 0600 as the SSH user, then installed with sudo.

As root (local, or `root` as the SSH user), privileged steps run without
sudo, so a host without the sudo package works too. A vhost rollback
checks for its backup and restores it in the same command: a refused sudo
never removes the vhost.

## Podman and rootless

podman and rootless Docker never get sudo (root storage is another store).
`restart: unless-stopped` with rootless podman needs
`podman-restart.service` enabled and user lingering (`loginctl
enable-linger`); the plan warns about it. Images are fully qualified
(`docker.io/…`), which podman requires without a terminal.

## Warning: `generate_config.sh` rewrites `config.conf`

`make config_gen_*` and `switch_odoo_*` (git mode) rewrite `config.conf`
entirely: ports, `gevent_port`, workers, queue_job and the master password
hash are erased. Run **Ports** and **Workers** again afterwards;
**View workspaces** flags a missing `gevent_port`.


## Security: firewall and fail2ban

**Configure › Deploy - Firewall** and **Deploy - fail2ban** (also
from a workspace's detail, the assistant's **Security** tab and the `firewall`
and `fail2ban` commands) configure the host, not one workspace. Every plan
shows the rules and the files before anything runs; applying it again changes
nothing.

### Firewall

The tool is detected: ufw (Debian, Ubuntu), firewalld (Fedora, RHEL), or
nftables with a dedicated table (Arch, or failing the others); one of the three
can be forced, and a missing package is installed. On a host with none of
them, the package manager picks it: apt → ufw, dnf → firewalld, pacman and
zypper → nftables. In the assistant's **Security** tab, a line under each
switch names the tool the plan will install and enable. Incoming traffic is denied
by default (ufw `default deny incoming`, a `drop` policy in our nftables
chain, the default zone's own reject with firewalld). Only what is needed is
opened: SSH, 80/443 when nginx serves a workspace, the Odoo ports of a
workspace served without nginx. The Odoo ports (http, longpolling/gevent) of a
workspace behind nginx are closed.

Our rules are recognised by construction, so removing them touches nothing
else:

- ufw: each rule carries the comment
  `erplibre:<role>:<action>:<proto>/<port>:<source>` and is inserted ahead of
  the others (`ufw prepend`, ufw 0.36 or newer). ufw compares rules by
  meaning (protocol, port, source): an administrator's rule equivalent to ours
  with the same action is kept and recorded, never renamed nor deleted; with a
  different action the plan stops. A kept rule stays below ours: when one of
  ours inserted above it would cancel it (an SSH allow for a network under the
  ERPLibre SSH deny), the plan stops and names the rule to delete by hand;
- firewalld (0.9 or newer): one policy object `erplibre`, of priority -100,
  in a file of its own;
- nftables: one table `inet erplibre`, loaded from `/etc/erplibre/firewall.nft`
  by the unit `erplibre-firewall.service`.

`/etc/erplibre/firewall.json` remembers what changed outside these objects (the
tool enabled by us, or installed by us when it was missing, the previous
incoming policy, the foreign rules kept). Removal disables a tool enabled or
installed by us, never one the administrator had enabled.

**Docker.** A rootful engine (Docker, Podman with netavark) publishes its ports
by DNAT and FORWARD: neither ufw, firewalld nor an INPUT rule filters them. A
Docker workspace behind nginx is therefore published on 127.0.0.1
(`ERPLIBRE_BIND` of its `.env`, the plan restarts it); a rootful workspace
without nginx gets a warning, the `DOCKER-USER` chain being mentioned, never
managed. A rootless engine opens real host sockets, which the rules filter.

**Restricting SSH to some addresses** is off by default. Turned on, only the
given addresses or networks (validated, overlaps merged) reach SSH: the plan
refuses a list that would leave out the address of the current SSH client,
and the menu reminds to keep it.

**The SSH guard.** The SSH port really listened to (`sshd -T`, `ss`) is opened
before incoming traffic is denied. On an SSH target, before the first change
(package install included), the plan writes a snapshot and a rollback script,
then arms it twice: a transient timer (`systemd-run --on-active`, 5 minutes,
10 when sudo asks a password at each step) and a persistent boot unit
`erplibre-firewall-guard.service`, because a reboot kills the timer. After
the changes, a NEW SSH connection, without the shared master connection,
confirms the access (a refused authentication still proves the port is
reachable) and disarms the guard. It keeps the address family (IPv4 or
IPv6) of the current session, except through a `ProxyJump` or a
`ProxyCommand`, or when this machine has no route in that family (NAT64). A
step that fails between the arm and the confirmation fires the rollback at
once. The rollback script leaves a `fired`
marker: a disarm that finds it fails and nothing is recorded. On a local
target reached over SSH, the operator confirms from a new SSH session; at a
local console there is no guard. A root shell (`sudo -i`, `su -`) loses
`SSH_CONNECTION`: a remote session listed by `who` still counts as SSH.

While a guard is pending, every new firewall plan is refused: its snapshot is
the only good baseline. **Roll back now** fires it at once. Locked out, the
same rollback runs from the provider's console:

```bash
sudo sh /etc/erplibre/firewall-rollback.sh
```


### fail2ban

Jails: **sshd**, one **Odoo login** jail per workspace, **nginx**
(`nginx-botsearch`, `nginx-http-auth`, and `nginx-limit-req` when a vhost has
`limit_req`) and **recidive** (one week ban of repeat offenders, on every
port). Defaults: 5 tries in 10 minutes, 1 hour ban; all can be changed. The
ban action follows the active firewall (`ufw`, `firewallcmd-ipset`,
`nftables-*`, else `iptables-*`). With firewalld, `firewallcmd-rich-rules` is
never used: its rules land in the default zone, after the ERPLibre policy that
accepts first. The `ufw` action needs fail2ban 1.0.1 or newer (`ufw prepend`):
older ones add bans with `ufw insert 1`, which ufw refuses for an IPv6
address above the ERPLibre IPv4 rules, so `iptables-*` bans instead, as it
does while the fail2ban version is unknown (not installed yet).
fail2ban 0.10 or newer.

The Odoo filter reads `Login failed for db:… login:… from <address>` (Odoo 12
to 18), anchored at the end of the line so that a login typed as
`x from 192.0.2.10` cannot redirect a ban; it never resolves a name. Odoo logs
the login as typed, line breaks included, and fail2ban reads line by line: a
login that ends with `from <address>` and a line break still writes a line
that looks like a real failure. List in `ignoreip` the addresses that must
never be banned. Its log source depends on the mode:

| Mode | Odoo log read by the jail |
|---|---|
| git, systemd unit | the unit's journal (`journalmatch`), or the `logfile` of its configuration |
| git, foreground | `logfile = /var/log/erplibre/<name>-<hash>/odoo.log`, set by the plan |
| Docker | the container's `journald` log driver, `journalmatch` on its tag |

A `log_level` or `log_handler` that hides the failed logins gets
`odoo.addons.base.models.res_users:INFO` added to `log_handler`.

An Odoo jail exists only where the logged address can be trusted: behind
nginx with `proxy_mode` on and the Odoo ports out of reach without nginx
(bound to 127.0.0.1 or closed by the firewall), or a git workspace without
nginx nor `proxy_mode`. It is skipped, with the reason, for a Docker workspace
without nginx, a workspace whose Odoo ports stay reachable around nginx, and
when the sites go through a CDN proxy such as Cloudflare in proxied mode
(the nginx jails are then skipped too): such a jail would ban the address of
nginx or of the CDN, or an address forged in `X-Forwarded-For`. The plan
offers to turn `proxy_mode` on and to set the log source, then restarts the
listed workspaces.

Each managed `ignoreip` starts with `%(known/ignoreip)s`, which keeps the
administrator's own whitelist, then holds localhost, the address of the SSH
client driving the deployment (never banned) and the addresses given.

Managed files, each setting in its jail's section, never in `[DEFAULT]`:
`jail.d/erplibre.conf` (sshd, nginx, recidive),
`jail.d/erplibre-odoo-<name>.conf`, `filter.d/erplibre-odoo.conf` and
`fail2ban.d/erplibre.local` (only the database purge age, when recidive bans
longer). `fail2ban-client -t` runs before the reload; on failure the previous
files are restored. **Status** lists the jails and the banned addresses,
**Unban an IP** releases one, from one jail or from all.

### Command line and make

```bash
python3 -m script.deploy_local firewall plan
python3 -m script.deploy_local firewall apply --ssh-allow 203.0.113.0/24
python3 -m script.deploy_local firewall status
python3 -m script.deploy_local firewall rollback
python3 -m script.deploy_local firewall remove
python3 -m script.deploy_local fail2ban apply --ignore-ip 198.51.100.7 --behind-cdn
python3 -m script.deploy_local fail2ban status
python3 -m script.deploy_local fail2ban unban 192.0.2.10 --jail sshd
make ssh_deploy_local_firewall SSH_HOST=hote.example.test SSH_FIREWALL_ACTION=apply
make ssh_deploy_local_fail2ban SSH_HOST=hote.example.test SSH_FAIL2BAN_ACTION=apply \
     SSH_SECURITY_ARGS="--maxretry 3 --bantime 7200"
make ssh_deploy_local_unban SSH_HOST=hote.example.test SSH_UNBAN_IP=192.0.2.10
make deploy_local_firewall DEPLOY_LOCAL_SECURITY_ACTION=plan
make deploy_local_fail2ban
```


`plan deploy` and `apply deploy` also accept `"firewall"` and `"fail2ban"`
objects in the configuration file; `plan firewall --config cfg.json` reads the
file's `"firewall"` object (else the whole file), and so does `fail2ban`.
Flags override the file. **View workspaces** shows the host's firewall and
fail2ban state, with an alert when an Odoo port stays reachable while nginx is
in front of it.


## Probes, checklist and external check

### Assistant on this machine or an SSH host

The **Assistant** works on the session's target, chosen on entering the
menu or through **Change target**: the question, the SSH master connection
and any password happen in the terminal, before Textual opens (an SSH or
sudo password prompt would break the screen). Its own **Change target**
button asks the same question in the terminal. Reconfiguring a workspace
keeps its host: **Change target** is then disabled.

The probes then run in the terminal, one progress line per step, and the
form opens with their results. Each probe is bounded in time, never asks a
question, never runs an interactive sudo (`sudo -n` only) and answers
"unknown" rather than failing. Worst case, every step at its bound: about
5 minutes before the form opens the first time, about 4 min 20 s on a
re-probe (Docker Hub tags are read once per session); a few seconds
usually.

| Category | What is probed |
|---|---|
| Host | arch, distribution, kernel, `hostnamectl`, CPU, RAM, free disk of the target directory, sudo mode, tools and versions (git, python3, docker/podman, nginx, certbot and its Cloudflare plugin, fail2ban, build tools), listening ports |
| Versions | Odoo/ERPLibre versions of the existing workspaces, Docker version, Odoo versions offered by the chosen branch |
| Git branch | `git ls-remote --heads` from this machine, existence of the chosen branch, a branch for the host's arch |
| DNS and Cloudflare | token valid, zone reachable, current A/AAAA record against the host's public address |
| KeePass vault | the TODO vault present and readable, the token entry when no password is needed |
| AI tools | `claude` and `opencode` on the host |
| Security | firewall, fail2ban and its jails, SELinux or AppArmor, sshd `PasswordAuthentication`/`PermitRootLogin`, automatic updates |
| External access | from this machine: HTTPS answers with a valid certificate, Odoo ports unreachable, SSH reachable |

The Cloudflare token of a probe comes only from what needs no question: the
environment variable, a KeePass vault already open or openable with the
configured password, or the session cache. It is never shown. A `.ini`
source is not read by a probe, only its presence is tested.

### Architecture and git branch

The **Branch** field is a choice among the repository's branches, free entry
still possible. On a host whose arch is neither amd64 nor arm64 (s390x, for
example), a branch whose name contains the arch is suggested and
preselected, with a warning when the chosen branch does not mention it.
When Docker Hub has no published image for the arch, git mode is
preselected for a new workspace, and Docker mode with the published image
is blocked (a local build stays possible).

Switching the branch of an existing git workspace is a `git-switch` plan
step: fetch of the branch, then `git switch`. A dirty tree makes it fail
before anything else changes (no `--force`, no stash); the install step
that follows reinstalls for the new branch.

### Overview of the form

An **Overview** pane, always visible, gives each section (target, mode,
branch, ports, workers, web, SSL/DNS, security, plan) a state and what is
left to fill: ✅ complete, 📝 missing data, 🔶 warning, ❌ blocking, ➖ not
applicable. It follows every typed answer. While a ❌ remains, the plan is
not built and **Run** stays disabled. The **Probes** tab lists every probe
result.

What the plan installs by itself shows as a ✅ line under its section:
nginx (Web), certbot and its plugin (SSL/DNS), the firewall tool and
fail2ban (Security). A missing tool whose box is unticked stays a 🔶 that
says where to tick it; ticking it turns the line into a ✅ at once.

Under 120 columns, the overview becomes a one-line strip above the tabs,
which keep the full width; the `o` key shows or hides the detailed overview
in both layouts.

**Re-run probes** and **Change target** close the screen, redo the probes or
the target in the terminal, and reopen the assistant with the answers
already typed. Only the edited answers are kept (never the master
password); the rest is recomputed for the new target, and CPU, RAM and the
DNS addresses are reread when the target changes.

### Workspaces found and carried security

Workspaces are searched under `~/erplibre*` and `~/git/erplibre*` by
default, physical paths, the running checkout excluded on this machine. A
directory found only under `~/git/erplibre*` without the deploy marker is
**unmanaged**: listed with `(unmanaged)`, never counted for ports or
workers, nor configured, firewall and fail2ban included. Naming the default
patterns explicitly (`--root '~/git/erplibre*'`, `DEPLOY_LOCAL_ROOT`) keeps
that rule; any other root, the parent directory or the clone's own path,
makes what it finds managed. `--root` (repeatable) and `--depth` change the
search for `workspaces`, `plan`, `apply`, `ports`, `firewall`, `fail2ban`
and `probe`; the root chosen in the menu holds for the whole session, firewall and fail2ban included, and is reset when the target
changes.

The firewall and fail2ban never reopen what a narrower search does not see:
the closed Odoo ports of an unseen workspace stay closed (recorded by path in
the firewall state), and its Odoo jail is kept (recorded by path in the jail
file header), each with a warning. A jail whose log file no longer exists is
removed. `--forget PATH` drops a carried path; the menu lists them and asks,
by default yes when the directory no longer exists.

### Menu entries and command line

**Deploy - Inspect host (probes)** (entry 23) prints the probes of the
session's target; **Deploy - Check external access** (entry 24, and
entry 15 of a workspace's detail) checks from this machine that HTTPS
answers, the Odoo ports are closed and SSH is reachable — a closed cloud
security group shows there. After a deployment with nginx and a domain, the
assistant offers that check.

```bash
python3 -m script.deploy_local probe --domain erp.example.test --branch 18.0_s390x
python3 -m script.deploy_local --ssh-host hote-demo --ssh-config probe --config cfg.json --json
python3 -m script.deploy_local check-external --domain erp.example.test --odoo-port 8069
python3 -m script.deploy_local workspaces --root '~/git/erplibre*' --depth 2
python3 -m script.deploy_local firewall apply --forget /home/exemple/erplibre_demo
make ssh_deploy_local_probe SSH_HOST=hote-demo SSH_CONFIG=1 DEPLOY_LOCAL_DOMAIN=erp.example.test
make ssh_deploy_local_check_external SSH_HOST=hote-demo SSH_CONFIG=1 \
     DEPLOY_LOCAL_DOMAIN='erp.example.test *.example.test'
make ssh_deploy_local_firewall SSH_HOST=hote-demo SSH_CONFIG=1 \
     DEPLOY_LOCAL_ROOT='~/erplibre* /srv/erplibre*'
make deploy_local_probe DEPLOY_LOCAL_PROBE_ARGS="--branch 18.0 --json"
make deploy_local_check_external DEPLOY_LOCAL_DOMAIN=erp.example.test
```


`probe` exits non-zero when `--config` is given and the checklist holds a
blocking point; `check-external`, when an external check is blocking. The
CLI takes the Cloudflare token from `EL_DEPLOY_CF_TOKEN` only (no KeePass).
With `SSH_CONFIG=1`, every `ssh_deploy_local_*` target uses the alias
(`--ssh-config` for the engine, plain `ssh` for `ssh_deploy_local_remote`):
user, port and key come from its `Host` block, and `SSH_USER`/`SSH_PORT`
are passed only when given explicitly. `check-external` expects the Odoo
ports of a `--workspace` closed only behind nginx; on this machine it checks
SSH on port 22 only when something listens there.
`DEPLOY_LOCAL_ROOT` patterns are passed quoted, so `~` and `*` expand on the
target host, not in the recipe's shell.
