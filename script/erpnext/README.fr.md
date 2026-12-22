
# ERPNext

ERPLibre installe et fait tourner [ERPNext](https://erpnext.com/) sur le
cadriciel [Frappe](https://frappe.io/framework), à côté d'Odoo. La série
prise en charge est la **v16**. Tout est épinglé dans
`conf/supported_version_erpnext.json` : les étiquettes de `frappe` et
d'`erpnext` avec le commit que chacune désigne, celles des applications
optionnelles (`hrms`, `crm`, `payments`), la version de `frappe-bench`, les
versions de Python, de Node et de yarn, la version de MariaDB sur laquelle
Frappe teste la série, les dépôts git que l'installation clone en plus des
applications, les archives que yarn télécharge de GitHub, et les outils `uv`
et `nvm` avec leur sha256. Ajouter une série plus tard, c'est une entrée de
plus sous `series`.

Depuis TODO :

- **Installation › ERPNext** installe une instance : native de
  développement, native de production derrière un mandataire inverse ou
  directe, ou le fichier compose épinglé de docker/ (voir
  `docker/README.fr.md`) ; les applications optionnelles
  sont demandées ;
- **Exécution › ERPNext** regroupe les outils des instances par section :
  - **Instances** : installer, démarrer, arrêter, redémarrer, état,
    journal, ouvrir la page web, montrer l'identifiant et le mot de passe
    d'administration ;
  - **Maintenance** : relever l'épinglage, y monter une instance, santé et
    sécurité, intégrité contre l'épinglage, sauvegarder, restaurer une
    sauvegarde ;
  - **Inventaire** : lister les instances, en retirer une, trouver les
    installations ici ou par SSH ;
  - **Conteneurs** : démarrer, arrêter, état et dernières lignes du journal
    du compose.

Chaque entrée de TODO lance un script de ce dossier avec ses paramètres ;
chaque script se lance aussi seul. Une instance de production derrière un
mandataire inverse ne répond que sur 127.0.0.1 : une fois installée, le
menu affiche la ligne `script/nginx/deploy_nginx_and_certbot.py` qui écrit
son site nginx, à compléter du domaine et du fichier du site.

Avec Podman, le compose démarre par docker-compose quand il est
installé (podman compose le préfère). podman-compose lit les mots de
passe du fichier compose en secrets d'environnement, dans son propre
environnement, que le menu remplit depuis le `.env` : les versions
jusqu'à la 1.6.0 ne les prennent pas en charge, et sudo vide cet
environnement ; le menu refuse donc les deux et nomme docker-compose.

## Scripts

| Script | Rôle |
|--------|------|
| `install_native.py` | Installe une instance de développement : MariaDB, Python par uv, frappe-bench, Node et yarn par nvm, un bench sur les étiquettes épinglées, le site, les données de démonstration, une unité systemd utilisateur qui lance `bench start` ; avec `--mode prod`, une instance de production |
| `native_prod.py` | Les étapes de la production : compte système, dossiers sous `/opt`, ressources de production, planificateur, sept unités du système |
| `run.py` | `start`, `restart`, `stop`, `status`, `logs` d'une instance ; `start` laisse en place un serveur qui répond déjà, `restart` remplace toujours les processus |
| `pin.py` | `show` l'épinglage, `update` frappe, erpnext et les applications optionnelles à leurs dernières étiquettes compatibles de la série (essai à blanc sans `--apply`) |
| `backup.py` | `create` une archive d'une instance (`bench backup --with-files` : vidage de la base, fichiers publics et privés, `site_config.json`, manifeste avec commits et sha256), `list` les archives, `restore` l'une d'elles (voir `restore.py`) |
| `restore.py` | Restaure une archive sur une instance inscrite, la même ou une autre, après une sauvegarde de sûreté, puis `bench migrate` |
| `upgrade.py` | Monte une instance aux étiquettes épinglées de sa série, sauvegarde d'abord, retour arrière sur échec |
| `doctor.py` | Bilan de santé : services, redis, MariaDB, ping, site par défaut, applications et commits, secrets, disque, planificateur et nginx en production |
| `fleet.py` | `list` les instances, `remove` l'une d'elles (unités, base et comptes, fichiers) après confirmation |
| `detect.py` | Trouve les benchs frappe de cette machine ou par SSH, et ceux qui manquent au registre |
| `integrity.py` | Applications du bench, commit de chaque clone contre l'épinglage, fichiers suivis modifiés dans les clones |
| `ops.py` | Commun aux outils ci-dessus : contexte Frappe d'une instance inscrite, commandes bench et git sous le bon compte, requêtes MariaDB, services arrêtés en gardant les redis du bench |
| `demo_data.py` | Données de démonstration par l'API de Frappe, lancé par le Python du bench |
| `lib_erpnext.py` | Décisions pures : épinglage, systèmes acceptés, ports, SQL et configuration de MariaDB |
| `units.py` | Rendu pur de l'unité systemd utilisateur, des unités du système de la production et du module WSGI que sert gunicorn |

## Installer

```bash
python3 script/erpnext/install_native.py --instance erpnext --yes
python3 script/erpnext/run.py status
```


L'installateur ne demande que le `python3` du système : c'est une amorce
légère, sans `make install_os` ni le venv d'ERPLibre. Les systèmes acceptés
sont **Debian 13** et **Ubuntu 24.04 et suivantes**, en amd64, ceux que
Frappe v16 demande ; Debian 12, Ubuntu 22.04, Fedora, Arch, NixOS et arm64
sont refusés avant toute écriture, avec la raison. MariaDB vient de la
distribution : Debian 13 livre la 11.8, la version que Frappe v16 annonce et
sur laquelle tourne son intégration continue ; Ubuntu 24.04 livre la 10.11,
en dessous. Frappe n'avertit lui-même que sous la 10.6 : l'installateur lit
donc la version du serveur et avertit, sans refuser, sous la version
`mariadb` de l'épinglage.

Les étapes, chacune constatée avant d'agir (relancer reprend où une
installation s'est arrêtée, et ne refait rien sur une installation finie) :

1. vérifications : système, systemd, un compte ordinaire (bench refuse
   root), registre des instances, les cinq ports
   du bench libres sur `127.0.0.1` (sauf quand l'unité de l'instance les
   tient), le registre ignoré par git par `/private/erpnext/` dans le
   `.gitignore` racine ; sous 6 Go de RAM, un avertissement ;
2. paquets apt : MariaDB, `redis-server`, git, curl, les en-têtes de
   compilation de `mysqlclient` (`build-essential`, `pkg-config`,
   `libmariadb-dev`), `libatomic1` pour Node, et les bibliothèques partagées
   que Chromium charge ;
3. MariaDB démarré, `utf8mb4` et `utf8mb4_unicode_ci` posés dans
   `/etc/mysql/mariadb.conf.d/99-erplibre-frappe.cnf`, avec
   `innodb_snapshot_isolation` coupé comme le fait frappe_docker (actif par
   défaut depuis MariaDB 11.6.2, il fait échouer des enregistrements
   concurrents par « Record has changed since last read » ; le préfixe
   `loose-` le fait ignorer par MariaDB 10.11), et un compte MariaDB
   `erpnext_<instance>_admin` qui a tous les droits, créé ou réaligné sur
   `secrets.env` (le SQL passe par l'entrée standard de `sudo mariadb`).
   `root` n'est pas touché. Un serveur antérieur à la version `mariadb` de
   l'épinglage reçoit un avertissement. Sur une installation finie, l'étape
   ne demande pas `sudo` : le fichier, lisible de tous, est déjà celui-là,
   et le compte se connecte par son propre mot de passe de `secrets.env`
   (par un fichier d'options en 0600, jamais par la ligne de commande) sur
   la socket et sur `127.0.0.1`, avec tous ses droits ;
4. `uv`, vérifié par sha256, puis Python 3.14 par `uv python install` ;
5. `nvm.sh` vérifié par sha256, Node 24 par `nvm install`, puis yarn par
   `npm install -g` ;
6. `frappe-bench` dans son propre venv ;
7. `bench init` sur l'étiquette épinglée de frappe, `bench get-app`
   d'erpnext et des applications choisies par `--apps`, chacune sur son
   étiquette, et chaque clone vérifié contre le commit épinglé : une
   étiquette déplacée est refusée ;
8. les cinq ports du bench (web, socketio, observateur de fichiers, les deux
   redis) : `--port` les décale ensemble, `bench setup redis` et
   `bench setup procfile` suivent. `webserver_host` vaut `127.0.0.1` :
   socketio authentifie chaque connexion en demandant à frappe par la boucle
   locale au lieu de l'adresse de la page, que la VM ne joint pas derrière
   un tunnel, un certificat auto-signé ou un proxy TLS d'amont ;
9. Chromium, que Frappe télécharge pour rendre ses PDF, posé par
   `bench setup-chrome` puis lancé une fois : une bibliothèque partagée qui
   manque est nommée ici, au lieu d'échouer au premier PDF ;
10. une unité systemd utilisateur qui lance `bench start`, activée, avec
    linger, pour que le serveur démarre avec la machine ; elle démarre tout
    de suite, `bench new-site` ayant besoin des redis du bench ;
11. le site `<instance>.localhost` sur la base `erpnext_<instance>`, ses
    applications, et `bench use` pour que `127.0.0.1:<port>` le serve sans
    en-tête `Host` ; le choix est relu dans `common_site_config.json`,
    `bench use` sortant en 0 sur un site qu'il ne trouve pas ;
12. données de démonstration (`--no-demo` les saute) : l'assistant de
    configuration terminé par son API (Canada, CAD, la langue de `--lang`,
    le plan comptable canadien en français, l'exercice de l'année civile
    courante), les comptes « TPS à payer » et « TVP/TVQ à payer » marqués
    comptes de taxe, et un modèle de taxes de vente par défaut « TPS et TVQ
    (Québec) » : TPS 5 % et TVQ 9,975 % sur le total net, chacune sur son
    propre compte. L'assistant répond « ok » sans rien faire tant qu'un autre
    processus tient son verrou : il n'est jugé fait que quand Frappe dit la
    configuration terminée, et repris jusqu'à 5 minutes avant d'échouer sur
    un message qui nomme le verrou ;
13. le serveur relancé quand une étape a changé ce qu'il a chargé, puis
    `/api/method/ping` attendu.

Options : `--instance`, `--port` (8000), `--series`, `--apps` (parmi `hrms`,
`crm`, `payments`, séparées par des virgules), `--lang` (`fr` ou `en`),
`--no-demo`, `--mode` (`dev` ou `prod`), `--web` (`proxy` ou `direct`, en
production seulement), `--yes`, `--dry-run`.

L'identifiant de l'administrateur est `Administrator`. Son mot de passe vient
de `EL_ERPNEXT_ADMIN_PASSWORD`, ou est généré ; il reste dans
`~/.local/share/ERPLibre/erpnext/<instance>/secrets.env` (0600) avec celui du
compte MariaDB. Aucun secret ne passe par une ligne de commande :
`bench new-site` les lit dans `common_site_config.json`, passé à 0600 le
temps de la commande et qui les perd aussitôt après, même quand elle échoue.
Un mot de passe saisi à la relance se pose par le Python du bench, sur son
entrée standard.

## Où vivent les choses

| Chemin | Contenu |
|--------|---------|
| `~/.local/share/ERPLibre/erpnext/<instance>/` | `frappe-bench/`, `secrets.env`, `site.json`, `bench.log` |
| `~/.local/share/ERPLibre/erpnext/.tools/` | `uv`, `nvm` et Node, `frappe-bench`, archives téléchargées |
| `~/.config/systemd/user/erplibre-erpnext-<instance>.service` | l'unité du serveur |
| `private/erpnext/instances.json` | le registre des instances, que git doit ignorer |
| `/opt/erplibre-erpnext/<instance>/frappe-bench/` | production : le bench, au compte `erpnext_<instance>` |
| `/opt/erplibre-erpnext/.tools/`, `/opt/erplibre-erpnext/.python/` | production : les outils partagés et le Python d'uv, au compte qui installe, lisibles de tous |
| `/var/lib/erplibre-erpnext/<instance>/` | production : dossier personnel du compte de l'instance (caches d'uv, de yarn et de Chromium), en 0700 |
| `/etc/systemd/system/erplibre-erpnext-<instance>*.service` | production : les sept unités |

Le serveur web de `bench start` écoute sur toutes les interfaces, au port
8000 par défaut, avec le débogueur interactif de Werkzeug actif : un PIN le
protège, que le serveur écrit dans `bench.log`. socketio écoute lui aussi sur
toutes les interfaces, au 9000 ; le bureau de `bench start` le joint au port
9000 du nom d'hôte de la page : un tunnel doit donc mener ce port au même
port local, `ssh -L 8000:127.0.0.1:8000 -L 9000:127.0.0.1:9000 <vm>`, et les
mises à jour en temps réel passent alors à `http://127.0.0.1:8000`. À
l'adresse de la VM, non : socketio nomme le site d'après l'hôte de la page et
le refuse. Contrairement au serveur de développement de
Tryton, lié à `127.0.0.1`, une instance de développement n'a donc sa place
que sur une machine privée ou derrière un NAT.

## Production

```bash
python3 script/erpnext/install_native.py --instance erpnext --mode prod --web proxy --yes
python3 script/erpnext/run.py status
```


`--mode prod` installe la même instance en production, avec les mêmes
vérifications, paquets, MariaDB, étiquettes épinglées, site et données de
démonstration, et ces différences :

- un compte système `erpnext_<instance>`, sans shell, possède le bench dans
  `/opt/erplibre-erpnext/<instance>/frappe-bench`, et chaque commande
  `bench`, les sondes Python du site et les données de démonstration
  tournent sous ce compte (frappe écrit dans `sites/`, `logs/` et
  `config/`). uv, son Python, nvm, Node, yarn et frappe-bench vivent dans
  `/opt/erplibre-erpnext/.tools` et `.python`, au compte qui installe et
  lisibles de tous ;
- `bench init` et `bench get-app` tournent avec `--skip-assets`, puis
  `bench build --production --force` construit les ressources une fois, sur
  place (`--force` construit celles de frappe au lieu de les télécharger
  depuis GitHub) ; elles ne se reconstruisent que quand les applications ou
  leurs étiquettes changent ;
- le planificateur du site est activé (un site neuf l'a coupé) ;
- sept unités du système remplacent `bench start`, activées au démarrage :
  `erplibre-erpnext-<instance>.service` (gunicorn, 2 processus `gthread` de
  4 fils, délai de 120 s, `--preload`, comme frappe_docker le lance),
  `-socketio` (`node apps/frappe/socketio.js`, tenu sur la boucle locale,
  voir plus bas), `-worker-short` (files `short,default`), `-worker-long`
  (`long,default,short`), `-schedule`, et les deux redis du bench, `-redis-cache` et `-redis-queue`, qui lancent le
  `redis-server` de la distribution sur les `config/redis_*.conf` du bench
  (ports 13000 et 11000, liés à `127.0.0.1`) plutôt que le redis du
  système, pour que deux benchs ne partagent jamais un cache ni une file ;
- gunicorn sert `frappe-bench/config/erplibre_wsgi.py`, qui fixe le site :
  tout `Host` (l'adresse de la VM, un tunnel, un domaine) y mène ;
- un arrêt est un arrêt à chaud, comme sous le supervisor de bench :
  gunicorn et les ouvriers portent `KillMode=mixed`, si bien que seul leur
  processus principal reçoit SIGTERM et qu'un ouvrier finit son travail en
  cours (le « work horse » de rq mourrait sur son propre SIGTERM), dans son
  `TimeoutStopSec` (40 s pour gunicorn, 360 s et 1560 s pour les ouvriers,
  les `stopwaitsecs` de bench) avant que le reste du groupe ne reçoive
  SIGKILL.

`--web proxy` (par défaut) lie gunicorn à `127.0.0.1:8000`, derrière nginx, qui
sert `/assets` et les fichiers publics du site directement depuis `sites/`,
mène `/socket.io` à socketio avec la montée en websocket, et envoie le reste à
gunicorn avec `X-Frappe-Site-Name`, `Host`, `X-Forwarded-Proto` (d'où frappe
tire ses URL absolues, et que gunicorn croit de `127.0.0.1` pour marquer
`Secure` le cookie de session en https) et `X-Forwarded-For` posé à l'adresse
du client, jamais complété : frappe en prend la première entrée. Dans le mode
d'accès web `http`, derrière un proxy qui termine TLS, nginx transmet le
`X-Forwarded-Proto` que le proxy envoie et, en `X-Forwarded-For`, la dernière
entrée de celui qu'il envoie, l'adresse du client que le proxy a vue. `/assets`
et les fichiers html, qui posent leurs propres en-têtes, répètent les en-têtes
de sécurité du serveur (`X-Frame-Options`, `X-Content-Type-Options`, et
`Strict-Transport-Security` en https), dont nginx ne les fait pas hériter. Les
fichiers privés restent à gunicorn, qui vérifie les droits, et les dossiers
privés et les journaux du site sont en 0700. Le site vient de
`script/nginx/deploy_nginx_and_certbot.py --erp erpnext --sites_path
<bench>/sites --frappe_site <site>`. `--web direct` lie gunicorn à toutes les
interfaces, qui sert lui-même `/assets` et `/files`, sans mises à jour en temps
réel : le bureau de production demande `/socket.io` à l'origine de la page, que
gunicorn ne sert pas. Sans nginx pour lire chaque requête en entier d'abord,
gunicorn reçoit alors aussi `--enable-adaptive-queueing`, une option du fork de
gunicorn de frappe : sans elle, son worker `gthread` confie une connexion à un
fil dès l'acceptation et le fil attend la requête sans échéance, si bien que
quatre clients muets par worker arrêtent le site. Avec elle, une connexion
attend dans le sélecteur que sa ligne de requête soit arrivée, et se ferme
sinon au bout du délai keep-alive ; les fils se partagent en une voie rapide et
une voie lente. Un client qui fait traîner ses en-têtes ou son corps après la
ligne de requête tient encore un fil : seul `--web proxy`, où nginx lit chaque
requête en entier, protège pleinement des clients lents.

Le serveur socketio de frappe écoute sur toutes les interfaces
(`server.listen` reçoit un port et aucune adresse). Dans les deux modes web,
son unité porte `IPAddressDeny=any` et `IPAddressAllow=localhost` : systemd
écarte tout paquet venu d'une adresse ou destiné à une adresse hors de
`127.0.0.0/8` et `::1`, si bien que le port 9000 ne répond que sur la
boucle locale, où nginx le joint, et que socketio y joint encore ses redis
et gunicorn. Le filtre repose sur l'eBPF des cgroups v2 des noyaux de
Debian 13 et d'Ubuntu 24.04 ; là où il manque, systemd l'ignore et le port
reste ouvert.

`host_name` reste absent de `site_config.json`. frappe construit alors un
lien à partir de la requête (`Host` et `X-Forwarded-Proto`), et un lien
construit hors de toute requête (un courriel ou une notification qu'envoie
un ouvrier, une tâche planifiée) à partir du nom du site,
`http://<instance>.localhost`. L'installateur ne connaît aucun nom public ;
avec letsencrypt, le poser sous le compte de l'instance, qui n'a pas de
shell, par le chemin complet de `bench` (le `secure_path` de sudo ne le
porte pas), depuis le dossier du bench, puis relancer les services :

```bash
cd /opt/erplibre-erpnext/<instance>/frappe-bench
sudo -u erpnext_<instance> env HOME=/var/lib/erplibre-erpnext/<instance> \
  /opt/erplibre-erpnext/.tools/bench-<bench>/bin/bench \
  --site <instance>.localhost set-config host_name https://<domain>
cd /opt/erplibre && python3 script/erpnext/run.py restart --instance <instance>
```

`<bench>` est la version `bench` de l'épinglage.

`run.py` mène les sept unités ensemble par `sudo systemctl` ; `status` lit
chacune, et `logs` lit le journal de gunicorn.

## Hors ligne

Chaque téléchargement passe en HTTPS par son adresse publique (GitHub, PyPI,
le registre npm pour yarn lui-même, `registry.yarnpkg.com` où se résolvent
les `yarn.lock` des applications, `nodejs.org`, `raw.githubusercontent.com`,
les builds Chromium de `storage.googleapis.com`), et le cache de
téléchargement d'ERPLibre le garde et le resert quand le réseau est coupé.
Les dépôts git se servent depuis le miroir git du cache : les applications,
et ceux que liste `git_dependencies` (une dépendance yarn de frappe et deux
dépendances Python de frappe, toutes sur GitHub), puis ceux qu'une
application optionnelle liste sous sa propre clé `git_dependencies`, tenus
seulement quand elle est choisie : la construction du frontal de crm clone
`frappe/whatsapp`, à l'étiquette que nomme `WHATSAPP_TAG` dans
`crm/frontend/whatsapp-ui.js` (`v1.9.0` pour crm `v16.10.0`). Une
dépendance yarn écrite `github:<org>/<nom>#<commit>` n'est pas un clone
git : yarn la télécharge en archive depuis `codeload.github.com`, et le
cache la garde comme tout autre téléchargement. `tarball_dependencies` les
liste (frappe-ui, que demandent la chaîne d'outils des îlots de frappe et
les îlots de hrms, au même commit). L'installateur fait approuver par uv
(`UV_SYSTEM_CERTS`), Node (`NODE_EXTRA_CA_CERTS`) et `requests` de Python
(`REQUESTS_CA_BUNDLE`) le magasin de certificats du système, où un
déploiement dépose l'autorité du cache ; l'audit de npm, qu'aucun cache ne
peut rejouer, est coupé.

Après chaque commande, `frappe-bench` demande à
`https://pypi.org/pypi/frappe-bench/json` s'il existe une version plus
récente. Seuls un bench de développement (`dev`) et `FRAPPE_DOCKER_BUILD`
l'en dispensent, et le second change aussi la construction des ressources :
la requête reste donc. Une installation en ligne la fait entrer au cache,
qui la resert hors ligne, et le pré-vol hors ligne la nomme parmi les
fichiers que le cache doit détenir.

## Exploitation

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

Ces outils suivent `script/dolibarr/` et `script/tryton/` et partagent
`script/erp_common/` : écriture atomique de l'archive, extraction sûre,
registre, pilote du retrait, sonde, bilan. Chacun lit l'instance dans
`private/erpnext/instances.json`, vaut pour les instances de développement
comme de production, et lance bench et git dans le bench de l'instance sous
le compte qui le possède (`sudo -u <compte>` en production).

**Sauvegarde.** Celle de Frappe : `bench --site <site> backup --with-files
--ignore-backup-conf`, chaque fichier écrit dans un dossier de travail par
`--backup-path-db`, `--backup-path-files`, `--backup-path-private-files` et
`--backup-path-conf`. Une archive `<instance>-<date>.tar.gz` porte
`database.sql.gz`, `public-files.tar`, `private-files.tar`,
`site_config.json` et `manifest.json` (série, étiquettes de frappe et
d'erpnext, applications, commit de chaque clone, sha256 de chaque membre).
Sans `--with-secrets`, toute clé de `site_config.json` dont le nom dit mot
de passe, secret, jeton ou clé (`db_password`, `encryption_key`…) est ôtée
et `secrets.env` n'y est pas ; `--with-secrets` garde les deux, pour
reconstruire une instance perdue (`encryption_key` déchiffre les mots de
passe que Frappe garde chiffrés ; `restore --with-encryption-key` la pose
sur la cible). Les archives vont sous
`private/erpnext/backups/<instance>/` (0600 dans un dossier 0700, ignoré
par git) ; un dossier que git pourrait commiter est refusé. `--keep N`
garde les N archives ordinaires les plus récentes ; les archives de sûreté
(`pre-upgrade`, `pre-restore`) restent. Les deux archives de fichiers se
vérifient avant que l'archive s'écrive, comme la restauration les
vérifiera : une sauvegarde qu'elle refuserait ne s'écrit pas. Les
sauvegardes chiffrées ne sont pas prises en charge : avec **Chiffrer les
sauvegardes** coché dans les Paramètres système, Frappe passe le vidage et
les deux archives de fichiers par gpg, que la restauration ne peut pas
vérifier ; la sauvegarde est refusée et le message demande de décocher ce
réglage.

**Restauration.** `--confirm` doit redire le nom de l'instance, et une
base existante ne se remplace qu'avec `--force`, après une sauvegarde de
sûreté. L'archive se vérifie d'abord : ses membres, leur sha256, puis
chaque archive de fichiers là où Frappe l'extrait, `tar xf … --strip 2`
dans le dossier du site : chaque membre doit tomber sous `public/files` (ou
`private/files`), sans lien ni fichier spécial, sinon l'archive est
refusée (une archive forgée pourrait écraser `site_config.json` ou servir
la configuration du bench sous `/files` ; les sha256 prouvent l'intégrité,
pas l'origine) ; une sauvegarde d'une autre série, plus récente que le frappe ou l'erpnext de
l'instance, ou qui porte une application que le bench n'a pas, est
refusée, comme un hôte sans la commande `file` que lance `bench restore`.
Puis : services de Frappe arrêtés, les deux redis du bench gardés en marche
(`bench migrate` exige le redis de cache), `public/files` et
`private/files` du site vidés, `bench --site <site> restore <vidage>
--with-public-files … --with-private-files … --non-interactive` (plus
`--install-app` pour chaque application du bench absente de la
sauvegarde), `bench migrate`, le mot de passe d'Administrator de
`secrets.env` de la cible reposé, services relancés et ping attendu. Le
compte d'administration MariaDB de l'instance et son mot de passe
parviennent à `bench restore` par `common_site_config.json` le temps de la
commande, jamais par une ligne de commande ; ce fichier se lit avant tout
arrêt, et illisible, il arrête la restauration sans rien toucher. Les deux
clés en sortent ensuite même quand il ne se relit pas : le contenu lu avant
la commande y est réécrit. Une réponse de MariaDB qui ne dit pas si la base
existe arrête la restauration au lieu de passer pour une base absente, qui
sauterait `--force` et la sauvegarde de sûreté. Toute
erreur, prévue ou non, relance les services arrêtés et nomme la sauvegarde
de sûreté. La cible garde son propre `site_config.json`, ses secrets et
son code. Frappe chiffre les champs Password (comptes de courriel, clés
d'API, intégrations) dans la table `__Auth` par l'`encryption_key` de
`site_config.json` : sous une autre clé, leur lecture échoue sur
« Encryption key is invalid ». Une sauvegarde d'une autre instance
s'annonce donc par un avertissement. `--with-encryption-key` pose sur la
cible l'`encryption_key` du `site_config.json` de l'archive, ce qui exige
une sauvegarde faite avec `--with-secrets` et une clé Fernet ; c'est le
cas d'une instance perdue puis réinstallée, même sous son ancien nom, dont
la nouvelle clé ne lit pas la base sauvegardée. La sauvegarde de sûreté
garde alors ses secrets, l'ancienne clé de la cible comprise.

**Montée.** Dans la série seulement : un autre `--series` est refusé, car
Frappe migre le schéma d'une version majeure à l'autre par des correctifs
qu'aucun retour arrière ne défait ; descendre est refusé aussi. La cible
est l'épinglage de la série de l'instance ; `--refresh-pin` lance d'abord
`pin.py update --apply`. Étapes : sauvegarde, commit de chaque clone
gardé, services arrêtés, chaque clone qui change récupère son étiquette
(`git fetch --depth 1 upstream tag <étiquette>`) et passe à son commit, que
`HEAD` doit ensuite porter, `bench setup requirements`, `bench --site
<site> migrate`, `bench build --force` (`--production` en production),
services relancés. Sur tout échec, les clones reviennent à leurs commits
gardés, `bench setup requirements` et `bench build` repassent, l'ancien
épinglage revient, et la sauvegarde est restaurée dès que `bench migrate` a
touché la base. Quand un clone ne revient pas, la base n'est pas restaurée
et les services restent arrêtés : le message nomme les commits gardés et la
sauvegarde. Quand la restauration du retour arrière échoue elle-même, les
services restent arrêtés aussi, car la base peut porter encore le schéma du
nouveau code, et le message nomme la sauvegarde à restaurer à la main.
Sur ces deux chemins, les unités de Frappe qu'une relance a démarrées sans
que le ping réponde s'arrêtent aussi.

**Épinglage.** `pin.py update` lit les étiquettes par `git ls-remote
--tags` (une étiquette annotée par sa ligne pelée `^{}`, préversions
écartées) : frappe prend sa dernière étiquette de la série ; erpnext et
chaque application optionnelle la plus récente, jamais plus ancienne que
l'épinglage, dont `[tool.bench.frappe-dependencies]` admet le frappe et
l'erpnext retenus. Les dépôts git et les archives yarn que l'installation
récupère se relisent dans les manifestes à ces étiquettes. Sans `--apply`,
il affiche le diff et n'écrit rien (code de sortie 3). frappe n'est jamais
retenu pour les autres applications : tant qu'aucune version d'erpnext ou
d'une application optionnelle n'admet sa dernière étiquette, `update` sort
en 1, comme `upgrade --refresh-pin`, jusqu'à ce qu'elles rattrapent.

**Bilan, intégrité.** `doctor.py` rend ok, warn ou fail par vérification
et sort en 1 au moindre fail ; il ne demande jamais de mot de passe
(`sudo -n` pour le `site_config.json` de production, MariaDB par un fichier
d'options 0600). `integrity.py` vérifie `sites/apps.txt` contre le
registre, le `HEAD` de chaque clone contre le commit épinglé (en retard sur
l'épinglage : warn, tout autre écart : fail) et `git status` de chaque
clone pour les fichiers suivis modifiés.

**Parc, détection.** `fleet.py remove` défait l'installation : unités,
base, compte du site et compte d'administration MariaDB de l'instance sur
chaque hôte, dossier d'état ; en production aussi les dossiers du code et
le dossier personnel, et le compte système. Les outils partagés, le Python
d'uv partagé, les sauvegardes et un site nginx qui menait à l'instance
restent, nommés. `detect.py` sonde par un script `sh` POSIX envoyé sur
stdin, ne lit de `common_site_config.json` que `default_site` et
`webserver_port`, n'affiche jamais de mot de passe, et avec `--local`
signale les benchs que le registre ne connaît pas ; les rapports vont sous
`private/erpnext/inventory/`.