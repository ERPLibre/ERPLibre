<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->

<!-- [en] -->
# ERPLibre production guide

## Requirement

- 5Go of disk space

## Production installation procedure

### 1. Clone the project:

<!-- [fr] -->
# Guide de production ERPLibre

## Prérequis

- 5 Go d'espace disque

## Procédure d'installation en production

### 1. Cloner le projet :

<!-- [common] -->
```bash
git clone https://github.com/ERPLibre/ERPLibre.git
cd ERPLibre
```

<!-- [en] -->
### 2. Modify the parameters

Modify the file env_var.sh for production installation. Enable nginx if you need a proxy with `EL_INSTALL_NGINX` at
True. Redirect your DNS to the proxy's ip and add your A and AAAA into `EL_WEBSITE_NAME` with space between.

### 3. Execute the scripts:

#### With proxy nginx production, install certbot before for SSL

<!-- [fr] -->
### 2. Modifier les paramètres

Modifiez le fichier env_var.sh pour l'installation en production. Activez nginx si vous avez besoin d'un proxy avec `EL_INSTALL_NGINX` à
True. Redirigez votre DNS vers l'adresse IP du proxy et ajoutez vos enregistrements A et AAAA dans `EL_WEBSITE_NAME` séparés par des espaces.

### 3. Exécuter les scripts :

#### Avec le proxy nginx en production, installer certbot avant pour le SSL

<!-- [common] -->
```bash
# Snap installation
# https://snapcraft.io/docs/installing-snap-on-debian
sudo apt install -y snapd
sudo snap install core
sudo snap refresh core

# https://certbot.eff.org/lets-encrypt/debianbuster-nginx
# Certbot
sudo snap install --classic certbot
sudo ln -s /snap/bin/certbot /usr/bin/certbot
```

<!-- [en] -->
#### Ubuntu server (24.04, 25.10, 26.04)

<!-- [fr] -->
#### Serveur Ubuntu (24.04, 25.10, 26.04)

<!-- [common] -->
```bash
./script/install/install_dev.sh
./script/install/install_production.sh
```

<!-- [en] -->
A service is running by SystemD, you can access it with the DNS name found in `env_var.sh`

### 4. SSL:

Generate a ssl certificate

<!-- [fr] -->
Un service est en cours d'exécution via SystemD, vous pouvez y accéder avec le nom DNS trouvé dans `env_var.sh`

### 4. SSL :

Générer un certificat SSL

<!-- [common] -->
```bash
sudo certbot --nginx
```

<!-- [en] -->
## Watch log

<!-- [fr] -->
## Consulter les journaux

<!-- [common] -->
```bash
sudo systemctl -feu [EL_USER]
```

<!-- [en] -->
## Run by address ip

Comment the following line in `/[EL_USER]/erplibre/config.conf`

<!-- [fr] -->
## Exécuter par adresse IP

Commentez la ligne suivante dans `/[EL_USER]/erplibre/config.conf`

<!-- [common] -->
```
xmlrpc_interface = 0.0.0.0
proxy_mode = True
```

<!-- [en] -->
Add your address ip server_name in nginx config `/etc/nginx/sites-available/[EL_WEBSITE_NAME]`

Restart daemon:

<!-- [fr] -->
Ajoutez votre adresse IP comme server_name dans la configuration nginx `/etc/nginx/sites-available/[EL_WEBSITE_NAME]`

Redémarrer le daemon :

<!-- [common] -->
```bash
sudo systemctl restart nginx
sudo systemctl restart [EL_USER]
```

<!-- [en] -->
## Production execution

<!-- [fr] -->
## Exécution en production

<!-- [common] -->
```bash
cd /[EL_USER]/erplibre
./run.sh -d [DATABASE] --no-database-list
```

<!-- [en] -->
## Move prod database to dev

When moving prod database to your dev environment, you want to remove email servers and install user test to test the
database. WARNING, this is not safe for production, you will expose all data.

1. Copy your database image to directory image_db, exemple the image name is `my_db.zip`
1. Run

<!-- [fr] -->
## Déplacer la base de données de production vers le développement

Lorsque vous déplacez une base de données de production vers votre environnement de développement, vous souhaitez supprimer les serveurs de messagerie et installer un utilisateur de test pour tester la base de données. ATTENTION, ceci n'est pas sécuritaire pour la production, vous exposerez toutes les données.

1. Copiez votre image de base de données dans le répertoire image_db, par exemple le nom de l'image est `my_db.zip`
1. Exécutez

<!-- [common] -->
```bash
./script/database/db_restore.py --clean_cache --database test_my_db --image my_db
./script/addons/update_prod_to_dev.sh test_my_db
```

<!-- [en] -->
## Update production

Update all features.

<!-- [fr] -->
## Mise à jour de la production

Mettre à jour toutes les fonctionnalités.

<!-- [common] -->
```bash
./run.sh --limit-time-real 99999 --no-http --stop-after-init -u all -d DATABASE
```

<!-- [en] -->
### Update modules of an instance run by systemd

`script/odoo/update_module.py` stops the unit, backs the database up,
updates the modules, restarts the unit and checks its log. The unit is only
read, never modified, and a unit that was running is restarted whatever
happens. Always simulate first:

<!-- [fr] -->
### Mettre à jour les modules d'une instance servie par systemd

`script/odoo/update_module.py` arrête l'unité, sauvegarde la base, met à
jour les modules, relance l'unité et vérifie son journal. L'unité est
seulement lue, jamais modifiée, et une unité qui tournait est relancée quoi
qu'il arrive. Toujours simuler d'abord :

<!-- [common] -->
```bash
./script/odoo/update_module.py --module 'my_module_*' --db DATABASE --dry-run
sudo ./script/odoo/update_module.py --module 'my_module_*' --db DATABASE
```

<!-- [en] -->
Before anything is stopped, the tool reads the Odoo configuration file the
way Odoo will read it at the restart: a key given twice, a comment after a
number (`workers = 4 # four`) or a memory limit written in MB instead of
bytes refuses the update (code 2), since the stopped unit would not come
back. See "Validate odoo.conf" below.

After a verified restart, the tool checks the health of the local instance
(see below; findings are warnings, never a failure of the update), and
`--warmup-deep` first warms up the public pages and their asset bundles.

With `--warmup-login` and `--warmup-key-file`, or the `login` and
`api_key_file` of the profile group `warmup`, the deep warm-up also loads
the read-only views; the key is read before anything is stopped, and the
production menu hands a KeePass key over as a 0600 file. The menu proposes
the deep warm-up by default. `--i18n-overwrite` lets the translations of
the modules' `.po` files replace those of the database, edited ones
included; the menu asks for it, No by default. After a success, the report
compares the versions of the installed modules before and after the
update.

`--restart-only` restarts the unit with the same guards, without `-u` or
backup, for example after a change to `odoo.conf`. `--update-list` updates
the apps list through an `odoo shell` built from the unit's `ExecStart`
(its `--addons-path` included), Odoo left running, and lists the modules
not installed whose code is missing; `--remove-missing` then removes them
from the list, after a backup and a confirmation on the terminal (or
`--yes`).

`--restart-postgresql` also restarts the PostgreSQL server while Odoo is
stopped, then waits until it accepts connections. Every database of the
server loses its sessions: they are listed before anything is stopped and
confirmed on the terminal (or `--yes`); without either, another database
with sessions refuses (code 2). `--zip ARCHIVE` brings the code of the
modules for a server without git: the archive is checked before the stop
(no path leaving the addons directory, no symbolic link), and each module
folder replaces the one of the addons directory after a tar copy of it.
`--rollback git` notes the commits of the repositories of the
`addons_path` instead. With either, a failure of `-u` or of the restart
puts the code back and restores the database from the backup taken
before; the database left by the update is kept aside. `--no-backup` is
refused with them.

Before stopping a running unit, for an update as for `--restart-only`,
the tool waits for a quiet site, judged from PostgreSQL only: no session
of the database running a query or holding a transaction open, and no
transaction of the instance's role ended in the last 15 seconds. It reads
`pg_stat_activity` every 10 seconds, `--wait-quiet` seconds at most (600
by default, 0 reads once, field `wait_quiet` of the profile); a site still
busy then refuses the update (code 2), the unit never stopped, unless
`--force`. An activity that cannot be read counts as busy, and so does a
session of another role whose state the instance's role cannot read.
`--check-activity` reads it once and exits, read-only, without root when
run under the unit's account: 0 quiet, 3 busy or unreadable. It is
`TODO › Execute › Production › Update › Check site activity`.

A requested module that the database has not installed is listed as a
warning, since `-u` ignores it; the update is refused before the stop when
none is installed. After the stop, an Odoo without `-d` whose configuration
serves this database, or a PostgreSQL session still connected to it,
refuses the update unless `--force`. The journal is read a second time
after the warm-up and the health check. The report ends with the duration
of each phase and how long the site stayed down. Old update logs of the
database are removed after each real run (`--log-keep-days`, 180 days by
default, the 10 most recent kept), a value also editable in `TODO ›
Execute › Production › Settings`.

The same is reachable from `make todo`: `TODO › Execute › Production ›
Update`. Options, detection order and exit codes:
[script/odoo/README.md](../script/odoo/README.md).

