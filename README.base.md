<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->

<!-- [common] -->

# ERPLibre

<!-- [en] -->

ERPLibre is a CRM/ERP platform including automated installation, maintenance, and development of open source modules of
the Odoo community version. It is a "soft-fork" of the Odoo Community Edition (OCE), meaning it aims at contributing
back upstream.
It is based on a set of production-ready modules, supported by the Odoo Community Association (OCA) and an
ecosystem of specialized companies. This solution ensures digital sovereignty in a local environment while integrating
pre-trained Generative Transformers (GPT), bringing an additional dimension to data management and automation.

<!-- [fr] -->

ERPLibre est une plateforme CRM/ERP incluant l'installation, la maintenance et le développement automatisés de modules
open source de la version communautaire d'Odoo. C'est un "soft-fork" de l'Odoo Community Edition (OCE), ce qui signifie
qu'il vise à contribuer en amont.
Il est basé sur un ensemble de modules prêts pour la production, supportés par l'Odoo Community Association (OCA) et un
écosystème d'entreprises spécialisées. Cette solution assure la souveraineté numérique dans un environnement local tout
en intégrant des Transformers Génératifs Pré-entraînés (GPT), apportant une dimension supplémentaire à la gestion des
données et à l'automatisation.

<!-- [en] -->

Follow us on Mastodon : https://fosstodon.org/@erplibre

<!-- [fr] -->

Suivez-nous sur Mastodon : https://fosstodon.org/@erplibre

<!-- [en] -->

# Features

- **Multi-version Odoo support** : run Odoo 12.0, 13.0, 14.0, 15.0, 16.0, 17.0 and 18.0 in the same workspace, with independent Python virtual environments (`.venv.erplibre` and `.venv.odooXX`)
- **Interactive CLI (TODO.py)** : guided interactive tool for installation, execution, database management, code formatting, mobile compilation, and more. Launch it with `make`
- **Code generator** : generate Odoo modules automatically with support for views, portal, snippets, inheritance, i18n, and JavaScript
- **Selenium automation** : web testing and automation with Selenium Grid, video recording, and login automation
- **Mobile application** : ERPLibre Home Mobile (Owl + Capacitor), compiled and deployed via TODO.py
- **Docker deployment** : production-ready Docker images with PostgreSQL 18 and PostGIS
- **Deployment tools** : Nginx, Apache, Cloudflare DDNS, Certbot SSL, systemd services
- **Database tools** : backup, restore, clone, migration between versions, production-to-dev migration
- **Performance tools** : request-per-second measurement, parallel test execution, coverage analysis

<!-- [fr] -->

# Fonctionnalités

- **Support multi-version Odoo** : exécutez Odoo 12.0, 13.0, 14.0, 15.0, 16.0, 17.0 et 18.0 dans le même espace de travail, avec des environnements virtuels Python indépendants (`.venv.erplibre` et `.venv.odooXX`)
- **CLI interactif (TODO.py)** : outil interactif guidé pour l'installation, l'exécution, la gestion de bases de données, le formatage de code, la compilation mobile, et plus encore. Lancez-le avec `make`
- **Générateur de code** : générez des modules Odoo automatiquement avec support des vues, portail, snippets, héritage, i18n et JavaScript
- **Automatisation Selenium** : tests web et automatisation avec Selenium Grid, enregistrement vidéo et automatisation de connexion
- **Application mobile** : ERPLibre Home Mobile (Owl + Capacitor), compilée et déployée via TODO.py
- **Déploiement Docker** : images Docker prêtes pour la production avec PostgreSQL 18 et PostGIS
- **Outils de déploiement** : Nginx, Apache, Cloudflare DDNS, Certbot SSL, services systemd
- **Outils de base de données** : sauvegarde, restauration, clonage, migration entre versions, migration production vers développement
- **Outils de performance** : mesure de requêtes par seconde, exécution de tests en parallèle, analyse de couverture

<!-- [en] -->

# Supported Odoo versions

<!-- [fr] -->

# Versions Odoo supportées

<!-- [common] -->

| Odoo version | Python  | Status     |
|--------------|---------|------------|
| 18.0         | 3.12.16 | Active     |
| 17.0         | 3.10.18 | Inactive   |
| 16.0         | 3.10.18 | Inactive   |
| 15.0         | 3.8.20  | Deprecated |
| 14.0         | 3.8.20  | Deprecated |
| 13.0         | 3.7.17  | Deprecated |
| 12.0         | 3.7.17  | Deprecated |

<!-- [en] -->

Switch between versions with `make switch_odoo_18`, `make switch_odoo_16`, etc.

