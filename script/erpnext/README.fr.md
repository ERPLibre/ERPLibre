
```bash
python3 script/erpnext/install_native.py --instance erpnext --yes
python3 script/erpnext/run.py status
```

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