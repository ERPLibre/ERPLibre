<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->

<!-- [en] -->
# Tryton

ERPLibre installs and runs [Tryton](https://www.tryton.org/), the Python ERP,
next to Odoo. The supported series is **8.0 LTS**. Everything is pinned in
`conf/supported_version_tryton.json`: the exact `trytond` release, the `sao`
web client archive with its sha256, the Python and Node versions, the module
list, and the `uv` and `nvm` tools with their sha256. Adding a series later
is one more entry under `series`.

From TODO:

- **Install › Tryton** installs an instance: native development, native
  production behind a reverse proxy or direct, or the pinned compose file of
  docker/ (see `docker/README.md`);
- **Execute › Tryton** groups the instance tools by section:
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
| `install_native.py` | Installs an instance: PostgreSQL, Python by uv, trytond and modules, Node by nvm, sao, demo data; a systemd user unit in development, three system units under gunicorn in production (`--mode prod`) |
| `run.py` | `start`, `restart`, `stop`, `status`, `logs` of an instance, development or production; `start` leaves a server that already answers alone, `restart` always replaces the process |
| `pin.py` | `show` the pin, `update` trytond and sao to the latest release of the series, yanked releases skipped (dry run unless `--apply`) |
| `backup.py` | `create` an archive of an instance (custom-format database dump, data folder, `trytond.conf`, manifest with sha256), `list` them, `restore` one (see `restore.py`) |
| `restore.py` | Restores an archive on a registered instance, the same or another, after a safety backup |
| `upgrade.py` | Upgrades an instance to the latest pinned patch of its series, backup first, rolled back on failure |
| `doctor.py` | Health check: services, port, page, database, versions, sao, secrets, disk, nginx |
| `fleet.py` | `list` the instances, `remove` one (units, database, files) after confirmation |
| `detect.py` | Finds Tryton installs on this machine or over SSH, and those missing from the registry |
| `integrity.py` | Installed versions and files against the pin and their RECORD, sao archive sha256 |
| `demo_data.py` | Demo data through proteus, run by the instance's own Python |
| `lib_tryton.py` | Pure decisions: pin, accepted systems, rendered configuration |
| `native_prod.py` | The production steps: system account, directories, permissions, system units |
| `units.py` | Pure rendering of the systemd units, user and system |

## Install

<!-- [fr] -->
# Tryton

ERPLibre installe et fait tourner [Tryton](https://www.tryton.org/), l'ERP
en Python, à côté d'Odoo. La série prise en charge est la **8.0 LTS**. Tout
est épinglé dans `conf/supported_version_tryton.json` : la version exacte de
`trytond`, l'archive du client web `sao` et sa somme sha256, les versions de
Python et de Node, la liste des modules, et les outils `uv` et `nvm` avec
leur sha256. Ajouter une série plus tard, c'est une entrée de plus sous
`series`.

Depuis TODO :

- **Installation › Tryton** installe une instance : native de
  développement, native de production derrière un mandataire inverse ou
  directe, ou le fichier compose épinglé de docker/ (voir
  `docker/README.fr.md`) ;
- **Exécution › Tryton** regroupe les outils des instances par section :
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
| `install_native.py` | Installe une instance : PostgreSQL, Python par uv, trytond et modules, Node par nvm, sao, données de démonstration ; une unité systemd utilisateur en développement, trois unités du système sous gunicorn en production (`--mode prod`) |
| `run.py` | `start`, `restart`, `stop`, `status`, `logs` d'une instance, de développement ou de production ; `start` laisse en place un serveur qui répond déjà, `restart` remplace toujours le processus |
| `pin.py` | `show` l'épinglage, `update` trytond et sao à la dernière version de la série, versions retirées écartées (à blanc sans `--apply`) |
| `backup.py` | `create` une archive d'une instance (vidage de la base au format personnalisé, dossier de données, `trytond.conf`, manifeste et sha256), `list` les archives, `restore` l'une d'elles (voir `restore.py`) |
| `restore.py` | Restaure une archive sur une instance inscrite, la même ou une autre, après une sauvegarde de sûreté |
| `upgrade.py` | Monte une instance au dernier correctif épinglé de sa série, sauvegarde d'abord, défaite sur échec |
| `doctor.py` | Bilan de santé : services, port, page, base, versions, sao, secrets, disque, nginx |
| `fleet.py` | `list` les instances, `remove` l'une d'elles (unités, base, fichiers) après confirmation |
| `detect.py` | Trouve les installations Tryton de cette machine ou par SSH, et celles qui manquent au registre |
| `integrity.py` | Versions et fichiers installés contre l'épinglage et leur RECORD, sha256 de l'archive de sao |
| `demo_data.py` | Données de démonstration par proteus, lancé par le Python de l'instance |
| `lib_tryton.py` | Décisions pures : épinglage, systèmes acceptés, configuration rendue |
| `native_prod.py` | Les étapes de production : compte système, dossiers, droits, unités du système |
| `units.py` | Rendu pur des unités systemd, utilisateur et du système |

## Installer

<!-- [common] -->
```bash
python3 script/tryton/install_native.py --instance tryton --yes
python3 script/tryton/run.py start --instance tryton
```

<!-- [en] -->
The installer only needs the system's `python3`: it is a light bootstrap,
without `make install_os` nor ERPLibre's virtualenv. Accepted systems are
**Debian 13** and **Ubuntu 24.04 and later**, on amd64; any other system is
refused before anything is written, with the reason.

Steps, each checked before it acts (running again resumes where an install
stopped, and does nothing on a finished one):

1. checks: system, systemd, instance registry, the port free on
   `127.0.0.1` (unless the instance's own unit holds it), and the registry
   ignored by git through `/private/tryton/` in the root `.gitignore`;
2. apt packages: `postgresql`, `libpq5`, `curl`, `ca-certificates`, `xz-utils`;
3. PostgreSQL role and database `tryton_<instance>`;
4. `uv`, downloaded from its GitHub release and checked by sha256;
5. Python of the series by `uv python install`, then the instance's
   virtualenv;
6. `trytond[postgresql]`, `proteus` and the modules, wheels only; each
   one is brought to the latest patch of the series, so a pin move updates
   them all together;
7. `nvm.sh` checked by sha256, then Node by `nvm install`;
8. `sao`, archive checked by sha256, then
   `npm install --production --legacy-peer-deps`;
9. `trytond.conf`, then `trytond-admin --all -u <modules>
   --activate-dependencies`, the admin password read from a one-line file
   given by `TRYTONPASSFILE` and removed right after;
10. demo data: a demo company in CAD, the universal chart of accounts in
    French, the fiscal year of the current calendar year with its monthly
    periods, and the TPS 5 % and TVQ 9.975 % taxes, each on its own
    account, « TPS à payer » (6.3.12) and « TVQ à payer » (6.3.13), under
    the chart's current tax account 6.3.0 (`--no-demo` skips it). The
    default accounts are chosen by the XML id of their template: 1.2.1
    receivable, 2.1.1 payable, 4.1.1 revenue and 5.1.1 expense of product
    categories. A re-run moves a tax still on the shared 6.3.6 and an
    expense default still on 2.2.1 « Charges à payer », a liability, and
    keeps any other choice;
11. a systemd user unit, enabled, and linger, so the server starts with the
    machine; a running server restarts when this run changed its packages,
    sao, its configuration, the database schema or the unit.

Base modules: party, company, country, currency, product, account,
account_invoice, account_product, sale, purchase, stock,
account_invoice_stock, plus their dependencies.

Options: `--instance`, `--port` (8000), `--series`, `--lang` (`fr` or
`en`), `--admin-email`, `--no-demo`, `--mode` (`dev` or `prod`), `--web`
(`proxy` or `direct`, production only), `--yes`, `--dry-run`.

The admin login is `admin`. Its password comes from
`EL_TRYTON_ADMIN_PASSWORD`, or is generated; it stays in
`~/.local/share/ERPLibre/tryton/<instance>/secrets.env` (0600) with the
database password.

## Where things live

| Path | Content |
|------|---------|
| `~/.local/share/ERPLibre/tryton/<instance>/` | `venv/`, `sao/`, `data/`, `trytond.conf`, `secrets.env`, `trytond.log` |
| `~/.local/share/ERPLibre/tryton/.tools/` | `uv`, `nvm` and Node, downloaded archives |
| `~/.config/systemd/user/erplibre-tryton-<instance>.service` | the server unit |
| `private/tryton/instances.json` | the instance registry, which git must ignore |

The server listens on `127.0.0.1` only and serves sao itself, at
`http://127.0.0.1:8000/`.

## Production

<!-- [common] -->
```bash
python3 script/tryton/install_native.py --instance tryton --mode prod --yes
python3 script/tryton/run.py status
```

<!-- [en] -->
`--mode prod` runs the same steps under a dedicated account, then three
system units in place of the user unit. An instance keeps the mode it was
installed in: installing it again in the other mode is refused.

| Path | Content |
|------|---------|
| `tryton_<instance>` | system account, no shell, same name as the database role |
| `/opt/erplibre-tryton/<instance>/` | `venv/` and `sao/`, owned by the installing account, read-only for the service |
| `/opt/erplibre-tryton/.python/` | the Python installed by uv, shared by the instances |
| `/var/lib/erplibre-tryton/<instance>/` | the data (attachments), `tryton_<instance>` only, 0700 |
| `/etc/erplibre-tryton/<instance>/trytond.conf` | `root:tryton_<instance>`, 0640 |
| `/etc/systemd/system/erplibre-tryton-<instance>{,-cron,-worker}.service` | the three units |

The units start after PostgreSQL and are enabled at boot:

- `erplibre-tryton-<instance>.service`: gunicorn, two sync workers, serving
  `trytond.application:app`. That WSGI application serves sao itself from
  `[web] root`, so nginx proxies every path and serves no static file.
  gunicorn is pinned in `conf/supported_version_tryton.json` and installed
  in the instance's virtualenv in production only;
- `-cron.service`: `trytond-cron`, the scheduled actions;
- `-worker.service`: `trytond-worker`, the task queue, with
  `[queue] worker = True` in the configuration.

`--web proxy` (default) binds gunicorn to `127.0.0.1` and sets
`[web] num_proxies = 1`: trytond trusts one level of `X-Forwarded-For`,
`-Proto`, `-Host`, so URLs and client addresses are those nginx received.
`--web direct` binds `0.0.0.0` and trusts no forwarded header. With no
nginx to read whole requests first, gunicorn then runs `gthread` workers
with 4 threads each: a new connection that sends nothing for 5 s goes
back to gunicorn's selector instead of holding a worker (gunicorn 27), and
the other clients are served on the remaining threads. A client that sends
its first bytes then trickles the rest of its request still holds a thread
with no deadline, which `--timeout` does not reclaim: only `--web proxy`,
where nginx reads whole requests, fully protects against slow clients.
trytond's WSGI application is thread-safe: its own Werkzeug server runs one
thread per request.

`trytond-admin` and the demo data run as `tryton_<instance>`, the admin
password file written 0600 to that account and removed right after.
`secrets.env` stays in the installing account's state directory (0600).
`run.py` drives the three units through `sudo systemctl`; `logs` reads
`journalctl`.


## Offline

Every download goes over HTTPS to its public address (PyPI, GitHub releases,
`raw.githubusercontent.com`, `downloads.tryton.org`, `nodejs.org`, the npm
registry), and ERPLibre's download cache stores it and serves it again when
the network is cut. The uv, `nvm.sh` and sao archives are checked by their
pinned sum, trytond, proteus and the modules by their pinned version. The
other Python dependencies, sao's npm packages (sao ships no lock file) and
Node's patch release resolve from the indexes of PyPI, the npm registry and
`nodejs.org`: offline, the cache replays the indexes it stored, so an offline
install needs one earlier online install through the same cache. The installer
makes uv (`UV_SYSTEM_CERTS`) and Node (`NODE_EXTRA_CA_CERTS`) trust the
system certificate store, where a deployment puts the cache's authority;
npm's audit, which no cache can replay, is turned off.

## Pin

<!-- [fr] -->
L'installateur ne demande que le `python3` du système : c'est une amorce
légère, sans `make install_os` ni le venv d'ERPLibre. Les systèmes acceptés
sont **Debian 13** et **Ubuntu 24.04 et suivantes**, en amd64 ; tout autre
système est refusé avant toute écriture, avec la raison.

Les étapes, chacune constatée avant d'agir (relancer reprend où une
installation s'est arrêtée, et ne refait rien sur une installation finie) :

1. vérifications : système, systemd, registre des instances, le port libre
   sur `127.0.0.1` (sauf quand l'unité de l'instance le tient), et le
   registre ignoré par git par `/private/tryton/` dans le `.gitignore`
   racine ;
2. paquets apt : `postgresql`, `libpq5`, `curl`, `ca-certificates`,
   `xz-utils` ;
3. rôle et base PostgreSQL `tryton_<instance>` ;
4. `uv`, téléchargé depuis sa publication GitHub et vérifié par sha256 ;
5. le Python de la série par `uv python install`, puis le venv de
   l'instance ;
6. `trytond[postgresql]`, `proteus` et les modules, en roues seulement ;
   chacun remonte au dernier correctif de la série, si bien qu'un
   relèvement de l'épinglage les déplace tous ensemble ;
7. `nvm.sh` vérifié par sha256, puis Node par `nvm install` ;
8. `sao`, archive vérifiée par sha256, puis
   `npm install --production --legacy-peer-deps` ;
9. `trytond.conf`, puis `trytond-admin --all -u <modules>
   --activate-dependencies`, le mot de passe admin lu dans un fichier d'une
   ligne désigné par `TRYTONPASSFILE` et effacé aussitôt ;
10. données de démonstration : une société de démonstration en CAD, le
    plan comptable universel en français, l'exercice de l'année civile
    courante et ses périodes mensuelles, et les taxes TPS 5 % et TVQ
    9,975 %, chacune sur son compte, « TPS à payer » (6.3.12) et « TVQ à
    payer » (6.3.13), sous le compte des impôts courants 6.3.0 du plan
    (`--no-demo` les saute). Les comptes par défaut se choisissent par
    l'identifiant XML de leur modèle : 1.2.1 clients, 2.1.1 fournisseurs,
    4.1.1 produits et 5.1.1 charges des catégories de produits. Une
    relance déplace une taxe restée sur le 6.3.6 partagé et un défaut de
    charges resté sur 2.2.1 « Charges à payer », un passif, et garde tout
    autre choix ;
11. une unité systemd utilisateur, activée, et linger, pour que le serveur
    démarre avec la machine ; un serveur qui tourne redémarre quand ce
    passage a changé ses paquets, sao, sa configuration, le schéma de la
    base ou l'unité.

Modules de base : party, company, country, currency, product, account,
account_invoice, account_product, sale, purchase, stock,
account_invoice_stock, et leurs dépendances.

Options : `--instance`, `--port` (8000), `--series`, `--lang` (`fr` ou
`en`), `--admin-email`, `--no-demo`, `--mode` (`dev` ou `prod`), `--web`
(`proxy` ou `direct`, en production seulement), `--yes`, `--dry-run`.

L'identifiant admin est `admin`. Son mot de passe vient de
`EL_TRYTON_ADMIN_PASSWORD`, ou est généré ; il reste dans
`~/.local/share/ERPLibre/tryton/<instance>/secrets.env` (0600) avec celui de
la base.

## Où vivent les choses

| Chemin | Contenu |
|--------|---------|
| `~/.local/share/ERPLibre/tryton/<instance>/` | `venv/`, `sao/`, `data/`, `trytond.conf`, `secrets.env`, `trytond.log` |
| `~/.local/share/ERPLibre/tryton/.tools/` | `uv`, `nvm` et Node, archives téléchargées |
| `~/.config/systemd/user/erplibre-tryton-<instance>.service` | l'unité du serveur |
| `private/tryton/instances.json` | le registre des instances, que git doit ignorer |

Le serveur n'écoute que sur `127.0.0.1` et sert sao lui-même, à
`http://127.0.0.1:8000/`.

## Production

<!-- [common] -->
```bash
python3 script/tryton/install_native.py --instance tryton --mode prod --yes
python3 script/tryton/run.py status
```

<!-- [fr] -->
`--mode prod` joue les mêmes étapes sous un compte dédié, puis trois
unités du système à la place de l'unité utilisateur. Une instance garde le
mode de son installation : la réinstaller dans l'autre mode est refusé.

| Chemin | Contenu |
|--------|---------|
| `tryton_<instance>` | compte système, sans shell, du même nom que le rôle de la base |
| `/opt/erplibre-tryton/<instance>/` | `venv/` et `sao/`, au compte qui installe, en lecture seule pour le service |
| `/opt/erplibre-tryton/.python/` | le Python installé par uv, partagé par les instances |
| `/var/lib/erplibre-tryton/<instance>/` | les données (pièces jointes), à `tryton_<instance>` seul, 0700 |
| `/etc/erplibre-tryton/<instance>/trytond.conf` | `root:tryton_<instance>`, 0640 |
| `/etc/systemd/system/erplibre-tryton-<instance>{,-cron,-worker}.service` | les trois unités |

Les unités démarrent après PostgreSQL et sont activées au démarrage :

- `erplibre-tryton-<instance>.service` : gunicorn, deux workers
  synchrones, qui sert `trytond.application:app`. Cette application WSGI
  sert sao elle-même depuis `[web] root` : nginx relaie tous les chemins
  et ne sert aucun fichier statique. gunicorn est épinglé dans
  `conf/supported_version_tryton.json` et installé dans le venv de
  l'instance en production seulement ;
- `-cron.service` : `trytond-cron`, les actions planifiées ;
- `-worker.service` : `trytond-worker`, la file de tâches, avec
  `[queue] worker = True` dans la configuration.

`--web proxy` (défaut) lie gunicorn à `127.0.0.1` et pose
`[web] num_proxies = 1` : trytond croit un niveau de `X-Forwarded-For`,
`-Proto`, `-Host`, si bien que les URL et les adresses des clients sont
celles que nginx a reçues. `--web direct` lie `0.0.0.0` et ne croit aucun
en-tête relayé. Sans nginx pour lire chaque requête en entier d'abord,
gunicorn prend alors des workers `gthread` de 4 fils chacun : une nouvelle
connexion qui n'envoie rien pendant 5 s retourne au sélecteur de gunicorn au
lieu de tenir un worker (gunicorn 27), et les autres clients sont servis sur
les fils restants. Un client qui envoie ses premiers octets puis fait traîner
le reste de sa requête tient encore un fil sans échéance, que `--timeout` ne
reprend pas : seul `--web proxy`, où nginx lit chaque requête en entier,
protège pleinement des clients lents. L'application WSGI de trytond tient les
fils : son propre serveur Werkzeug ouvre un fil par requête.

`trytond-admin` et les données de démonstration tournent sous
`tryton_<instance>`, le fichier du mot de passe admin écrit en 0600 à ce
compte et effacé aussitôt. `secrets.env` reste dans le dossier d'état du
compte qui installe (0600). `run.py` mène les trois unités par
`sudo systemctl` ; `logs` lit `journalctl`.


## Hors ligne

Chaque téléchargement passe en HTTPS par son adresse publique (PyPI,
publications GitHub, `raw.githubusercontent.com`, `downloads.tryton.org`,
`nodejs.org`, le registre npm), et le cache de téléchargement d'ERPLibre le
garde et le resservira réseau coupé. Les archives d'uv, de `nvm.sh` et de sao
se vérifient par leur somme épinglée, trytond, proteus et les modules par leur
version épinglée. Les autres dépendances Python, les paquets npm de sao (sao
ne livre aucun fichier de verrouillage) et le correctif de Node se résolvent
par les index de PyPI, du registre npm et de `nodejs.org` : hors ligne, le
cache rejoue les index qu'il a gardés, et une installation hors ligne demande
donc une installation en ligne préalable par le même cache. L'installateur fait approuver par uv (`UV_SYSTEM_CERTS`) et par
Node (`NODE_EXTRA_CA_CERTS`) le magasin de certificats du système, où un
déploiement dépose l'autorité du cache ; l'audit de npm, qu'aucun cache ne
peut rejouer, est coupé.

## Épinglage

<!-- [common] -->
```bash
python3 script/tryton/pin.py show
python3 script/tryton/pin.py update           # shows the change, exit 3
python3 script/tryton/pin.py update --apply   # writes it
```

<!-- [en] -->
`update` reads the latest `trytond` of the series on PyPI, yanked releases
skipped, and the latest `sao` on `downloads.tryton.org`, checks that proteus
and every module have a release in the series, and computes the sha256 of
the new sao archive. `uv` and `nvm` are changed by hand, version and sha256
together, and `gunicorn` by hand too, by its version.

Node only runs `npm install` for sao: the browser runs sao, and sao's
`package.json` sets no `engines`. The pin follows the Node line in Active
LTS on the [release schedule](https://github.com/nodejs/Release): Node 26
since 2026-10-28, Node 24 having entered maintenance on 2026-10-20. sao
8.0.14 installs with Node 26 and npm 12 (`npm install --production
--legacy-peer-deps`): every file `index.html` loads is there, and none of
the production packages has an install script. Moving to another major is
the same check, then the `node` value of the series.

<!-- [fr] -->
`update` lit le dernier `trytond` de la série sur PyPI, versions retirées
(« yanked ») écartées, et la dernière `sao` sur `downloads.tryton.org`,
vérifie que proteus et chaque module ont une version dans la série, et
calcule la somme sha256 de la nouvelle archive de sao. `uv` et `nvm` se
changent à la main, version et sha256 ensemble, et `gunicorn` à la main
aussi, par sa version.

Node ne sert qu'au `npm install` de sao : c'est le navigateur qui exécute
sao, et le `package.json` de sao ne fixe aucun `engines`. L'épinglage suit
la ligne de Node en LTS active du [calendrier de
publication](https://github.com/nodejs/Release) : Node 26 depuis le
2026-10-28, Node 24 étant passé en maintenance le 2026-10-20. sao 8.0.14
s'installe avec Node 26 et npm 12 (`npm install --production
--legacy-peer-deps`) : chaque fichier que charge `index.html` est là, et
aucun paquet de production n'a de script d'installation. Passer à une
autre version majeure, c'est la même vérification, puis la valeur `node`
de la série.

<!-- [en] -->
## Operations

<!-- [fr] -->
## Exploitation

<!-- [common] -->
```bash
python3 script/tryton/backup.py create --instance tryton [--keep 7]
python3 script/tryton/backup.py create --instance tryton --with-secrets
python3 script/tryton/backup.py list
python3 script/tryton/backup.py restore --instance tryton \
    --archive private/tryton/backups/tryton/tryton-<date>.tar.gz \
    --confirm tryton --force
python3 script/tryton/upgrade.py --instance tryton [--refresh-pin]
python3 script/tryton/doctor.py --all
python3 script/tryton/integrity.py --instance tryton --files
python3 script/tryton/fleet.py list
python3 script/tryton/fleet.py remove --instance tryton --dry-run
python3 script/tryton/detect.py --local
```

<!-- [en] -->
These tools mirror `script/dolibarr/` and share `script/erp_common/`: atomic
archive writing, safe extraction, registry, removal driver, probe, report.
Each one reads the instance from `private/tryton/instances.json` and works
on development and production instances alike; production steps go through
`sudo`.

**Backup.** An archive `<instance>-<date>.tar.gz` holds `db.dump`
(`pg_dump --format=custom`, made by the instance's own database account
over TCP, its password from `secrets.env` passed in the environment),
`data.tar` (the `[database] path` folder, trytond's file store, one
sub-folder per database), `trytond.conf` and `manifest.json` (series,
versions, sha256 of each member). Without `--with-secrets` the database
password is stripped from the `uri` of `trytond.conf` and `secrets.env` is
left out; `--with-secrets` keeps both, to rebuild a lost instance. Archives
go to `private/tryton/backups/<instance>/` (0600 in a 0700 folder, ignored
by git); a folder git could commit is refused. `--keep N` keeps the N latest
ordinary archives; safety archives (`pre-upgrade`, `pre-restore`) stay.

**Restore.** `--confirm` must repeat the instance name, and an existing
database is only replaced with `--force`, after a safety backup. The
archive is checked first: its members, their sha256, no member leaving its
folder; a backup of another series, newer than the instance's `trytond`,
with an unreadable version, or whose database name is not a plain name
(it becomes a path under the data folder), is refused. Then: services stopped, database dropped and
recreated under the instance's account, `pg_restore --single-transaction
--role=<account>`, data folder replaced (the file-store sub-folder takes
the target database's name when the archive comes from another instance),
`trytond-admin -d <db> --all -p` with the target's admin password from its
`secrets.env`, services started, sao page awaited. Any error, expected or
not, restarts the stopped services and names the safety backup. An answer
of PostgreSQL that does not say whether the database exists stops the
restore: it is never taken for an absent database, which would skip
`--force` and the safety backup. Only the database is protected that way:
when the target database is absent, the data folder is emptied without a
copy, with whatever a dropped database left in it. The target keeps its own
`trytond.conf`, secrets and code.

**Upgrade.** Within the series only: another `--series` is refused, since
Tryton migrates the schema between series and may need manual steps. The
target is the pin of the instance's series; `--refresh-pin` runs `pin.py
update --apply` first. Steps: backup, `uv pip freeze` of the venv, services
stopped, `uv pip install` of the series (wheels only), new sao when its
version changes (a missing sao is installed), in production the code made
readable again by the instance's account, `trytond-admin -d <db> --all`
(the documented update command, required at every patch release),
services started. On any failure, `uv pip sync` puts the venv back, the
old sao and the old pin come back, and the backup is restored once
`trytond-admin` has touched the database. When `uv pip sync` itself fails,
the database is not restored and the services stay stopped: the message
names the kept venv state and the backup to restore by hand; a sync that
exits 0 without bringing trytond back to its kept version counts as a
failure too. A rollback restore that fails also leaves the services stopped
and names the backup to restore by hand. The target is trytond and sao: the modules and proteus, pinned to the series only, get
their own patch releases with the next trytond or sao release.

**Doctor, integrity.** `doctor.py` reports ok, warn or fail per check and
exits 1 on any fail; it never asks for a password (`sudo -n` for the
production `trytond.conf`, `--no-password` for psql, like the backup). A
`secrets.env` without `DB_PASSWORD` fails the database check, and refuses a
backup before any command. `integrity.py --files` checks every file of
trytond, proteus and the modules against the sha256 of its distribution's
`RECORD`.

**Fleet, detect.** `fleet.py remove` undoes the install: units, database
and account, state folder; in production also the code, data and
configuration folders and the system account. Shared tools, the shared uv
Python, backups and an nginx site that led to the instance are kept and
named. `detect.py` probes with a POSIX `sh` script sent on stdin, never
prints a password, and with `--local` marks what the registry does not
know; reports go to `private/tryton/inventory/`.

<!-- [fr] -->
Ces outils suivent `script/dolibarr/` et partagent `script/erp_common/` :
écriture atomique de l'archive, extraction sûre, registre, pilote du
retrait, sonde, bilan. Chacun lit l'instance dans
`private/tryton/instances.json` et vaut pour les instances de développement
comme de production ; les étapes de production passent par `sudo`.

**Sauvegarde.** Une archive `<instance>-<date>.tar.gz` porte `db.dump`
(`pg_dump --format=custom`, sous le compte de base de l'instance par TCP,
son mot de passe de `secrets.env` passé par l'environnement), `data.tar`
(le dossier `[database] path`, le magasin de fichiers de trytond, un
sous-dossier par base), `trytond.conf` et `manifest.json` (série,
versions, sha256 de chaque membre). Sans `--with-secrets`, le mot de passe
de la base est ôté de l'`uri` de `trytond.conf` et `secrets.env` n'y est
pas ; `--with-secrets` garde les deux, pour reconstruire une instance
perdue. Les archives vont sous `private/tryton/backups/<instance>/` (0600
dans un dossier 0700, ignoré par git) ; un dossier que git pourrait
commiter est refusé. `--keep N` garde les N archives ordinaires les plus
récentes ; les archives de sûreté (`pre-upgrade`, `pre-restore`) restent.

**Restauration.** `--confirm` doit redire le nom de l'instance, et une
base existante ne se remplace qu'avec `--force`, après une sauvegarde de
sûreté. L'archive se vérifie d'abord : ses membres, leur sha256, aucun
membre qui sortirait de son dossier ; une sauvegarde d'une autre série,
plus récente que le `trytond` de l'instance, d'une version illisible, ou
dont le nom de base n'est pas un nom simple (il devient un chemin sous le
dossier de données), est refusée. Puis : services
arrêtés, base supprimée et recréée sous le compte de l'instance,
`pg_restore --single-transaction --role=<compte>`, dossier de données
remplacé (le sous-dossier du magasin prend le nom de la base cible quand
l'archive vient d'une autre instance), `trytond-admin -d <base> --all -p`
avec le mot de passe d'administrateur de `secrets.env` de la cible,
services relancés, page de sao attendue. Toute erreur, prévue ou non,
relance les services arrêtés et nomme la sauvegarde de sûreté. Une réponse
de PostgreSQL qui ne dit pas si la base existe arrête la restauration :
elle ne passe jamais pour une base absente, qui sauterait `--force` et la
sauvegarde de sûreté. Seule la base est protégée ainsi : quand la base cible
est absente, le dossier de données est vidé sans copie, avec ce qu'une base
supprimée y aurait laissé. La cible garde son propre `trytond.conf`, ses
secrets et son code.

**Montée.** Dans la série seulement : un autre `--series` est refusé, car
Tryton migre le schéma d'une série à l'autre et peut demander des actions
manuelles. La cible est l'épinglage de la série de l'instance ;
`--refresh-pin` lance d'abord `pin.py update --apply`. Étapes :
sauvegarde, `uv pip freeze` du venv, services arrêtés, `uv pip install` de
la série (roues seules), nouveau sao quand sa version change (un sao
absent s'installe), en production le code rendu lisible au compte de
l'instance, `trytond-admin -d <base> --all` (la commande de mise à jour
documentée, exigée à chaque correctif), services relancés. Sur tout échec,
`uv pip sync` remet le venv, l'ancien sao et l'ancien épinglage
reviennent, et la sauvegarde est restaurée dès que `trytond-admin` a
touché la base. Quand `uv pip sync` échoue lui-même, la base n'est pas
restaurée et les services restent arrêtés : le message nomme l'état gardé
du venv et la sauvegarde à restaurer à la main ; un sync qui sort en 0 sans
remettre trytond à sa version gardée compte aussi comme un échec. Une
restauration de retour arrière qui échoue laisse aussi les services arrêtés
et nomme la sauvegarde à restaurer à la main. La cible est trytond et
sao : les modules et proteus, épinglés à la série seule, reçoivent leurs
correctifs avec le prochain correctif de trytond ou de sao.

**Bilan, intégrité.** `doctor.py` rend ok, warn ou fail par vérification
et sort en 1 au moindre fail ; il ne demande jamais de mot de passe
(`sudo -n` pour le `trytond.conf` de production, `--no-password` pour psql,
comme la sauvegarde). Un `secrets.env` sans `DB_PASSWORD` fait échouer la
vérification de la base, et refuse une sauvegarde avant toute commande. `integrity.py --files`
vérifie chaque fichier de trytond, de proteus et des modules contre le
sha256 du `RECORD` de sa distribution.

**Parc, détection.** `fleet.py remove` défait l'installation : unités,
base et compte, dossier d'état ; en production aussi les dossiers du code,
des données et de la configuration, et le compte système. Les outils
partagés, le Python d'uv partagé, les sauvegardes et un site nginx qui
menait à l'instance restent, nommés. `detect.py` sonde par un script `sh`
POSIX envoyé sur stdin, n'affiche jamais de mot de passe, et avec
`--local` signale ce que le registre ne connaît pas ; les rapports vont
sous `private/tryton/inventory/`.