The Python in that table is the one of the Odoo virtual environment. The
tooling virtual environment `.venv.erplibre` (TODO, `repo`, formatters) runs
its own interpreter, **3.15.2**, set by `conf/python-erplibre-version`. Where a
distribution does not carry it, pyenv compiles it.

<!-- [fr] -->

Changez de version avec `make switch_odoo_18`, `make switch_odoo_16`, etc.

Le Python de ce tableau est celui de l'environnement virtuel Odoo.
L'environnement virtuel d'outillage `.venv.erplibre` (TODO, `repo`, formateurs)
tourne sur son propre interpréteur, **3.15.2**, fixé par
`conf/python-erplibre-version`. Là où une distribution ne le porte pas, pyenv
le compile.

<!-- [en] -->

# Supported platforms

- **Ubuntu** : 24.04, 25.10, 26.04 — 20.04 and 22.04 are dropped, pikepdf requiring a qpdf 12.2 built in C++20
- **Linux Mint** : 22.3
- **Debian** : 12 (bookworm) and 13 (trixie)
- **Fedora** : 41 and later
- **AlmaLinux, Rocky Linux** : 9 and 10 — RHEL and CentOS Stream take the same path
- **openSUSE** : Leap 16.0 and Tumbleweed
- **Arch Linux** : rolling release
- **NixOS** : 25.11 — the dependencies are DECLARED in `conf/nixos/erplibre.nix` and applied by `nixos-rebuild`, where the four other families install them one command at a time
- **macOS** : through mise or pyenv
- **Windows** : through WSL or Docker
- **Architectures** : amd64, arm64 and s390x (IBM Z mainframe). On any other, `make install_os` and `make install` say so and ask whether to go on; `EL_ALLOW_UNSUPPORTED_ARCH=1 make install_os` answers yes without asking, as needed without a terminal

<!-- [fr] -->

# Plateformes supportées

- **Ubuntu** : 24.04, 25.10, 26.04 — 20.04 et 22.04 sont retirées, pikepdf réclamant un qpdf 12.2 bâti en C++20
- **Linux Mint** : 22.3
- **Debian** : 12 (bookworm) et 13 (trixie)
- **Fedora** : 41 et suivantes
- **AlmaLinux, Rocky Linux** : 9 et 10 — RHEL et CentOS Stream empruntent le même chemin
- **openSUSE** : Leap 16.0 et Tumbleweed
- **Arch Linux** : rolling release
- **NixOS** : 25.11 — les dépendances y sont DÉCLARÉES dans `conf/nixos/erplibre.nix` puis appliquées par `nixos-rebuild`, là où les quatre autres familles les installent commande par commande
- **macOS** : par mise ou pyenv
- **Windows** : par WSL ou Docker
- **Architectures** : amd64, arm64 et s390x (mainframe IBM Z). Sur toute autre, `make install_os` et `make install` le disent et demandent s'il faut continuer ; `EL_ALLOW_UNSUPPORTED_ARCH=1 make install_os` répond oui sans question, comme il le faut sans terminal

<!-- [en] -->

# Installation in production

## Easy installation on Ubuntu or Debian using Docker

This has been tested in Debian 12 and Ubuntu 24.04 LTS.

**Note** : This is meant for a test environment, on a local network or similar environment not directly exposed to the
Internet.

<!-- [fr] -->

# Installation en production

## Installation facile sur Ubuntu ou Debian avec Docker

Ceci a été testé sur Debian 12 et Ubuntu 24.04 LTS.

**Note** : Ceci est prévu pour un environnement de test, sur un réseau local ou un environnement similaire non exposé
directement à Internet.

<!-- [en] -->

1. Make sure Docker and nginx web server are installed:<BR>
   `sudo apt install docker.io docker-compose-v2 nginx`
1. Get the latest ERPLibre Docker compose file:<BR>
   `wget https://raw.githubusercontent.com/ERPLibre/ERPLibre/master/docker-compose.yml`
1. Install and run ERPLibre with Docker running as a daemon (web server):<BR>
   `sudo docker compose up -d`
1. Open the final installation step at this web page :<BR>
   `http://[server IP]:8069/web/database/manager`<BR>
   ![odoo_first_installation.png](doc/image/odoo_first_installation.png)
1. Finish the installation by providing a database name, email and password. then click on **Create Database**.
   Depending on your system resources **this may take more than 2 minutes without feedback !** Check your browser
   loading indicator.
1. Next, the web page will reload itself, and you should see the Applications list in ERPLibre:<BR>
   ![odoo_application_list.png](doc/image/odoo_application_list.png)

   You can now personalize your ERPLibre installation.

<!-- [fr] -->

