
# ERPLibre - Docker

Ces images sont préparées pour permettre une meilleure portabilité et reproductibilité des versions d'ERPLibre.

En raison du code croissant d'ERPLibre, cela pourrait aussi simplifier le développement.

NOTE : Ces Dockerfiles sont en développement actif pour le moment. Les incompatibilités entre les versions sont normales jusqu'à ce que l'interface soit stabilisée.

## Prérequis

- Connaissances de base avec Docker, Linux et bash
- Dernière version de Docker

## Représentation des fichiers

- Dockerfile.base : Ce Dockerfile représente la couche d'image Docker de base réutilisée par les autres couches enfants.
- Dockerfile.dev : Ce Dockerfile est spécialisé pour le développement.
- Dockerfile.prod{pkg,src} : Dockerfile.prod.\* est une image Docker spécialisée pour les systèmes de production. Dockerfile.prod.pkg réutilise les fichiers Debian officiels d'Odoo.com. Dockerfile.prod.src récupère le code source d'Odoo comme environnement d'exécution ERPLibre.

## Démarrage

Assurez-vous de démarrer le démon docker

```bash
systemctl start docker
```

### Construire les images docker

```bash
cd docker
docker build -f Dockerfile.base -t technolibre/erplibre-base:12.0 .
docker build -f Dockerfile.prod.pkg -t technolibre/erplibre:12.0-pkg .
```


`.venv.erplibre` est bâti sur le Python de l'image, celui d'Odoo, sans mise ni
pyenv. La construction s'arrête quand ce Python ne sait pas lire `script/`, ce
qui arrive avec une version d'Odoo dépréciée.

### Base Debian et architectures

`script/docker/docker_build.sh --odoo_<N>` construit Odoo 16 à 18 sur Debian
trixie et Odoo 12 à 15 sur bookworm, la dernière Debian qui ait une image
Python 3.7 ou 3.8. Chaque image existe pour amd64, arm64 et s390x :

- `--platform=amd64,arm64,s390x` nomme les architectures, celle de l'hôte par
  défaut. Une architecture étrangère tourne sous émulation QEMU, que
  `sudo bash script/install/install_container.sh --multiarch` installe avec
  buildx ; le script refuse une architecture non émulée ou que l'image Python
  ne publie pas, et `--print-platforms` liste celles qu'elle publie ;
- l'architecture de l'hôte garde l'étiquette sans suffixe, celle que lance
  `docker-compose.yml`, et les autres prennent `-<arch>` ; `--push` pousse
  chaque architecture avec son suffixe, puis fait de l'étiquette sans suffixe
  un manifeste qui les réunit, après un `docker login` ;
- **TODO › Exécution › Docker / Podman › Construire l'image d'une version
  d'Odoo** demande la version, les architectures et la sortie, et propose
  l'émulation quand elle manque.

wkhtmltopdf au Qt patché, le seul qui imprime en-tête et pied de page dans les
PDF d'Odoo, n'existe que pour amd64 et arm64 ; Debian trixie n'empaquette plus
du tout wkhtmltopdf. Une image s390x imprime ses rapports en HTML. Son client
PostgreSQL est celui de Debian, 17 sur trixie, le dépôt de PostgreSQL ne
publiant pas s390x : son `pg_dump` refuse un serveur PostgreSQL 18, si bien
qu'une sauvegarde depuis Odoo demande un serveur en version 17 au plus.

### Code gelé

L'image clone chaque dépôt sur le commit de son `freeze-revision`, et non sur
la tête de sa branche : deux constructions du même commit d'ERPLibre portent
le même code. Les gels des manifestes de la version d'Odoo active
s'appliquent, et ceux des fragments communs que liste `conf/git_manifest*.csv`,
comme `image_db` et les outils ; un projet sans `freeze-revision` arrête la
construction avant toute synchronisation, et il est nommé. Avancer un gel,
puis le commiter et le pousser, fait entrer un code plus récent dans une
image. `docker_build.sh --branches` construit une image de développement sur
les branches.

L'image porte aussi les modules extra, CybroOdoo et le reste du manifeste
extra de la version, comme l'installation de production du TODO avec modules
extra. `docker_build.sh --without_extra`, ou l'installation standard dans le
menu de construction du TODO, les laisse de côté.

