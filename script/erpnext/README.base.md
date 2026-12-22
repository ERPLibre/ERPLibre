<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->

<!-- [en] -->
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

<!-- [fr] -->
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

<!-- [common] -->
```bash
python3 script/erpnext/install_native.py --instance erpnext --yes
python3 script/erpnext/run.py status
```

<!-- [en] -->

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

<!-- [fr] -->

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

<!-- [common] -->
```bash
python3 script/erpnext/install_native.py --instance erpnext --mode prod --web proxy --yes
python3 script/erpnext/run.py status
```

<!-- [en] -->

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

<!-- [fr] -->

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

<!-- [en] -->
## Operations

<!-- [fr] -->
## Exploitation

<!-- [common] -->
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

<!-- [en] -->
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

<!-- [fr] -->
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
