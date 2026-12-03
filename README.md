

# ERPLibre


ERPLibre is a CRM/ERP platform including automated installation, maintenance, and development of open source modules of
the Odoo community version. It is a "soft-fork" of the Odoo Community Edition (OCE), meaning it aims at contributing
back upstream.
It is based on a set of production-ready modules, supported by the Odoo Community Association (OCA) and an
ecosystem of specialized companies. This solution ensures digital sovereignty in a local environment while integrating
pre-trained Generative Transformers (GPT), bringing an additional dimension to data management and automation.


Follow us on Mastodon : https://fosstodon.org/@erplibre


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


# Supported Odoo versions


| Odoo version | Python  | Status     |
|--------------|---------|------------|
| 18.0         | 3.12.16 | Active     |
| 17.0         | 3.10.18 | Inactive   |
| 16.0         | 3.10.18 | Inactive   |
| 15.0         | 3.8.20  | Deprecated |
| 14.0         | 3.8.20  | Deprecated |
| 13.0         | 3.7.17  | Deprecated |
| 12.0         | 3.7.17  | Deprecated |


Switch between versions with `make switch_odoo_18`, `make switch_odoo_16`, etc.

The Python in that table is the one of the Odoo virtual environment. The
tooling virtual environment `.venv.erplibre` (TODO, `repo`, formatters) runs
its own interpreter, **3.15.2**, set by `conf/python-erplibre-version`. Where a
distribution does not carry it, pyenv compiles it.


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


# Installation in production

## Easy installation on Ubuntu or Debian using Docker

This has been tested in Debian 12 and Ubuntu 24.04 LTS.

**Note** : This is meant for a test environment, on a local network or similar environment not directly exposed to the
Internet.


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


For more information, read [Docker guide](./docker/README.md).

## Install from source code

### Automated installation


For Debian/Ubuntu


```bash
sudo apt install make python3
```


Clone the project:


```bash
git clone https://github.com/ERPLibre/ERPLibre.git
cd ERPLibre
```


Follow the instruction on the following script, it will try to detect your environment.


```bash
make
```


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


### Non-interactive installation

With nobody at the keyboard — a VM, a CI job, a script — the TODO install
menu takes its answers in advance and asks nothing:


```bash
./todo.sh install --non-interactive --target 18.0 --env dev --type standard --system yes
make install_non_interactive EL_INSTALL_TARGET=18.0 FREEZE=0 EL_WITH_EXTRA=0 EL_INSTALL_SYSTEM=1
```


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


### Manually

Into Ubuntu, minimal dependency:


```bash
sudo apt install make git curl
```


Into Ubuntu, developer dependency:


```bash
sudo apt install make build-essential libssl-dev zlib1g-dev libreadline-dev libsqlite3-dev curl llvm libncurses5-dev libncursesw5-dev xz-utils tk-dev liblzma-dev libbz2-dev libldap2-dev libsasl2-dev
```


Clone the project:


```bash
git clone https://github.com/ERPLibre/ERPLibre.git
cd ERPLibre
```


`make install_os` detects the distribution and picks the right dependency script: apt for Ubuntu, Linux Mint and Debian, dnf for Fedora and the RHEL family, zypper for openSUSE, pacman for Arch, and a declarative module for NixOS. See the supported platforms above.


```bash
make install_os
make install_odoo_18
```


Install a specific Odoo version:


```bash
make install_odoo_16
make install_odoo_17
make install_odoo_18
```


Update your configuration if you need to run from another interface than 127.0.0.1, file `config.conf`


```
xmlrpc_interface = 0.0.0.0
```


Show version :


```bash
make version
```


Besides Python, Odoo and Poetry, it lists the ERPLibre Home components cloned in the checkout — GNOME extension, Stream Deck program and games, mobile — as `vX.Y.HASH` (contract version and commit), with the contract version ERPLibre requires and the position against the manifest's `freeze-revision`; a missing component reads `not installed`.



Ready to execute:


```bash
make run
```


# Test

Execute ERPLibre test with his code generator.


```bash
time make test_full_fast
```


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


```bash
export ERPLIBRE_REQUIREMENT_URL=https://odoo.example.com
export ERPLIBRE_REQUIREMENT_DB=registry
export ERPLIBRE_REQUIREMENT_LOGIN=test_runner
read -rs ERPLIBRE_REQUIREMENT_KEY && export ERPLIBRE_REQUIREMENT_KEY
./script/test/run_unit_test.sh
```


The URL must be HTTPS. Plain HTTP is accepted only for a loopback address,
such as an SSH tunnel to the instance, because the key travels with every call.
The tests themselves do not receive these variables. Each sent log has the key
masked, paths relative to the repository, and the home directory shown as `~`.

Without these variables, the runner opens no connection and its output is
unchanged. A failed send prints one warning line and stops. The exit code is
the suite's own; only Ctrl+C during the send ends `--watch`, with code 130. The
key is never printed.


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


```bash
./script/test/odoo_test_report.py --modules erplibre_devops_requirement
```


Odoo never starts with the repository's `config.conf`: the run uses a generated
configuration that keeps only `addons_path` and the PostgreSQL access, listens
on 127.0.0.1 only, on two free ports, and never receives the registry
variables. `--keep-db` keeps the database and prints its name. The exit code is
0 when every test passes, 1 when a test fails, 2 when the run proves nothing
(a module that does not install, Odoo crashing, no test run), and 130 after
Ctrl+C, which still drops the database and sends nothing.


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


# Contributing

See [CONTRIBUTION.md](doc/CONTRIBUTION.md) for guidelines.


# License

This project is licensed under the [GNU Affero General Public License v3.0](LICENSE).
