
# Automatic local deployment (deploy_local)

`script/deploy_local` deploys and configures ERPLibre workspaces on this
machine or on an SSH host: Docker or git clone, ports, workers and
queue_job, database filter, nginx vhost, SSL certificate and Cloudflare DNS
record. The same engine serves three front ends:

- **TODO › Execute › Deploy › Local › Automatic deployment**: a click menu,
  one action per entry, questions with defaults;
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
those declared by the other workspaces.

## Deployment modes

**Docker** — the published image by default (the tag of the checkout's
`docker-compose.yml`); **Docker image** lists the tags of
`technolibre/erplibre` on Docker Hub, newest first, a tag of another
architecture being marked. A local build from the checkout's
`docker/Dockerfile` is also offered. Docker and podman (rootless included)
are detected.

**git clone** — clones ERPLibre, runs `make install_odoo_<version>`, then
Odoo runs either under a systemd unit per workspace or in the foreground.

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
internal-authority certificates. A missing certbot, plugin or renewal timer
is reported with the install command for the distribution, offered to run.
**Renew certificates** runs `certbot renew`.

The Cloudflare DNS record entry creates or updates the A (and optionally
AAAA) record of each domain to the target's public address.

### Cloudflare API key

Three sources, the first one by default:

1. **`.ini` file**, `/etc/letsencrypt/erplibre/cloudflare.ini`, root:root
   0600, in the format of `certbot-dns-cloudflare`, read again by certbot at
   each renewal;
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
`EL_DEPLOY_ADMIN_PASSWD` (master password). Exit codes: 0 success, 1 failed
step, 2 invalid input, 3 missing dependency, 4 network unavailable.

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

From the menu, **Choose target** switches the session to the SSH host of
the SSH menu. With make:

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
  share its ticket;
- `tty` (SSH without passwordless sudo): each sudo step runs through
  `ssh -t` and asks for the password on the remote terminal; a secret file
  is first written 0600 as the SSH user, then installed with sudo.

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
