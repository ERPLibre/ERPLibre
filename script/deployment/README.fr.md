
# Informations sur le déploiement avec Cloudflare

Le script update_dns_cloudflare.py est utilisé pour mettre à jour tous les DNS dans le cas d'un DDNS, lorsque l'adresse IP change, avec un cron. Cette version supporte une ancienne version de cloudflare==2.20.0

Le script cloudflare_dns.py est utilisé pour mettre à jour une adresse spécifique lors d'un déploiement.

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

```bash
sudo systemd-run --quiet --pipe --wait \
  -p User=<service account> \
  -p EnvironmentFile=/etc/erplibre/erplibre.env \
  -p WorkingDirectory=<checkout> \
  --setenv=ODOO_RC=/var/lib/erplibre/odoo.conf \
  <command>
```

Le fichier d'environnement seul ne suffit pas : une option du fichier de
configuration qui porte une valeur remplace sa variable libpq, et le `db_user`
de `config.conf` remplace `PGUSER`. `odoo.conf` seul ne suffit pas non plus :
il ne porte aucun mot de passe de base, que seul le fichier d'environnement
porte. Le contrôle PostgreSQL du bilan de santé ne suit pas `ODOO_RC` : il
prend l'hôte et le port dans `config.conf`. Ne jamais écrire la base distante
dans `config.conf` : chaque installation réécrit ce fichier, et la base
redeviendrait locale en silence.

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