### Exécuter ERPLibre avec Docker-Compose

Allez à la racine de ce projet git.

```bash
cd ERPLibre
docker compose -f docker-compose.yml up -d
```

### Paquets Python supplémentaires pour les addons

Un addon, ou un script d'ERPLibre, peut demander un paquet Python que l'image
n'a pas. Listez-les sur une ligne, séparés par des espaces, avec une version
quand elle compte ; une contrainte ne contient ni espace ni guillemet. Chaque
venv de l'image a sa liste : `PIP_EXTRA_REQUIREMENTS_ODOO` pour le venv d'Odoo,
celui qu'importent les addons, et `PIP_EXTRA_REQUIREMENTS_ERPLIBRE` pour
`.venv.erplibre`, celui des outils de `script/` :

```yaml
    environment:
      PIP_EXTRA_REQUIREMENTS_ODOO: "humanize pyotp==2.9.0 phonenumbers>=8.13,<9"
      PIP_EXTRA_REQUIREMENTS_ERPLIBRE: ""
```

À chaque démarrage, `docker/entrypoint_pip_extra.sh` installe chaque liste
avec le pip de son venv, puis lance Odoo sous `odoo` : le conteneur démarre en
root pour que chaque pip tourne sous le propriétaire de son venv,
l'`ERPLIBRE_CODE_OWNER` de la construction. Une exigence déjà satisfaite ne
télécharge rien. Une exigence que pip ne peut pas installer arrête le conteneur
avant Odoo, avec l'erreur de pip dans `docker compose logs`.

Root ne garde que les deux capacités dont setpriv a besoin (`cap_drop`,
`cap_add`), et `no-new-privileges` empêche Odoo d'en regagner une. Comme le
conteneur démarre en root, `docker exec` ouvre un shell root par défaut : un
fichier qu'il écrit dans le filestore ou dans `/etc/odoo` appartient à root, et
Odoo ne peut plus le modifier. Passez le compte :

```bash
docker compose exec -u odoo ERPLibre bash
```

### Une commande à chaque démarrage

`INIT_CMD` porte une commande shell que `docker/entrypoint.sh` lance dans un
bash de connexion à chaque démarrage, une fois que PostgreSQL répond et avant
Odoo, dans `/ERPLibre`, sous le compte qui fait tourner Odoo. Une commande qui
échoue arrête le conteneur avant Odoo, avec son erreur dans `docker compose
logs` ; le journal nomme l'étape, jamais la commande. Un paquet Python va
plutôt dans les listes `PIP_EXTRA_REQUIREMENTS_*` : lancé sous `odoo`, un pip
ne peut pas écrire dans un venv que la construction a laissé à root.

```yaml
    environment:
      INIT_CMD: "./script/my_startup.sh"
```

### Tirer le code depuis Odoo

`erplibre_info_git_fetch` fait le fetch et le tirage des clones git depuis
Odoo, ce qui demande deux choses au conteneur :

- le code et ses dépôts git appartiennent au compte qui fait tourner Odoo.
  L'image se construit avec `ERPLIBRE_CODE_OWNER=odoo`, la valeur par défaut ;
  `root` construit une image qu'Odoo ne peut pas réécrire, et
  `script/git/repo_pull.py` refuse ses clones en nommant leur propriétaire. Les
  images d'ERPLibre 1.6.0 et antérieures laissent le code à root :
  `script/update/docker_fix_erplibre_info_docker_erplibre_160.sh` ne prépare un
  tel conteneur que pour les instantanés d'`erplibre_info_git`, et son dernier
  message nomme la condition qui manque ;
- Odoo tourne avec une valeur de `--dev` :

```yaml
    command: odoo --dev=all
```

Écrivez le `=` : l'entrée de l'image ajoute ses arguments de base de données
après la commande, et un `--dev` seul prend le suivant, `--db_host`, pour
valeur. Odoo 18 ne lit `--dev` que sur la ligne de commande, une ligne
`dev_mode` d'`odoo.conf` est ignorée. `all` active `reload`, `qweb` et `xml`,
ce qui ralentit le serveur.

Un clone monté depuis l'hôte apporte ses fichiers, pas son git : le `.git`
d'un projet git-repo est un lien relatif vers `.repo/projects`, qui mène au
`.repo` du conteneur lui-même. Odoo charge les modules montés, mais un
instantané lit ce dépôt depuis l'image.