1. Assurez-vous que Docker et le serveur web nginx sont installés :<BR>
   `sudo apt install docker.io docker-compose-v2 nginx`
1. Obtenez le dernier fichier Docker compose d'ERPLibre :<BR>
   `wget https://raw.githubusercontent.com/ERPLibre/ERPLibre/master/docker-compose.yml`
1. Installez et lancez ERPLibre avec Docker en mode daemon (serveur web) :<BR>
   ``sudo docker compose up -d`
1. Ouvrez l'étape finale d'installation à cette page web :<BR>
   `http://[server IP]:8069/web/database/manager`<BR>
   ![odoo_first_installation.png](doc/image/odoo_first_installation.png)
1. Terminez l'installation en fournissant un nom de base de données, un courriel et un mot de passe, puis cliquez sur **Create Database**.
   Selon les ressources de votre système, **cela peut prendre plus de 2 minutes sans retour visuel !** Vérifiez
   l'indicateur de chargement de votre navigateur.
1. Ensuite, la page web se rechargera automatiquement et vous devriez voir la liste des applications dans ERPLibre :<BR>
   ![odoo_application_list.png](doc/image/odoo_application_list.png)

   Vous pouvez maintenant personnaliser votre installation ERPLibre.

<!-- [en] -->

For more information, read [Docker guide](./docker/README.md).

## Install from source code

### Automated installation

<!-- [fr] -->

Pour plus d'informations, consultez le [guide Docker](./docker/README.md).

## Installation depuis le code source

### Installation automatisée

<!-- [en] -->

For Debian/Ubuntu

<!-- [fr] -->

Pour Debian/Ubuntu

<!-- [common] -->

```bash
sudo apt install make python3
```

<!-- [en] -->

Clone the project:

<!-- [fr] -->

Clonez le projet :

<!-- [common] -->

```bash
git clone https://github.com/ERPLibre/ERPLibre.git
cd ERPLibre
```

<!-- [en] -->

Follow the instruction on the following script, it will try to detect your environment.

<!-- [fr] -->

Suivez les instructions du script suivant, il essaiera de détecter votre environnement.

<!-- [common] -->

```bash
make
```

<!-- [en] -->

`make` and `./install.sh` start TODO through the interpreter that can read it:
`.venv.erplibre` when it carries the right version, otherwise the system
`python3` when it is recent enough, otherwise the install itself — a system
older than `conf/python-erplibre-version` cannot parse the code, so it offers
the install rather than stopping on a syntax error. The install runs only on a
yes typed in a terminal (`o`, `oui`, `y` or `yes`); Enter alone, or no
terminal, means no. When the
environment is missing but the system Python suffices, TODO offers to run
`./script/install/install_erplibre.sh` (in a terminal) or prints that command. The install builds the environment
through `EL_PYTHON_PROVIDER` (mise or pyenv); an existing `.venv.erplibre` on
another Python version is DELETED and rebuilt, and whatever was installed in it
by hand goes with it.

<!-- [fr] -->

`make` et `./install.sh` lancent TODO par l'interpréteur capable de le lire :
`.venv.erplibre` quand il porte la bonne version, sinon le `python3` du système
s'il est assez récent, sinon l'installation elle-même — un système plus ancien
que `conf/python-erplibre-version` ne sait pas analyser le code, donc
l'installation est proposée plutôt que de s'arrêter sur une erreur de syntaxe.
Elle ne part que sur un oui tapé au terminal (`o`, `oui`, `y` ou `yes`) ;
Entrée seule, ou l'absence de terminal, vaut non. Quand
l'environnement manque mais que le Python du système suffit, TODO propose de
lancer `./script/install/install_erplibre.sh` (dans un terminal) ou affiche
cette commande. L'installation bâtit l'environnement par
`EL_PYTHON_PROVIDER` (mise ou pyenv) ; un `.venv.erplibre` existant sur une
autre version de Python est SUPPRIMÉ puis rebâti, et ce qu'on y avait posé à la
main part avec lui.

<!-- [en] -->

### Non-interactive installation

With nobody at the keyboard — a VM, a CI job, a script — the TODO install
menu takes its answers in advance and asks nothing:

<!-- [fr] -->

### Installation non interactive

Sans personne au clavier — une VM, une CI, un script — le menu Installation
de TODO prend ses réponses d'avance et ne demande rien :

<!-- [common] -->

```bash
./todo.sh install --non-interactive --target 18.0 --env dev --type standard --system yes
make install_non_interactive EL_INSTALL_TARGET=18.0 FREEZE=0 EL_WITH_EXTRA=0 EL_INSTALL_SYSTEM=1
```

