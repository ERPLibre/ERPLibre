
# Déploiement automatique (deploy_local)

`script/deploy_local` déploie et configure des workspaces ERPLibre sur cette
machine ou sur un hôte SSH : Docker ou git clone, ports, workers et
queue_job, filtre de bases, vhost nginx, certificat SSL et enregistrement DNS
Cloudflare. Le même moteur sert trois interfaces :

- **TODO › Exécution › Déployer › Déploiement automatique** : un menu click
  qui demande d'abord sur quelle machine exécuter, puis propose une action
  par entrée, des questions avec valeurs par défaut ;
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
déclarés par les autres workspaces. Un répertoire qui porte déjà un workspace
de l'autre mode (un checkout git pour un déploiement Docker, ou l'inverse) est
refusé : choisir un autre répertoire.

## Modes de déploiement

**Docker** — l'image publiée par défaut (l'étiquette du `docker-compose.yml`
du checkout) ; **Image Docker** liste les étiquettes de
`technolibre/erplibre` sur Docker Hub, la plus récente d'abord, une
étiquette d'une autre architecture étant marquée. Une construction locale
depuis le `docker/Dockerfile` du checkout est aussi proposée ; sur un hôte
SSH, elle demande un checkout ERPLibre existant de cet hôte, qui n'est pas le
répertoire du workspace. La construction parle à Docker comme les étapes
compose : par sudo quand l'utilisateur n'a pas accès au socket de Docker, avec
`DOCKER_HOST` quand la sonde en a trouvé un. Docker et podman (rootless
compris) sont détectés.

**git clone** — clone ERPLibre, lance `make install_odoo_<version>`, puis
Odoo tourne soit sous une unité systemd propre au workspace, soit au premier
plan. **Installer les dépendances système de compilation (make install_os)**
ajoute entre le clone et l'installation une étape qui lance la commande de
`make install_os` (`script/version/update_env_version.py --install`) par
`python3`, sans make, qu'elle pose elle-même : les scripts de distribution de `script/install/` posent le compilateur, les
en-têtes de Python et les bibliothèques contre lesquelles pip compile, dont
une arch sans wheel précompilé (s390x) ne peut se passer. L'étape tourne
dans le terminal, où sudo demande son mot de passe. La case est cochée par
défaut quand les sondes trouvent gcc, make ou les en-têtes de Python
absents, ou ne savent pas le dire, et décochée quand les trois sont
présents ; décochée avec un outil absent, la vue d'ensemble garde un 🔶 qui
le nomme. Le menu du terminal pose la même question, son défaut lu sur la
cible par une sonde courte.
Un nouveau déploiement par-dessus un workspace existant redémarre son unité
systemd, pour qu'Odoo relise le nouveau `config.conf` (ports, réglages,
`proxy_mode`).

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

Un nouveau workspace Docker dont le gestionnaire de bases est masqué, sans
nom de base ni filtre de bases, reçoit le nom de son répertoire pour `db_name`
(`--database`, ou `db_name` de `odoo.conf`) : son conteneur PostgreSQL démarre
vide, et Odoo crée cette base à son premier démarrage, sans données de
démonstration (`--without-demo=all`, ou `without_demo = all`). Son identifiant
est `admin`, mot de passe `admin` : le changer à la première connexion, avant
que le domaine soit public. Les avertissements du plan nomment la base et le
disent. Un redéploiement par-dessus un workspace existant garde ses
bases et n'impose aucun nom.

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

Sur un hôte sans nginx, le plan l'installe avant le premier `nginx -t` :
apt (après `apt-get update`, sans question), dnf, pacman ou zypper, puis
`systemctl enable nginx`. L'onglet **Web** de l'assistant ne montre
**Installer nginx** que lorsque les sondes trouvent nginx absent, cochée par
défaut ; décochée, le plan laisse nginx de côté et la vue d'ensemble garde
un 🔶. Le `nginx.conf` du paquet d'Arch n'inclut aucun répertoire de vhosts :
le plan dit d'ajouter la ligne d'inclusion. Sans gestionnaire de paquets
connu, la vue d'ensemble bloque et le plan est refusé.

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
pour les certificats auto-signés et d'autorité interne. Un certbot ou le
greffon du mode choisi manquant est installé par le plan avant la première
étape certbot (le certbot de snap reçoit le greffon Cloudflare par snap ; la
famille RHEL les prend dans EPEL), et un certbot que le plan installe voit
son minuteur de renouvellement activé. Le minuteur manquant d'un certbot
déjà là est signalé avec sa commande, proposée à l'exécution.
**Renouveler les certificats** lance `certbot renew`.
En mode certbot nginx, tant que le certificat n'existe pas, un vhost du port
80 sert le défi et rend 503 partout ailleurs. Quand il a remplacé le vhost
d'un site déjà servi en HTTP, un certbot en échec remet ce vhost en place et
recharge nginx ; un vhost de défi neuf reste.

