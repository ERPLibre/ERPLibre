<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->

<!-- [en] -->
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

<!-- [fr] -->
# Déploiement automatique local (deploy_local)

`script/deploy_local` déploie et configure des workspaces ERPLibre sur cette
machine ou sur un hôte SSH : Docker ou git clone, ports, workers et
queue_job, filtre de bases, vhost nginx, certificat SSL et enregistrement DNS
Cloudflare. Le même moteur sert trois interfaces :

- **TODO › Exécution › Déployer › Local › Déploiement automatique** : un menu
  click, une action par entrée, des questions avec valeurs par défaut ;
- l'entrée **Assistant** de ce menu : un formulaire Textual, toutes les
  questions en onglets, puis le plan avant toute exécution ;
- la ligne de commande `python3 -m script.deploy_local`.

Chaque action construit d'abord un **plan** : une liste numérotée d'étapes,
chacune avec sa commande, affichée secrets masqués, puis confirmée. Le même
plan s'exécute en local (`LocalRunner`) ou sur un hôte SSH (`SshRunner`) :
rien n'est installé sur l'hôte distant pour le piloter, le moteur n'y demande
que le `python3` du système (3.8 ou plus récent) quand il y est lancé
directement.

## Workspaces

Un workspace est un répertoire, `~/erplibre_<n>` par défaut. **Voir les
workspaces** les découvre sans registre, en lisant les vrais fichiers sous
les racines de recherche (`~/erplibre*` par défaut ; une autre racine
s'ajoute pour la session) : mode, versions d'Odoo et d'ERPLibre, image,
ports, workers, queue_job, dbfilter, domaines nginx, certificat et son
expiration, service systemd, et état réel (ports écoutés, conteneurs). Le
fichier `.erplibre-deploy.json` écrit dans chaque workspace déployé ne sert
qu'à distinguer le mode, la méthode de configuration et le service ; il ne
porte jamais de secret. Depuis le détail d'un workspace : démarrer, arrêter,
redémarrer, statut, journaux, ports, workers, dbfilter, nginx, SSL,
renouvellement, ou reconfigurer dans l'assistant.

Les ports sont vérifiés contre ceux déjà à l'écoute sur la cible et ceux
déclarés par les autres workspaces.

## Modes de déploiement

**Docker** — l'image publiée par défaut (l'étiquette du `docker-compose.yml`
du checkout) ; **Image Docker** liste les étiquettes de
`technolibre/erplibre` sur Docker Hub, la plus récente d'abord, une
étiquette d'une autre architecture étant marquée. Une construction locale
depuis le `docker/Dockerfile` du checkout est aussi proposée. Docker et
podman (rootless compris) sont détectés.

**git clone** — clone ERPLibre, lance `make install_odoo_<version>`, puis
Odoo tourne soit sous une unité systemd propre au workspace, soit au premier
plan.

### Deux méthodes de configuration (Docker)

Le `docker-compose.yml` généré est **statique** : il ne dépend que des choix
de structure et commence par un en-tête géré. Chaque réglage vit dans le
`.env` du workspace (mode 0600, il porte le mot de passe de la base) : une
reconfiguration ne modifie que le `.env` et lance `compose up -d`, et les
retouches faites à la main dans le fichier compose survivent. Un fichier
compose sans l'en-tête géré n'est jamais réécrit.

- **drapeaux docker-compose** : les options d'Odoo vont dans
  `ERPLIBRE_ODOO_ARGS` du `.env`, les canaux queue_job dans
  `ODOO_QUEUE_JOB_CHANNELS`. Cette méthode ne peut pas fixer de mot de passe
  maître : le gestionnaire de bases y est masqué (`--no-database-list`).
- **odoo.conf monté** : l'`odoo.conf` de l'image est copié dans le workspace
  et monté sur `/etc/odoo/odoo.conf` ; les options y sont écrites. Requise
  pour un mot de passe maître propre et pour un filtre de bases hors des
  caractères qu'une ligne de commande accepte.

En mode git, le fichier est le `config.conf` du workspace. Les ports du
conteneur ne changent jamais (8069/8072) : seuls les ports publiés sur l'hôte
bougent. Odoo 16 et plus reçoivent `gevent_port` en mode git.

## Workers