<!-- [fr] -->
Avant tout arrêt, l'outil relit le fichier de configuration d'Odoo comme
Odoo le lira au redémarrage : une clé donnée deux fois, un commentaire
après un nombre (`workers = 4 # quatre`) ou une limite de mémoire écrite en
Mo au lieu d'octets refuse la mise à jour (code 2), puisque l'unité
arrêtée ne repartirait pas. Voir « Valider odoo.conf » plus bas.

Après une relance vérifiée, l'outil vérifie la santé de l'instance locale
(voir plus bas ; ses constats sont des avertissements, jamais un échec de
la mise à jour), et `--warmup-deep` préchauffe d'abord les pages publiques
et leurs paquets d'assets.

Avec `--warmup-login` et `--warmup-key-file`, ou le `login` et
l'`api_key_file` du groupe `warmup` du profil, le préchauffage profond
charge aussi les vues en lecture seule ; la clé est lue avant tout arrêt,
et le menu Production transmet une clé KeePass par un fichier 0600. Le
menu propose le préchauffage profond par défaut. `--i18n-overwrite` laisse
les traductions des fichiers `.po` des modules remplacer celles de la
base, modifiées comprises ; le menu la demande, Non par défaut. Après une
réussite, le rapport compare les versions des modules installés avant et
après la mise à jour.

`--restart-only` relance l'unité avec les mêmes garde-fous, sans `-u` ni
sauvegarde, par exemple après une modification d'`odoo.conf`.
`--update-list` met à jour la liste des applications par un `odoo shell`
construit à partir de l'`ExecStart` de l'unité (son `--addons-path`
compris), Odoo laissé en marche, et liste les modules non installés dont
le code manque ; `--remove-missing` les retire ensuite de la liste, après
une sauvegarde et une confirmation au terminal (ou `--yes`).