L'entrée Enregistrement DNS Cloudflare crée ou met à jour l'enregistrement A
(et AAAA au choix) de chaque domaine vers l'adresse publique de la cible.

### Clé API Cloudflare

Trois sources, la première par défaut :

1. **fichier `.ini`**, `/etc/letsencrypt/erplibre/cloudflare.ini`, root:root
   0600, au format de `certbot-dns-cloudflare`, relu par certbot à chaque
   renouvellement. Il porte une ligne, `dns_cloudflare_api_token = <jeton>`,
   pour un jeton API doté de la permission Zone › DNS › Modifier. Un jeton
   tapé dans l'assistant (champ masqué) ou au terminal quand le fichier
   manque, ou donné à la ligne de commande dans `EL_DEPLOY_CF_TOKEN`, le
   fait écrire par le plan ; vide, le plan vérifie qu'il existe ;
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
`EL_DEPLOY_ADMIN_PASSWD` (mot de passe maître). Avec la source `ini` d'un
certificat DNS, `EL_DEPLOY_CF_TOKEN` fait écrire le `.ini` par le plan (créé
ou remplacé, comme pour un jeton tapé dans l'assistant) ; sans elle, le plan
vérifie le fichier, et une mise à jour d'enregistrement DNS y lit son jeton
avec sudo, après avoir pris le ticket sudo au terminal en mode `cached` sur
cette machine (pas sur une cible SSH).
Codes de sortie : 0 succès, 1 étape en échec, 2 saisie invalide,
3 dépendance manquante, 4 réseau indisponible.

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

En entrant, le menu demande sur quelle machine exécuter : cette machine ou
une machine distante (SSH), saisie à la main ou choisie parmi les alias de
`~/.ssh/config` (le défaut quand le fichier en déclare), plus la cible SSH
courante quand la session en a une. La connexion SSH maîtresse s'y ouvre,
dans le terminal ; une connexion refusée repose la question, Ctrl+C revient
au menu Déployer. **Changer de cible** (entrée 3) pose la même question sans
quitter le menu ; là, Ctrl+C garde la cible courante. Choisir l'hôte ne
demande aucun chemin. Avec make :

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
  étapes partagent son ticket. Pendant le plan, `sudo -n -v` le prolonge
  chaque minute sans jamais rien demander : une longue étape sans sudo
  (`make install_odoo_*`, `docker build`) ne le laisse pas expirer avant
  les étapes sudo suivantes ;
- `tty` (SSH sans sudo sans mot de passe) : chaque étape sudo passe par
  `ssh -t` et demande le mot de passe sur le terminal distant, sans limite
  de temps pendant la saisie (Ctrl-C l'arrête) ; un fichier secret est
  d'abord écrit en 0600 par l'utilisateur SSH, puis installé avec sudo.

En root (en local, ou `root` comme utilisateur SSH), les étapes
privilégiées passent sans sudo : un hôte sans le paquet sudo convient
aussi. Le retour arrière d'un vhost vérifie sa sauvegarde et la remet en
place dans la même commande : un sudo refusé ne retire jamais le vhost.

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


## Sécurité : pare-feu et fail2ban

**Configurer › Déploiement - Pare-feu** et **Déploiement - fail2ban**
(aussi depuis le détail d'un workspace, l'onglet **Sécurité** de
l'assistant et les commandes `firewall` et `fail2ban`) configurent l'hôte, et
non un workspace. Chaque plan montre les règles et les fichiers avant toute
exécution ; l'appliquer de nouveau ne change rien.

### Pare-feu

L'outil est détecté : ufw (Debian, Ubuntu), firewalld (Fedora, RHEL), ou
nftables avec une table dédiée (Arch, ou à défaut des autres) ; l'un des trois
peut être forcé, et un paquet manquant est installé. Sur un hôte qui n'en a
aucun, le gestionnaire de paquets le choisit : apt → ufw, dnf → firewalld,
pacman et zypper → nftables. Dans l'onglet **Sécurité** de l'assistant, une
ligne sous chaque case nomme l'outil que le plan installera et activera. L'entrée est refusée par
défaut (ufw `default deny incoming`, une politique `drop` dans notre chaîne
nftables, le rejet propre à la zone par défaut avec firewalld). Seul le
nécessaire est ouvert : SSH, 80/443 quand nginx sert un workspace, les ports
Odoo d'un workspace servi sans nginx. Les ports Odoo (http,
longpolling/gevent) d'un workspace derrière nginx sont fermés.

Nos règles se reconnaissent par construction, si bien que les retirer ne
touche à rien d'autre :

- ufw : chaque règle porte le commentaire
  `erplibre:<rôle>:<action>:<proto>/<port>:<source>` et passe devant les
  autres (`ufw prepend`, ufw 0.36 ou plus récent). ufw compare les règles par
  leur sens (protocole, port, source) : une règle de l'administrateur
  équivalente à la nôtre, de même action, est gardée et notée, jamais
  renommée ni supprimée ; d'action différente, le plan s'arrête. Une règle
  gardée reste sous les nôtres : quand l'une des nôtres, insérée au-dessus,
  l'annulerait (un accès SSH pour un réseau sous le refus SSH ERPLibre), le
  plan s'arrête et nomme la règle à supprimer à la main ;
- firewalld (0.9 ou plus récent) : un seul objet policy `erplibre`, de
  priorité -100, dans un fichier à lui ;
- nftables : une seule table `inet erplibre`, chargée depuis
  `/etc/erplibre/firewall.nft` par l'unité `erplibre-firewall.service`.

`/etc/erplibre/firewall.json` garde ce qui a changé hors de ces objets
(l'outil activé par nous, ou installé par nous quand il manquait, la
politique d'entrée d'avant, les règles étrangères gardées). Le retrait
désactive un outil activé ou installé par nous, jamais celui que
l'administrateur avait activé.

**Docker.** Un moteur rootful (Docker, Podman avec netavark) publie ses ports
par DNAT et FORWARD : ni ufw, ni firewalld, ni une règle INPUT ne les
filtrent. Un workspace Docker derrière nginx se publie donc sur 127.0.0.1
(`ERPLIBRE_BIND` de son `.env`, le plan le redémarre) ; un workspace rootful
sans nginx vaut un avertissement, la chaîne `DOCKER-USER` étant citée, jamais
gérée. Un moteur rootless ouvre de vraies sockets de l'hôte, que les règles
filtrent.

**Limiter SSH à certaines adresses** est désactivé par défaut. Activé, seules
les adresses ou réseaux donnés (validés, chevauchements fusionnés) atteignent
SSH : le plan refuse une liste qui laisserait dehors l'adresse du client SSH
courant, et le menu rappelle de la garder.

**La garde SSH.** Le port SSH réellement écouté (`sshd -T`, `ss`) est ouvert
avant que l'entrée soit refusée. Sur une cible SSH, avant le premier
changement (installation de paquet comprise), le plan écrit un instantané et
un script de remise en état, puis l'arme deux fois : un minuteur transitoire
(`systemd-run --on-active`, 5 minutes, 10 quand sudo demande un mot de passe
à chaque étape) et une unité de démarrage persistante
`erplibre-firewall-guard.service`, car un redémarrage tue le minuteur. Après
les changements, une NOUVELLE connexion SSH, sans la connexion maîtresse
partagée, confirme l'accès (une authentification refusée prouve quand même
que le port est joignable) et désarme la garde. Elle garde la famille
d'adresses (IPv4 ou IPv6) de la session courante, sauf à travers un
`ProxyJump` ou un `ProxyCommand`, ou quand ce poste n'a pas de route dans
cette famille (NAT64). Une étape en échec entre l'armement et la
confirmation déclenche aussitôt la remise en état. Le script
de remise en état laisse un marqueur `fired` : un désarmement qui le trouve
échoue et rien n'est enregistré. Sur une cible locale atteinte par SSH,
l'opérateur confirme depuis une nouvelle session SSH ; à une console locale,
il n'y a pas de garde. Un shell root (`sudo -i`, `su -`) perd
`SSH_CONNECTION` : une session distante listée par `who` compte quand même
comme SSH.

Tant qu'une garde est en attente, tout nouveau plan de pare-feu est refusé :
son instantané est la seule base saine. **Annuler maintenant** la déclenche
sur-le-champ. Verrouillé dehors, la même remise en état se lance depuis la
console de l'hébergeur :

```bash
sudo sh /etc/erplibre/firewall-rollback.sh
```


### fail2ban

Prisons : **sshd**, une prison de **connexion Odoo** par workspace, **nginx**
(`nginx-botsearch`, `nginx-http-auth`, et `nginx-limit-req` quand un vhost
porte `limit_req`) et **recidive** (bannissement d'une semaine des
récidivistes, sur tous les ports). Valeurs par défaut : 5 essais en 10
minutes, 1 heure de bannissement ; toutes modifiables. L'action de
bannissement suit le pare-feu actif (`ufw`, `firewallcmd-ipset`,
`nftables-*`, sinon `iptables-*`). Avec firewalld, `firewallcmd-rich-rules`
n'est jamais employé : ses règles vont dans la zone par défaut, après la
politique ERPLibre qui accepte la première. L'action `ufw` demande fail2ban
1.0.1 ou plus récent (`ufw prepend`) : les précédents bannissent par
`ufw insert 1`, que ufw refuse pour une adresse IPv6 au-dessus des règles
IPv4 d'ERPLibre ; `iptables-*` bannit alors à sa place, comme tant que la
version de fail2ban est inconnue (pas encore installé). fail2ban 0.10 ou plus
récent.

Le filtre Odoo lit `Login failed for db:… login:… from <adresse>` (Odoo 12 à
18), ancré en fin de ligne pour qu'un identifiant saisi `x from 192.0.2.10`
ne puisse pas détourner un bannissement ; il ne résout jamais de nom. Odoo
journalise l'identifiant tel que saisi, sauts de ligne compris, et fail2ban
lit ligne par ligne : un identifiant qui finit par `from <adresse>` et un saut
de ligne écrit encore une ligne semblable à un vrai échec. Lister dans
`ignoreip` les adresses qui ne doivent jamais être bannies. Sa source de
journal dépend du mode :

| Mode | Journal d'Odoo lu par la prison |
|---|---|
| git, unité systemd | le journal de l'unité (`journalmatch`), ou le `logfile` de sa configuration |
| git, premier plan | `logfile = /var/log/erplibre/<nom>-<empreinte>/odoo.log`, posé par le plan |
| Docker | le pilote de journal `journald` du conteneur, `journalmatch` sur son étiquette |

Un `log_level` ou un `log_handler` qui masque les connexions échouées reçoit
`odoo.addons.base.models.res_users:INFO` en plus dans `log_handler`.

Une prison Odoo n'existe que là où l'adresse journalisée est sûre : derrière
nginx avec `proxy_mode` actif et les ports Odoo injoignables sans nginx
(liés à 127.0.0.1 ou fermés par le pare-feu), ou un workspace git sans nginx
ni `proxy_mode`. Elle est sautée, avec la raison, pour un workspace Docker
sans nginx, un workspace dont les ports Odoo restent joignables en
contournant nginx, et quand les sites passent par un proxy de CDN comme
Cloudflare en mode proxifié (les prisons nginx sont alors sautées aussi) :
une telle prison bannirait l'adresse de nginx ou du CDN, ou une adresse
forgée dans `X-Forwarded-For`. Le plan propose d'activer `proxy_mode` et de
poser la source de journal, puis redémarre les workspaces listés.

Chaque `ignoreip` géré commence par `%(known/ignoreip)s`, qui garde la liste
blanche de l'administrateur, puis porte localhost, l'adresse du client SSH
qui pilote le déploiement (jamais bannie) et les adresses données.

Fichiers gérés, chaque réglage dans la section de sa prison, jamais dans
`[DEFAULT]` : `jail.d/erplibre.conf` (sshd, nginx, recidive),
`jail.d/erplibre-odoo-<nom>.conf`, `filter.d/erplibre-odoo.conf` et
`fail2ban.d/erplibre.local` (la seule durée de purge de la base, quand
recidive bannit plus longtemps). `fail2ban-client -t` passe avant le
rechargement ; en cas d'échec, les fichiers précédents sont restaurés.
**État** liste les prisons et les adresses bannies, **Débannir une IP** en
libère une, d'une prison ou de toutes.

### Ligne de commande et make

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


`plan deploy` et `apply deploy` acceptent aussi des objets `"firewall"` et
`"fail2ban"` dans le fichier de configuration ; `plan firewall --config
cfg.json` lit l'objet `"firewall"` du fichier (sinon le fichier entier), et
de même pour `fail2ban`. Les drapeaux priment sur le fichier. **Voir les
workspaces** montre l'état du pare-feu et de fail2ban de l'hôte, avec une
alerte quand un port Odoo reste joignable alors que nginx est devant.


## Sondes, suivi et vérification externe

### Assistant sur cette machine ou un hôte SSH

L'**Assistant** travaille sur la cible de la session, choisie en entrant
dans le menu ou par **Changer de cible** : la question, la connexion SSH
maîtresse et tout mot de passe passent par le terminal, avant l'ouverture de
Textual (une invite de mot de passe SSH ou sudo casserait l'écran). Son
propre bouton **Changer de cible** pose la même question dans le terminal.
Reconfigurer un workspace garde son hôte : **Changer de cible** est alors
désactivé.

Les sondes tournent ensuite dans le terminal, une ligne de progression par
étape, et le formulaire s'ouvre avec leurs résultats. Chaque sonde est
bornée dans le temps, ne pose aucune question, ne lance aucun sudo
interactif (`sudo -n` seulement) et répond « inconnu » plutôt que d'échouer.
Au pire, chaque étape à sa borne : environ 5 minutes avant l'ouverture du
formulaire la première fois, environ 4 min 20 s pour une nouvelle sonde (les
étiquettes Docker Hub se lisent une fois par session) ; quelques secondes
d'ordinaire.

| Catégorie | Ce qui est sondé |
|---|---|
| Hôte | arch, distribution, noyau, `hostnamectl`, CPU, RAM, disque libre du répertoire cible, mode sudo, outils et versions (git, python3, docker/podman, nginx, certbot et son greffon Cloudflare, fail2ban, outils de compilation), ports à l'écoute |
| Versions | versions Odoo/ERPLibre des workspaces existants, version de Docker, versions d'Odoo proposées par la branche choisie |
| Branche git | `git ls-remote --heads` depuis cette machine, existence de la branche choisie, une branche pour l'arch de l'hôte |
| DNS et Cloudflare | jeton valide, zone accessible, enregistrement A/AAAA actuel contre l'adresse publique de l'hôte |
| Coffre KeePass | le coffre du TODO présent et lisible, l'entrée du jeton quand aucun mot de passe n'est requis |
| Outils IA | `claude` et `opencode` sur l'hôte |
| Sécurité | pare-feu, fail2ban et ses prisons, SELinux ou AppArmor, `PasswordAuthentication`/`PermitRootLogin` de sshd, mises à jour automatiques |
| Accès externe | depuis cette machine : HTTPS répond avec un certificat valide, ports Odoo injoignables, SSH joignable |

Le jeton Cloudflare d'une sonde ne vient que de ce qui ne pose aucune
question : la variable d'environnement, un coffre KeePass déjà ouvert ou
ouvrable avec le mot de passe configuré, ou le cache de la session. Il n'est
jamais affiché. Une source `.ini` n'est pas lue par une sonde, seule sa
présence est vérifiée.

### Architecture et branche git

Le champ **Branche** est un choix parmi les branches du dépôt, saisie libre
toujours possible. Sur un hôte dont l'arch n'est ni amd64 ni arm64 (s390x,
par exemple), une branche dont le nom porte l'arch est suggérée et
présélectionnée, avec un avertissement si la branche choisie ne la mentionne
pas. Quand Docker Hub n'a aucune image publiée pour l'arch, le mode git est
présélectionné pour un nouveau workspace, et le mode Docker avec l'image
publiée est bloqué (une construction locale reste possible).

Changer la branche d'un workspace git existant est une étape du plan,
`git-switch` : récupération de la branche, puis `git switch`. Un arbre
modifié la fait échouer avant tout autre changement (ni `--force`, ni
remisage) ; l'étape d'installation qui suit réinstalle pour la nouvelle
branche.

### Vue d'ensemble du formulaire

Un volet **Vue d'ensemble**, toujours visible, donne à chaque section (cible,
mode, branche, ports, workers, web, SSL/DNS, sécurité, plan) un état et ce
qu'il reste à remplir : ✅ complet, 📝 données manquantes, 🔶 avertissement,
❌ bloquant, ➖ sans objet. Il suit chaque réponse saisie. Tant qu'un ❌
subsiste, le plan n'est pas construit et **Exécuter** reste désactivé.
L'onglet **Sondes** liste chaque résultat de sonde.

Ce que le plan installe de lui-même s'affiche en ligne ✅ sous sa section :
nginx (Web), certbot et son greffon (SSL/DNS), l'outil de pare-feu et
fail2ban (Sécurité). Un outil manquant dont la case est décochée reste un 🔶
qui dit où la cocher ; la cocher change aussitôt la ligne en ✅.

Sous 120 colonnes, la vue d'ensemble devient une bande d'une ligne au-dessus
des onglets, qui gardent toute la largeur ; la touche `o` montre ou cache la
vue d'ensemble détaillée dans les deux dispositions.

**Relancer les sondes** et **Changer de cible** ferment l'écran, refont les
sondes ou la cible dans le terminal, et rouvrent l'assistant avec les
réponses déjà saisies. Seules les réponses modifiées sont gardées (jamais le
mot de passe maître) ; le reste est recalculé pour la nouvelle cible, et
CPU, RAM et adresses DNS sont relus quand la cible change.

### Workspaces trouvés et sécurité reportée

Les workspaces se cherchent par défaut sous `~/erplibre*` et
`~/git/erplibre*`, chemins physiques, le checkout en cours exclu sur cette
machine. Un répertoire trouvé seulement sous `~/git/erplibre*` sans le
marqueur du déploiement est **non géré** : listé avec `(unmanaged)`, jamais
compté pour les ports ni les workers, ni configuré, pare-feu et fail2ban
compris. Nommer explicitement les motifs par défaut (`--root
'~/git/erplibre*'`, `DEPLOY_LOCAL_ROOT`) garde cette règle ; toute autre
racine, le répertoire parent ou le chemin du clone lui-même, rend géré ce
qu'elle trouve. `--root` (répétable) et
`--depth` changent la recherche de `workspaces`, `plan`, `apply`, `ports`,
`firewall`, `fail2ban` et `probe` ; la racine choisie dans le menu vaut pour toute la session, pare-feu et fail2ban compris, et se
réinitialise quand la cible change.

Le pare-feu et fail2ban ne rouvrent jamais ce qu'une recherche plus étroite
ne voit pas : les ports Odoo fermés d'un workspace non vu restent fermés
(retenus par chemin dans l'état du pare-feu), et sa prison Odoo est gardée
(retenue par chemin dans l'en-tête du fichier de prison), chacun avec un
avertissement. Une prison dont le fichier journal n'existe plus est retirée.
`--forget CHEMIN` abandonne un chemin reporté ; le menu les liste et le
demande, oui par défaut quand le répertoire n'existe plus.

### Entrées du menu et ligne de commande

**Déploiement - Inspecter l'hôte (sondes)** (entrée 23) affiche les
sondes de la cible de la session ; **Déploiement - Vérifier l'accès
externe** (entrée 24, et entrée 15 du détail d'un workspace) vérifie depuis
cette machine que HTTPS répond, que les ports Odoo sont fermés et que SSH est
joignable — un groupe de sécurité de nuage fermé s'y révèle. Après un
déploiement avec nginx et un domaine, l'assistant propose cette
vérification.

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


`probe` rend un code non nul quand `--config` est donné et que le suivi
porte un point bloquant ; `check-external`, quand une vérification externe
est bloquante. La CLI ne prend le jeton Cloudflare que dans
`EL_DEPLOY_CF_TOKEN` (pas de KeePass). Avec `SSH_CONFIG=1`, chaque cible
`ssh_deploy_local_*` prend l'alias : utilisateur, port et clé viennent
du bloc `Host` de l'alias, et `SSH_USER`/`SSH_PORT` ne passent que donnés
explicitement (`--ssh-config` pour le moteur, `ssh` seul pour
`ssh_deploy_local_remote`). `check-external` n'attend les ports Odoo d'un
`--workspace` fermés que derrière nginx ; sur cette machine, il ne vérifie
SSH sur le port 22 que si quelque chose y écoute. Les motifs de `DEPLOY_LOCAL_ROOT` passent cités, si bien que
`~` et `*` se développent sur l'hôte cible, pas dans le shell de la recette.