Soit saisis librement (workers, max_cron_threads, limit_memory_soft/hard,
limit_time_cpu/real, limit_request, tous validés), soit calculés par un
questionnaire : utilisateurs concurrents, CPU, RAM, base sur le même hôte,
autres instances d'Odoo sur l'hôte, part de requêtes lourdes, requêtes
longues. Le calcul suit la documentation d'Odoo (*Deploying Odoo › Builtin
server* : `workers = 2 × CPU + 1`, environ 6 utilisateurs concurrents par
worker, 80 % de requêtes légères d'environ 150 Mo et 20 % de lourdes
d'environ 1 Go) et les valeurs par défaut d'Odoo (`limit_memory_hard = 1,25 ×
soft`, `limit_request` 65536 dès Odoo 17, 8192 avant). Le résultat dit ce qui
l'a limité (CPU, RAM ou utilisateurs).

<!-- [common] -->
```
workers   = max(2, min(ceil(users / 6), min(2·CPU + 1, RAM_available / per_worker) − cron))
cron      = 1 up to 50 users, else 2
soft      = clamp(RAM_available / (workers + cron), 1 GiB, 2 GiB) ; hard = min(1.25 × soft, 2.5 GiB)
```

<!-- [en] -->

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

<!-- [fr] -->

### queue_job

L'activer ajoute `queue_job` à `server_wide_modules` et écrit les canaux de
`[queue_job]` (`root:N`, N environ la moitié des workers). L'hôte et le port
du jobrunner sont laissés à Odoo par défaut : il joint ainsi toujours l'Odoo
où il tourne (le port 8069 du conteneur, ou le `http_port` du workspace git) ;
ils ne se fixent que sur une réponse « avancé » explicite. Le jobrunner
surveille toutes les bases de son PostgreSQL quel que soit `dbfilter` :
quand plusieurs workspaces git partagent un PostgreSQL, définir `db_name`.

## Web : nginx, filtre de bases

Le vhost est généré avec les ports amont du workspace, `proxy_mode` actif, et
des noms préfixés `erplibre_dl_` (upstream, map, fichier) : plusieurs
workspaces coexistent entre eux et avec les vhosts de `script/nginx`.
`nginx -t` passe avant le rechargement ; en cas d'échec le vhost précédent
est restauré puis testé de nouveau. Un domaine **joker** propose
`dbfilter = ^%d$` (une base par sous-domaine) et
`server_name *.example.test example.test` ; sinon le filtre de bases est
libre et la liste des bases active ou non. Liste active, un mot de passe
maître est demandé et enregistré sous forme de hachage pbkdf2-sha512.

## Certificats SSL

| Mode | Comment |
|---|---|
| certbot DNS Cloudflare | défi DNS-01, prend en charge le joker `*.domaine` |
| certbot nginx | défi HTTP-01 par l'authentificateur nginx, `nginx -t` avant et après |
| Certificat existant | chemins du `fullchain` et du `privkey`, paire vérifiée |
| Auto-signé | `openssl`, 397 jours |
| Autorité interne | AC locale de `script/reverse_proxy/local_cert.py` ; son certificat public est publié pour l'importer dans les navigateurs |

certbot ne fait qu'**obtenir** les certificats (`certbot certonly`, crochet de
déploiement `systemctl reload nginx`) : seul le gabarit du vhost écrit les
lignes TLS, qu'un nouveau rendu ne perd donc jamais. HSTS reste désactivé
pour les certificats auto-signés et d'autorité interne. Un certbot, un
greffon ou un minuteur de renouvellement manquant est signalé avec la
commande d'installation de la distribution, proposée à l'exécution.
**Renouveler les certificats** lance `certbot renew`.

L'entrée Enregistrement DNS Cloudflare crée ou met à jour l'enregistrement A
(et AAAA au choix) de chaque domaine vers l'adresse publique de la cible.

### Clé API Cloudflare

Trois sources, la première par défaut :

1. **fichier `.ini`**, `/etc/letsencrypt/erplibre/cloudflare.ini`, root:root
   0600, au format de `certbot-dns-cloudflare`, relu par certbot à chaque
   renouvellement ;
2. **KeePass** : une entrée du coffre du TODO (`cloudflare_api_token` par
   défaut), écrite dans le `.ini` au moment de demander le certificat ;
3. **variable d'environnement** `CLOUDFLARE_API_TOKEN`, retirée de
   l'environnement une fois lue.

Le jeton n'est jamais dans une ligne de commande, un journal, un plan affiché
ni un fichier dont le mode n'est pas 0600 ; il n'atteint un processus que par
son entrée standard.