<!-- [en] -->

| Answer | Option | Variable |
|---|---|---|
| Odoo version, or `q`, `w` as in the menu | `--target` | `EL_INSTALL_TARGET` |
| development or production (Odoo version only) | `--env dev\|prod` | `EL_FREEZE=0\|1` (make: `FREEZE`) |
| extra modules (Odoo version only) | `--type standard\|extra` | `EL_WITH_EXTRA=0\|1` |
| system packages first | `--system yes\|no` | `EL_INSTALL_SYSTEM=0\|1` |
| install mise rather than compile Python (when mise is absent) | `--mise yes\|no` | `EL_INSTALL_MISE=0\|1` |
| git identity, optional | `--git-name`, `--git-email` | `EL_GIT_NAME`, `EL_GIT_EMAIL` |
| Arch Linux options, optional | `--arch-options aur,zram,comfort,desktop,mirrors\|none` | `EL_ARCH_OPTIONS` |
| mirror country, with `mirrors` only | `--arch-mirror-country` | `EL_ARCH_MIRROR_COUNTRY` |

An option wins over its variable. None of these answers has a default: a
missing one stops the installation before it starts — before even the tools
virtualenv of a fresh clone — naming the option and the variable that give
it. The target `m` is refused in this mode: its last step chooses an Android
device at the keyboard. Without `--non-interactive` (or
`EL_NON_INTERACTIVE=1`), the answers given are used and the others asked.

In this mode, `EL_NON_INTERACTIVE=1` reaches every script of the
installation: apt answers no question and keeps a locally modified
configuration file, needrestart only lists the services to restart, and git,
pip and poetry never ask for credentials, and mise never asks to trust a
configuration file. sudo cannot ask for a password: open a sudo ticket just
before (`sudo -v`), which the installation keeps alive until it ends, or give
the account a password-less sudo; otherwise the installation stops at once
and says so. An
unsupported architecture still needs `EL_ALLOW_UNSUPPORTED_ARCH=1`. Without a
git identity, `repo init` runs without asking for one.

Someone who starts from the menu can also leave once the first questions are
answered: after the system question, **Rest of the installation** offers
*Unattended* (default, Enter) or *Interactive*; the target `m` does not offer
it. Unattended, each following question takes its default answer — no git
identity is written, mise is installed when absent unless `--mise no` or
`EL_INSTALL_MISE=0` says otherwise, PyCharm is not offered — and, when the
system step was chosen, sudo asks for its password at that moment, once,
while someone is still there.

On Arch Linux, a yes to the system question is followed by **Arch Linux
options**, nothing checked: Enter installs none, `0` goes back and installs
nothing. In non-interactive mode they are never required and none is
installed without `--arch-options`; an unknown value is refused everywhere,
and the answer is ignored outside Arch. Each option is idempotent and a
failed one never stops the installation
(`script/install/lib_arch_options.sh`):

- `aur`: the AUR helper yay, built from `yay-bin` by makepkg as the user,
  never as root; it then installs `wkhtmltopdf-bin` when wkhtmltopdf is
  asked. An unreachable AUR skips it
- `zram`: compressed swap in memory by zram-generator (a quarter of the RAM,
  32 GiB at most, zstd) and its sysctl settings; an existing zram-generator
  configuration or an active zram is left alone, a disk swap stays
- `comfort`: bash-completion, pacman-contrib and `paccache.timer`
- `desktop`: fonts, CUPS printing, GNOME and gdm only when no desktop is
  present — no display manager enabled, no `startx` setup (`xorg-xinit`
  or `~/.xinitrc`), no known desktop or window manager such as i3 or
  sway — (gdm starts at the next boot), `LANG` only when unset
  (`EL_ARCH_LOCALE`, `en_US.UTF-8` by default) and `KEYMAP` only when unset
  and given by `EL_ARCH_KEYMAP`
- `mirrors`: reflector, before the full system upgrade; with a country,
  the mirrorlist before reflector is copied once to
  `mirrorlist.erplibre-avant-reflector`, then generated for that country
  (x86_64 only); without one, it is kept

Disks, encryption, boot loader, Secure Boot, TPM, kernels and graphics
drivers are never touched.

<!-- [fr] -->

