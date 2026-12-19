---
name: erplibre-deployment
description: >-
  Déploiement ERPLibre : installation de production, installation sans
  question, déploiement distant par SSH (make ssh_*), service systemd,
  nginx et SSL (certbot), DNS Cloudflare, Docker, VM QEMU/KVM et Proxmox,
  VPN, NTFY, infrastructure d'appel (coturn, ntfy, Let's Encrypt),
  Asterisk, serveur de cartes, géocodeur, plateformes supportées, et le
  choix de l'interpréteur Python (EL_PYTHON_PROVIDER) comme du gestionnaire
  de paquets (EL_PIP_PROVIDER). À charger pour déployer, installer un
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
(`SSH_TARGET`). Variables : `SSH_HOST` (requise), `SSH_USER`, `SSH_PORT`,
`SSH_KEY`, `SSH_PATH`.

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
  `repo init`. Cloner d'abord ERPLibre dans `SSH_PATH` par `git clone`, ou
  le poser par TODO › Exécution › Déployer › [1] Installer ERPLibre, qui
  clone et installe sur un chemin LIBRE d'ici ou d'un hôte de
  `~/.ssh/config`.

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
  Un membre du groupe `libvirt` le lance sans sudo : disque, graine et
  cache d'images passent par l'API de volumes de libvirt.
  `script/qemu/README.md`.
- Proxmox VE : `script/proxmox/README.md` (TODO › Execute › Deploy ›
  Proxmox VE).
- VPN : `script/vpn/` — cinq pilotes (L2TP/IPsec PSK, WireGuard, OpenVPN,
  OpenConnect, sshuttle), profils en JSON, secrets dans un coffre
  KeePassXC. `script/vpn/README.md`.
- NTFY : `script/install/install_ntfy.sh`, accès refusé par défaut
  (`NTFY_PUBLIC=1` le rouvre). Le menu l'installe par l'infrastructure
  d'appel (ci-dessous).
- Asterisk : `script/install/install_asterisk.sh`, sans FreePBX ; ses
  variables sont dans l'en-tête du script.
- Serveur de cartes : `script/install/install_map_server.sh` (TODO ›
  Execute › Deploy › Install map server) — tuiles PMTiles par Planetiler,
  Martin, nginx en HTTPS seul, OSRM en option ; le style MapLibre est
  réécrit par `script/install/map_style_rewrite.py`. Variables `MAP_*`
  dans l'en-tête du script.
- Géocodeur : `script/install/install_geocoder.sh` (TODO › Execute ›
  Deploy › Install geocoder, menu dans `script/todo/geocoder_menu.py`) —
  import Nominatim en Docker, substitué seulement une fois complet ; nginx
  en HTTPS seul, accès ouvert, à secret (`X-Geocoder-Key`) ou à liste
  d'adresses. Variables `GEO_*` dans l'en-tête du script.

## Infrastructure d'appel

TODO › Execute › Deploy › Call infrastructure (« Déployer - Infrastructure
d'appel ») installe sur un hôte, local ou par ssh, les serveurs des appels
Odoo et des notifications d'ERPLibre Home Mobile : coturn (STUN/TURN) et
ntfy, par les paquets (Debian, Ubuntu, Arch, sous systemd) ou en conteneurs
(Docker, Podman, Podman sans root). Le sous-menu branche ou retire un
serveur Odoo 18 (module optionnel `erplibre_turn`), prépare ntfy pour
l'app mobile, vérifie (vraie allocation TURN) et désinstalle d'après l'état
de l'hôte. Le mode production pose nginx devant ntfy, avec un certificat
fourni ou de Let's Encrypt (refuse de rester sans TLS) ; Let's Encrypt est
toujours précédé d'un essai certbot `--dry-run`.

- `script/todo/call_infra_menu.py` demande et affiche ;
  `script/todo/call_infra.py` décide et construit les scripts root, lancés
  par `sudo` ou ssh ; `script/todo/call_infra_container.py` porte ce qui
  est propre à Docker et à Podman (images épinglées, fichier compose).
- Scripts root, réglés par l'environnement que pose l'appelant :
  `script/install/install_coturn.sh`, `script/install/install_ntfy.sh`,
  `script/install/install_nginx.sh` (son propre site seulement, défi ACME
  puis relais https de ntfy) et `script/install/install_certbot.sh` (un
  certificat pour tous les noms, minuteur de renouvellement).
- `script/install/erplibre_call_deploy_hook.sh` est posé en crochet de
  déploiement certbot : au renouvellement, il copie le certificat pour
  coturn, qui le relit sans redémarrer.
- Test long, sur des VM jetables : `long_test/call_infra.py --dry-run`
  (TODO › Execute › Test › Long tests, entrées 22 et 23 ; `--scenario`,
  `--moteur`, `--detruire`).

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