### Tryton 8.0 et ERPNext v16 avec Docker Compose

Deux fichiers compose lancent les images officielles, chacune épinglée par
empreinte (`dépôt:étiquette@sha256:…`) : une image reconstruite sous la même
étiquette ne change pas ce qui tourne.

- `docker-compose_tryton_8.0.yml` : `tryton/tryton:8.0` (trytond, tous les
  modules de la série et sao, servi par trytond) et `postgres:18`. Un service
  `init` d'un coup lance `trytond-admin -u <modules> --all
  --activate-dependencies -p` à chaque démarrage : il initialise la base la
  première fois et la met à jour ensuite ; puis `server` (gunicorn) et `cron`
  démarrent. Les modules sont ceux de `conf/supported_version_tryton.json`,
  sauf si `TRYTON_MODULES` en dit d'autres. À chaque démarrage, `init` repose
  aussi le mot de passe d'`admin` depuis le `.env`, et son adresse depuis
  `TRYTON_ADMIN_EMAIL` quand elle n'est pas vide : un changement fait dans
  Tryton est défait au `up` suivant. L'image vérifie que le domaine de
  l'adresse reçoit du courrier : une adresse de `example.com`, `.test` ou
  `localhost` fait échouer `init` et empêche `server` et `cron` de démarrer ;
  vide, par défaut, la base est créée sans adresse. L'image n'est publiée que
  pour amd64 ;
- `docker-compose_erpnext_16.yml` : `frappe/erpnext` à l'étiquette d'ERPNext
  de `conf/supported_version_erpnext.json`, MariaDB de la même série et deux
  redis. Les services sont ceux du `compose.yaml` de frappe_docker (étiquette
  `v5.0.0+f16`) avec ses surcharges `mariadb`, `mariadb-secrets`, `redis` et
  `noproxy` : configurator, backend, frontend, websocket, queue-short,
  queue-long et scheduler, plus le service `create-site` de son `pwd.yml`,
  qui crée le site une fois, au premier démarrage. Un site dont la création
  a été interrompue (`docker stop` ou `down` pendant le premier `up`) ne
  passe pas pour un site fini : `create-site` échoue et le nomme, à retirer
  avant de relancer. L'image ne porte que frappe et erpnext : les
  applications optionnelles (hrms, crm, payments) demandent une image
  construite avec frappe_docker.

Aucun mot de passe n'est écrit dans ces fichiers. Chacun vient d'un fichier
`.env` que git ignore, généré depuis son modèle :

```bash
python3 script/docker/compose_env.py docker/tryton.env.example
docker compose --env-file docker/tryton.env \
    -f docker/docker-compose_tryton_8.0.yml up -d

python3 script/docker/compose_env.py docker/erpnext.env.example
docker compose --env-file docker/erpnext.env \
    -f docker/docker-compose_erpnext_16.yml up -d
```

`compose_env.py` écrit `docker/tryton.env` ou `docker/erpnext.env` en mode
0600, donne à chaque `*_PASSWORD=` vide du modèle un secret aléatoire de 32
caractères hexadécimaux, affiche les noms qu'il a générés et jamais leurs
valeurs. Il ne réécrit jamais un fichier présent : une base déjà initialisée
dans un volume garde les mots de passe de sa création, donc ne supprimez le
`.env` qu'avec les volumes (`docker compose … down -v`). Compose copie chaque
mot de passe dans les conteneurs en fichier sous `/run/secrets` ; PostgreSQL
et MariaDB le lisent par leurs variables `*_FILE`, trytond-admin par
`TRYTONPASSFILE`, et `bench new-site` dans `common_site_config.json`, qui ne
le porte que le temps de la commande : `create-site` l'en retire à la fin, sur
échec et sur `docker stop` aussi, et un `create-site` tué par SIGKILL l'y
laisse jusqu'à son démarrage suivant, qui l'ôte d'abord. Aucun mot de passe
n'est dans la configuration d'un conteneur, que montre `docker inspect`, ni
sur une ligne de commande que le `ps` de l'hôte montre. À l'intérieur, les entrées des
images les exportent dans l'environnement de leurs processus, que lit
quiconque a `docker exec`.

Tryton répond sur `http://127.0.0.1:8000/` (utilisateur `admin`), ERPNext sur
`http://127.0.0.1:8080/` (utilisateur `Administrator`) : les ports n'écoutent
que sur la boucle locale. `TRYTON_BIND` / `ERPNEXT_BIND` et `TRYTON_PORT` /
`ERPNEXT_PORT` dans le `.env` le changent ; placez un proxy inverse TLS
devant avant de les ouvrir à un réseau. Le site que sert nginx est
`ERPNEXT_SITE`, quel que soit le nom d'hôte demandé.

