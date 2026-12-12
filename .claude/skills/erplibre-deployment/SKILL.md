---
name: erplibre-deployment
description: >-
  Déploiement ERPLibre : installation de production, installation sans
  question, déploiement distant par SSH (make ssh_*), service systemd,
  nginx et SSL (certbot), DNS Cloudflare, Docker, VM QEMU/KVM et Proxmox,
  livrable hors ligne (erplibre_dist), moteur Set-OPS, VPN, NTFY,
  Asterisk, plateformes supportées, et le choix de
  l'interpréteur Python (EL_PYTHON_PROVIDER) comme du gestionnaire de
  paquets (EL_PIP_PROVIDER). À charger pour déployer, installer un
  serveur, ou changer de fournisseur Python.
---

# Déploiement

## Règles d'agent

- Toute cible qui touche un hôte se lit d'abord : `make -n <cible> SSH_HOST=<hôte>`.
- Ne jamais répondre à une question destructive (`delete_production.sh`,
  `make docker_volume_clean`, qui en pose deux) : c'est à l'utilisateur.
- `private/` ne part avec aucun déploiement : `make ssh_push` l'exclut, et
  `install_production.sh` reclone `origin`. Copier explicitement ce que le
  projet exige (voir la skill `erplibre-private-project`).

## Installation de production

`make install_production` lance `install_dev.sh` puis `install_production.sh` :
utilisateur système `EL_USER`, rôle PostgreSQL, clone de `origin` dans
`EL_HOME_ERPLIBRE`, dépôts extraits sur le SHA de leur `freeze-revision`
plutôt que sur leur branche si `FREEZE=1`, service systemd, nginx si
`EL_INSTALL_NGINX=True`. Régler d'abord `env_var.sh` : par défaut
`EL_HOME_ERPLIBRE` vaut le dossier courant, déjà occupé, et le clone échoue.
Dans `env_var.sh`, la valeur de production de `EL_USER`, `EL_HOME` et
`EL_HOME_ERPLIBRE` est en commentaire, sur la ligne juste au-dessus. Détail :
`doc/PRODUCTION.md`.

Sans question (VM, CI) :

```bash
make install_non_interactive FREEZE=1
./todo.sh install --non-interactive --help     # les réponses à fournir
```

## Déploiement distant par SSH

`conf/make.ssh.Makefile` : `ssh_check`, `ssh_push`, `ssh_install`,
`ssh_install_systemd`, `ssh_install_nginx` (`SSH_DOMAIN`), `ssh_run`,
`ssh_stop`, `ssh_restart`, `ssh_status`, `ssh_logs`, `ssh_make`
(`SSH_TARGET`), `ssh_dist` (`SSH_DIST`). Variables : `SSH_HOST` (requise),
`SSH_USER`, `SSH_PORT`, `SSH_KEY`, `SSH_PATH`, `SSH_JUMP` (machine de
rebond, passée en `-J` à ssh comme à rsync).

- `SSH_PORT` est vide par défaut : sans lui, le `Port` qu'un alias de
  `~/.ssh/config` déclare fait foi. Le poser l'écrase.
- `ssh_dist` construit SUR l'hôte le livrable hors ligne
  (`script/deployment/erplibre_dist.py --figer`, dans `SSH_DIST`, par
  défaut `~/erplibre-dist`), détaché : une connexion perdue n'arrête que
  le suivi, et relancer le verbe reprend la construction en cours. Le
  journal est `.erplibre-dist.log` dans `SSH_PATH`.

- `ssh_run` lance `make run` sur l'hôte : il bloque.
- `ssh_stop`, `ssh_restart`, `ssh_status`, `ssh_logs` visent une unité
  nommée `erplibre`, qui n'est pas le nom que posent les scripts systemd
  (ci-dessous) ; leur repli appelle une cible `process_kill_odoo` qui
  n'existe pas.
- `ssh_install_systemd` lance `install_daemon.py` sans sudo, alors qu'il
  exige root.
- `ssh_push` exclut `.git/` (et `private/`, `odoo<V>/`) : il met à jour un
  clone déjà présent dans `SSH_PATH`. Sur un hôte neuf, `ssh_install`, qui
  lance `make install_odoo_18` dans `SSH_PATH`, échoue faute de dépôt git :
  `script/manifest/manifest_revision.sh` lit la branche extraite pour
  `repo init`. Cloner d'abord ERPLibre dans `SSH_PATH` par `git clone`.

## Livrable hors ligne

