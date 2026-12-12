
# Information about deployment with cloudflare

The script update_dns_cloudflare.py is used to update all DNS for case of DDNS, when ip address change, with a cron. This version support an old version of cloudflare==2.20.0

The script cloudflare_dns.py is used to update specific address at a deployment.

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

```bash
sudo systemd-run --quiet --pipe --wait \
  -p User=<service account> \
  -p EnvironmentFile=/etc/erplibre/erplibre.env \
  -p WorkingDirectory=<checkout> \
  --setenv=ODOO_RC=/var/lib/erplibre/odoo.conf \
  <command>
```

The environment file alone is not enough: an option of the configuration file
that carries a value replaces its libpq variable, and the `db_user` of
`config.conf` replaces `PGUSER`. `odoo.conf` alone is not enough either: it
holds no database password, which only the environment file carries. The
healthcheck's PostgreSQL check does not follow `ODOO_RC`: it takes the host
and port from `config.conf`. Never write the remote database into
`config.conf`: each installation rewrites that file, and the database would
silently become local again.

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