## Ligne de commande

<!-- [common] -->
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

<!-- [en] -->

Global options: `--ssh-host/--ssh-user/--ssh-port/--ssh-key` (SSH target),
`--dry-run`, `--json`, `--yes`, `--sudo-mode`. Plan kinds: `deploy`,
`configure`, `nginx`, `ssl`, `dns`, `service`, `renew`. Secrets come only
from the environment: `EL_DEPLOY_CF_TOKEN` (Cloudflare token),
`EL_DEPLOY_ADMIN_PASSWD` (master password). Exit codes: 0 success, 1 failed
step, 2 invalid input, 3 missing dependency, 4 network unavailable.

A configuration file is the JSON of the answers; missing fields take their
defaults. The assistant saves it in `private/deploy_local/<workspace>.json`
(mode 0600, without secrets).

<!-- [fr] -->

Options globales : `--ssh-host/--ssh-user/--ssh-port/--ssh-key` (cible
SSH), `--dry-run`, `--json`, `--yes`, `--sudo-mode`. Types de plan :
`deploy`, `configure`, `nginx`, `ssl`, `dns`, `service`, `renew`. Les secrets
ne viennent que de l'environnement : `EL_DEPLOY_CF_TOKEN` (jeton Cloudflare),
`EL_DEPLOY_ADMIN_PASSWD` (mot de passe maître). Codes de sortie : 0 succès,
1 étape en échec, 2 saisie invalide, 3 dépendance manquante, 4 réseau
indisponible.

Un fichier de configuration est le JSON des réponses ; les champs absents
prennent leur valeur par défaut. L'assistant l'enregistre dans
`private/deploy_local/<workspace>.json` (mode 0600, sans secret).

<!-- [common] -->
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

<!-- [en] -->

## SSH host

From the menu, **Choose target** switches the session to the SSH host of
the SSH menu. With make:

<!-- [fr] -->

## Hôte SSH

Depuis le menu, **Choisir la cible** bascule la session vers l'hôte SSH du
menu SSH. Avec make :

<!-- [common] -->
```bash
make ssh_deploy_local_workspaces SSH_HOST=hote.example.test
make ssh_deploy_local_plan  SSH_HOST=hote.example.test SSH_DEPLOY_CONFIG=cfg.json
make ssh_deploy_local_apply SSH_HOST=hote.example.test SSH_DEPLOY_CONFIG=cfg.json
make ssh_deploy_local SSH_HOST=hote.example.test DEPLOY_LOCAL_ARGS="service status /home/exemple/erplibre_1"
make ssh_deploy_local_remote SSH_HOST=hote.example.test DEPLOY_LOCAL_ARGS="workspaces"
make deploy_local_workspaces
make deploy_local_tags DEPLOY_LOCAL_ODOO=18.0
```

<!-- [en] -->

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

<!-- [fr] -->

`ssh_deploy_local_remote` lance le moteur du checkout distant (`SSH_PATH`)
avec le `python3` de l'hôte ; les autres cibles `ssh_deploy_local_*` lancent
le moteur de ce checkout contre l'hôte.

sudo, selon `--sudo-mode` (ou `SSH_SUDO_MODE`) :

- `nopasswd` : l'hôte permet sudo sans mot de passe, `sudo -n` partout ;
- `cached` (défaut en local) : `sudo -v` passe une fois dans le terminal, les
  étapes partagent son ticket ;
- `tty` (SSH sans sudo sans mot de passe) : chaque étape sudo passe par
  `ssh -t` et demande le mot de passe sur le terminal distant ; un fichier
  secret est d'abord écrit en 0600 par l'utilisateur SSH, puis installé avec
  sudo.

## Podman et rootless

podman et Docker rootless ne reçoivent jamais sudo (le stockage de root est
un autre magasin). `restart: unless-stopped` avec podman rootless exige
`podman-restart.service` activé et la persistance de l'utilisateur
(`loginctl enable-linger`) ; le plan le signale. Les images sont pleinement
qualifiées (`docker.io/…`), ce que podman exige sans terminal.

## Attention : `generate_config.sh` réécrit `config.conf`

`make config_gen_*` et `switch_odoo_*` (mode git) réécrivent `config.conf` en
entier : ports, `gevent_port`, workers, queue_job et le hachage du mot de
passe maître sont effacés. Relancer **Ports** et **Workers** ensuite ;
**Voir les workspaces** signale un `gevent_port` manquant.
