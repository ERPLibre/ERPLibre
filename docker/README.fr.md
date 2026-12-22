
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

### Image de migration, toutes les versions d'Odoo

`script/docker/docker_build_migration.sh` construit
`docker/Dockerfile.migration` : un seul checkout sur Debian trixie qui porte
toutes les versions d'Odoo du catalogue, de 8.0 à 20.0, pour monter une base
de version en version avec la migration du TODO. Les installateurs du dépôt
y tournent eux-mêmes, sous un compte qui a sudo, comme sur un hôte où
`make install_odoo_all_version` a tourné ; une couche par version, si bien
qu'une construction en échec reprend à la version fautive.

- Le code est l'arbre du commit `HEAD`, en un seul commit sans historique
  sur la branche courante, passé en git bundle : une modification non
  commitée n'est pas dans l'image, rien de ce que git ne suit pas —
  `private/`, `tasks/`, une sauvegarde de client — ne peut y entrer, et un
  fichier retiré par un commit passé n'y revient pas par l'historique. Un
  fichier suivi sous `private/`, hors de ses trois fichiers publics, arrête
  la construction.
- Chaque dépôt est cloné sur son `freeze-revision`, sans son historique
  (`EL_REPO_DEPTH=1`) : la migration n'en lit aucun. Un `clone-depth` du
  manifeste l'emporte ; `--repo-depth=<N>` change la profondeur, et
  `--repo-depth=` garde l'historique complet. Les checkouts de travail créés
  dans le conteneur reçoivent la même profondeur.
- `--versions="12.0 18.0"` construit une image d'essai avec ces seules
  versions ; `--dry-run` affiche la commande docker.
- L'image complète des 13 versions occupe environ 60 Go décompressée,
  surtout les addons extraits et un venv par version ; `docker images` en
  affiche environ 76 Go avec le magasin d'images de containerd, qui garde
  aussi les couches compressées. La construction prend environ 80 Go de
  disque : le script s'arrête sous 100 Go libres sous la racine de Docker,
  seuil que change `--min-free-gb=<N>`.
- Firefox ESR et geckodriver y sont pour le rapport HTML, la migration
  coupant le réseau des processus d'Odoo.

```bash
make docker_build_migration
./script/docker/docker_run_migration.sh --backups=/chemin/des/sauvegardes
```

Les deux scripts trouvent le socket de Docker rootless quand `DOCKER_HOST`
n'est pas posé. Sous Docker rootless, le compte de l'image n'est pas l'uid
de l'hôte qui l'a construite : l'uid N du conteneur y est le N-ième uid
subordonné du compte du démon (`/etc/subuid`). `docker_run_migration.sh`
donne alors à cet uid, et à lui seul, la lecture du dossier des sauvegardes
par une ACL (`setfacl u:<uid>:rX`, récursive et par défaut), l'annonce
d'abord et dit comment la retirer ; `--no-acl` s'en passe. Le compte ne
peut pas être root : PostgreSQL refuse d'y tourner.

La sauvegarde finale de chaque migration arrive sur l'hôte, dans le dossier
que donne `--output=<dossier>` (par défaut `private/image_db/` de ce
checkout), monté comme `private/image_db/` du conteneur ; sous Docker
rootless, le même uid y reçoit l'écriture (`u:<uid>:rwX`). La migration
affiche son chemin absolu à la fin, et le rapport HTML le montre.

Les sauvegardes sont en lecture seule sous `/backups`, lues par un compte à
l'uid de qui a construit l'image : une sauvegarde en 0600 d'un autre compte
de l'hôte lui reste illisible. Rapports, archives, bases restaurées et leur
filestore, préférences du TODO restent dans des volumes nommés ; les
checkouts de travail ne durent qu'une session. Le compose assouplit seccomp
et AppArmor, sans quoi `unshare` ne peut pas couper le réseau de la
migration ; Ubuntu 23.10 et suivantes demandent en plus, sur l'hôte,
`sysctl kernel.apparmor_restrict_unprivileged_userns=0`, et le conteneur dit
au démarrage si la coupure fonctionne. Odoo ne répond qu'au `127.0.0.1:8069`
de l'hôte ; Odoo 20 demande `--http-interface=0.0.0.0` pour y être joint.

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