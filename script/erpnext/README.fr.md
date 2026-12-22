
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

## Scripts

| Script | Rôle |
|--------|------|
| `install_native.py` | Installe une instance de développement : MariaDB, Python par uv, frappe-bench, Node et yarn par nvm, un bench sur les étiquettes épinglées, le site, les données de démonstration, une unité systemd utilisateur qui lance `bench start` ; avec `--mode prod`, une instance de production |
| `native_prod.py` | Les étapes de la production : compte système, dossiers sous `/opt`, ressources de production, planificateur, sept unités du système |
| `run.py` | `start`, `restart`, `stop`, `status`, `logs` d'une instance ; `start` laisse en place un serveur qui répond déjà, `restart` remplace toujours les processus |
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