Vérifier un fichier sans rien démarrer :

```bash
docker compose --env-file docker/tryton.env \
    -f docker/docker-compose_tryton_8.0.yml config --quiet
```

`script/docker/compose_digest.py` lit au Docker Hub l'empreinte de
l'étiquette de chaque image épinglée, l'index multi-architecture quand
l'image en publie un, et montre ce qui changerait ; `--apply` l'écrit, et
seules les lignes `image:` bougent. `--tag frappe/erpnext=v16.65.0` change
aussi l'étiquette, une fois que `script/erpnext/pin.py update --apply` a
changé l'épinglage natif ; une étiquette que le Hub ne publie pas encore garde
l'image telle quelle, et le dit. Quand le Hub ne rend pas d'empreinte pour
l'étiquette que porte déjà une image, Hub injoignable compris, rien n'est
écrit et le script sort en 2. Les images sans empreinte, comme celles
d'Odoo, ne sont pas touchées.

```bash
python3 script/docker/compose_digest.py
python3 script/docker/compose_digest.py --apply
```

### Diagnostic Docker-Compose

Afficher les informations docker-compose

```bash
docker compose ps
docker compose logs IMAGE_NAME
```

Afficher les informations docker

```bash
docker ps -a
docker volume ls
docker inspect DOCKER_NAME
```

Se connecter à un docker en cours d'exécution

```bash
docker exec -ti DOCKER_NAME bash
docker exec -u root -ti DOCKER_NAME bash
```

Commandes pour le débogage

```bash
docker run -p 8069:8069 --entrypoint bash -ti DOCKER_NAME
docker exec -ti DOCKER_NAME bash
docker exec -u root -ti DOCKER_NAME bash
docker run --name some-postgres -e POSTGRES_PASSWORD=mysecretpassword -e POSTGRES_USER=odoo -e POSTGRES_DB=postgres postgre

export
db_host = "host.docker.internal"

docker stats erplibre_ERPLibre_1
```

### Nettoyage

Supprimer tout le système

```bash
docker system prune -a
```

Supprimer une image docker

```bash
docker image prune
docker rmi $(docker images -q)
```

Supprimer les volumes de ce projet : toutes les bases, le filestore d'Odoo et
sa configuration, sans retour. La commande les liste, puis demande un `y` et
le nom du projet retapé ; toute autre réponse n'efface rien.

```bash
make docker_volume_clean
```

Supprimer les conteneurs

```bash
docker rm $(docker ps -a | grep -v IMAGE | awk '{print $1}')
```

Supprimer un volume

```bash
docker volume prune
```

# Changer le répertoire docker
Vous pouvez changer le répertoire docker en modifiant le fichier `/etc/docker/daemon.json`

```json
{
  "data-root": "/home/docker"
}
```

Et redémarrez le service docker. Vous pouvez supprimer ou déplacer tous les anciens emplacements de docker.

Ou

Ajoutez `--data-root /second_drive/docker` comme dans l'exemple suivant dans le fichier `/lib/systemd/system/docker.service` :

```
ExecStart=/usr/bin/dockerd --data-root /second_drive/docker -H fd:// --containerd=/run/containerd/containerd.sock
```

# Mettre à jour docker
Lors de la construction de votre docker avec le script
> make docker_build_odoo_18

Listez vos versions docker
> docker images

Vous devez pousser votre image docker et mettre à jour votre tag, comme 1.0.1 :
> docker push technolibre/erplibre:VERSION

# Diagnostic
Lorsque vous obtenez une erreur de module manquant, ou après une mise à jour, vous devez mettre à jour le fichier de configuration.
> make docker_exec_erplibre_gen_config