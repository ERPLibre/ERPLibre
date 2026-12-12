<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->

<!-- [en] -->
# Information about deployment with cloudflare

The script update_dns_cloudflare.py is used to update all DNS for case of DDNS, when ip address change, with a cron. This version support an old version of cloudflare==2.20.0

The script cloudflare_dns.py is used to update specific address at a deployment.

<!-- [fr] -->
# Informations sur le déploiement avec Cloudflare

Le script update_dns_cloudflare.py est utilisé pour mettre à jour tous les DNS dans le cas d'un DDNS, lorsque l'adresse IP change, avec un cron. Cette version supporte une ancienne version de cloudflare==2.20.0

Le script cloudflare_dns.py est utilisé pour mettre à jour une adresse spécifique lors d'un déploiement.

<!-- [en] -->
# erplibre_serve.py — starting a hosted ERPLibre

`erplibre_serve.py --port <port> --etat <state dir>` starts the Odoo of an
ERPLibre checkout from the host's environment, the way a hosting server
provides it. The database connection comes from libpq's variables (`PGHOST`,
`PGDATABASE`, `PGUSER`, `PGPASSWORD`, `PGSSLMODE`, `PGSSLROOTCERT`); the master
password from `ODOO_ADMIN_PASSWD`. The database password never enters the
configuration file. The versions are ERPLibre's own: `.erplibre-version` and
`.odoo-version`, else the default pair of `conf/supported_version_erplibre.json`.

On each start it initialises an empty database with the profile — the
modules of the `odoo<version>_base` image of
`conf/module_list_image_db_odoo.json`, the ones ERPLibre's reference database
holds; `--profil` replaces it —, migrates when the code changed, serves
otherwise, and REFUSES an empty database that its state
directory had already initialised: a restore that did not happen must not be
covered by a fresh database.

It runs Odoo with `.venv.<pair>` of the checkout. `--venv-courant` uses the
venv that runs the launcher instead, for a host that lays its own venv (the
Set-OPS role names it after the interpreter); it refuses an interpreter that
is not a venv's, or not the pair's Python.

<!-- [fr] -->
# erplibre_serve.py — démarrer un ERPLibre hébergé

`erplibre_serve.py --port <port> --etat <dossier d'état>` démarre l'Odoo d'un
dépôt ERPLibre depuis l'environnement de l'hôte, tel qu'un serveur d'hébergement
le fournit. La connexion à la base vient des variables de libpq (`PGHOST`,
`PGDATABASE`, `PGUSER`, `PGPASSWORD`, `PGSSLMODE`, `PGSSLROOTCERT`) ; le mot de
passe maître de `ODOO_ADMIN_PASSWD`. Le mot de passe de la base n'entre jamais
dans le fichier de configuration. Les versions sont celles d'ERPLibre :
`.erplibre-version` et `.odoo-version`, sinon le couple par défaut de
`conf/supported_version_erplibre.json`.

À chaque démarrage, il initialise une base vide avec le profil — les modules
de l'image `odoo<version>_base` de `conf/module_list_image_db_odoo.json`, ceux
de la base de référence d'ERPLibre ; `--profil` le remplace —, migre quand le
code a changé, sert sinon, et REFUSE une base vide que son dossier d'état avait déjà
initialisée : une restauration qui n'a pas eu lieu ne doit pas être couverte
par une base neuve.

Il lance Odoo par le `.venv.<couple>` du dépôt. `--venv-courant` prend à la
place le venv qui exécute le lanceur, pour un hôte qui pose son propre venv
(le rôle de Set-OPS le nomme d'après l'interpréteur) ; il refuse un
interpréteur qui n'est pas celui d'un venv, ou pas le Python du couple.

