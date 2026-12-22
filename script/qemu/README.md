
# QEMU/KVM — Linux VM deployment

`deploy_qemu.py` deploys a Linux VM (libvirt/KVM) from an official cloud
image, using `qemu-img` + `cloud-init` + `virt-install`. Pick the
distribution with `--distro` (`ubuntu` default, plus `debian`, `fedora`,
`almalinux`, `rocky`, `opensuse`, `arch`, `nixos` and `proxmox`) and the
release with `--version`; run `--list-images` to see the full catalogue with
minimum specs. It:

1. **Downloads the cloud image by itself** (cached, no double download).
2. Converts it to a dedicated qcow2 working disk and resizes it.
3. Generates `user-data` / `meta-data` and builds the `seed.iso` (cloud-init).
4. Runs `virt-install` importing the disk + the seed as a CD-ROM.
5. Waits for the DHCP lease and prints the SSH command.

## Prerequisites

- A host with KVM available (bare-metal or nested virtualization enabled).
- `sudo` rights (the deployment writes to `/var/lib/libvirt/images` and drives
  libvirt).

## Installation

The script **auto-installs the missing pieces it needs**: on first run it
detects your package manager (apt / dnf / pacman / zypper / brew), lists the
missing components (the client tools, **plus the libvirt daemon and the QEMU
system emulator**), asks for confirmation, installs them with `sudo`, then
enables and starts `libvirtd`. Use `-y` to accept automatically or
`--no-install-deps` to disable this behaviour.

To install everything manually on Ubuntu/Debian (recommended full KVM stack):

```bash
sudo apt install qemu-utils virtinst libvirt-clients cloud-image-utils \
    libvirt-daemon-system qemu-system-x86
sudo systemctl enable --now libvirtd
sudo usermod -aG libvirt,kvm "$USER"   # re-login / reconnectez-vous
```

`libvirt-daemon-system` provides the `libvirtd` daemon (and the
`/var/run/libvirt/libvirt-sock` socket) and `qemu-system-x86` the emulator —
without them `virt-install` fails with *"Failed to connect socket to
'/var/run/libvirt/libvirt-sock'"*. The script installs and starts them for
you; this manual command is only needed if you prefer to prepare the host
yourself or run with `--no-install-deps`.

## Usage

Simplest form — the image is downloaded automatically (path derived from
`--version`, cached in `/var/lib/libvirt/images/iso`):

```bash
sudo ./script/qemu/deploy_qemu.py --name test-vm --version 24.04 \
    --ssh-key ~/.ssh/id_ed25519.pub
```

Download (and verify) an image without creating a VM:

```bash
sudo ./script/qemu/deploy_qemu.py --download-only --version 24.04 --verify
```

Deploy with an interactive password instead of an SSH key:

```bash
sudo ./script/qemu/deploy_qemu.py --name test-vm --version 24.04 --ask-password
```

Larger VM (8 GB RAM, 8 vCPU, 120 GB disk), overwriting an existing disk:

```bash
sudo ./script/qemu/deploy_qemu.py --name test-vm --version 24.04 \
    --memory 8192 --vcpus 8 --disk-size 120G --ask-password --force
```

Preview what would happen, without doing anything (no sudo, no download):

```bash
./script/qemu/deploy_qemu.py --name test-vm --version 24.04 --dry-run
```

Non-interactive deployment (accept dependency install automatically):

```bash
sudo ./script/qemu/deploy_qemu.py --name test-vm --version 24.04 \
    --ssh-key ~/.ssh/id_ed25519.pub -y
```

Catalog, per architecture (`deploy_qemu.py` is the source of truth):

| Distro | Versions | amd64 | arm64 | s390x |
|---|---|:-:|:-:|:-:|
| ubuntu | `24.04` (default), `25.10`, `26.04` | ✔ | ✔ | ✔ |
| debian | `12` (default), `13` | ✔ | ✔ | ✔ (debian-installer) |
| fedora | `44` (default), `45` | ✔ | ✔ | ✔ |
| almalinux | `9` (default), `10` | ✔ | ✔ | ✔ |
| rocky | `9`, `10` (default) | ✔ | ✔ | ✔ |
| opensuse | `16.0` (default), `tumbleweed` | ✔ | ✔ | ✔ |
| arch | `latest` | ✔ | — | — |
| proxmox | `9` | ✔ | ✔ | — |

Fedora publishes s390x on a separate tree (`fedora-secondary`), so its
s390x versions are listed by hand in `ARCH_ONLY_VERSIONS`.

Debian ships two cloud image variants. `genericcloud` runs a kernel built
without any display driver and without USB, so a graphical VM (`--desktop`)
or one that receives a USB device (`--usb-hostdev`, `--spice-usbredir`)
downloads `generic`, whose kernel drives the virtual screen and the USB bus.
Debian 13 publishes only
`generic`; Debian 12 keeps `genericcloud` for servers. Each variant has its
own cache file.

`proxmox` is Proxmox VE, and it deserves a word: it publishes **no cloud
image** — its ISO is an installer that formats the disk. So the deployment
does what upstream itself documents for every other case, *Proxmox VE on
Debian*: it downloads the **Debian trixie** cloud image (the very same file, so
a Debian 13 and a Proxmox deployment share one download) and the `pve`
packages turn it into a hypervisor — Proxmox kernel, web UI on `:8006`.

The version number is Proxmox's, not Debian's: PVE 9 = trixie. arm64 has been
official since PVE 9 (the upstream `trixie` Release announces `amd64 arm64`,
and the arm64 index really serves `proxmox-ve`). s390x is absent and will stay
so by this route: the repository has no `binary-s390x` index at all — the
catalog says it before the deployment rather than failing at the first `apt`.

`opensuse` covers two distinct products, not two versions of one. Leap `16.0`
is numbered and stable (SLE base) and is the default. `tumbleweed` is the
rolling one, kept as a bellwether for breakage to come: its snapshot drift is
real, and it demands a full `zypper dup` before anything can be installed.

Both ship a qpdf above the pikepdf threshold, so the half-hour qpdf build
never runs there — which matters under s390x emulation.

Provide an explicit image path as a positional argument to override the
automatic download location.

Ubuntu `20.04` and `22.04` were **dropped on every architecture**: pikepdf
needs qpdf 12.2, whose build requires C++20, and focal ships GCC 9 — it does
not even publish `g++-10` for s390x. Python 3.8, node 10, cargo 0.67 and
OpenSSL 1.1.1 each had a workaround; the pile of them did not.

## After deployment

```bash
virsh list --all
virsh console test-vm                    # Ctrl+] to quit / pour quitter
virsh domifaddr test-vm --source lease   # find the IP / trouver l'IP
ssh erplibre@<IP>
```

The default user is `erplibre` (change it with `--user`).

## Via the TODO menu

The script is integrated into the interactive assistant. Run `make todo` (or
`./script/todo/todo.py`), then go to **Execute → Deploy → QEMU/KVM - Deploy an
Ubuntu VM (libvirt)**. From there you can deploy a VM, preview a dry-run,
download an image, list VMs and show a VM IP address — the menu asks for the
parameters and builds the command for you.