`script/deployment/erplibre_dist.py --racine <checkout> --sortie <dossier>`
fait d'un ERPLibre installé UN dossier qui s'installe sans index : arbre
Odoo tiré de chaque commit figé par `git archive`, sans module
propriétaire, une roue par dépendance avec leur empreinte, le contrat
Set-OPS `setops-app.yml` (interpréteur que `mise lock` verrouille, paquets
Debian que lient directement les roues compilées), et une épreuve finale (venv neuf
sur CET interpréteur, `--no-index --require-hashes`, profil
`odoo<v>_base` de `conf/module_list_image_db_odoo.json` initialisé). Il
exige mise et se construit sur le système de la cible (Debian 13). Il
refuse un projet qui suit sa branche : `make repo_configure_all FREEZE=1`
d'abord, ou `--figer`. `script/deployment/erplibre_serve.py --port <port>
--etat <dossier>` lance l'Odoo du livrable depuis les variables libpq de
l'hôte ; `--venv-courant` sert par le venv qui le lance (celui que pose
Set-OPS). Détail : `script/deployment/README.md`.

## Set-OPS

Moteur externe qui bâtit un écosystème depuis un plan déclaratif (Ansible,
Proxmox). ERPLibre le LANCE sans le copier, depuis TODO › Execute › Deploy
› Set-OPS (`script/todo/setops_menu.py`). Il n'est pas installé par
défaut : `manifest/git_manifest_setops.xml` épingle son chemin et son SHA,
et `./script/manifest/update_manifest_local_setops.sh` est le seul geste
qui le rapatrie. Manuel : `doc/SETOPS.md`.

Les paquets d'ERPLibre qui le servent (README sauf `script/vault/`) :

- `script/setops/` : lecture du manifeste, état de l'intégration,
  environnement Ansible, écosystèmes, séquences du moteur ;
- `script/remote/` : le contrat d'exécution à distance
  (`appliance_ssh`), sonde d'hôte, cible de déploiement ;
- `script/vm/` : un vocabulaire pour trois backends (libvirt, Proxmox,
  lima) ;
- `script/posture/` : ce que le réseau d'une VM atteint, décidé avant
  qu'elle n'existe ;
- `script/vault/` : la seule voie d'accès aux secrets.

## systemd

Trois noms d'unité, selon l'outil :

- `script/systemd/install_daemon.sh` (appelé par `install_production.sh`) :
  `EL_CONFIG`, soit `erplibre_<dossier>` (`env_var.sh`).
- `script/systemd/install_daemon.py` : `--config-name`, sinon
  `erplibre_<user>_<dossier>` ; il exige root, `--dry-run` compris.
- `make ssh_*` : `erplibre`.

```bash
sudo .venv.erplibre/bin/python script/systemd/install_daemon.py --user <user> --home-erplibre <chemin> --dry-run
sudo journalctl -feu <nom de l'unité>
```

## nginx, SSL, DNS

```bash
sudo .venv.erplibre/bin/python script/nginx/deploy_nginx_and_certbot.py --domain <domaine> --generate_nginx --run_certbot --admin_email <courriel>
CLOUDFLARE_API_TOKEN=… .venv.erplibre/bin/python script/deployment/cloudflare_dns.py --domain <nom> --ip <adresse> --zone_name <zone>
```

Gabarits nginx par version : `script/nginx/template_nginx_*odoo_<V>.txt`.
`script/deployment/update_dns_cloudflare.py` (DDNS par cron) vise l'API 2.x
de cloudflare et échoue avec la bibliothèque de `.venv.erplibre`.

## Docker

```bash
make docker_run_daemon        # docker compose up -d (docker-compose.yml : Odoo, PostgreSQL 18 + PostGIS 3.6)
make docker_stop
make docker_show_logs_live
make docker_build_odoo_18     # docker_build_odoo_<V>, _clean : sans cache
```

`docker-compose.yml` (`make docker_run_daemon`) monte
`odoo<V>/addons/addons`, pas les dépôts d'un manifeste privé ;
`docker-compose-dev.yml` monte tout le checkout. Détail : `docker/README.md`.

## VM et services

- QEMU/KVM : `script/qemu/deploy_qemu.py --list-images`, puis `--dry-run`.
  `script/qemu/README.md`.
- Proxmox VE : `script/proxmox/README.md` (TODO › Execute › Deploy ›
  Proxmox VE).
- VPN : `script/vpn/` — cinq pilotes (L2TP/IPsec PSK, WireGuard, OpenVPN,
  OpenConnect, sshuttle), profils en JSON, secrets dans un coffre
  KeePassXC. `script/vpn/README.md`.
- NTFY : `script/install/install_ntfy.sh`, accès refusé par défaut
  (`NTFY_PUBLIC=1` le rouvre).
- Asterisk : `script/install/install_asterisk.sh`, sans FreePBX ; ses
  variables sont dans l'en-tête du script.

## Plateformes

`README.md`, section « Supported platforms » : distributions, NixOS
(`conf/nixos/erplibre.nix`), architectures amd64, arm64 et s390x
(`EL_ALLOW_UNSUPPORTED_ARCH=1` pour une autre). Ubuntu 20.04 et 22.04 sont
abandonnées : pikepdf exige qpdf >= 12.2, compilé en C++20.

## Interpréteur Python

`EL_PYTHON_PROVIDER` (dans `env_var.sh`) vaut `auto`, `mise` ou `pyenv`.
`auto` reprend un interpréteur DÉJÀ posé, quel que soit le fournisseur ; sinon
il préfère mise, qui pose un CPython précompilé, et retombe sur pyenv, qui le
compile.

Un seul fichier décide : `script/install/lib_python_provider.sh`. Devant un
terminal, l'installation propose mise juste avant que pyenv ne compile
(Entrée vaut oui), puis propose d'écrire son activation dans `~/.bashrc` (ou
`~/.zshrc`, non par défaut) ; `make install_mise` le pose sur demande. Sans
terminal — VM, Docker, CI — rien n'est demandé. Au bout de
`EL_QUESTION_DELAI` secondes (60) sans réponse, chaque question prend son
défaut : oui pour mise, non pour le `~/.bashrc`. Chaque venv s'installe dans
son propre processus : en mode `auto`, un refus de mise est donc retenu dans
`.erplibre-mise-refus`, à la racine du dépôt, pour que le délai écoulé au venv
suivant ne le renverse pas ; `make install_mise` pose mise et l'efface. Le
mode non interactif ne demande rien :
`EL_INSTALL_MISE=1|0` décide, et le menu TODO « sans interaction » pose 1, sauf
réponse déjà donnée.
Pas de binaire mise pour s390x à ce jour : cette architecture reste sur pyenv.

## Le Python de l'outillage

`conf/python-erplibre-version` (3.15.2) donne l'interpréteur de
`.venv.erplibre`, le venv d'outillage, distinct du venv Odoo (3.12.16 pour
Odoo 18.0). C'est la seule version que `script/` vise : là où une distribution
ne la porte pas, mise en pose une précompilée, et pyenv la compile en repli.

Le PATCH ne borne que le venv d'Odoo, dont le pyproject exige
`>=3.12.16,<3.13`. Pour l'outillage, la majeure.mineure suffit : exiger le
patch écarterait le Python d'une distribution d'un cran en retard — qui livre
3.15.0 quand conf/ demande 3.15.2 — et ferait compiler CPython pour rien.

`install_erplibre.sh` passe par `install_venv.sh`, donc par
`EL_PYTHON_PROVIDER`. Un venv dont `bin/python` n'est pas compatible (même
majeure.mineure, patch au moins égal) est DÉTRUIT puis rebâti : ce qui y avait
été posé à la main part avec lui. Le venv d'Odoo, lui, n'est rebâti que s'il
est HORS SERVICE : une simple différence de version le laisse en place, parce
que le rebâtir refait une installation Poetry entière. Un répertoire sans
`pyvenv.cfg` n'est jamais effacé.

`make` / `make todo` hors venv : TODO se relance dans `.venv.erplibre` ; si le
venv manque, il propose `install_erplibre.sh` en terminal, ou nomme la
commande.

Le hook `pre-commit` relaie `script/analyse/check_python_version.py` : il
signale le source qui ne parse pas sous cette version, sans bloquer, et dit
quand aucun interpréteur de cette version n'était là pour vérifier.

L'image Docker de production bâtit `.venv.erplibre` sur le Python d'Odoo de son
image de base, et s'arrête si ce Python ne sait pas importer les points
d'entrée que l'image lance (`docker/Dockerfile.prod.pkg`).

## Paquets Python

`EL_PIP_PROVIDER` (dans `env_var.sh`) vaut `auto`, `uv` ou `pip`. `auto` prend
uv s'il est présent et si le venv visé est en Python ≥ 3.8, sinon pip ; un
échec d'uv retombe sur pip. Un seul fichier décide :
`script/install/lib_pip_provider.sh`. uv n'est jamais installé
automatiquement — `make install_uv` porte cette décision.

Portée réelle : le venv d'outils et l'amorçage de Poetry. **`poetry install`
n'est pas concerné** — uv ne lit pas `poetry.lock` — et c'est pourtant l'étape
qui domine. Sur s390x le gain est quasi nul : une trentaine de paquets sans
roue se compilent, et uv n'enlève pas une seconde de gcc.