| Réponse | Option | Variable |
|---|---|---|
| version d'Odoo, ou `q`, `w` comme dans le menu | `--target` | `EL_INSTALL_TARGET` |
| développement ou production (version d'Odoo seulement) | `--env dev\|prod` | `EL_FREEZE=0\|1` (make : `FREEZE`) |
| modules extra (version d'Odoo seulement) | `--type standard\|extra` | `EL_WITH_EXTRA=0\|1` |
| paquets du système d'abord | `--system yes\|no` | `EL_INSTALL_SYSTEM=0\|1` |
| poser mise plutôt que compiler Python (quand mise est absent) | `--mise yes\|no` | `EL_INSTALL_MISE=0\|1` |
| identité git, facultative | `--git-name`, `--git-email` | `EL_GIT_NAME`, `EL_GIT_EMAIL` |
| options Arch Linux, facultatives | `--arch-options aur,zram,comfort,desktop,mirrors\|none` | `EL_ARCH_OPTIONS` |
| pays des miroirs, avec `mirrors` seulement | `--arch-mirror-country` | `EL_ARCH_MIRROR_COUNTRY` |

Une option l'emporte sur sa variable. Aucune de ces réponses n'a de défaut :
une réponse manquante arrête l'installation avant qu'elle commence — avant
même le venv d'outillage d'un clone neuf — en nommant l'option et la
variable qui la donnent. La cible `m` est refusée dans ce mode : sa dernière
étape fait choisir un appareil Android au clavier. Sans `--non-interactive`
(ou `EL_NON_INTERACTIVE=1`), les réponses données servent et les autres sont
demandées.

Dans ce mode, `EL_NON_INTERACTIVE=1` atteint chaque script de
l'installation : apt ne pose aucune question et garde un fichier de
configuration modifié localement, needrestart se contente de lister les
services à relancer, git, pip et poetry ne demandent jamais d'identifiants,
et mise ne demande jamais d'approuver un fichier de configuration. sudo ne
peut pas demander de mot de passe : ouvrez un ticket sudo juste avant
(`sudo -v`), que l'installation garde vivant jusqu'à la fin, ou donnez au
compte un sudo sans mot de passe ; sinon l'installation s'arrête aussitôt et
le dit. Une architecture non supportée
demande toujours `EL_ALLOW_UNSUPPORTED_ARCH=1`. Sans identité git, `repo
init` tourne sans en demander.

Qui part du menu peut aussi s'en aller une fois les premières questions
répondues : après la question système, **Suite de l'installation** offre
*Sans interaction* (défaut, Entrée) ou *Interactive* ; la cible `m` ne l'offre
pas. Sans interaction, chaque question suivante prend sa réponse par défaut
— aucune identité git n'est écrite, mise est posé s'il manque sauf
`--mise no` ou `EL_INSTALL_MISE=0`, PyCharm n'est pas proposé — et, si
l'étape système a été choisie, sudo demande son mot de passe à ce moment,
une seule fois, tant que quelqu'un est là.

Sur Arch Linux, un oui à la question système est suivi des **Options Arch
Linux**, rien de coché : Entrée n'en pose aucune, `0` revient en arrière et
n'installe rien. En mode non interactif, elles ne sont jamais exigées et
aucune n'est posée sans `--arch-options` ; une valeur inconnue est refusée
partout, et la réponse est ignorée hors d'Arch. Chaque option est
idempotente et un échec n'arrête jamais l'installation
(`script/install/lib_arch_options.sh`) :

- `aur` : l'assistant AUR yay, construit depuis `yay-bin` par makepkg en
  utilisateur, jamais en root ; il pose ensuite `wkhtmltopdf-bin` quand
  wkhtmltopdf est demandé. Un AUR injoignable la saute
- `zram` : swap compressé en mémoire par zram-generator (le quart de la RAM,
  32 Gio au plus, zstd) et ses réglages sysctl ; une configuration
  zram-generator présente ou un zram actif sont laissés tels quels, un swap
  disque reste
- `comfort` : bash-completion, pacman-contrib et `paccache.timer`
- `desktop` : polices, impression CUPS, GNOME et gdm seulement sans bureau
  présent — aucun gestionnaire de session activé, aucun `startx`
  (`xorg-xinit` ou `~/.xinitrc`), aucun bureau ni gestionnaire de fenêtres
  connu comme i3 ou sway — (gdm s'ouvre au prochain démarrage), `LANG` seulement s'il n'est
  pas réglé (`EL_ARCH_LOCALE`, `en_US.UTF-8` par défaut) et `KEYMAP`
  seulement s'il n'est pas réglé et que `EL_ARCH_KEYMAP` le donne
- `mirrors` : reflector, avant la mise à jour complète du système ; avec un
  pays, la liste de miroirs d'avant reflector est copiée une fois dans
  `mirrorlist.erplibre-avant-reflector`, puis générée pour ce pays (x86_64
  seulement) ; sans pays, elle est gardée

Disques, chiffrement, chargeur d'amorçage, Secure Boot, TPM, noyaux et
pilotes graphiques ne sont jamais touchés.

<!-- [en] -->

### Manually

Into Ubuntu, minimal dependency:

<!-- [fr] -->

### Manuellement

Sous Ubuntu, dépendance minimale :

<!-- [common] -->

```bash
sudo apt install make git curl
```

<!-- [en] -->

Into Ubuntu, developer dependency:

<!-- [fr] -->

Sous Ubuntu, dépendance développeur :

<!-- [common] -->

```bash
sudo apt install make build-essential libssl-dev zlib1g-dev libreadline-dev libsqlite3-dev curl llvm libncurses5-dev libncursesw5-dev xz-utils tk-dev liblzma-dev libbz2-dev libldap2-dev libsasl2-dev
```

<!-- [en] -->

Clone the project:

<!-- [fr] -->

Clonez le projet :

<!-- [common] -->

```bash
git clone https://github.com/ERPLibre/ERPLibre.git
cd ERPLibre
```

<!-- [en] -->

`make install_os` detects the distribution and picks the right dependency script: apt for Ubuntu, Linux Mint and Debian, dnf for Fedora and the RHEL family, zypper for openSUSE, pacman for Arch, and a declarative module for NixOS. See the supported platforms above.

<!-- [fr] -->

`make install_os` détecte la distribution et choisit le bon script de dépendances : apt pour Ubuntu, Linux Mint et Debian, dnf pour Fedora et la famille RHEL, zypper pour openSUSE, pacman pour Arch, et un module déclaratif pour NixOS. Voir les plateformes supportées ci-dessus.

<!-- [common] -->

```bash
make install_os
make install_odoo_18
```

<!-- [en] -->

Install a specific Odoo version:

<!-- [fr] -->

Installez une version spécifique d'Odoo :

<!-- [common] -->

```bash
make install_odoo_16
make install_odoo_17
make install_odoo_18
```

<!-- [en] -->

Update your configuration if you need to run from another interface than 127.0.0.1, file `config.conf`

<!-- [fr] -->

Mettez à jour votre configuration si vous devez exécuter depuis une autre interface que 127.0.0.1, fichier `config.conf`

<!-- [common] -->

```
xmlrpc_interface = 0.0.0.0
```

<!-- [en] -->

Show version :

<!-- [fr] -->

Afficher la version :

<!-- [common] -->

```bash
make version
```

<!-- [en] -->

Besides Python, Odoo and Poetry, it lists the ERPLibre Home components cloned in the checkout — GNOME extension, Stream Deck program and games, mobile — as `vX.Y.HASH` (contract version and commit), with the contract version ERPLibre requires and the position against the manifest's `freeze-revision`; a missing component reads `not installed`.

<!-- [fr] -->

En plus de Python, Odoo et Poetry, elle liste les composants d'ERPLibre Home clonés dans le checkout — extension GNOME, programme et jeux du Stream Deck, mobile — en `vX.Y.HASH` (version du contrat et commit), avec la version du contrat qu'exige ERPLibre et la position par rapport au `freeze-revision` du manifeste ; un composant absent se lit `not installed`.

<!-- [common] -->

<!-- [en] -->

Ready to execute:

<!-- [fr] -->

Prêt à exécuter :

<!-- [common] -->

```bash
make run
```

<!-- [en] -->

# Test

Execute ERPLibre test with his code generator.

<!-- [fr] -->

# Test

Exécutez les tests ERPLibre avec son générateur de code.

<!-- [common] -->

```bash
time make test_full_fast
```

<!-- [en] -->

## Test verdicts in the requirement registry

The unit tests can send each test's verdict to the requirement registry of an
Odoo instance that runs the `erplibre_devops_requirement` module. A requirement
that a unit test proves lists a *Repository unit test* line with the
reference `erplibre:test/<file>::<Class>::<method>`. A test of the deck program,
cloned under `script/stream_deck/deck`, is named in its own repository:
`erplibre_streamdeck:tests/<file>::<Class>::<method>`. After the suite, the
runner writes the verdict of each declared reference that ran, with one call
per reference. A test that no requirement cites costs no call. A declared test
missing from a file that ran to the end is recorded as an error: it was renamed
or deleted, and its reference needs updating.

Four environment variables turn this on, all four or none. The login is a user
of the *Requirement test runner* group, and the key is that user's API key.
`read -rs` reads the key without echoing it and keeps it out of the shell
history:

<!-- [fr] -->

## Verdicts des tests dans le registre des requis

Les tests unitaires peuvent envoyer le verdict de chaque test au registre des
requis d'une instance Odoo qui porte le module `erplibre_devops_requirement`.
Un requis prouvé par un test unitaire liste une ligne *Test unitaire de
dépôt* avec la référence `erplibre:test/<fichier>::<Classe>::<méthode>`. Un
test du programme du deck, cloné sous `script/stream_deck/deck`, se nomme dans
son propre dépôt : `erplibre_streamdeck:tests/<fichier>::<Classe>::<méthode>`.
Après la suite, le lanceur écrit le verdict de chaque référence déclarée qui a
tourné, avec un appel par référence. Un test qu'aucun requis ne cite ne coûte
aucun appel. Un test déclaré absent d'un fichier qui a tourné jusqu'au bout est
noté en erreur : il a été renommé ou supprimé, et sa référence est à mettre à
jour.

Quatre variables d'environnement l'activent, les quatre ou aucune.
L'identifiant est un utilisateur du groupe *Lanceur de tests de requis*, et la
clé est la clé d'API de cet utilisateur. `read -rs` lit la clé sans l'afficher
et la garde hors de l'historique du shell :

<!-- [common] -->

```bash
export ERPLIBRE_REQUIREMENT_URL=https://odoo.example.com
export ERPLIBRE_REQUIREMENT_DB=registry
export ERPLIBRE_REQUIREMENT_LOGIN=test_runner
read -rs ERPLIBRE_REQUIREMENT_KEY && export ERPLIBRE_REQUIREMENT_KEY
./script/test/run_unit_test.sh
```

<!-- [en] -->

The URL must be HTTPS. Plain HTTP is accepted only for a loopback address,
such as an SSH tunnel to the instance, because the key travels with every call.
The tests themselves do not receive these variables. Each sent log has the key
masked, paths relative to the repository, and the home directory shown as `~`.

Without these variables, the runner opens no connection and its output is
unchanged. A failed send prints one warning line and stops. The exit code is
the suite's own; only Ctrl+C during the send ends `--watch`, with code 130. The
key is never printed.

<!-- [fr] -->

L'URL doit être en HTTPS. HTTP sans chiffrement n'est accepté que vers une
adresse de bouclage, comme un tunnel SSH vers l'instance, parce que la clé part
avec chaque appel. Les tests eux-mêmes ne reçoivent pas ces variables. Chaque
journal envoyé a la clé masquée, les chemins relatifs au dépôt et le répertoire
personnel affiché `~`.

Sans ces variables, le lanceur n'ouvre aucune connexion et sa sortie est
inchangée. Un envoi qui échoue affiche une ligne d'avertissement et
s'arrête. Le code de sortie est celui de la suite ; seul un Ctrl+C pendant
l'envoi met fin à `--watch`, avec le code 130. La clé n'est jamais affichée.

<!-- [en] -->

### Odoo module tests

`script/test/odoo_test_report.py` runs the tests of Odoo modules and sends
their verdicts with the same four variables. It installs the modules on a
throwaway database, `erplibre_odoo_test_<random>`, runs their standard tests,
drops the database and prints a summary. A requirement that an Odoo test proves
lists a *Python test* line whose reference is the dotted path of the test
method, `odoo.addons.<module>.tests.<file>.<Class>.<method>`. A `setUpClass`
error reaches every declared method of its class. A declared test missing from
a complete run, one where Odoo printed its final summary and returned the
tests' exit code, is recorded as an error. After an incomplete run, a declared
test that did not run keeps its last verdict, unless its module was never
reached.

<!-- [fr] -->

### Tests des modules Odoo

`script/test/odoo_test_report.py` lance les tests de modules Odoo et envoie
leurs verdicts avec les mêmes quatre variables. Il installe les modules sur une
base jetable, `erplibre_odoo_test_<aléatoire>`, lance leurs tests standard,
supprime la base et affiche un bilan. Un requis prouvé par un test Odoo liste
une ligne *Test Python* dont la référence est le chemin pointé de la méthode
de test, `odoo.addons.<module>.tests.<fichier>.<Classe>.<méthode>`. Une erreur
de `setUpClass` atteint chaque méthode déclarée de sa classe. Un test déclaré
absent d'un passage complet, où Odoo a écrit son bilan final et rendu le code
des tests, est noté en erreur. Après un passage incomplet, un test déclaré qui
n'a pas tourné garde son dernier verdict, sauf si son module n'a jamais été
atteint.

<!-- [common] -->

```bash
./script/test/odoo_test_report.py --modules erplibre_devops_requirement
```

<!-- [en] -->

Odoo never starts with the repository's `config.conf`: the run uses a generated
configuration that keeps only `addons_path` and the PostgreSQL access, listens
on 127.0.0.1 only, on two free ports, and never receives the registry
variables. `--keep-db` keeps the database and prints its name. The exit code is
0 when every test passes, 1 when a test fails, 2 when the run proves nothing
(a module that does not install, Odoo crashing, no test run), and 130 after
Ctrl+C, which still drops the database and sends nothing.

<!-- [fr] -->

Odoo ne démarre jamais avec le `config.conf` du dépôt : le passage utilise une
configuration générée qui n'en garde que `addons_path` et l'accès à
PostgreSQL, n'écoute que sur 127.0.0.1, sur deux ports libres, et ne reçoit
jamais les variables du registre. `--keep-db` garde la base et affiche son
nom. Le code de sortie vaut 0 quand tous les tests passent, 1 quand un test
échoue, 2 quand le passage ne prouve rien (un module qui ne s'installe pas,
Odoo qui plante, aucun test lancé), et 130 après Ctrl+C, qui supprime quand
même la base et n'envoie rien.

<!-- [en] -->

# Documentation

| Guide | Description |
|-------|-------------|
| [DISCOVER](doc/DISCOVER.md) | Learn and explore ERPLibre |
| [DEVELOPMENT](doc/DEVELOPMENT.md) | Development environment setup |
| [PRODUCTION](doc/PRODUCTION.md) | Production server deployment |
| [RUN](doc/RUN.md) | Execution modes and use cases |
| [CODE_GENERATOR](doc/CODE_GENERATOR.md) | Odoo module code generation |
| [MIGRATION](doc/MIGRATION.md) | Database migration between versions |
| [GIT_REPO](doc/GIT_REPO.md) | Git repository management |
| [IMPROVE_ODOO](doc/improve_odoo.md) | ERPLibre's Odoo fork and its patches |
| [streamdeck_game](doc/streamdeck_game.md) | Stream Deck games, a repository of their own |
| [erplibre_home_gnome_extension](doc/erplibre_home_gnome_extension.md) | The ERPLibre Home GNOME extension, a repository of its own |
| [erplibre_streamdeck_deck](doc/erplibre_streamdeck_deck.md) | The Stream Deck deck program, a repository of its own |
| [POETRY](doc/POETRY.md) | Python dependency management |
| [FAQ](doc/FAQ.md) | Frequently asked questions |
| [HOWTO](doc/HOWTO.md) | How-to guides |
| [WINDOWS_INSTALLATION](doc/WINDOWS_INSTALLATION.md) | Windows installation |

<!-- [fr] -->

# Documentation

| Guide | Description |
|-------|-------------|
| [DISCOVER](doc/DISCOVER.md) | Découvrir et explorer ERPLibre |
| [DEVELOPMENT](doc/DEVELOPMENT.md) | Configuration de l'environnement de développement |
| [PRODUCTION](doc/PRODUCTION.md) | Déploiement du serveur de production |
| [RUN](doc/RUN.md) | Modes d'exécution et cas d'utilisation |
| [CODE_GENERATOR](doc/CODE_GENERATOR.md) | Génération de code de modules Odoo |
| [MIGRATION](doc/MIGRATION.md) | Migration de base de données entre versions |
| [GIT_REPO](doc/GIT_REPO.md) | Gestion des dépôts Git |
| [IMPROVE_ODOO](doc/improve_odoo.fr.md) | Le fork Odoo d'ERPLibre et ses correctifs |
| [streamdeck_game](doc/streamdeck_game.fr.md) | Les jeux Stream Deck, un dépôt à part |
| [erplibre_home_gnome_extension](doc/erplibre_home_gnome_extension.fr.md) | L'extension GNOME ERPLibre Home, un dépôt à part |
| [erplibre_streamdeck_deck](doc/erplibre_streamdeck_deck.fr.md) | Le programme du deck Stream Deck, un dépôt à part |
| [POETRY](doc/POETRY.md) | Gestion des dépendances Python |
| [FAQ](doc/FAQ.md) | Foire aux questions |
| [HOWTO](doc/HOWTO.md) | Guides pratiques |
| [WINDOWS_INSTALLATION](doc/WINDOWS_INSTALLATION.md) | Installation sous Windows |

<!-- [en] -->

# Contributing

See [CONTRIBUTION.md](doc/CONTRIBUTION.md) for guidelines.

<!-- [fr] -->

# Contribution

Consultez [CONTRIBUTION.md](doc/CONTRIBUTION.md) pour les directives.

<!-- [en] -->

# License

This project is licensed under the [GNU Affero General Public License v3.0](LICENSE).

<!-- [fr] -->

# Licence

Ce projet est sous licence [GNU Affero General Public License v3.0](LICENSE).