The desktop step ends by looking for the desktop binary, `gnome-shell` or
`cinnamon`: a package group can report success without bringing it, and the
step then fails on one line naming the missing binary, before the display
manager and the remote access. On AlmaLinux, Rocky Linux, CentOS Stream and
RHEL, the step enables EPEL and CRB before installing anything, since the
Cinnamon group and xrdp come from EPEL; an xrdp that still does not install
only costs the remote access, the desktop stays.

When a VM is graphical, the menu also offers a **check list of development
tools**: PyCharm Community (installed from the official
JetBrains archive into `/opt/pycharm`, its launcher opening the ERPLibre
checkout — the Community line, because the unified 2025.3 build stops on a
licence screen and never opens a project), Android
Studio (`/opt/android-studio`, command `studio` or `android-studio`; x86_64
only — Google publishes no Linux aarch64 build) and a set of suggested GNOME extensions.

The extension packages of the distribution are installed but left disabled —
their UUID is not reliably known, and the Extension Manager is there to pick
from. Three extensions named by UUID are installed **and enabled**, straight
from extensions.gnome.org: **gTile**, **Freon** and **Tracker**. The archive
is fetched for the GNOME Shell version actually running in the VM — the same
endpoint serves gTile v59 for GNOME 46 and v62 for GNOME 48, so a frozen URL
would install a build made for another release. A mismatched build is never
loaded by GNOME anyway: it compares `metadata.json` with its own version and
shows the extension as outdated rather than breaking the session.

The tools are installed **before** the clone and the ERPLibre install, and
the order matters: PyCharm writes the repository's `.idea/` the first time it
opens the project, and the install that follows runs
`pycharm_configuration.py` on it (`update_env_version.pycharm_update()`,
which skips silently when there is no `.idea` yet). That first open is automated: PyCharm runs once under
Xvfb — a virtual framebuffer inside the guest, so the orchestrating host
needs no graphics at all — with the trust, privacy and data-sharing dialogs
answered in advance. Measured on an Ubuntu 26.04 VM with 16 GB: `.idea/` is
written in 195 s, and the install then adds its exclusions to the `.iml`.
When Xvfb is unavailable or the IDE does not get there in five minutes, the
log says so and the install carries on.

A fourth one needs no desktop at all: **ERPLibre mobile (build)**. It adds
the mobile repository to the manifest (which is additive, so it coexists with
an Odoo 18 install), runs the repository's own `install-android.sh` — JDK 17,
command-line tools, SDK licences accepted, NDK, whisper.cpp and sentencepiece
— then builds: `npm ci`, `vite build`, `cap sync`, `gradlew assembleDebug`,
and finally `npm test`. **A failed build fails the VM**: the exit code reaches
the dashboard, and the log names the probable cause instead of leaving a
40 MB Gradle log to read: disk full, missing SDK platform, JDK/Gradle
mismatch, unaccepted licences, a Gradle daemon killed by the kernel (with the
machine's RAM, swap and oom-kill count, because a memory cause is proven and
not assumed), or too many asset files for one APK. The heavy output goes to
`~/erplibre-mobile-build.log` inside the VM so the install log stays readable.

That last cause is fixed rather than avoided. The app carries the manifest
repositories so their code can be browsed offline, and an APK is a ZIP capped at
65535 entries — one file per source asked for 123 678 and the build stopped
there. Those files now enter as **packs**: 4 MB slices, plus an `index.json` per
repository saying which slice holds a file, at which offset and length. The
reader asks for a byte range, and falls back to the whole slice when the WebView
server ignores `Range` — 4 MB at worst, which is why the slices are bounded.
Raster images are left out: addon screenshots, in a browser that shows text.

Images are packed too, and a packed file has no URL of its own: the reader turns
its bytes into a blob URL. Gettext catalogues, on the other hand, are dropped —
41 594 `.po`/`.pot` files weighing 857 MB, 72 % of the payload for content that
Weblate maintains and nobody reads on a phone. `BUNDLE_KEEP_PO=1` brings them
back, `BUNDLE_SKIP_IMG=1` drops the images.

Measured on a VM: 139 repositories, 80 841 files in 233 slices, an APK of 354 MB
with **2 844 entries**, and 20 files read back from the packs identical byte for
byte to their source. The APK does not follow the payload — text compresses,
PNG does not: the code alone is 331 MB of assets for about 130 MB of APK. The
install verifies the transfer with `script/mobile/check_bundle_transfer.py`,
which also runs on its own, and a failed transfer fails the VM — an app that
does not carry the code it is meant to show is not the app that was asked for.

It is bounded to apt-based distributions, because that upstream installer
starts with `sudo apt install openjdk-17-jdk`. It requires no Android Studio
— a plain server VM builds the APK — and when Android Studio is also ticked
they share one SDK through `ANDROID_HOME`. Without Android, the same app runs
in a browser: `npm start`.

A fifth, **Android emulator (Pixel)**, creates an AVD. Drive it from the
QEMU menu, *Android emulator (start, tunnel, scrcpy)*: it starts the emulator
without a window and hands you the adb tunnel and the scrcpy command. Prefer
that to a window over X11 — scrcpy receives H.264 encoded by the device, where
`ssh -X` ships every frame as raw pixels in software rendering. If you do want
the window, the path must be absolute, because `ssh host 'command'` reads
neither `~/.profile` nor `~/.bashrc`:
`ssh -XC erplibre@<ip> '$HOME/android/emulator/emulator -avd erplibre -no-audio'`.

It needs no desktop in the VM, but it does need KVM inside the guest, so
nested virtualisation on the host; the log says so when `/dev/kvm` is missing.
The device is not frozen: the SDK is asked for its profiles and the newest
plain Pixel with the smallest screen wins (no Pro, XL, Fold or tablet).
Rendering is `swangle` in the AVD's own `config.ini` — `auto` would open a
black screen, and `swiftshader_indirect` no longer exists, the emulator
answering `Selected GPU option ... is not valid`.

A sixth, **Forgejo**, installs a self-hosted git forge — the software behind
Codeberg — from the project's official static binary, and leaves it serving on
port 3000 with git-over-SSH on 2222. Like the mobile build it needs no desktop,
and unlike it no package family is excluded: the binary is static, so the same
file serves apt, dnf, pacman and zypper. That is what makes it portable across
the ERPLibre platforms without a branch per distribution. Architectures follow
upstream, which publishes amd64, arm64 and arm-6 — the checkbox greys out on
s390x rather than dropping a binary that cannot run.

The work lives in `script/forgejo/install_forgejo.sh`, callable on its own for
an existing machine: `./script/forgejo/install_forgejo.sh`. It verifies the
published checksum, writes all four secrets itself so the service never needs
to rewrite its own configuration, and stores its data in SQLite so it does not
dispute PostgreSQL with Odoo on the same VM. Replaying it is cheap and safe —
1.5 s measured with everything in place: it skips a binary already at the right
version, never overwrites an existing `app.ini`, and does not recreate the
administrator. `FORGEJO_VERSION`, `FORGEJO_HTTP_PORT`, `FORGEJO_ADMIN_USER` and
a few others tune it; `--help` lists them.

A seventh, **AI coding tools**, pre-configures the shell one works in: tig,
htop and vim, rtk with its global hook, starship, one agent — Claude Code
or opencode — the git settings, the checkout hooks and the Claude commands.
Nothing there fails the VM: each pose is time-bounded and given no standard
input, because a `curl | sh` that asks a question would hang a deployment
that has no terminal to answer it.

