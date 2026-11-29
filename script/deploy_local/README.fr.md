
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

```
workers   = max(2, min(ceil(users / 6), min(2·CPU + 1, RAM_available / per_worker) − cron))
cron      = 1 up to 50 users, else 2
soft      = clamp(RAM_available / (workers + cron), 1 GiB, 2 GiB) ; hard = min(1.25 × soft, 2.5 GiB)
```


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


## Hôte SSH

Depuis le menu, **Choisir la cible** bascule la session vers l'hôte SSH du
menu SSH. Avec make :

```bash
make ssh_deploy_local_workspaces SSH_HOST=hote.example.test
make ssh_deploy_local_plan  SSH_HOST=hote.example.test SSH_DEPLOY_CONFIG=cfg.json
make ssh_deploy_local_apply SSH_HOST=hote.example.test SSH_DEPLOY_CONFIG=cfg.json
make ssh_deploy_local SSH_HOST=hote.example.test DEPLOY_LOCAL_ARGS="service status /home/exemple/erplibre_1"
make ssh_deploy_local_remote SSH_HOST=hote.example.test DEPLOY_LOCAL_ARGS="workspaces"
make deploy_local_workspaces
make deploy_local_tags DEPLOY_LOCAL_ODOO=18.0
```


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