`--restart-postgresql` redémarre aussi le serveur PostgreSQL pendant
qu'Odoo est arrêté, puis attend qu'il accepte les connexions. Chaque base
du serveur perd ses sessions : elles sont listées avant tout arrêt et
confirmées au terminal (ou `--yes`) ; sans l'un ni l'autre, une autre base
qui a des sessions refuse (code 2). `--zip ARCHIVE` apporte le code des
modules à un serveur sans git : l'archive est contrôlée avant l'arrêt
(aucun chemin qui sort du dossier d'addons, aucun lien symbolique), et
chaque dossier de module remplace celui du dossier d'addons après une
copie tar de ce dernier. `--rollback git` note plutôt les commits des
dépôts de l'`addons_path`. Avec l'un ou l'autre, un échec de `-u` ou de la
relance remet le code et restaure la base depuis la sauvegarde prise
avant ; la base laissée par la mise à jour est gardée à part.
`--no-backup` est refusé avec eux.

Avant d'arrêter une unité qui tourne, pour une mise à jour comme pour
`--restart-only`, l'outil attend un site calme, jugé par PostgreSQL
seulement : aucune session de la base avec une requête en cours ou une
transaction ouverte, et aucune transaction du rôle de l'instance finie
dans les 15 dernières secondes. Il lit `pg_stat_activity` toutes les 10
secondes, `--wait-quiet` secondes au plus (600 par défaut, 0 lit une seule
fois, champ `wait_quiet` du profil) ; un site encore occupé ensuite refuse
la mise à jour (code 2), l'unité jamais arrêtée, sauf `--force`. Une
activité qui ne se lit pas compte comme occupée, tout comme une session
d'un autre rôle dont le rôle de l'instance ne lit pas l'état.
`--check-activity` la lit une fois et sort, en lecture seule, sans root
sous le compte de l'unité : 0 calme, 3 occupé ou illisible. C'est
`TODO › Exécution › Production › Mise à jour › Lire l'activité du site`.

Un module demandé que la base n'a pas installé est signalé, puisque `-u`
l'ignore ; la mise à jour est refusée avant l'arrêt quand aucun ne l'est.
Après l'arrêt, un Odoo sans `-d` dont la configuration sert cette base, ou
une session PostgreSQL encore connectée à elle, refuse la mise à jour sauf
`--force`. Le journal est relu une seconde fois après le préchauffage et la
santé. Le rapport finit par la durée de chaque phase et le temps où le site
est resté coupé. Les anciens journaux de mise à jour de la base sont
retirés après chaque exécution réelle (`--log-keep-days`, 180 jours par
défaut, les 10 plus récents gardés), une valeur aussi modifiable dans
`TODO › Exécution › Production › Réglages`.

Le même geste est accessible depuis `make todo` : `TODO › Exécution ›
Production › Mise à jour`. Options, ordre de détection et codes de sortie :
[script/odoo/README.fr.md](../script/odoo/README.fr.md).

<!-- [en] -->
### Verified backups

`script/database/odoo_backup.py` backs a database up in Odoo's own zip
format, verifies the file, keeps a daily, weekly and monthly retention,
reports the age of the last success, test-restores into a temporary
database and restores into a new database only. `update_module.py` uses it
for its backup before an update, under the same database lock.

<!-- [fr] -->
### Sauvegardes vérifiées

`script/database/odoo_backup.py` sauvegarde une base au format zip d'Odoo,
vérifie le fichier, tient une rétention quotidienne, hebdomadaire et
mensuelle, donne l'âge du dernier succès, essaie la restauration dans une
base temporaire et ne restaure que dans une nouvelle base.
`update_module.py` s'en sert pour sa sauvegarde avant une mise à jour, sous
le même verrou de base.

<!-- [common] -->
```bash
./script/database/odoo_backup.py --db DATABASE --dry-run
sudo ./script/database/odoo_backup.py --db DATABASE
./script/database/odoo_backup.py --status
sudo ./script/database/odoo_backup.py --test-restore --db DATABASE
```

<!-- [en] -->
The scheduled backup is a systemd service and timer written by
`script/systemd/install_backup_timer.py`. The service runs the backup as
the account of the Odoo unit, never as root, with every option in its
`ExecStart`; the timer runs daily at 03:00 by default (`--on-calendar`),
with `RandomizedDelaySec` and `Persistent=true`. A tmpfiles.d entry
creates the shared lock file `/run/lock/erplibre-db-DATABASE.lock` at
boot, so the account can take the lock where `/run/lock` belongs to root.
Before writing anything, the script checks as that account that it can
run the interpreter and read the tool and the Odoo configuration. It
refuses to replace a file it did not write, and `--uninstall` keeps the
backups:

<!-- [fr] -->
La sauvegarde planifiée est un service et une minuterie systemd écrits par
`script/systemd/install_backup_timer.py`. Le service lance la sauvegarde
sous le compte de l'unité Odoo, jamais en root, toutes ses options dans son
`ExecStart` ; la minuterie part chaque jour à 03:00 par défaut
(`--on-calendar`), avec `RandomizedDelaySec` et `Persistent=true`. Une
entrée tmpfiles.d crée au démarrage le fichier du verrou partagé
`/run/lock/erplibre-db-DATABASE.lock` : le compte prend le verrou même là
où `/run/lock` appartient à root. Avant d'écrire quoi que ce soit, le
script vérifie sous ce compte qu'il peut lancer l'interpréteur et lire
l'outil et la configuration Odoo. Il refuse de remplacer un fichier qu'il
n'a pas écrit, et `--uninstall` garde les sauvegardes :

<!-- [common] -->
```bash
sudo ./script/systemd/install_backup_timer.py --db DATABASE --dry-run
sudo ./script/systemd/install_backup_timer.py --db DATABASE --copy-to backup@backup.example.org:/srv/backups
sudo ./script/systemd/install_backup_timer.py --db DATABASE --copy-to backup@backup.example.org:/srv/backups --copy-prune
sudo ./script/database/odoo_backup.py --test-restore --db DATABASE --file /var/backups/odoo/DATABASE/DATABASE_2031-03-09_030000.tar.xz
systemctl list-timers 'erplibre-backup-*'
sudo ./script/systemd/install_backup_timer.py --db DATABASE --uninstall
```

<!-- [en] -->
`--copy-to` adds an off-site copy, after the retention: rsync over ssh
with the account's key, which also sends again a copy missed or cut short
before, and never leaves a partial file under a final name. Without
`--copy-prune` the remote side has no retention and grows; with it, the
same retention applies to the backups listed at the destination, never to
one still present locally, at most `--copy-prune-max` per run, and nothing
else: a rebuilt server or a new destination does not empty the remote
history. Monitor `--status`: it exits with code 1 when the last success is
older than `--max-age` (or the profile's `max_age`) when given, else the
threshold derived from the schedule while the timer is installed, else
26 h, or when the last test restore failed; it warns about a missing or
stopped timer, a backup service without `--copy-to`, active `auto_backup`
crons that have a backup configuration, and a test restore older than 7
days. Archives of the older backup tool (`.zip` or `.tar.xz`, named
`DATABASE_YYYY-MM-DD_HHMMSS`) are not pruned nor seen by `--status`: test
or restore them with `--file`, then delete them by hand. All of it is also
in `make todo`: `TODO › Execute › Production › Backups` and `› systemd
timers`, which asks for the off-site copy and the calendar. Details,
retention rules and exit codes:
[script/database/README.md](../script/database/README.md).

<!-- [fr] -->
`--copy-to` ajoute une copie hors site, après la rétention : rsync sur ssh
avec la clé du compte, qui renvoie aussi une copie manquée ou tronquée
avant, et ne laisse jamais un fichier partiel sous un nom final. Sans
`--copy-prune`, le côté distant n'a pas de rétention et grossit ; avec, la
même rétention s'applique aux sauvegardes listées à la destination, jamais
à une encore présente en local, au plus `--copy-prune-max` par passage, et
rien d'autre : un serveur reconstruit ou une nouvelle destination ne vide
pas l'historique distant. Surveiller `--status` : il sort en code 1 quand
le dernier succès date de plus que `--max-age` (ou le `max_age` du profil)
s'il est donné, sinon le seuil déduit du calendrier tant que la minuterie
est installée, sinon 26 h, ou quand le dernier essai de restauration a
échoué ; il signale une minuterie absente ou arrêtée, un service de
sauvegarde sans `--copy-to`, des tâches `auto_backup` actives qui ont une
configuration de sauvegarde, et un essai de restauration de plus de 7
jours. Les archives de l'ancien
outil de sauvegarde (`.zip` ou `.tar.xz`, nommées
`BASE_AAAA-MM-JJ_HHMMSS`) ne sont ni élaguées ni vues par `--status` : les
essayer ou les restaurer par `--file`, puis les supprimer à la main. Tout
cela est aussi dans `make todo` : `TODO › Exécution › Production ›
Sauvegardes` et `› Minuteries systemd`, qui demande la copie hors site et
le calendrier. Détails, règles de rétention et codes de sortie :
[script/database/README.fr.md](../script/database/README.fr.md).

<!-- [en] -->
### Orphan tables

`script/database/orphan_tables.py` lists the tables no installed model
owns, which every backup copies, then exports one and drops it:
simulation first, the table name typed on the terminal (`--yes` skips
it), the lock of the database, and never a table of the `base` namespace
or one that a non-orphan table references. The export is verified before
the `DROP`, and the drop fails if a row was written since the export. In
`make todo`: `TODO › Execute › Production › Backups › Database
maintenance`. Details and exit codes:
[script/database/README.md](../script/database/README.md).

<!-- [fr] -->
### Tables orphelines

`script/database/orphan_tables.py` liste les tables qu'aucun modèle
installé ne réclame, que chaque sauvegarde recopie, puis en exporte une
et la supprime : simulation d'abord, nom de la table tapé au terminal
(`--yes` le saute), verrou de la base, et jamais une table de l'espace de
noms de `base` ni une table qu'une table non orpheline référence. L'export
est vérifié avant le `DROP`, et la suppression échoue si une ligne a été
écrite depuis l'export. Dans `make todo` : `TODO › Exécution › Production ›
Sauvegardes › Maintenance de la base`. Détails et codes de sortie :
[script/database/README.fr.md](../script/database/README.fr.md).

<!-- [en] -->
### Per-instance settings (profile)

Every production tool reads the lasting settings of an instance from one
JSON profile, `private/production/<unit>.json` of the tool's checkout
(`--profile FILE` names another one). It holds, per tool, the values its
command line would receive: `instance` (the database, shared),
`update_module`, `backup`, `backup_timer`, `log_check`, `mail_retry`,
`health_check` and `warmup`. The performance audit has a profile per
host, `private/production/host/local.json` or `host/pve-<target>.json`.
The directory is not versioned (`private/.gitignore`), and the file holds
no secret: a secret is a KeePass reference or an absolute path.

- The command line always wins: `--profile-unset NAME` drops one value,
  `--no-profile` ignores the file, `--profile-required` refuses to run
  without it. `--no-profile` makes the abbreviation `--no` ambiguous:
  spell options in full.
- Paths are absolute; the retention keeps at least one daily backup and
  two in all, `--max-age` stays at most 168 h; a journal pattern that
  matches any error line is refused.
- Under root, a profile that is a symbolic link, writable by its group or
  by all, or owned by another account, is refused (code 2).
- A value in conflict with the command line (`--namespace` with `--file`)
  is set aside with an ATTN, never an error.

`TODO › Execute › Production › Settings` edits it, as a Textual form or
line by line (`Production settings interface` in `TODO › Configuration`),
shows each value with its default and origin, checks it with this
checkout's tools before saving, previews how many backups a retention
change would delete, and offers to reinstall a timer whose unit uses the
profile when a value fixed at installation changes. A refused save returns
to the editor with every change kept; removing a secret deletes its
KeePass entry only when asked, once the profile is written.

Each command of the menu carries `--service` when the tool targets a unit
and `--profile <absolute path>`: the tool applies the profile itself, and
the simulation lists the values that come from it. Before a gesture that
writes, the question names the instance, the database and the profile
values that decide what is deleted, copied or ignored; the real run
carries `--profile-sha256`, refused when the profile changed since the
simulation.

```text
TODO › Execute › Production
🏭 Instance: <unit> · profile: private/production/<unit>.json (n value(s))
[1] Choose the instance
── Operate ──
[2] Update              update, simulate only, restart (with PostgreSQL),
                        apps list, modules without code, zip archive,
                        git rollback, site activity
[3] Backups             now, status, test restore, restore into a new database,
                        test restore of a file (.zip or older .tar.xz);
                        database maintenance: orphan tables, export then drop
[4] Journal and mail    Odoo errors (since the last check, last hours, per hour),
                        failed outgoing mail (list, retry), errors only,
                        mail diagnosis with the database, mail overview
[5] Health and warm-up  this instance, public URLs, deep warm-up,
                        odoo.conf (validate, preload, trim), deep warm-up
                        of a public URL, this instance with its asset
                        bundles
[6] Host audit          audit of this machine, its settings, JSON report,
                        modes, reversible tunings with an undo script
── Configure ──
[7] systemd timers      status and credentials, backup: install or update,
                        remove; warm-up after each start: install or
                        update, remove; scheduled health check: install
                        or update, remove
[8] Settings            edit, show, check, KeePass secrets, delete,
                        host audit settings
```

<!-- [fr] -->
### Réglages par instance (profil)

Chaque outil de production lit les réglages durables d'une instance dans
un seul profil JSON, `private/production/<unité>.json` du checkout de
l'outil (`--profile FICHIER` en nomme un autre). Il porte, par outil, les
valeurs que sa ligne de commande recevrait : `instance` (la base,
partagée), `update_module`, `backup`, `backup_timer`, `log_check`,
`mail_retry`, `health_check` et `warmup`. L'audit de performance a un
profil par hôte, `private/production/host/local.json` ou
`host/pve-<cible>.json`. Le dossier n'est pas versionné
(`private/.gitignore`), et le fichier ne porte aucun secret : un secret
est une référence KeePass ou un chemin absolu.

- La ligne de commande gagne toujours : `--profile-unset NOM` retire une
  valeur, `--no-profile` ignore le fichier, `--profile-required` refuse de
  tourner sans lui. `--no-profile` rend l'abréviation `--no` ambiguë :
  écrire les options en entier.
- Les chemins sont absolus ; la rétention garde au moins une sauvegarde
  quotidienne et deux en tout, `--max-age` reste d'au plus 168 h ; un
  motif de journal qui trouve n'importe quelle ligne d'erreur est refusé.
- Sous root, un profil qui est un lien symbolique, inscriptible par son
  groupe ou par tous, ou qui appartient à un autre compte, est refusé
  (code 2).
- Une valeur en conflit avec la ligne de commande (`--namespace` avec
  `--file`) est écartée avec un ATTN, jamais une erreur.

`TODO › Exécution › Production › Réglages` l'édite, en formulaire Textual
ou ligne par ligne (`Interface des réglages de production` dans
`TODO › Configuration`), montre chaque valeur avec son défaut et son
origine, le vérifie avec les outils de ce checkout avant d'enregistrer,
annonce combien de sauvegardes un changement de rétention supprimerait,
et propose de réinstaller une minuterie dont l'unité cite le profil quand
une valeur fixée à l'installation change. Un enregistrement refusé revient
à l'édition sans rien perdre ; retirer un secret ne supprime son entrée
KeePass que sur demande, une fois le profil écrit.

Chaque commande du menu porte `--service` quand l'outil vise une unité, et
`--profile <chemin absolu>` : l'outil applique lui-même le profil, et la
simulation liste les valeurs qui en viennent. Avant un geste qui écrit, la
question nomme l'instance, la base et les valeurs du profil qui décident
de ce qui est supprimé, copié ou ignoré ; l'exécution réelle porte
`--profile-sha256`, refusé quand le profil a changé depuis la simulation.

```text
TODO › Exécution › Production
🏭 Instance : <unité> · profil : private/production/<unité>.json (n valeur(s))
[1] Choisir l'instance
── Exploiter ──
[2] Mise à jour             mettre à jour, simuler seulement, relancer (avec
                            PostgreSQL), liste des applications, modules sans
                            code, archive zip, retour git, activité du site
[3] Sauvegardes             maintenant, état, restauration d'essai,
                            restauration dans une nouvelle base,
                            essai d'un fichier (.zip ou ancien .tar.xz) ;
                            maintenance de la base : tables orphelines,
                            exporter puis supprimer
[4] Journal et courriels    erreurs d'Odoo (depuis la dernière lecture,
                            dernières heures, par heure), courriels en échec
                            (liste, renvoi), erreurs seules, diagnostic des
                            courriels avec la base, vue d'ensemble des
                            courriels
[5] Santé et préchauffage   cette instance, URL publiques, préchauffage,
                            odoo.conf (valider, précharger, réduire),
                            préchauffage d'une URL publique, cette instance
                            avec ses paquets d'assets
[6] Audit de l'hôte         audit de ce poste, ses réglages, rapport JSON,
                            modes, réglages réversibles avec script
                            d'annulation
── Configurer ──
[7] Minuteries systemd      état et credentials, sauvegarde : installer ou
                            mettre à jour, retirer ; préchauffage après
                            chaque démarrage : installer ou mettre à jour,
                            retirer ; santé planifiée : installer ou mettre
                            à jour, retirer
[8] Réglages                modifier, afficher, vérifier, secrets KeePass,
                            supprimer, réglages de l'audit de l'hôte
```

<!-- [en] -->
### Secrets and timers

A scheduled unit receives its secrets as systemd credentials, never on a
command line nor in the environment. The deployer (`--credential
NAME=PATH` of `install_backup_timer.py`) reads the file as root and
stores it according to the systemd version, checked before anything is
written. From the menu, todo checks this version itself, without sudo,
before asking for a secret:

- 250 and later, with `systemd-creds`: encrypted by `systemd-creds encrypt
  --with-key=host` (the secret on its standard input) into
  `/etc/credstore.encrypted/<unit>.<NAME>`, unit line
  `LoadCredentialEncrypted=`. A host key rather than the TPM, so that the
  file survives the migration or the restore of a VM; it is only readable
  with the host's `/var/lib/systemd/credential.secret`, so restoring
  `/etc` alone leaves the unit unable to start;
- 247 to 249, or without `systemd-creds`: in clear at rest, 0600 root in
  `/etc/credstore/<unit>.<NAME>`, unit line `LoadCredential=`, with a
  warning. Only a missing `systemd-creds` (code 127) leads here: any other
  failure of `systemd-creds --version` on 250+ is refused (code 2);
- before 247: refused (code 2).

The tool reads `$CREDENTIALS_DIRECTORY/<NAME>` first: inside the unit, the
credential wins over the file option and over the profile, the one
exception to "the command line wins". `warmup_http.py --deep` takes its
API key from the `warmup.api_key` credential this way, says where the key
comes from, and then also keeps the profile's `login`, even when the
profile only holds a KeePass reference.

A secret of the profile lives in KeePass, under
`ERPLibre/Production/<unit>/<name>`: `TODO › Execute › Production ›
Settings › Secrets in KeePass` asks for it with a hidden prompt, never in
the Textual form. For a run from the menu, todo writes it to a 0600 file
of a tmpfs (`$XDG_RUNTIME_DIR`, else `/dev/shm`; without either, the
secret is left out) and passes only its path. The file is removed when the
gesture ends, Ctrl-C and the retry under sudo included, and the leftovers
of a todo that no longer runs are purged when the Production menu opens. Without a KeePass file, todo asks
whether to continue without the authenticated warm-up, and the tool sets
the `login` aside.

The scheduled backup reads the instance profile at each run ("profile
mode": `--profile <path> --profile-required` in `ExecStart`) when its
account can read it and its checkout's tool supports it; otherwise every
value is written in `ExecStart` ("frozen mode") and a warning says that an
edit of the profile needs a reinstall. The database, the backup and state
directories, `--copy-to`, the calendar and the random delay are fixed at
installation either way: reinstall after changing them. Details:
[script/database/README.md](../script/database/README.md).

<!-- [fr] -->
### Secrets et minuteries

Une unité planifiée reçoit ses secrets en credentials systemd, jamais sur
une ligne de commande ni dans l'environnement. Le déployeur
(`--credential NOM=CHEMIN` d'`install_backup_timer.py`) lit le fichier en
root et le range selon la version de systemd, vérifiée avant toute
écriture. Depuis le menu, todo vérifie lui-même cette version, sans sudo,
avant de demander un secret :

- 250 et plus, avec `systemd-creds` : chiffré par `systemd-creds encrypt
  --with-key=host` (le secret sur son entrée standard) dans
  `/etc/credstore.encrypted/<unité>.<NOM>`, ligne d'unité
  `LoadCredentialEncrypted=`. Une clé d'hôte plutôt que le TPM, pour que
  le fichier survive à la migration ou à la restauration d'une VM ; il ne
  se lit qu'avec `/var/lib/systemd/credential.secret` de l'hôte : restaurer
  `/etc` seul rend l'unité incapable de démarrer ;
- 247 à 249, ou sans `systemd-creds` : en clair au repos, 0600 root dans
  `/etc/credstore/<unité>.<NOM>`, ligne d'unité `LoadCredential=`, avec un
  avertissement. Seul un `systemd-creds` absent (code 127) y mène : tout
  autre échec de `systemd-creds --version` sous 250 et plus est refusé
  (code 2) ;
- avant 247 : refus (code 2).

L'outil lit d'abord `$CREDENTIALS_DIRECTORY/<NOM>` : dans l'unité, le
credential passe avant l'option fichier et avant le profil, seule
exception à « la ligne de commande gagne ». `warmup_http.py --deep` prend
ainsi sa clé d'API du credential `warmup.api_key`, dit d'où vient la clé,
et garde alors aussi le `login` du profil, même quand le profil ne porte
qu'une référence KeePass.

Un secret du profil vit dans KeePass, sous
`ERPLibre/Production/<unité>/<nom>` : `TODO › Exécution › Production ›
Réglages › Secrets dans KeePass` le demande par une saisie masquée, jamais
dans le formulaire Textual. Pour un lancement depuis le menu, todo
l'écrit dans un fichier 0600 d'un tmpfs (`$XDG_RUNTIME_DIR`, sinon
`/dev/shm` ; sans l'un ni l'autre, le secret est laissé de côté) et ne
passe que son chemin. Le fichier est retiré à la fin du geste, Ctrl-C et
reprise sous sudo compris, et les restes d'un todo qui ne tourne plus sont
purgés à l'ouverture du menu Production. Sans fichier KeePass, todo demande s'il faut continuer sans le
préchauffage authentifié, et l'outil écarte le `login`.

La sauvegarde planifiée relit le profil de l'instance à chaque passage
(« mode profil » : `--profile <chemin> --profile-required` dans
`ExecStart`) quand son compte peut le lire et que l'outil de son checkout
le connaît ; sinon chaque valeur est écrite dans `ExecStart` (« mode
figé ») et un avertissement dit qu'une édition du profil demande une
réinstallation. La base, les dossiers de sauvegarde et d'état,
`--copy-to`, le calendrier et le délai aléatoire sont fixés à
l'installation dans les deux cas : réinstaller après les avoir changés.
Détails : [script/database/README.fr.md](../script/database/README.fr.md).

<!-- [en] -->
### Odoo journal

`script/odoo/log_check.py` reads the journal of the instance and says what
needs a look: Python tracebacks grouped by their final exception, other
`ERROR`/`CRITICAL` records, refused SQL queries, and mail sending failures
classified as transient or PERMANENT with the Odoo setting to check. It
reads the unit's `logfile` when its configuration sets one, otherwise
`journalctl` for the unit; `--file` reads any Odoo log file. Known harmless
messages are counted apart, and `--ignore REGEX` adds local ones. A
summary opens the report; each traceback carries a hint for its class of
exception, and a group that ended before the last restart of the unit
says so. Requests that a client sends straight to an Odoo port, bypassing
the reverse proxy (TLS to the plain HTTP port, scanners), are grouped by
source address: the HTTP and gevent ports must be reachable from the proxy
only. ACL refusals logged at `INFO` are counted apart, never to review.
`--with-db` adds, read-only and as the unit's account, the mails by state
and the outgoing mail servers, without personal data unless `--details`.

<!-- [fr] -->
### Journal d'Odoo

`script/odoo/log_check.py` lit le journal de l'instance et dit ce qui mérite
un regard : traces Python groupées par leur exception finale, autres
enregistrements `ERROR`/`CRITICAL`, requêtes SQL refusées, et échecs
d'envoi de courriel classés passagers ou PERMANENTS avec le réglage d'Odoo
à vérifier. Il lit le `logfile` de l'unité quand sa configuration en pose
un, sinon `journalctl` pour l'unité ; `--file` lit n'importe quel fichier
de journal d'Odoo. Les messages connus et sans gravité sont comptés à part,
et `--ignore REGEX` en ajoute de locaux. Un sommaire ouvre le rapport ;
chaque trace porte une indication selon sa classe d'exception, et un groupe
fini avant le dernier démarrage de l'unité le dit. Les requêtes qu'un
client envoie directement à un port d'Odoo, sans passer par le proxy
inverse (TLS vers le port HTTP simple, scanners), sont groupées par
adresse source : les ports HTTP et gevent ne doivent être joignables que
depuis le proxy. Les refus d'ACL journalisés en `INFO` sont comptés à
part, jamais à revoir. `--with-db` ajoute, en lecture seule et sous le
compte de l'unité, les courriels par état et les serveurs de courriel
sortant, sans donnée personnelle sauf `--details`.

<!-- [common] -->
```bash
./script/odoo/log_check.py --since-last
./script/odoo/log_check.py --last 6
./script/odoo/log_check.py --by-hour --days 7
./script/odoo/log_check.py --since-last --json
./script/odoo/log_check.py --last 24 --errors-only
sudo ./script/odoo/log_check.py --last 24 --with-db
```

<!-- [en] -->
`--since-last` remembers where it stopped (journal cursor, or file inode
and offset) in `/var/lib/erplibre-logcheck/<unit>.json` (`--state-dir`),
only after a complete read; the first run covers the last 24 h. Without a
window option it reads the last 24 h. If the state folder is not writable
the report is still printed and says that the position was not saved; run
it with sudo, or point `--state-dir` to a folder the account can write. An
account in the `systemd-journal` (or `adm`) group reads the journal without
sudo; otherwise the tool exits with code 2 instead of reporting nothing.
Exit codes: 0 nothing to review, 1 something to review, 2 could not read.
It writes nothing but its state file. Details:
[script/odoo/README.md](../script/odoo/README.md).

<!-- [fr] -->
`--since-last` retient où il s'est arrêté (curseur du journal, ou inode et
octet d'un fichier) dans `/var/lib/erplibre-logcheck/<unité>.json`
(`--state-dir`), seulement après une lecture complète ; la première fois
couvre les dernières 24 h. Sans option de fenêtre, il lit les dernières
24 h. Si le dossier d'état n'est pas inscriptible, le rapport s'affiche
quand même et dit que la position n'a pas été retenue ; le lancer avec
sudo, ou désigner par `--state-dir` un dossier où le compte peut écrire. Un
compte du groupe `systemd-journal` (ou `adm`) lit le journal sans sudo ;
sinon l'outil sort en code 2 au lieu de ne rien signaler. Codes de sortie :
0 rien à revoir, 1 quelque chose à revoir, 2 lecture impossible. Il
n'écrit rien d'autre que son fichier d'état. Détails :
[script/odoo/README.fr.md](../script/odoo/README.fr.md).

<!-- [en] -->
### Failed outgoing mail

`script/odoo/mail_retry.py` lists the mails Odoo could not send in the last
`--days` (30), read-only, as the unit's account: date, subject, recipients
masked unless `--details`, and the cause, transient or PERMANENT. A
PERMANENT cause (authentication, sender, relay, TLS, invalid address) fails
again on resend until the named setting is fixed. Resending puts the chosen
mails back in the queue through the unit's Odoo shell and the ORM
(`action_retry`, or `state = outgoing` where that method does not exist);
the scheduled action "Mail: Email Queue Manager" sends them at its next
run, every hour by default in Odoo 18. `--send-now` sends them right away
in the same shell; `--interval S` sends them one by one, each in its own
SMTP session, S seconds apart, for a server that limits messages per
connection. Both report each mail: sent, deleted by Odoo after handling,
failed again or still queued. Each resend is traced by `logger -t
erplibre-mail-retry` (ids and outcome, never an address), else in
`/var/lib/erplibre-mail-retry/`. The list also shows the outgoing mail
servers, flags an address that is invalid or probably misspelled with a
masked correction and its linked document, `--sent N` adds the latest sent
mails and `--all-databases` counts failed and queued mails in every
database of the server, read-only.

<!-- [fr] -->
### Courriels sortants en échec

`script/odoo/mail_retry.py` liste les courriels qu'Odoo n'a pas pu envoyer
dans les `--days` derniers jours (30), en lecture seule, sous le compte de
l'unité : date, sujet, destinataires masqués sauf `--details`, et la
cause, passagère ou PERMANENTE. Une cause PERMANENTE (authentification,
expéditeur, relais, TLS, adresse invalide) échoue de nouveau au renvoi tant
que le réglage nommé n'est pas corrigé. Le renvoi remet les courriels
choisis en file par le shell d'Odoo de l'unité et l'ORM (`action_retry`, ou
`state = outgoing` là où la méthode n'existe pas) ; l'action planifiée
« Mail: Email Queue Manager » les envoie à son prochain passage, toutes les
heures par défaut en Odoo 18. `--send-now` les envoie tout de suite dans le
même shell ; `--interval S` les envoie un par un, chacun dans sa propre
session SMTP, à S secondes d'intervalle, pour un serveur qui limite les
messages par connexion. Les deux rapportent chaque courriel : envoyé,
supprimé par Odoo après traitement, de nouveau en échec ou encore en file.
Chaque renvoi est tracé par `logger -t erplibre-mail-retry` (ids et issue,
jamais d'adresse), sinon dans `/var/lib/erplibre-mail-retry/`. La liste
montre aussi les serveurs de courriel sortant, signale une adresse invalide
ou probablement mal tapée avec une correction masquée et son document lié,
`--sent N` ajoute les derniers envoyés et `--all-databases` compte les
courriels en échec et en file de chaque base du serveur, en lecture seule.

<!-- [common] -->
```bash
./script/odoo/mail_retry.py --dry-run
sudo ./script/odoo/mail_retry.py
sudo ./script/odoo/mail_retry.py --resend oldest 10 --yes
sudo ./script/odoo/mail_retry.py --resend all --yes --interval 30
./script/odoo/mail_retry.py --list --all-databases --sent 20
```

<!-- [en] -->
On a terminal, without `--resend`, a menu asks which ones to resend (all,
the oldest batch, chosen ids, one by one, none — the default); it is only
offered when the unit's Odoo shell can be run. Without a terminal,
`--resend all | oldest N | ids LIST` needs `--yes`. Exit codes: 0 nothing
failed or every chosen mail requeued, 1 failures left or part of the
selection skipped, 2 refused or impossible. Both tools are in `make todo`:
`TODO › Execute › Production › Journal and mail`. Details and the Odoo 12
to 18 matrix:
[script/odoo/README.md](../script/odoo/README.md).

<!-- [fr] -->
Sur un terminal, sans `--resend`, un menu demande lesquels renvoyer (tous,
les plus anciens, des ids choisis, un par un, aucun — le défaut) ; il n'est
offert que si le shell d'Odoo de l'unité peut se lancer. Sans terminal,
`--resend all | oldest N | ids LISTE` exige `--yes`. Codes de sortie : 0
aucun échec ou tous les courriels choisis remis en file, 1 des échecs
restent ou une partie de la sélection est ignorée, 2 refusé ou impossible.
Les deux outils sont dans `make todo` : `TODO › Exécution › Production ›
Journal et courriels`. Détails et matrice Odoo 12 à 18 :
[script/odoo/README.fr.md](../script/odoo/README.fr.md).

<!-- [en] -->
### Health check and cache warm-up

`script/odoo/health_check.py` checks, read-only, that an instance answers
and exposes nothing it should not. `--url https://host` probes through the
reverse proxy, as a browser would; `--local` probes the instance of the
detected systemd unit where Odoo listens. Each check says OK, ATTN, FAIL or
SKIP with a one-line hint: login page, `/web/health` (SKIP where the route
does not exist), TLS certificate (ATTN under 21 days, FAIL under 7),
HTTP to HTTPS redirect, HSTS, database manager and selector, bus path
behind the proxy (`/websocket` from Odoo 16, `/longpolling/poll` before),
robots.txt, the framing headers of the login page (ATTN when the proxy
strips both X-Frame-Options and CSP `frame-ancestors`), the
`redirect_uri` of each OAuth link of the login page (FAIL when its scheme,
host or port is not the URL's: `proxy_mode` or `X-Forwarded-*` missing),
and with `--mail-domain` the SPF, DMARC (and `--dkim-selector` DKIM) and
MX records, read by `dig` or `host` (ATTN without MX or with a null MX).
With `--local`, `mail_session_limit` reads the failed mails of the last
`--mail-days` (7, 0 disables) read-only as the unit's account and fails
when the SMTP server's per-session limit refused some, with the largest
recipient group and `mail.session.batch.size`; never an address.
`certbot_renewal` checks that `certbot.timer`, `snap.certbot.renew.timer`
or `/etc/cron.d/certbot` renews the certificates (ATTN when certbot is
installed without any; the Debian package's cron does not run under
systemd). Without root, an unreadable configuration no longer stops
`--local` when the unit's ExecStart names the port: port and database come
from it and the checks that read the file give a SKIP naming it; the TODO
menu passes `--strict-config` instead, and offers sudo. `--assets` fetches each
asset bundle the login page cites and fails on one that does not answer
200 (a blank page after an update). No credential, no cookie, no
third-party service.

<!-- [fr] -->
### Santé et préchauffage du cache

`script/odoo/health_check.py` vérifie, en lecture seule, qu'une instance
répond et n'expose rien de trop. `--url https://hote` sonde à travers le
proxy inverse, comme un navigateur ; `--local` sonde l'instance de l'unité
systemd détectée, là où Odoo écoute. Chaque vérification dit OK, ATTN, FAIL
ou SKIP avec un conseil d'une ligne : page de connexion, `/web/health`
(SKIP là où la route n'existe pas), certificat TLS (ATTN sous 21 jours,
FAIL sous 7), redirection HTTP vers HTTPS, HSTS, gestionnaire et sélecteur
de bases, chemin du bus derrière le proxy (`/websocket` dès Odoo 16,
`/longpolling/poll` avant), robots.txt, et avec `--mail-domain` les
enregistrements SPF, DMARC (et DKIM avec `--dkim-selector`), lus par `dig`
ou `host`, ainsi que le MX (ATTN sans MX ou avec un MX nul). La page de
connexion donne aussi ses en-têtes de cadre (ATTN quand le proxy retire à
la fois X-Frame-Options et `frame-ancestors` de CSP) et le `redirect_uri`
de chaque lien OAuth (FAIL quand son schéma, son hôte ou son port n'est
pas celui de l'URL : `proxy_mode` ou `X-Forwarded-*` manquent). Avec
`--local`, `mail_session_limit` lit les courriels en échec des
`--mail-days` derniers jours (7, 0 désactive) en lecture seule sous le
compte de l'unité et échoue quand la limite par session du serveur SMTP en
a refusé, avec le plus grand groupe de destinataires et
`mail.session.batch.size` ; jamais d'adresse. `certbot_renewal` vérifie que
`certbot.timer`, `snap.certbot.renew.timer` ou `/etc/cron.d/certbot`
renouvelle les certificats (ATTN quand certbot est installé sans aucun ;
le cron du paquet Debian ne tourne pas sous systemd). Sans root, une
configuration illisible n'arrête plus `--local` quand l'ExecStart de
l'unité nomme le port : port et base viennent de lui, et les vérifications
qui lisent le fichier rendent un SKIP qui le nomme ; le menu TODO passe
plutôt `--strict-config`, et propose sudo. `--assets` demande chaque paquet
d'assets que cite la page de connexion et échoue sur celui qui ne répond
pas 200 (une page blanche après une mise à jour). Aucun identifiant, aucun
cookie, aucun service tiers.

<!-- [common] -->
```bash
./script/odoo/health_check.py --url https://odoo.example.org --mail-domain example.org
./script/odoo/health_check.py --local --json
./script/odoo/warmup_http.py --deep --local
./script/odoo/warmup_http.py --deep --url https://odoo.example.org --connect-to 127.0.0.1 --workers 4
./script/systemd/install_warmup_unit.py
sudo ./script/systemd/install_warmup_unit.py --apply --credential warmup.api_key=/root/warmup.key
./script/systemd/install_health_timer.py --on-failure notify-admin@%n
sudo ./script/systemd/install_health_timer.py --host --apply
systemctl --failed 'erplibre-*'
```

<!-- [en] -->
A default deployment exposes the database manager: Odoo keeps
`list_db = True` when the configuration does not set it, and the nginx
templates do not block `/web/database`. The check rightly reports FAIL on
`--url`; set `list_db = False` in the Odoo configuration, or deny
`/web/database` in nginx. Exit codes: 0 no FAIL (ATTN are listed), 1 at
least one FAIL, 2 could not check (usage, detection, configuration not
found, or unreadable and not worked around).

`script/odoo/warmup_http.py --deep` first waits for an answer from each
prefork worker (502, 503 and 504 from a reverse proxy mean "not ready
yet"), each probe also asking a static file on the Odoo port. It then
fetches `/web/login`, `/`, the `--page PATH` given, up to `--max-pages`
(20) pages of `/sitemap.xml` and the language variants they announce
(`hreflang`), the asset bundles they reference and, from Odoo 17, the web
client bundles. Each item is built once alone, then by the other lanes at
the same time: the lanes default to half the workers read from the unit
(at least 2, at most the workers, one when threaded or unknown behind
`--url`; `--workers` or `--repeat` set them). A 5xx answer is asked again
up to 4 times, never a 4xx. With `--login` and `--api-key-file` (an Odoo
API key read from a file, never on the command line), it also loads menus
and views through read-only RPC calls. `--verbose` prints one line per
request and the summary names the slowest one. It exits 0, or 1 with
`--strict` when a request failed. `update_module.py --warmup-deep` uses the
same lanes. With `--url`, both tools accept `--connect-to HOST[:PORT]`:
the connections go to that address (the local proxy, when the server
cannot reach its own public name) while the Host header, TLS SNI and
certificate keep the name of the URL. All of it is in `make todo`: `TODO ›
Execute › Production › Health and warm-up`. Details and the Odoo 12 to 18
matrix: [script/odoo/README.md](../script/odoo/README.md).

`script/systemd/install_warmup_unit.py` installs a deep warm-up run after
each start of the Odoo unit: a separate oneshot unit,
`erplibre-warmup-<unit>.service`, wanted by the Odoo unit, ordered after
it, never starting it, run as its account after `--delay` seconds (120).
It never runs as root: an Odoo unit without `User=` runs as root, so it
needs `--user` with an unprivileged account. It simulates by default; `--apply` writes (root, confirmation, `--yes`
skips it) and `--remove` takes it away. The API key reaches it only as the
systemd credential `warmup.api_key` (`--credential` or the absolute path
of the profile), never in the unit text. It is in `TODO › Execute ›
Production › systemd timers`.

`script/systemd/install_health_timer.py` schedules the health check: a
service and a timer, `erplibre-health-<unit>.service` and `.timer`, run
`health_check.py --local` as the account of the Odoo unit (never root),
`hourly` by default (`--on-calendar`, `--randomized-delay`), without
catching up a run missed while the machine was off. On a Proxmox VE host,
`--host` schedules `host_perf_audit.py --health` as root instead
(`erplibre-host-health.*`, run by `/usr/bin/python3 -I`); it is refused
when the audit file or one of its folders can be changed by an account
other than root, and its code 1 ("something to watch") is not a failure.
The report goes to the journal (`journalctl -u <service>`). A failed check
(a FAIL, a host problem, a check that could not run, or 30 minutes
exceeded) leaves the service `failed`, listed by `systemctl --failed`
until the next success; `--on-failure UNIT` adds `OnFailure=UNIT`, a
service systemd starts at each failure, for instance one that mails the
administrator (`%n` in its name becomes the failed unit); any other unit
type, such as `poweroff.target`, is refused. The health
settings come from the `health_check` group of the profile, read again at
each run when the unit's account can read it; the calendar, the random
delay and `--on-failure` are fixed at installation. Neither tool reads a
secret, and a URL carrying credentials is refused, so the unit text holds
none. Like the warm-up deployer it simulates by default; `--apply` writes
(root, confirmation, `--yes` skips it) and `--remove` takes both units
away. It is in `TODO › Execute › Production › systemd timers`, which asks
for the target on a Proxmox VE host.

**Validate odoo.conf.** Odoo has no command that only checks its
configuration file, and configparser keeps a comment written after a value
inside the value: only a line that starts with `#` or `;` is a comment.
`script/odoo/odoo_conf_check.py` reads the file the unit uses (or
`--file PATH`) the way Odoo will read it at its next start, without
starting anything: repeated keys and sections, lines outside a section,
values of typed and choice options refused by optparse, comments after a
connection value, memory limits in bytes, soft
limit above the hard one, `gevent` limits, old option names, with the
types of the Odoo version of the checkout. It adds workers and memory
advice from the processors and memory of the machine. Exit codes: 0 no
error, 1 Odoo would refuse the file, 2 could not check. `health_check.py
--local` reports the same as `odoo_conf`, and it is in `make todo`: `TODO ›
Execute › Production › Health and warm-up › Validate odoo.conf`.

**Static folders and addons_path.** From Odoo 16, each worker reads the
manifest of every module of every `addons_path` directory the first time
it serves a static file, in the order of ten seconds with a full ERPLibre
`addons_path`, paid by a visitor or by the first PDF report of the worker.
The server-wide module `erplibre_preload_statics` (in
`ERPLibre_erplibre_addons`) builds that list once in the main Odoo
process, before the workers start; every worker, recycled ones included,
inherits it. It is never installed in a database: it goes in
`server_wide_modules`, `base,web` kept. It does nothing before Odoo 16
nor in the gevent process, and a failure is only logged.
`health_check.py --local` reports `addons_path`: the directories that hold
no installed module (read-only, in the databases of the instance), never
the ones of `base`, `web` or a server-wide module. `odoo_conf_check.py
--preload` adds the module to `server_wide_modules`, `--trim` removes
those directories from `addons_path`; both write `odoo.conf` only after a
copy `odoo.conf.bak-YYYYMMDD-HHMMSS`, list the changes first and ask on
the terminal (`--yes` skips the question, `--dry-run` writes nothing,
without a terminal nothing is written). `--trim` refuses when the
installed modules cannot be read or one of them is in no directory; both
refuse when the unit passes `--load` or `--addons-path`, which win over
the file. Odoo reads the change at its next start (`update_module.py
--restart-only`). `warmup_http.py` detects the module and then asks a
single static file, as a control. `update_module.py` refuses (code 2,
nothing stopped) a server-wide module given to `-m` that the database has
not installed: `-u` does nothing for it. Both writes are in `TODO ›
Execute › Production › Health and warm-up`.

<!-- [fr] -->
Un déploiement par défaut expose le gestionnaire de bases : Odoo garde
`list_db = True` quand la configuration ne le pose pas, et les gabarits
nginx ne bloquent pas `/web/database`. La vérification rend à juste titre
un FAIL sur `--url` ; poser `list_db = False` dans la configuration d'Odoo,
ou refuser `/web/database` dans nginx. Codes de sortie : 0 aucun FAIL (les
ATTN sont listés), 1 au moins un FAIL, 2 vérification impossible (usage,
détection, configuration introuvable, ou illisible et non contournée).

`script/odoo/warmup_http.py --deep` attend d'abord une réponse de chaque
worker prefork (502, 503 et 504 d'un proxy inverse veulent dire « pas
encore prêt »), chaque sonde demandant aussi un fichier statique au port
d'Odoo. Il demande ensuite `/web/login`, `/`, les `--page CHEMIN` donnés,
au plus `--max-pages` (20) pages de `/sitemap.xml` et les variantes de
langue qu'elles annoncent (`hreflang`), les paquets d'assets qu'elles
citent et, dès Odoo 17, les paquets du client web. Chaque élément est
construit d'abord seul, puis par les autres voies à la fois : par défaut,
la moitié des workers lus dans l'unité (au moins 2, au plus les workers,
une seule en mode threadé ou derrière `--url`, où leur nombre est
inconnu ; `--workers` ou `--repeat` les fixent). Une réponse 5xx est
redemandée jusqu'à 4 fois, jamais un 4xx. Avec `--login` et
`--api-key-file` (une clé d'API Odoo lue dans un fichier, jamais sur la
ligne de commande), il charge aussi menus et vues par des appels RPC en
lecture seule. `--verbose` écrit une ligne par requête et le bilan nomme la
plus lente. Il sort en 0, ou en 1 avec `--strict` quand une requête a
échoué. `update_module.py --warmup-deep` prend les mêmes voies. Avec
`--url`, les deux outils acceptent `--connect-to HOTE[:PORT]` : les
connexions partent vers cette adresse (le proxy local, quand le serveur ne
joint pas son propre nom public), l'en-tête Host, le SNI de TLS et le
certificat gardant le nom de l'URL. Tout est dans `make todo` : `TODO ›
Exécution › Production › Santé et préchauffage`. Détails et matrice Odoo 12
à 18 : [script/odoo/README.fr.md](../script/odoo/README.fr.md).

`script/systemd/install_warmup_unit.py` installe un préchauffage profond
lancé après chaque démarrage de l'unité Odoo : une unité oneshot séparée,
`erplibre-warmup-<unité>.service`, voulue par l'unité Odoo, ordonnée après
elle, qui ne la démarre jamais, lancée sous son compte après `--delay`
secondes (120). Elle ne tourne jamais sous root : une unité Odoo sans
`User=` tourne sous root, et demande donc `--user` avec un compte sans
privilège. Il simule par défaut ; `--apply` écrit (root, confirmation,
que `--yes` saute) et `--remove` la retire. La clé d'API ne lui arrive que
par le credential systemd `warmup.api_key` (`--credential` ou le chemin
absolu du profil), jamais dans le texte de l'unité. Il est dans `TODO ›
Exécution › Production › Minuteries systemd`.

`script/systemd/install_health_timer.py` planifie la vérification de
santé : un service et une minuterie, `erplibre-health-<unité>.service` et
`.timer`, lancent `health_check.py --local` sous le compte de l'unité
Odoo (jamais root), `hourly` par défaut (`--on-calendar`,
`--randomized-delay`), sans rattraper un passage manqué machine éteinte.
Sur un hôte Proxmox VE, `--host` planifie plutôt `host_perf_audit.py
--health` sous root (`erplibre-host-health.*`, lancé par
`/usr/bin/python3 -I`) ; il est refusé quand le fichier de l'audit ou l'un
de ses dossiers peut être changé par un autre compte que root, et son
code 1 (« à surveiller ») n'est pas un échec. Le rapport va au journal
(`journalctl -u <service>`). Une vérification en échec (un FAIL, un
problème de l'hôte, une vérification impossible, ou 30 minutes
dépassées) laisse le service `failed`, listé par `systemctl --failed`
jusqu'au succès suivant ; `--on-failure UNITÉ` ajoute `OnFailure=UNITÉ`,
un service que systemd démarre à chaque échec, par exemple un qui écrit à
l'administrateur (`%n` dans son nom devient l'unité en échec) ; tout autre
type d'unité, comme `poweroff.target`, est refusé. Les
réglages de la santé viennent du groupe `health_check` du profil, relu à
chaque passage quand le compte de l'unité peut le lire ; le calendrier,
le délai aléatoire et `--on-failure` sont fixés à l'installation. Aucun
des deux outils ne lit de secret, et une URL qui porte un identifiant est
refusée : le texte de l'unité n'en porte aucun. Comme le déployeur du
préchauffage, il simule par défaut ; `--apply` écrit (root, confirmation,
que `--yes` saute) et `--remove` retire les deux unités. Il est dans
`TODO › Exécution › Production › Minuteries systemd`, qui demande la cible
sur un hôte Proxmox VE.

**Valider odoo.conf.** Odoo n'a pas de commande qui vérifie seulement son
fichier de configuration, et configparser garde dans la valeur un
commentaire écrit après elle : seule une ligne qui commence par `#` ou `;`
est un commentaire. `script/odoo/odoo_conf_check.py` lit le fichier de
l'unité (ou `--file CHEMIN`) comme Odoo le lira à son prochain démarrage,
sans rien lancer : clés et sections répétées, lignes hors section, valeurs
d'options typées et à choix refusées par optparse, commentaires après une
valeur de connexion, limites de mémoire en octets,
limite douce au-dessus de la dure, limites `gevent`, anciens noms
d'options, avec les types de la version d'Odoo du checkout. Il ajoute des
conseils de workers et de mémoire d'après les processeurs et la mémoire du
poste. Codes de sortie : 0 aucune erreur, 1 Odoo refuserait le fichier, 2
vérification impossible. `health_check.py --local` rend le même constat
sous `odoo_conf`, et l'outil est dans `make todo` : `TODO › Exécution ›
Production › Santé et préchauffage › Valider odoo.conf`.

**Dossiers statiques et addons_path.** Dès Odoo 16, chaque worker lit le
manifeste de chaque module de chaque dossier de l'`addons_path` au premier
fichier statique qu'il sert, de l'ordre de dix secondes avec un
`addons_path` ERPLibre complet, payées par un visiteur ou par le premier
rapport PDF du worker. Le module server-wide `erplibre_preload_statics`
(dans `ERPLibre_erplibre_addons`) bâtit cette liste une seule fois dans le
processus maître d'Odoo, avant le démarrage des workers ; chaque worker,
y compris ceux qui sont recyclés, en hérite. Il ne s'installe jamais dans
une base : il va dans `server_wide_modules`, `base,web` gardés. Il ne fait
rien avant Odoo 16 ni dans le processus gevent, et un échec est seulement
journalisé. `health_check.py --local` rend `addons_path` : les dossiers
qui ne portent aucun module installé (lus en lecture seule dans les bases
de l'instance), jamais ceux de `base`, de `web` ou d'un module
server-wide. `odoo_conf_check.py --preload` ajoute le module à
`server_wide_modules`, `--trim` retire ces dossiers de l'`addons_path` ;
les deux n'écrivent `odoo.conf` qu'après une copie
`odoo.conf.bak-AAAAMMJJ-HHMMSS`, listent d'abord les changements et
demandent au terminal (`--yes` saute la question, `--dry-run` n'écrit
rien, sans terminal rien n'est écrit). `--trim` refuse quand les modules
installés ne se lisent pas ou que l'un d'eux n'est dans aucun dossier ;
les deux refusent quand l'unité passe `--load` ou `--addons-path`, qui
l'emportent sur le fichier. Odoo lit le changement à son prochain
démarrage (`update_module.py --restart-only`). `warmup_http.py` détecte le
module et ne demande alors qu'un seul fichier statique, comme contrôle.
`update_module.py` refuse (code 2, rien d'arrêté) un module server-wide
passé à `-m` que la base n'a pas installé : `-u` n'en fait rien. Les deux
écritures sont dans `TODO › Exécution › Production › Santé et
préchauffage`.

<!-- [en] -->
### Host performance audit

`script/proxmox/host_perf_audit.py` measures, read-only, what limits the
performance of the host — processor, memory, disks, network, ZFS and, on
Proxmox VE, each guest — over a chosen duration, and prints a verdict per
resource, the answer to "are SSD disks justified?" and the settings to
consider as commands. Without `--apply` none is run; `--apply` (root)
applies only the reversible ones — `vm.swappiness`, the ARC maximum and
the I/O scheduler as running values, ZFS `compression`, `atime`, `sync`
and `recordsize` — after listing each with its current value and asking
once, and writes an undo script before the first change; never on the
disk of a running guest. It is in `make todo`:
`TODO › Execute › Production › Host audit` for this host, and the Proxmox
VE menu for the remembered hypervisor. The target is chosen first, then
its host profile (`private/production/host/local.json` or
`host/pve-<target>.json`) gives the default duration and the other
settings; a remote host does not have the file, so its values are sent as
validated options. `TODO › Execute › System › Performance audit of this
machine` runs the same audit of this host, with the same profile; next to
it, `TODO › Execute › System › System diagnostic` describes the machine at
one instant, pending security updates (apt simulation, without root) and
a required reboot included, and `TODO › Execute › System › Swap memory` applies the swap
and `vm.swappiness` settings with their boot file, which the audit only
prints. Details:
[script/proxmox/README.md](../script/proxmox/README.md).

<!-- [fr] -->
### Audit de performance de l'hôte

`script/proxmox/host_perf_audit.py` mesure, en lecture seule, ce qui
limite les performances de l'hôte — processeur, mémoire, disques, réseau,
ZFS et, sous Proxmox VE, chaque invité — sur une durée choisie, et affiche
un verdict par ressource, la réponse à « des disques SSD sont-ils
justifiés ? » et les réglages à envisager sous forme de commandes. Sans
`--apply`, aucune n'est exécutée ; `--apply` (root) n'applique que les
réversibles — `vm.swappiness`, le maximum de l'ARC et l'ordonnanceur
d'E/S en valeurs en marche, `compression`, `atime`, `sync` et
`recordsize` ZFS — après les avoir listés avec leur valeur actuelle et
demandé une fois, et écrit un script d'annulation avant le premier
changement ; jamais sur le disque d'un invité en marche. Il est dans
`make todo` : `TODO › Exécution › Production › Audit
de l'hôte` pour ce poste, et le menu Proxmox VE pour l'hyperviseur retenu.
La cible se choisit d'abord, puis son profil d'hôte
(`private/production/host/local.json` ou `host/pve-<cible>.json`) donne la
durée par défaut et les autres réglages ; un hôte distant n'a pas le
fichier, ses valeurs partent donc en options validées. `TODO › Exécution ›
Système › Audit de performance de ce poste` lance le même audit de ce
poste, avec le même profil ; à côté, `TODO › Exécution › Système ›
Diagnostic du système` décrit le poste à un instant, mises à jour de
sécurité en attente (simulation d'apt, sans root) et redémarrage requis
compris, et `TODO › Exécution ›
Système › Mémoire Swap` applique les réglages du swap et de
`vm.swappiness` avec leur fichier de démarrage, que l'audit ne fait
qu'afficher. Détails :
[script/proxmox/README.fr.md](../script/proxmox/README.fr.md).

<!-- [en] -->
# Postgresql

To show config files:
> psql -U postgres -c 'SHOW config_file'

Edit this file to accept interface from all networks:
> /var/lib/postgres/data/postgresql.conf

# Delete an instance in production

CAUTION, this will delete user's home, it's irrevocable.

<!-- [fr] -->
# Postgresql

Pour afficher les fichiers de configuration :
> psql -U postgres -c 'SHOW config_file'

Éditez ce fichier pour accepter les interfaces de tous les réseaux :
> /var/lib/postgres/data/postgresql.conf

# Supprimer une instance en production

ATTENTION, ceci supprimera le répertoire personnel de l'utilisateur, c'est irrévocable.

<!-- [common] -->
```bash
./script/database/delete_production.sh
```

<!-- [en] -->
# Update ip when public ip change with CloudFlare and crontab

First you need a valid python3 interpreter running with cloudflare module installed: (make sure your pip3 pointing the right python3)

<!-- [fr] -->
# Mettre à jour l'IP lorsque l'IP publique change avec CloudFlare et crontab

Vous avez d'abord besoin d'un interpréteur python3 valide avec le module cloudflare installé : (assurez-vous que votre pip3 pointe vers le bon python3)

<!-- [common] -->
```bash
pip3 install cloudflare==2.20.0
```

<!-- [en] -->
Then you need to create the cfg files with credentials for your cloudflare account.

<!-- [fr] -->
Ensuite, vous devez créer les fichiers cfg avec les identifiants de votre compte cloudflare.

<!-- [common] -->
```bash
mkdir ~/.cloudflare
```

<!-- [en] -->
Edit ~/.cloudflare/cloudflare.cfg

<!-- [fr] -->
Éditez ~/.cloudflare/cloudflare.cfg

<!-- [common] -->
```
[PROFILE_NAME]
email=EMAIL
token=TOKEN (Use the global API key so that it works)
```

<!-- [en] -->
Add your cron and specify the python3 you want to use with it.
- USER is the local user with permissions to execute the script
- PATH is path to inside of ERPLibre/deployment/ folder
- PROFILE_NAME must match the PROFILE_NAME in cloudflare.cfg
- CLOUDFLARE_ZONE_NAME is the name of the website zone on cloudflare
- DNS_NAME is the name of one DNS A record name available on that zone

Notes:
- Only one crontab is required because the script will automatically research all available zones with outdated ip and update them on all A records.
- For each crontab run, if public IP did not change compared to what is on cloudflare, the script will not do unnecessary changes and let everything as is.

<!-- [fr] -->
Ajoutez votre cron et spécifiez le python3 que vous souhaitez utiliser.
- USER est l'utilisateur local avec les permissions pour exécuter le script
- PATH est le chemin vers l'intérieur du dossier ERPLibre/deployment/
- PROFILE_NAME doit correspondre au PROFILE_NAME dans cloudflare.cfg
- CLOUDFLARE_ZONE_NAME est le nom de la zone du site web sur cloudflare
- DNS_NAME est le nom d'un enregistrement DNS A disponible sur cette zone

Notes :
- Un seul crontab est nécessaire car le script recherchera automatiquement toutes les zones disponibles avec une IP obsolète et les mettra à jour sur tous les enregistrements A.
- À chaque exécution du crontab, si l'IP publique n'a pas changé par rapport à ce qui est sur cloudflare, le script ne fera pas de changements inutiles et laissera tout en l'état.

<!-- [common] -->
```bash
vim /etc/crontab
# Add
*/5 * * * * USER cd PATH && python3 script/deployment/update_dns_cloudflare.py --profile PROFILE_NAME --zone_name CLOUDFLARE_ZONE_NAME --dns_name DNS_NAME --auto_sync
```

<!-- [en] -->
Check log with

<!-- [fr] -->
Vérifier les journaux avec

<!-- [common] -->
```bash
sudo journalctl -feu cron
```

<!-- [en] -->
If you want to log what is happening and when the script is run, like logging when ip changes, you can add a logging part to your cron

<!-- [fr] -->
Si vous souhaitez journaliser ce qui se passe et quand le script est exécuté, comme la journalisation des changements d'IP, vous pouvez ajouter une partie de journalisation à votre cron

<!-- [common] -->
```bash
vim /etc/crontab
# Add
*/5 * * * * USER cd PATH && python3 script/deployment/update_dns_cloudflare.py --profile PROFILE_NAME --zone_name CLOUDFLARE_ZONE_NAME --dns_name DNS_NAME --auto_sync > /home/USER/logs/update_dns_ZONE_NAME.log 2>&1

```

<!-- [en] -->
You can then read all logs with this command (Need to have ts installed: sudo apt install moreutils)

<!-- [fr] -->
Vous pouvez ensuite lire tous les journaux avec cette commande (Nécessite l'installation de ts : sudo apt install moreutils)

<!-- [common] -->
```bash
tail -f /home/USER/logs/update_dns_ZONE_NAME.log | ts
```

<!-- [en] -->
# Docker

## Update

When update a docker, you need to update the list of module.

Run script to update configuration :

<!-- [fr] -->
# Docker

## Mise à jour

Lors de la mise à jour d'un docker, vous devez mettre à jour la liste des modules.

Exécutez le script pour mettre à jour la configuration :

<!-- [common] -->
```bash
./script/docker/docker_gen_config.sh
```

<!-- [en] -->
Edit the docker-compose.yml and update the command line (change DATABASE) to :

<!-- [fr] -->
Éditez le docker-compose.yml et mettez à jour la ligne de commande (changez DATABASE) pour :

<!-- [common] -->
```yaml
    command: odoo --workers 2 -u erplibre_info -d DATABASE
```

<!-- [en] -->
Note, the goal is to call `env['ir.module.module'].update_list()`.

Restart the docker :

<!-- [fr] -->
Note, l'objectif est d'appeler `env['ir.module.module'].update_list()`.

Redémarrez le docker :

<!-- [common] -->
```bash
docker compose down
docker compose up -d
```

<!-- [en] -->
Revert the command in docker-compose.yml.

You can validate in log the update, you need to find `odoo.modules.loading: updating modules list`, check

<!-- [fr] -->
Annulez la commande dans docker-compose.yml.

Vous pouvez valider la mise à jour dans les journaux, vous devez trouver `odoo.modules.loading: updating modules list`, vérifiez

<!-- [common] -->
```bash
docker compose logs -f
```

<!-- [en] -->
## Update all

Do a backup on url https://HOST/web/database/manager

Edit the docker-compose.yml and update the command line (change DATABASE) to :

<!-- [fr] -->
## Tout mettre à jour

Faites une sauvegarde à l'URL https://HOST/web/database/manager

Éditez le docker-compose.yml et mettez à jour la ligne de commande (changez DATABASE) pour :

<!-- [common] -->
```yaml
    command: odoo --workers 2 -u all -d DATABASE
```

<!-- [en] -->
Watch log to see error, if you got error, you need to do some code to migrate your data, depend the case.

<!-- [fr] -->
Surveillez les journaux pour voir les erreurs, si vous obtenez une erreur, vous devez écrire du code pour migrer vos données, selon le cas.

<!-- [common] -->
```bash
make docker_show_logs_live
```