An eighth, **nix + nixos-anywhere**, is the reverse of picking NixOS in the
catalogue: it leaves an ordinary VM able to INSTALL NixOS onto another
machine reachable over SSH. The official multi-user installer, flakes
enabled, and `nixos-anywhere` in the user profile. It greys out on NixOS,
where nix already is the system, and outside amd64/arm64.

Each tool is filtered per VM — by architecture, desktop flavour and package
family — and its disk cost is added to the plan before anything is created.

### VM account

One account serves the whole deployment: every VM created by it gets the same
user and password. The defaults are `erplibre` / `erplibre`, a public
password, which suits a disposable development VM and nothing else.

The **VM account** section of the form (QEMU/KVM and Proxmox alike) holds:

- the user — lowercase, `^[a-z_][a-z0-9_-]{0,31}$`, and not a name an
  account or a group of the images already holds (`root`, `ubuntu`, `gdm`,
  `git`, `sudo`, `wheel`…);
- the password, masked, with three buttons: **Generate** (16 characters, no
  `0 O 1 l I`, a letter first), **Copy** (to the clipboard, through OSC 52)
  and **Show/Hide**;
- **Keep the password in the VM**, off by default.

The QEMU/KVM command-line prompts ask the same: Enter keeps `erplibre`, `g`
generates a password and prints it once, anything else asks for it twice
without echo. The Proxmox command-line path asks nothing and uses the
defaults.

The clear password is kept nowhere. The VM receives its SHA-512 crypt hash
(`--password-hash`); the spec, `session.json`, the form history, the logs and
the preview hold none of it. A GNOME desktop needs the clear value for its RDP
login: the host sends it over ssh's standard input to a root-only file,
GNOME Remote Desktop reads it, and the file is deleted once the RDP login is
checked. An install that stops before that point leaves the file for its
relaunch. A server VM never receives it. With **Keep the password in the
VM**, the file stays, and the form shows how to read it:

```bash
sudo cat /etc/erplibre/vm-password
```

A VM created earlier keeps the account it was created with. The menu finds it
in the install monitor's `session.json`, then in `~/.ssh/config`, and falls
back to `erplibre`. A VM recreated from its kept spec gets the same account
back from the stored hash. Once todo has been restarted the clear password is
gone, so recreating a GNOME desktop asks for it again and accepts it only if it
matches the stored hash. Leaving it out recreates the VM without RDP.

GNOME Remote Desktop 47 and later read the password on their standard input.
`grdctl` 46 only takes it as an argument, and `pkexec`, which `grdctl
--system` goes through, logs that command line in the VM's journal.

### ERP and version

The QEMU/KVM and Proxmox VE deployment forms ask what to install in two
lists: **ERP** — Odoo, Dolibarr, ERPNext, Tryton or None — then
**Version**. Odoo's versions are read from
`conf/supported_version_erplibre.json`, newest first, the deprecated ones
marked, the `default` one (18.0) preselected, followed by *All versions*.
Dolibarr offers its single pinned version, from
`conf/supported_version_dolibarr.json`, ERPNext one version per series of
`conf/supported_version_erpnext.json` (16), and Tryton one version per
series of `conf/supported_version_tryton.json` (8.0 LTS). *None* replaces
the version list with the profiles that install no ERP: ERPLibre only,
ERPLibre mobile, ERPLibre Home, ERPLibre Deployment and the Proxmox VE
hypervisor. A system that imposes its profile, such as Proxmox VE, still
does.

The common choice is every VM's default, and each row of the plan can take
its own ERP and version. The text prompts ask the same two questions, and a
question with a single answer is skipped; a blank answer keeps the starred
choice, Odoo 18 by default.