<!-- [en] -->
With a remote database (the `distant` mode of an SSH deployment,
`script/remote/erplibre_base.py`), the systemd unit runs this launcher as the
service account, with `EnvironmentFile=/etc/erplibre/erplibre.env` (root,
0600) and the state directory `/var/lib/erplibre`. A database tool run by hand
on that machine sees neither: the ones that read the database through
`script/database/pg_connexion.py` (`db_restore.py`, `pg_state.py`,
`script/analyse/lib_analyse.py` and so `drill_guard.py`, the PostgreSQL check
of TODO's upgrade) take the connection from `ODOO_RC`, then `./config.conf`,
then `/etc/odoo/odoo.conf`, and reach the LOCAL PostgreSQL that the
installation still sets up. To aim at the served database, run the tool as the
service account with both the rendered configuration and the environment file:

<!-- [fr] -->
Avec une base distante (le mode `distant` d'un déploiement par SSH,
`script/remote/erplibre_base.py`), l'unité systemd lance ce lanceur sous le
compte du service, avec `EnvironmentFile=/etc/erplibre/erplibre.env` (root,
0600) et le dossier d'état `/var/lib/erplibre`. Un outil de base lancé à la
main sur cette machine ne voit ni l'un ni l'autre : ceux qui lisent la base
par `script/database/pg_connexion.py` (`db_restore.py`, `pg_state.py`,
`script/analyse/lib_analyse.py` et donc `drill_guard.py`, le contrôle
PostgreSQL de la mise à niveau de TODO) prennent la connexion dans `ODOO_RC`,
puis `./config.conf`, puis `/etc/odoo/odoo.conf`, et joignent le PostgreSQL
LOCAL que l'installation pose toujours. Pour viser la base servie, lancer
l'outil sous le compte du service avec la configuration rendue ET le fichier
d'environnement :

<!-- [common] -->
```bash
sudo systemd-run --quiet --pipe --wait \
  -p User=<service account> \
  -p EnvironmentFile=/etc/erplibre/erplibre.env \
  -p WorkingDirectory=<checkout> \
  --setenv=ODOO_RC=/var/lib/erplibre/odoo.conf \
  <command>
```

<!-- [en] -->
The environment file alone is not enough: an option of the configuration file
that carries a value replaces its libpq variable, and the `db_user` of
`config.conf` replaces `PGUSER`. `odoo.conf` alone is not enough either: it
holds no database password, which only the environment file carries. The
healthcheck's PostgreSQL check does not follow `ODOO_RC`: it takes the host
and port from `config.conf`. Never write the remote database into
`config.conf`: each installation rewrites that file, and the database would
silently become local again.

<!-- [fr] -->
Le fichier d'environnement seul ne suffit pas : une option du fichier de
configuration qui porte une valeur remplace sa variable libpq, et le `db_user`
de `config.conf` remplace `PGUSER`. `odoo.conf` seul ne suffit pas non plus :
il ne porte aucun mot de passe de base, que seul le fichier d'environnement
porte. Le contrôle PostgreSQL du bilan de santé ne suit pas `ODOO_RC` : il
prend l'hôte et le port dans `config.conf`. Ne jamais écrire la base distante
dans `config.conf` : chaque installation réécrit ce fichier, et la base
redeviendrait locale en silence.

<!-- [en] -->
# erplibre_dist.py — building a self-contained ERPLibre

`erplibre_dist.py --racine <ERPLibre checkout> --sortie <dir>` turns an
installed ERPLibre into ONE directory that installs without an index, for a
hosting server that reads an application from a single repository. Freeze the
checkout first: `make repo_configure_all FREEZE=1` puts every project on its
frozen commit, and the build refuses a project that still follows its branch.
The build reads the local manifest, not `manifest/`: without `--figer`, each
project whose local manifest commit differs from the one `manifest/` freezes
is named with a warning, and the build goes on; `--figer` follows
`manifest/`.

The directory holds the Odoo tree of the version, taken from each frozen
commit with `git archive` (no `.git`, no uncommitted or ignored file) and
without proprietary modules (OPL-1, OEEL-1, « Other proprietary »), one wheel
per dependency in `roues/` (those installed from git included) with
`requirements.lock.txt` naming each by its sha256, ERPLibre's version files, a `config.conf` whose `addons_path` is
relative, the `erplibre_serve.py` launcher, `PROVENANCE.lock` (the
commit of each project, the excluded modules and the interpreter), and
`setops-app.yml`, the Set-OPS application contract. The contract declares
the interpreter that `mise lock` pins for the pair's Python — a
python-build-standalone archive for x86_64 glibc, named by its sha256 —,
the wheels and their lock, the Debian packages of the libraries that the
compiled wheels link directly (`readelf -d`, `ldd`, then `dpkg -S`; apt
brings their dependencies, and a library not found refuses the build), and
the service command. The build ends with a proof: a fresh venv
on that interpreter — downloaded once into `~/.cache/erplibre-dist`, its sum
checked —, installed with `--no-index --require-hashes`, must initialise the
profile in a throwaway database. The bundle carries
`conf/module_list_image_db_odoo.json`, and a profile module it lacks (excluded
for its licence, or from a project outside the groups) refuses the build. Wheels built from source link the
build host's libraries (libpq, libldap…): the target runs the same system.

`--figer` runs the freeze first, behind the guards of
`Git repository › Repo › Switch to production`, run in `.venv.erplibre`:
nothing is frozen when `manifest/` freezes no commit, or when the sync would
discard local commits that no branch holds — each such repository is named
with `git -C <path> switch -c <branch>`, and a missing `.venv.erplibre` is a
refusal too. `--detache <journal>` runs the build in its
own session and follows the journal to the verdict: a dropped connection
stops only the follow-up, and the same command resumes it. TODO runs both on
the selected SSH target with `Deploy › SSH › Build the offline bundle`
(`make ssh_dist`, output in `SSH_DIST`, `~/erplibre-dist` by default) — a
build machine, since its repositories are frozen. The output is emptied
before each build except its `.git`, and only when it is a previous bundle
that does not overlap the checkout.

<!-- [fr] -->
# erplibre_dist.py — construire un ERPLibre autonome

`erplibre_dist.py --racine <dépôt ERPLibre> --sortie <dossier>` fait d'un
ERPLibre installé UN dossier qui s'installe sans index, pour un serveur
d'hébergement qui lit une application dans un seul dépôt. Figer d'abord :
`make repo_configure_all FREEZE=1` met chaque projet sur son commit figé, et
la construction refuse un projet qui suit encore sa branche. La construction
lit le manifeste local, pas `manifest/` : sans `--figer`, chaque projet dont
le commit du manifeste local diffère de celui que `manifest/` gèle est nommé
par un avertissement, et la construction continue ; `--figer` suit
`manifest/`.

Le dossier porte l'arbre Odoo de la version, tiré de chaque commit figé par
`git archive` (ni `.git`, ni fichier non commité ou ignoré) et sans modules
propriétaires (OPL-1, OEEL-1, « Other proprietary »), une roue par dépendance
dans `roues/` (celles installées depuis git comprises) avec
`requirements.lock.txt` qui nomme chacune par son sha256,
les fichiers de version d'ERPLibre, un `config.conf` dont l'`addons_path` est
relatif, le lanceur `erplibre_serve.py`, `PROVENANCE.lock` (le commit de
chaque projet, les modules exclus et l'interpréteur), et `setops-app.yml`, le
contrat d'application de Set-OPS. Le contrat déclare l'interpréteur que
`mise lock` verrouille pour le Python du couple — une archive
python-build-standalone x86_64 glibc, nommée par son sha256 —, les roues et
leur verrou, les paquets Debian des bibliothèques que lient directement les
roues compilées (`readelf -d`, `ldd`, puis `dpkg -S` ; apt tire leurs
dépendances, et une bibliothèque introuvable fait refuser la construction),
et la commande de service. La construction finit par une
épreuve : un venv neuf sur cet interpréteur — téléchargé une fois dans
`~/.cache/erplibre-dist`, somme vérifiée —, installé en `--no-index
--require-hashes`, doit initialiser le profil dans une base jetable. Le livrable porte
`conf/module_list_image_db_odoo.json`, et un module du profil qui lui manque
(exclu pour sa licence, ou d'un projet hors des groupes) fait refuser la
construction. Les roues construites depuis les sources lient
les bibliothèques de l'hôte de construction (libpq, libldap…) : la cible
exécute le même système.

`--figer` fige d'abord, derrière les gardes de
`Répertoire git › Repo › Passer en production`, jouées dans `.venv.erplibre` :
rien n'est figé quand `manifest/` ne gèle aucun commit, ou quand la
synchronisation jetterait des commits locaux qu'aucune branche ne tient —
chacun de ces dépôts est nommé avec `git -C <chemin> switch -c <branche>`, et
un `.venv.erplibre` absent est aussi un refus. `--detache <journal>` lance la
construction dans sa
propre session et suit le journal jusqu'au verdict : une connexion perdue
n'arrête que le suivi, et la même commande le reprend. TODO joue les deux sur
la cible SSH retenue par `Deploy › SSH › Construire le livrable hors ligne`
(`make ssh_dist`, sortie dans `SSH_DIST`, `~/erplibre-dist` par défaut) —
une machine de construction, puisque ses dépôts sont figés. La sortie est
vidée avant chaque construction, sauf son `.git`, et seulement si c'est un
livrable précédent qui ne chevauche pas le checkout.
