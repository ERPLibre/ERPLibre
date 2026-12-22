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
install clones besides the apps, the archives yarn
downloads from GitHub, and the `uv` and
`nvm` tools with their sha256. Adding a series later is one more entry under
`series`.

## Scripts

| Script | Role |
|--------|------|
| `install_native.py` | Installs a development instance: MariaDB, Python by uv, frappe-bench, Node and yarn by nvm, a bench on the pinned tags, the site, demo data, a systemd user unit running `bench start` |
| `run.py` | `start`, `restart`, `stop`, `status`, `logs` of an instance; `start` leaves a server that already answers alone, `restart` always replaces the processes |
| `demo_data.py` | Demo data through Frappe's API, run by the bench's own Python |
| `lib_erpnext.py` | Pure decisions: pin, accepted systems, ports, MariaDB SQL and configuration |
| `units.py` | Pure rendering of the systemd user unit |

## Install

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
   version gets a warning;
4. `uv`, checked by sha256, then Python 3.14 by `uv python install`;
5. `nvm.sh` checked by sha256, Node 24 by `nvm install`, then yarn by
   `npm install -g`;
6. `frappe-bench` in its own virtualenv;
7. `bench init` on the pinned frappe tag, `bench get-app` of erpnext and of
   the apps chosen by `--apps`, each on its tag, and each clone checked
   against the pinned commit: a moved tag is refused;
8. the five ports of the bench (web, socketio, file watcher, the two redis):
   `--port` shifts them together, `bench setup redis` and
   `bench setup procfile` follow;
9. Chromium, which Frappe downloads to render PDFs, set up by
   `bench setup-chrome` then run once: a missing shared library is named
   here instead of failing at the first PDF;
10. a systemd user unit running `bench start`, enabled, with linger, so the
    server starts with the machine; it starts now, as `bench new-site`
    needs the bench's redis;
11. the site `<instance>.localhost` on the database `erpnext_<instance>`,
    its apps, and `bench use` so that `127.0.0.1:<port>` serves it without a
    `Host` header;
12. demo data (`--no-demo` skips it): the setup wizard completed through its
    API (Canada, CAD, the language of `--lang`, the French Canadian chart of
    accounts, the fiscal year of the current calendar year), the accounts
    « TPS à payer » and « TVP/TVQ à payer » marked as tax accounts, and a
    default sales taxes template « TPS et TVQ (Québec) »: TPS 5 % and TVQ
    9.975 % on the net total, each on its own account;
13. the server restarted when a step changed what it loaded, then
    `/api/method/ping` awaited.

Options: `--instance`, `--port` (8000), `--series`, `--apps` (any of `hrms`,
`crm`, `payments`, comma separated), `--lang` (`fr` or `en`), `--no-demo`,
`--mode` (`dev` only for now), `--yes`, `--dry-run`.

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

`bench start`'s web server listens on every interface, on port 8000 by
default, with Werkzeug's interactive debugger turned on: it is protected by
a PIN, which the server writes to `bench.log`. socketio also listens on every
interface, on 9000. Unlike Tryton's development server, bound to
`127.0.0.1`, a development instance therefore belongs on a private or NATed
machine only.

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
dependency written
`github:<org>/<name>#<commit>` is not a git clone: yarn downloads it as an
archive from `codeload.github.com`, and the cache keeps it like any other
download. `tarball_dependencies` lists them (frappe-ui, which frappe's island
toolchain and the islands of hrms ask for). The installer makes uv (`UV_SYSTEM_CERTS`), Node
(`NODE_EXTRA_CA_CERTS`) and Python's `requests` (`REQUESTS_CA_BUNDLE`) trust
the system certificate store, where a deployment puts the cache's authority;
npm's audit, which no cache can replay, is turned off.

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
applications, les archives que yarn télécharge de GitHub,
et les outils `uv` et `nvm` avec leur sha256.
Ajouter une série plus tard, c'est une entrée de plus sous `series`.

## Scripts

| Script | Rôle |
|--------|------|
| `install_native.py` | Installe une instance de développement : MariaDB, Python par uv, frappe-bench, Node et yarn par nvm, un bench sur les étiquettes épinglées, le site, les données de démonstration, une unité systemd utilisateur qui lance `bench start` |
| `run.py` | `start`, `restart`, `stop`, `status`, `logs` d'une instance ; `start` laisse en place un serveur qui répond déjà, `restart` remplace toujours les processus |
| `demo_data.py` | Données de démonstration par l'API de Frappe, lancé par le Python du bench |
| `lib_erpnext.py` | Décisions pures : épinglage, systèmes acceptés, ports, SQL et configuration de MariaDB |
| `units.py` | Rendu pur de l'unité systemd utilisateur |

## Installer

<!-- [common] -->
```bash
python3 script/erpnext/install_native.py --instance erpnext --yes
python3 script/erpnext/run.py status
```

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
   l'épinglage reçoit un avertissement ;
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
   `bench setup procfile` suivent ;
9. Chromium, que Frappe télécharge pour rendre ses PDF, posé par
   `bench setup-chrome` puis lancé une fois : une bibliothèque partagée qui
   manque est nommée ici, au lieu d'échouer au premier PDF ;
10. une unité systemd utilisateur qui lance `bench start`, activée, avec
    linger, pour que le serveur démarre avec la machine ; elle démarre tout
    de suite, `bench new-site` ayant besoin des redis du bench ;
11. le site `<instance>.localhost` sur la base `erpnext_<instance>`, ses
    applications, et `bench use` pour que `127.0.0.1:<port>` le serve sans
    en-tête `Host` ;
12. données de démonstration (`--no-demo` les saute) : l'assistant de
    configuration terminé par son API (Canada, CAD, la langue de `--lang`,
    le plan comptable canadien en français, l'exercice de l'année civile
    courante), les comptes « TPS à payer » et « TVP/TVQ à payer » marqués
    comptes de taxe, et un modèle de taxes de vente par défaut « TPS et TVQ
    (Québec) » : TPS 5 % et TVQ 9,975 % sur le total net, chacune sur son
    propre compte ;
13. le serveur relancé quand une étape a changé ce qu'il a chargé, puis
    `/api/method/ping` attendu.

Options : `--instance`, `--port` (8000), `--series`, `--apps` (parmi `hrms`,
`crm`, `payments`, séparées par des virgules), `--lang` (`fr` ou `en`),
`--no-demo`, `--mode` (`dev` seulement pour l'instant), `--yes`, `--dry-run`.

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

Le serveur web de `bench start` écoute sur toutes les interfaces, au port
8000 par défaut, avec le débogueur interactif de Werkzeug actif : un PIN le
protège, que le serveur écrit dans `bench.log`. socketio écoute lui aussi sur
toutes les interfaces, au 9000. Contrairement au serveur de développement de
Tryton, lié à `127.0.0.1`, une instance de développement n'a donc sa place
que sur une machine privée ou derrière un NAT.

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
dépendance yarn écrite
`github:<org>/<nom>#<commit>` n'est pas un clone git : yarn la télécharge en
archive depuis `codeload.github.com`, et le cache la garde comme tout autre
téléchargement. `tarball_dependencies` les liste (frappe-ui, que demandent
la chaîne d'outils des îlots de frappe et les îlots de hrms). L'installateur fait approuver par uv
(`UV_SYSTEM_CERTS`), Node (`NODE_EXTRA_CA_CERTS`) et `requests` de Python
(`REQUESTS_CA_BUNDLE`) le magasin de certificats du système, où un
déploiement dépose l'autorité du cache ; l'audit de npm, qu'aucun cache ne
peut rejouer, est coupé.