The spec carries the choice next to the install command: `app`, `version`
and `options` in the `install` block, `app`, `app_version` and
`app_options` on a VM that has its own command (a VM's `version` is its
system's). The command is derived from the ERP and its version, and stays
in `cmd` and `install_cmd`, which the deployment runs. A spec without these
keys is judged on its command, so it replays as before.

An ERP may declare optional applications. ERPNext declares three — HRMS,
CRM and Payments —, shown under the version as boxes, all unticked, while
the common choice or a row installs ERPNext. A box holds for every ERPNext
VM of the plan, common choice and rows alike; the command passes the ticked
ones to the installer, and `options` carries them as `{"hrms": false,
"crm": true, …}`. The text prompt asks one question per application,
*no* by default. The command alone still tells the ERP, its version and its
applications, which is how a spec and the form history replay them.

### Dolibarr profile

The ERP **Dolibarr**, profile **Dolibarr (development, MariaDB)**, puts
Dolibarr in the VM instead of Odoo. The VM clones ERPLibre into
`~/git/erplibre`, runs `script/dolibarr/install_native.py --mode dev` on
MariaDB, then starts the instance with `script/dolibarr/run.py start`: no Odoo,
no `erplibre.service`, no reboot. The instance listens on the VM's loopback
only, on port 8080. The admin password is generated in the VM and stays there,
in `~/.local/share/ERPLibre/dolibarr/dolibarr/secrets.env`.

The profile installs development only, so Production does not apply to it.
NixOS and a Proxmox VE system are refused before anything is created, with
the reason (NixOS declares `services.dolibarr` instead), and so is an offline
deployment: the Dolibarr source is not in the download cache.

The install monitor checks such a VM over SSH, never on port 8069. `w` opens
the instance through an SSH tunnel from local port 18080 to the VM's 8080,
and opens no page when that local port is taken. The VM actions show the
admin login and password, read in the VM, and restart the instance with
`run.py restart`, which stops it, waits for its daemons to exit and starts
it again; the Odoo database restore and the update of Odoo's Python
dependencies are refused with a message.

**Test a VM**, in the QEMU/KVM and Proxmox VE menus, opens the page that
`w` opens, from what the monitor noted for the VM: its ERP's port and
tunnel, its web access; a VM the monitor never noted opens on 8069. Behind
a Proxmox host, the tunnel goes through that host.

### Tryton profile

The ERP **Tryton**, profile **Tryton 8.0 (PostgreSQL)**, puts
Tryton in the VM instead of Odoo. The VM clones ERPLibre into
`~/git/erplibre` and runs `script/tryton/install_native.py` with the
system's `python3`, without `make install_os`: the installer brings
PostgreSQL, uv and its Python, the server and its modules, nvm and Node for
the sao web client, at the versions pinned by
`conf/supported_version_tryton.json`, then loads the demonstration company.
`script/tryton/run.py start` then starts the server, in a systemd `--user`
unit that linger restarts at boot: no Odoo, no `erplibre.service`, no
reboot. The server listens on the VM's loopback only, on port 8000. The
admin password is generated in the VM and stays there, in
`~/.local/share/ERPLibre/tryton/tryton/secrets.env`.

Only Debian 13 and Ubuntu 24.04 and later, on amd64, are accepted; every other
system, Debian 12 and Ubuntu 22.04 included, is refused before anything is
created, with its name and version. An offline deployment is accepted: every
download of the installer is an HTTPS GET that the download cache keeps and
replays. The offline pre-flight names the pinned archives (sao, uv, `nvm.sh`,
the `trytond` wheel) that the cache has never served: a first Tryton VM
deployed online fills it.

With **Production** checked, the VM clones ERPLibre into `/opt/erplibre`
and runs `install_native.py --mode prod`: a `tryton_tryton` system account,
the code in `/opt/erplibre-tryton/tryton`, the data in
`/var/lib/erplibre-tryton/tryton`, `trytond.conf` in
`/etc/erplibre-tryton/tryton`, and three system units enabled at boot after
PostgreSQL: gunicorn serving trytond and sao, `trytond-cron` and
`trytond-worker` (see `script/tryton/README.md`). The four web accesses of
Odoo apply, self-signed HTTPS by default; *Direct* names port 8000. With
an nginx mode, gunicorn listens on `127.0.0.1` and trytond trusts one
level of `X-Forwarded-*` (`[web] num_proxies = 1`); with *Direct*, it
listens on every interface and trusts none, with `gthread` workers that
keep a client silent before its first bytes from holding one (see
`script/tryton/README.md`). A monitor entry written while Tryton installed
in development only, under a production common choice, keeps reading as
development: the command the VM ran decides, and recreating the VM, on
QEMU/KVM as on Proxmox VE, replays it in development.


The install monitor checks such a VM over SSH, on the VM's loopback. `w`
opens sao through an SSH tunnel from local port 18000 to the VM's 8000. The
VM actions show the admin login and password, read in the VM, and restart
the instance with `run.py restart`, which replaces the process even when
the server already answers; the Odoo database restore, the update of
Odoo's Python dependencies and the git update, whose `install_git_repo.sh`
needs ERPLibre's virtualenv, are refused with a message.

A Tryton VM gets at least 2048 MB of RAM: the form, the prompts and the
deployment raise a smaller one and say so. It has no ERPLibre virtualenv,
so the mobile build and Android emulator tools, which need it, are skipped
on that VM only: the final review, the form and the VM's log say so, and
the other VMs of the fleet still get them. The offline pre-flight
does not name unmirrored Odoo addon repositories for a fleet that installs
no Odoo, and judges the Tryton archives of the series each VM installs.

### ERPNext profile

The ERP **ERPNext**, profile **ERPNext 16 (MariaDB)**, puts a Frappe
development bench in the VM instead of Odoo. The VM clones ERPLibre into
`~/git/erplibre` and runs `script/erpnext/install_native.py` with the
system's `python3`, without `make install_os`: the installer brings
MariaDB and redis, uv and Python 3.14, nvm and Node 24, yarn and
frappe-bench, then frappe, erpnext and the ticked optional applications,
each pinned by tag and commit in `conf/supported_version_erpnext.json`
(see `script/erpnext/README.md`). It creates the site, completes the setup
wizard and loads the demonstration data. `bench start` runs in a systemd
`--user` unit that linger restarts at boot: no Odoo, no
`erplibre.service`, no reboot. The development server listens on every
interface of the VM, on port 8000, with Werkzeug's interactive debugger,
protected by a PIN; socketio listens on every interface too, on 9000. Such
a VM therefore belongs on a private or NATed network. The password of
`Administrator` is generated in the VM and stays there, in
`~/.local/share/ERPLibre/erpnext/erpnext/secrets.env`.

Only Debian 13 and Ubuntu 24.04 and later, on amd64, are accepted; every
other system, Debian 12, Ubuntu 22.04 and arm64 included, is refused
before anything is created, with its name. The profile installs
development only for now: the Production box is greyed with the reason.
An offline deployment is accepted: every download is an HTTPS GET that
the download cache keeps, every clone goes through its git mirror. The
offline pre-flight names the pinned archives (uv, `nvm.sh`, the
frappe-bench wheel, yarn, the yarn dependencies fetched from
codeload.github.com) that the cache has never served, and the repositories
of frappe, erpnext, the ticked applications and their git dependencies that
have no mirror yet: a first ERPNext VM deployed online fills both.

The install monitor checks such a VM over SSH, on the VM's loopback. `w`
opens the site through an SSH tunnel from local port 18800 to the VM's
8000; a text browser needs nothing else. Under `bench start`, Frappe's page
reaches its socketio server on port 9000 of the page's host name, so the
tunnel also forwards local port 9000 to the VM's 9000, and real-time
updates work in a browser that runs JavaScript; when local port 9000 is
taken, the monitor opens the page without it and says so. At
`http://<VM address>:8000` the desk has no real-time updates: socketio
names the site after the page's host and refuses it. The login guide gives
the tunnel of both ports for a graphical browser of the host. The VM
actions show the `Administrator`
password, read in the VM, and restart the instance with `run.py restart`;
the Odoo database restore, the update of Odoo's Python dependencies and the
git update are refused with a message.

An ERPNext VM gets at least 4096 MB of RAM, the floor that frappe_docker
asks for its development environment; the installer still warns under
6144 MB. Its disk gets 10 GB on top of ERPLibre's 5 GB margin, an estimate
to measure. It has no ERPLibre virtualenv, so the mobile build and Android
emulator tools are skipped on that VM, as for Tryton.

### Production web access

With **Production** ticked, an Odoo VM also gets a **Web access** choice;
the text prompts ask it after the environment. Odoo still listens on 8069
in every mode, and the monitor keeps probing it there.

- **HTTPS self-signed** (default): nginx in front of Odoo, with a
  certificate generated by openssl in the VM, in `/etc/ssl/erplibre` (key
  in mode 0600, CN the VM's host name, its address as subjectAltName). The
  browser warns about the certificate. Port 80 redirects any host name,
  the VM's address included, to https.
- **HTTP (TLS terminated elsewhere)**: nginx on port 80, for a proxy or a
  load balancer that holds the certificate. The `X-Forwarded-Proto` it
  sends reaches Odoo, `$scheme` without it, and so does the port of the
  `Host` header, a tunnel's included.
- **Let's Encrypt**: nginx, then `certbot --nginx` for the domain, with the
  admin email; both fields are checked before F5. The domain must point to
  the VM, with port 80 reachable from the Internet. One domain names one
  VM: several VMs each take their own domain, and the same domain on two
  VMs is refused.
- **Direct :8069, no nginx**: nothing is installed in front of Odoo, and
  the browser reaches it on port 8069. For Tryton, the label and the port
  are 8000.

The common choice is every VM's default, and each row of the plan can take
its own web access, with its own Let's Encrypt domain and email; a row
without its own domain or email takes the common one. Changing the common
choice brings the unlocked rows back to it. The text prompts ask one
choice for every VM: with NixOS VMs only, Direct is taken without a
question; with some of them, Direct is the default and an nginx mode is
refused at once.

The site is written by `script/nginx/deploy_nginx_and_certbot.py` and its
templates, for the VM's Odoo version, in `sites-available` on Debian and
Ubuntu, in `conf.d` elsewhere. The VM runs the host's copy of the script
and templates, sent with the install command, and not the one of its
clone: the cloned branch may not have the options the install passes.
`proxy_mode = True` is set in `config.conf`, and `--proxy-mode` in a
systemd drop-in of `erplibre.service`, so a `config.conf` regenerated by
`make install_odoo_<version>` keeps the proxy mode. SELinux receives
`httpd_can_network_connect`, and firewalld opens http and https when it is
there. A package that cannot be installed stops the install with its name.
NixOS is refused for the three nginx modes: its `/etc` is read-only.
Dolibarr stays development only and gets no choice.

For Tryton, the same script writes the site with `--erp tryton`, from the
Tryton templates: every path goes to gunicorn on port 8000, with no
websocket nor longpolling, and the probe after the reload asks for `/`.
`config.conf`, `proxy_mode` and the drop-in of `erplibre.service` are
Odoo's alone: Tryton's proxy setting is written by its installer.

The spec carries `access`, and `domain` and `email` for Let's Encrypt, in
the `install` block; a VM that has its own carries `access`,
`access_domain` and `access_email`, empty when it follows the block. A
production spec without `access` replays as Direct. `w` in the monitor
opens `https://<ip>/`, `http://<ip>/` or `https://<domain>/`; behind a
Proxmox host, the tunnel goes to 443 (local 18443) or 80 (local 18480)
instead of 8069. The login guide gives the same URL.

## Main options

- `--distro` — `ubuntu` (default), `debian`, `fedora`, `almalinux`,
  `rocky`, `opensuse`, `arch`, `nixos` or `proxmox`. NixOS is the one
  image no distribution publishes: it is rebuilt by a third party, so the
  release is pinned and its sha256 verified at every download, and the
  origin is printed before anything is created.
- `--version` — release for the distro (default: the distro's default).
- `--list-images` — print all distros/versions and their specs, then exit.
- `--image-dir` — image cache directory (default `/var/lib/libvirt/images/iso`).
- `--download-only` — download the image then exit (no VM).
- `--name` — VM name (required for deployment).
- `--memory`, `--vcpus`, `--disk-size` — VM sizing. When omitted, `--memory`
  and `--disk-size` default to the **minimum required by the chosen version**
  (libosinfo values, see `--list-images`: Ubuntu 24.04+ → 3072 MB/20G, Debian
  → 1024 MB/10G, Fedora → 2048 MB/15G); `--vcpus` defaults to 2.
- `--ssh-key`, `--ask-password`, `--password-hash` — authentication.
- `-y` / `--assume-yes` — auto-accept dependency installation.
- `--no-install-deps` — never auto-install dependencies.
- `--dry-run` — show the commands without executing anything.
- `--force` — overwrite the existing working qcow2 disk.
- `--gpu` — 3D acceleration by the host GPU: `auto` (default, on when the
  host has a render node), `on` (force), `off` (software rendering).
- `--gpu-node` — which render node to use, on a multi-GPU host.
- `--lang` — language of the SSH login guide, `fr` (default) or `en`. The
  TODO menu passes its own language.
- `--erplibre-dir` — where ERPLibre will live in the VM
  (`~/git/erplibre`, or `/opt/erplibre` in production). Adds the ERPLibre
  section to the login guide; omitted, that section is left out.
- `--erplibre-make` — the make target that installed the VM
  (e.g. `install_odoo_18`), shown in the guide as the way to update it.
- `--app` — `odoo` (default), `dolibarr`, `erpnext` or `tryton`: the
  application installed in the VM, whose block replaces the ERPLibre one in
  the login guide.
- `--web-access`, `--web-domain` — the production web access of the VM
  (`direct` by default, `selfsigned`, `http`, `letsencrypt`) and its Let's
  Encrypt domain: the login guide gives the nginx URL instead of :8069.
- `--no-git-identity` — do not copy the host's `user.name`, `user.email`
  and `core.editor` into the VM's `~/.gitconfig`.

Run `./script/qemu/deploy_qemu.py --help` for the full list.

## Login guide (`/etc/motd` or `profile.d`)

Every VM greets you, at each interactive SSH login, with the commands of
**its own** distribution — `apt`, `dnf`, `zypper` or `pacman` — plus the
ERPLibre ones (edit the server, restart it, update modules, update Odoo,
inspect the instance, open the TODO menu). It is written by cloud-init, so
it is there from the first boot: before ERPLibre is installed, and still
there if that installation fails, which is exactly when you log in by hand.

On a VM of the Dolibarr profile (`--app dolibarr`), a Dolibarr block takes
the place of the ERPLibre commands: the instance's status, how to start it
again after a reboot, the command that reads the admin password in
`secrets.env` — never the password itself — and the address it listens on.
A VM of the Tryton profile (`--app tryton`) gets a Tryton block of the same
kind, with `run.py status`, `start` and `logs`, the command that reads its
`secrets.env`, and its address on port 8000. In production
(`--erplibre-dir /opt/erplibre`), the block gives `run.py status` and
`restart`, the journal and the status of the three units, the command that
reads `trytond.conf`, and the URL of the web access. A VM of the ERPNext
profile (`--app erpnext`) gets `run.py status`, `restart` and `logs`, the
command that reads its `secrets.env`, its address on port 8000, and the
`ssh -L` tunnel of ports 8000 and 9000 for a graphical browser.

`--dry-run` prints the generated guide along with the rest of the user-data.
The guide is not shown to `ssh host 'command'`, so it never pollutes an
installation log.

A VM with a desktop (`--desktop`), except on NixOS, does not get `/etc/motd`: `pam_motd` sits in
the generic login PAM stack, so GDM would show the guide as a PAM message and
delay the start of the graphical session in proportion to its length (tens of
seconds). The same text is written to `/etc/erplibre-login-guide`, and
`/etc/profile.d/erplibre-login-guide.sh` prints it in interactive login
shells of an SSH session (a nested login shell that keeps
`SSH_CONNECTION`, such as `bash -l`, shows it again); desktop terminals, `ssh host 'command'`, `scp` and
`sftp` stay silent. A server VM keeps `/etc/motd`, and so does a NixOS VM,
desktop included: its sshd reads `/etc/motd`, it has no `pam_motd` and its
`/etc/profile` does not source `profile.d`.

The host's git identity travels with it, into the VM's `~/.gitconfig`: a
commit made in the VM then carries your name instead of
`erplibre@<vm-name>`. The editor follows the same route — `core.editor`, the
`config.conf` line of the guide, and the package installed in the VM all
come from one table, so the guide never names a command the VM does not
have.

## Managing VMs

List, stop and remove VMs (the qcow2 disk under `/var/lib/libvirt/images`
is kept unless you delete it):

```bash
sudo virsh list --all          # toutes les VM et leur état / all VMs and state
sudo virsh shutdown <nom-vm>   # arrêt propre ACPI / graceful shutdown
sudo virsh destroy <nom-vm>    # arrêt forcé / force off (pull the plug)
sudo virsh undefine <nom-vm>   # supprime la définition / remove definition
sudo virsh domifaddr <nom-vm>  # adresse IP de la VM / VM IP address
```

`destroy` only powers the VM off (disk kept); `undefine` removes its
definition. To fully recreate a VM with the same name, `destroy` + `undefine`
it first, or redeploy with `--force`.

## The VMs' subnet

Every VM deployed here lives in the libvirt network `default`, which serves a
/24 — `192.168.122.0/24` out of the box. The VMs take an address in it by DHCP
and leave through its `.1`, carried by the bridge. Move that /24 under a
running VM and it keeps a lease that leads nowhere; tear the network down and
its tap is no longer on any bridge, which libvirt does not undo by itself.

`network_qemu.py` reads that state, and puts the subnet back under the VMs:

```bash
# What the network serves, its bridge, its VMs, their leases — reads only
./script/qemu/network_qemu.py --status

# Put the subnet back: stop the attached VMs, redefine, start them again
./script/qemu/network_qemu.py --recreate
./script/qemu/network_qemu.py --recreate --prefix 192.168.140
./script/qemu/network_qemu.py --recreate --force-off   # VMs that ignore ACPI
```

The default prefix is libvirt's own, `192.168.122`: it is what the `.ssh/config`
entries and the notes written before assume. A prefix that overlaps what the
host already routes is refused — a bridge taking the host's gateway address is
how a machine loses its own network. A VM that ignores the shutdown cancels the
redefinition rather than losing its bridge under it.

Both are also at **TODO › Execute › Deploy › QEMU/KVM**, section **Network**.

## USB devices: passthrough and SPICE redirection (Stream Deck)

A USB device reaches a VM by one of two paths, depending on **where it is
plugged in**. Stream Decks (Elgato, vendor `0fd9`) are always listed first and
marked, because ERPLibre Home in the guest drives them.

| Device plugged into… | Path | What it takes |
|---|---|---|
| the **libvirt host** (this machine, or the hypervisor behind a ProxyJump) | `<hostdev>` passthrough, attached by `virsh` | a USB controller in the VM; nothing on the viewer side |
| the **workstation** that opens `virt-viewer` | SPICE USB redirection (`usbredir`) | a SPICE display placed **before** the VNC one, `spicevmc` redirection slots, a viewer session kept open |

Pick passthrough when the deck sits on the machine that runs the VM: it holds
without a viewer, can come back at every start, and can follow a replug.
Pick SPICE redirection when the deck sits on your desk and the VM runs
elsewhere: the deck follows the viewer window and goes back to the workstation
when it closes.

A host USB device serves **one** running domain at a time: libvirt refuses to
start a second VM that holds it, and `startupPolicy='optional'` does not cover
a device already in use.

### The TODO menu

**TODO › Execute › Deploy › QEMU/KVM**, section **USB**, entry **USB devices
(Stream Deck, passthrough, SPICE)**:

- *Device on the libvirt host* — list this machine's USB devices (hubs left
  out); attach a device to a VM; detach it; show the USB devices of a VM
  (each view, USB controllers, display order, redirection slots).
- *Device on this workstation (SPICE)* — open `virt-viewer` with USB
  redirection; enable SPICE USB redirection on a VM; disable it.
- *Replug* — auto-reattach on replug (udev rule, device mapping); restart a
  USB device of a VM (detach, reattach).

The VM is picked among the local libvirt domains, then the hosts of
`~/.ssh/config`: a remote host is reached through its `ProxyJump` as
`qemu+ssh://<jump>/system`, and the device list then comes from **that**
hypervisor. A host without a `ProxyJump` is refused. Every plan is shown —
skipped steps with their reason, then the commands — and runs only once
confirmed. `sudo` precedes `virsh` only for a local `qemu:///system` that the
`libvirt` group does not open, never for `qemu+ssh`.

**Persistence is chosen at every attach**:

- **live and config** — now, and at every start;
- **live only** — until the VM stops;
- **config only** — from the next start.

A view that already holds the device is skipped, so attaching twice changes
nothing. The live view is skipped when the VM is off. A VM without a USB
controller, or with model `none`, is refused. The XML is written with
`startupPolicy='optional'`: the VM still starts when the deck is unplugged.

Two identical devices plugged in make `VID:PID` ambiguous for libvirt: the
device is then pinned by `BUS.DEV`, an address that changes on replug.

### The CLI `script/qemu/usb_qemu.py`

The same plans, without questions — what needs consent goes through `--yes`.
Exit codes: `0` done or nothing to do, `1` failure, `2` usage, `3` consent
required.

```bash
# Host devices, decks first (marked *); --json for a script
./script/qemu/usb_qemu.py list
./script/qemu/usb_qemu.py list --uri qemu+ssh://<jump>/system

# Attach: --live, --config or both; none is implied
./script/qemu/usb_qemu.py attach <vm-name> 0fd9:0080 --live --config
./script/qemu/usb_qemu.py attach <vm-name> 3.5 --live    # BUS.DEV
./script/qemu/usb_qemu.py attach <vm-name> 0fd9:0080 --live \
    --uri qemu+ssh://<jump>/system

# Detach; --yes restarts the host deck service afterwards
./script/qemu/usb_qemu.py detach <vm-name> 0fd9:0080 --live --config --yes

# Common options: --dry-run (commands and XML, nothing changed), --no-sudo
```

The selector is `VID:PID` (`0x` prefixes allowed) or `BUS.DEV` as `list`
prints it. A sysfs name such as `3-5` is refused: its second number is a
port, not a device number. A `VID:PID` that is not plugged in is accepted for
a detach, and for an attach with `--config` only. On a remote URI, `list`
reads the hypervisor through `virsh nodedev-list`, not the local sysfs.

### At install time

The deployment form has the checkbox **Attach the plugged Stream Decks (USB
passthrough + SPICE)**, and the prompts ask the same question; both appear
only when a selected VM has a desktop. Ticking it adds two options to
`deploy_qemu.py`:

```bash
./script/qemu/deploy_qemu.py --name <vm-name> --desktop \
    --usb-hostdev 0fd9:0080 --spice-usbredir --dry-run
```

- `--usb-hostdev VID:PID|BUS.DEV` (repeatable) passes a host device with
  `startupPolicy=optional`. A device absent from the host is skipped with a
  warning and the VM is created anyway; identical devices are each pinned by
  `bus.dev`.
- `--spice-usbredir` adds a SPICE display **before** the VNC one, with its
  redirection slots: `virt-viewer` opens the first display, so it offers its
  *USB device selection* menu. The VNC display stays for the SSH tunnels and
  the console diagnosis. Graphical x86_64 VMs only: a VM without a display,
  or of another architecture, is refused before any download.
  `--usb-hostdev` is refused on s390x, which has no USB bus.

When several VMs are deployed at once, the decks go to the **first** graphical
VM only — the others still get SPICE. A recreated VM gets the decks back only
if it had them at creation. With the `erplibre_home_streamdeck` tool, the guest
install always gets `--stream-deck --autostart`, so the deck service starts in
the guest whichever path brings the deck in.

### SPICE redirection on an existing VM

The entry *Enable SPICE USB redirection on a VM* reads the saved definition and
adds only what is missing: a SPICE display moved or added before the VNC one,
a `qemu-xhci` controller, two `spicevmc` slots, the SPICE agent channel, and —
if you accept — a filter that redirects only vendor `0fd9`. A display change
applies at the next start: a running VM is shut down only with your consent,
redefined, then started again. *Open virt-viewer with USB redirection* then
launches `virt-viewer` with the auto-redirect filter for `0fd9`, so a deck
plugged into the workstation follows the window; other devices are picked by
hand in **File › USB device selection**.

*Disable SPICE USB redirection on a VM* removes the `spicevmc` redirection
slots and the vendor filter, the same way: at the next start, with your
consent to stop a running VM. The SPICE display, the USB controller and the
agent channel stay — they also serve the screen and the clipboard — and so
does every device passed directly as a `<hostdev>`.

### Restart a device

Without auto-reattach, a replugged device stays out of the VM: its live
`<hostdev>` keeps the old address, or is marked missing. *Restart a USB device
of a VM* fixes it by hand, on a running VM: it detaches that `<hostdev>` by
the address the VM holds, then attaches the device as it is plugged now — by
`VID:PID` alone, pinned by its new address only when two identical devices
are plugged. Only the live view changes; the saved definition already names
the device for the next start. Nothing is detached when the device is not
plugged into the host, or when the VM has no USB controller to take it back.
For a deck, the host's deck service is stopped first, with your consent: it
would take the deck between the two steps.

### Auto-reattach on replug

A replug gives the device a new device number, and QEMU loses its own. On the
libvirt host, a udev rule starts a root systemd unit that reads the mapping
*device → VM* and reattaches the device **live** to its running VM. It never
touches the saved definition — persistence was chosen at attach time.

On **unplug**, libvirt keeps the live `<hostdev>` at its dead address and the
guest keeps a phantom device. The same rule starts a second unit that detaches
it live right away: only a `<hostdev>` whose `VID:PID` is in the mapping and
whose address is exactly the one of the device that left, never a still
plugged identical deck. The removal event no longer has the sysfs attributes,
so the rule reads the kernel variables `PRODUCT`, `BUSNUM` and `DEVNUM`, and
the unit instance is `VID-BUS-DEV` (`0fd9-003-002`). Both units share a lock,
so a fast unplug/replug runs them one after the other.

| File | Role |
|---|---|
| `/etc/udev/rules.d/85-erplibre-usb-passthrough.rules` | two lines per mapped vendor (deck always): add and remove |
| `/etc/systemd/system/erplibre-usb-reattach@.service` | replug, `Type=oneshot`, runs as root |
| `/etc/systemd/system/erplibre-usb-detach@.service` | unplug, `Type=oneshot`, runs as root |
| `/usr/local/libexec/erplibre-usb/` | a **copy** of `usb_qemu.py`, `qemu_usb.py` and `streamdeck_models.py`: the root units never run a file of the checkout |
| `/etc/erplibre/usb-passthrough.json` | the mapping, kept by the removal unless `--purge` |

The removal takes away only the directories the installation created: a
`/usr/local/libexec` that existed before stays.

Removing the **last mapping entry of a deck**, or removing auto-reattach while
a deck is mapped, gives the deck back to the host. When the ERPLibre Home deck
service is installed and stopped there, the command asks for a decision first:
`--yes` restarts it, `--no-restart` leaves it stopped, and without either it
changes nothing and exits with code 3. The TODO menu asks the question.

```bash
# On the libvirt host (re-runs itself under sudo when needed)
./script/qemu/usb_qemu.py install-autoreattach [--vendor VID]...
./script/qemu/usb_qemu.py mapping add <vm-name> 0fd9:0080 [--serial SERIAL]
./script/qemu/usb_qemu.py mapping list
./script/qemu/usb_qemu.py mapping remove 0fd9:0080 --domain <vm-name> [--serial SERIAL] [--yes|--no-restart]
./script/qemu/usb_qemu.py remove-autoreattach [--purge] [--yes|--no-restart]

journalctl -u 'erplibre-usb-reattach@*' -u 'erplibre-usb-detach@*'   # one line per decision
```

The serial only matters for two identical decks going to two VMs: an entry
with a matching serial wins over one without. On removal, no `--serial`
removes every entry of that model for the VM, and `--serial ""` only the
entry without a serial. Installing twice changes nothing.

For a **remote hypervisor**, *Replug* installs from the menu: it copies
`usb_qemu.py` and `qemu_usb.py` into a temporary directory there, runs
`ssh -t <jump> 'sudo python3 -I -B <tmp>/usb_qemu.py install-autoreattach'`, and
deletes the directory. Mappings then go through the installed copy,
`/usr/local/libexec/erplibre-usb/usb_qemu.py`, which must be present.

### Proxmox VE

A Proxmox USB assignment (`qm set <vmid> -usbN host=…`) is **always
persistent**: it is written to the VM configuration and follows a replug by
`VID:PID` without any udev rule. There is no live/config choice and no SPICE
path there. The QEMU USB menu refuses a Proxmox hypervisor and points to
**TODO › Execute › Deploy › Proxmox VE**, entry **USB devices (Stream Deck)**,
described in [`script/proxmox/README.md`](../proxmox/README.md). The
deployment checkbox exists there too, and reads the node's decks when the VM
is created.

### The host's own deck service

A host that runs ERPLibre Home with the Stream Deck holds the deck through its
`erplibre-home-streamdeck.service` user unit; QEMU and spice-gtk take it away
from it. Before a live attach of a deck, or a redirection from this
workstation, the tool **asks**: *no* cancels, *yes* stops the service once the
final confirmation is given; a config-only attach, or one to a stopped VM,
asks nothing. If the attach then fails, it offers to restart the service. A
deployment that passes the decks to a new VM asks the same question before the
VM starts: *no* creates the VM without the passthrough. Detaching a deck live
offers to restart it. The
CLI stops with code `3` instead of asking, and `--yes` gives consent; with
`--config` alone it only prints a note. That service also starts on its own
when the deck is replugged: on a host that maps a deck to a VM, turn its
autostart off (**TODO › Execute › ERPLibre Home**, deck settings).

### Check on real hardware

With a real Stream Deck:

1. `./script/qemu/usb_qemu.py list` on the libvirt host shows the deck first,
   marked `*`.
2. Attach it, then
   `sudo virsh dumpxml <vm-name> | grep -A6 hostdev` shows the device.
3. In the guest, `cat /sys/bus/usb/devices/*/idVendor` lists `0fd9`, and
   `./script/install/erplibre_home_deck.sh --check`, run from the guest's
   ERPLibre checkout, exits 0 once a graphical session is open.
4. The deck's **buttons render** from the guest's ERPLibre Home.
5. Start the VM with the deck unplugged: it still starts.
6. With auto-reattach: unplug the deck on the host; the journal of
   `erplibre-usb-detach@*` shows the detach, and the guest sees the deck
   leave. Replug it; the journal of `erplibre-usb-reattach@*` shows the
   reattach, and the buttons come back.
7. SPICE: open `virt-viewer` from the menu. It opens the SPICE display, not
   the VNC one; **File › USB device selection** lists the workstation's
   devices, and the deck is ticked.
8. Detach: the deck goes back to the host, and the host deck service is
   offered a restart.

## SSH access from another machine (ProxyJump)

With the default NAT network the VM is reachable **only from the KVM host**.
To reach it from another machine **without changing the network**, use the
host as a jump host (it already reaches the VM). Get the VM IP with
`sudo virsh domifaddr <nom-vm>`, then from the other machine:

```bash
# Rebond SSH vers la VM / jump through the KVM host
ssh -J user@<ip-hote> erplibre@<ip-vm>

# Tunnel d'un service, ex. Odoo 8069 / tunnel a service, then http://localhost:8069
ssh -L 8069:<ip-vm>:8069 user@<ip-hote>
```

To make it permanent, add this to `~/.ssh/config` on the other machine (then
just `ssh myvm`):

```text
Host myvm
    HostName <ip-vm>            # ex. 192.168.122.50 (reseau NAT)
    User erplibre
    ProxyJump user@<ip-hote>    # IP LAN de l'hote KVM
```

This works over Wi-Fi and needs no VM shutdown — the simplest option for
personal access. Prefer a bridge (below) if the VM must be a full server
exposed on the LAN.

## 3D acceleration (host GPU)

A graphical VM without acceleration renders everything on the CPU — the
desktop, and the Android emulator running inside it. The deployment therefore
takes the host GPU **by default** (`--gpu auto`): when the host exposes a
render node, the VM gets a virtio-GPU with `accel3d` plus an `egl-headless`
display that carries the OpenGL context **beside** the VNC console — it opens
no port and replaces nothing. No render node, no 3D, and the deployment says
why instead of quietly falling back.

```bash
ls /dev/dri/renderD*             # the GPU QEMU can use — empty means no 3D
sudo virsh dumpxml <vm-name> | grep -A2 -E "accel3d|egl-headless"
```

An existing VM is adjusted from the TODO menu **while it is shut off**:
libvirt only reads these settings when QEMU starts. `QEMU/KVM › List VMs ›
[2] Change the state`, then either accept *Adjust hardware before starting*,
or take `[3] Adjust hardware only`. In a form when Textual is available, in
prompts otherwise, it sets:

- **vCPU, RAM, autostart** — the plain sizing knobs.
- **CPU mode** — `host-passthrough` (what the fleet uses) hands the host CPU
  instructions over as they are: that is what makes nested virtualization
  possible *inside* the VM. `host-model` describes an equivalent model,
  migratable to another machine.
- **Screens** — the virtio-GPU `heads`, which becomes `max_outputs` on the
  QEMU command line. `vram` is deliberately *not* offered: on a virtio-GPU
  libvirt writes it into the XML and QEMU never receives it (check with
  `virsh domxml-to-native` — only `max_outputs` shows up). Only qxl uses vram.
- **Network** — the libvirt networks and the host bridges, the latter to put
  the VM on the LAN (see the bridge section below). Switching keeps the MAC
  address and the PCI slot, so the guest finds *its* card again — same
  interface name, same DHCP lease.

Two things worth knowing:

- A host that is **itself a VM** has no render node unless a GPU was handed
  down to it. Nested without passthrough, 3D is out of reach: the Android
  emulator then runs on SwiftShader, and no option changes that.
- Once the VM does have 3D, the emulator can be tried with `-gpu host`
  instead of its default `-gpu swangle`: `EL_EMULATOR_GPU=host ./todo.sh`.
  It stays a manual test — an emulator whose GL context fails hangs instead
  of falling back, so `swangle` remains the default.

## QEMU inside QEMU (nested) & exposing the VM via a bridge

If the KVM host is **itself a VM** (QEMU-in-QEMU), the deployment works only
when **nested virtualization** is enabled on the outer/physical host and the
middle VM uses CPU mode `host-passthrough`. Check from inside the KVM host
(the first command must be non-empty):

```bash
grep -E -o '(vmx|svm)' /proc/cpuinfo | sort -u   # extensions visibles / visible
# Sur l'hote PHYSIQUE / on the PHYSICAL host:
cat /sys/module/kvm_intel/parameters/nested      # Intel -> Y/1
cat /sys/module/kvm_amd/parameters/nested        # AMD   -> Y/1
```

To enable nesting on the physical host (Intel shown; use `kvm_amd` on AMD),
then recreate the middle VM with `host-passthrough`:

```bash
echo "options kvm_intel nested=1" | sudo tee /etc/modprobe.d/kvm-nested.conf
sudo modprobe -r kvm_intel && sudo modprobe kvm_intel   # ou / or reboot
```

On **s390x and arm64** the parameter lives on the `kvm` module itself, not on
`kvm_intel` / `kvm_amd` — and `/sys/module/kvm/parameters/nested` does not even
exist on x86. Reading the wrong file returns a reassuring `0` that commands
nothing:

```bash
echo "options kvm nested=1" | sudo tee /etc/modprobe.d/kvm-nested.conf
sudo modprobe -r kvm && sudo modprobe kvm               # ou / or reboot
```

`nested` on a machine means « let MY guests run VMs ». To accelerate a VM
created on host H, the setting belongs to the hypervisor **above** H, not to H
itself. The one command that settles it, run on H:

```bash
ls -l /dev/kvm     # absent -> pas d'imbrication, tout sera émulé
```

Measured on an s390x host that was itself a KVM guest without nesting:
`/dev/kvm` absent, `virsh dumpxml` showing `<domain type='qemu'>`, and a
7 min 30 boot instead of well under a minute. `systemd-detect-virt` inside the
VM is **not** proof of acceleration — on s390x, QEMU fabricates the STSI answer
and reports `kvm` even under TCG. Only `<domain type=…>` on the host is
conclusive.

If nesting is unavailable, QEMU still runs via software emulation (TCG) — it
works but is slow.

### Bridge for external access

A NAT VM is isolated; a **bridged** VM gets an IP directly on the LAN,
reachable by any machine. On the KVM host, create a bridge `br0` over the
physical NIC (**wired only** — Wi-Fi cannot be bridged). netplan (Ubuntu
server) — replace `enp3s0` with your interface:

```yaml
# /etc/netplan/01-br0.yaml
network:
  version: 2
  renderer: networkd
  ethernets:
    enp3s0: {dhcp4: no, dhcp6: no}
  bridges:
    br0:
      interfaces: [enp3s0]
      dhcp4: yes
      parameters: {stp: false, forward-delay: 0}
```

Apply safely (auto-reverts if you lose the connection) and verify — or use
NetworkManager (Ubuntu desktop):

```bash
# netplan
sudo netplan try && sudo netplan apply
ip addr show br0        # br0 porte l'IP du LAN / br0 holds the LAN IP

# NetworkManager (alternative)
nmcli con add type bridge ifname br0 con-name br0
nmcli con add type ethernet ifname enp3s0 master br0 con-name br0-port
nmcli con modify br0 ipv4.method auto
nmcli con down "Wired connection 1" ; nmcli con up br0
```

Then attach the VM to the bridge — **either at creation**:

```bash
sudo ./script/qemu/deploy_qemu.py --name <nom-vm> --version 24.04 \
    --ssh-key ~/.ssh/id_ed25519.pub --network bridge=br0,model=virtio -y --force
```

**or by editing a VM already created**: stop it, replace its `<interface>`
block (`type='network'` / `<source network='default'/>` → `type='bridge'` /
`<source bridge='br0'/>`), then start it again:

```bash
sudo virsh shutdown <nom-vm>
sudo virsh edit <nom-vm>        # mettre l'interface en bridge=br0
sudo virsh start <nom-vm>
sudo virsh domifaddr <nom-vm>   # nouvelle IP LAN / new LAN IP
```

The VM now gets a LAN IP from your router, reachable by other machines. From
the Internet you additionally need a port-forward on your router (or a VPN);
in a nested setup the outer host must also forward/expose the middle VM.
