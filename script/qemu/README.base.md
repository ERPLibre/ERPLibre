<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->

<!-- [en] -->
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

<!-- [fr] -->
# QEMU/KVM — Déploiement de VM Linux

`deploy_qemu.py` déploie une VM Linux (libvirt/KVM) à partir d'une image
cloud officielle, via `qemu-img` + `cloud-init` + `virt-install`. Choisissez
la distribution avec `--distro` (`ubuntu` par défaut, puis `debian`,
`fedora`, `almalinux`, `rocky`, `opensuse`, `arch`, `nixos` et `proxmox`) et
la version avec `--version` ; `--list-images` affiche tout le catalogue avec
les specs minimales. Il :

1. **Télécharge lui-même l'image cloud** (mise en cache, sans double
   téléchargement).
2. La convertit en un disque de travail qcow2 dédié et le redimensionne.
3. Génère `user-data` / `meta-data` et construit le `seed.iso` (cloud-init).
4. Lance `virt-install` en important le disque + le seed en CD-ROM.
5. Attend le bail DHCP et affiche la commande SSH.

<!-- [en] -->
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

<!-- [fr] -->
## Prérequis

- Un hôte disposant de KVM (bare-metal ou virtualisation imbriquée activée).
- Les droits `sudo` (le déploiement écrit dans `/var/lib/libvirt/images` et
  pilote libvirt).

## Installation

Le script **installe automatiquement les composants manquants** : au premier
lancement, il détecte votre gestionnaire de paquets (apt / dnf / pacman /
zypper / brew), liste les composants absents (les outils clients, **ainsi que
le démon libvirt et l'émulateur QEMU système**), demande confirmation, les
installe avec `sudo`, puis active et démarre `libvirtd`. Utilisez `-y` pour
accepter automatiquement ou `--no-install-deps` pour désactiver ce
comportement.

Pour tout installer manuellement sur Ubuntu/Debian (pile KVM complète
recommandée) :

<!-- [common] -->
```bash
sudo apt install qemu-utils virtinst libvirt-clients cloud-image-utils \
    libvirt-daemon-system qemu-system-x86
sudo systemctl enable --now libvirtd
sudo usermod -aG libvirt,kvm "$USER"   # re-login / reconnectez-vous
```

<!-- [en] -->
`libvirt-daemon-system` provides the `libvirtd` daemon (and the
`/var/run/libvirt/libvirt-sock` socket) and `qemu-system-x86` the emulator —
without them `virt-install` fails with *"Failed to connect socket to
'/var/run/libvirt/libvirt-sock'"*. The script installs and starts them for
you; this manual command is only needed if you prefer to prepare the host
yourself or run with `--no-install-deps`.

## Usage

Simplest form — the image is downloaded automatically (path derived from
`--version`, cached in `/var/lib/libvirt/images/iso`):

<!-- [fr] -->
`libvirt-daemon-system` fournit le démon `libvirtd` (et le socket
`/var/run/libvirt/libvirt-sock`) et `qemu-system-x86` l'émulateur — sans eux
`virt-install` échoue avec *« Failed to connect socket to
'/var/run/libvirt/libvirt-sock' »*. Le script les installe et les démarre pour
vous ; cette commande manuelle n'est utile que si vous préférez préparer
l'hôte vous-même ou utiliser `--no-install-deps`.

## Utilisation

Forme la plus simple — l'image est téléchargée automatiquement (chemin déduit
de `--version`, mis en cache dans `/var/lib/libvirt/images/iso`) :

<!-- [common] -->
```bash
sudo ./script/qemu/deploy_qemu.py --name test-vm --version 24.04 \
    --ssh-key ~/.ssh/id_ed25519.pub
```

<!-- [en] -->
Download (and verify) an image without creating a VM:

<!-- [fr] -->
Télécharger (et vérifier) une image sans créer de VM :

<!-- [common] -->
```bash
sudo ./script/qemu/deploy_qemu.py --download-only --version 24.04 --verify
```

<!-- [en] -->
Deploy with an interactive password instead of an SSH key:

<!-- [fr] -->
Déployer avec un mot de passe interactif au lieu d'une clé SSH :

<!-- [common] -->
```bash
sudo ./script/qemu/deploy_qemu.py --name test-vm --version 24.04 --ask-password
```

<!-- [en] -->
Larger VM (8 GB RAM, 8 vCPU, 120 GB disk), overwriting an existing disk:

<!-- [fr] -->
VM plus grande (8 Go RAM, 8 vCPU, disque 120 Go), en écrasant un disque
existant :

<!-- [common] -->
```bash
sudo ./script/qemu/deploy_qemu.py --name test-vm --version 24.04 \
    --memory 8192 --vcpus 8 --disk-size 120G --ask-password --force
```

<!-- [en] -->
Preview what would happen, without doing anything (no sudo, no download):

<!-- [fr] -->
Prévisualiser ce qui serait fait, sans rien exécuter (sans sudo, sans
téléchargement) :

<!-- [common] -->
```bash
./script/qemu/deploy_qemu.py --name test-vm --version 24.04 --dry-run
```

<!-- [en] -->
Non-interactive deployment (accept dependency install automatically):

<!-- [fr] -->
Déploiement non interactif (accepte automatiquement l'installation des
dépendances) :

<!-- [common] -->
```bash
sudo ./script/qemu/deploy_qemu.py --name test-vm --version 24.04 \
    --ssh-key ~/.ssh/id_ed25519.pub -y
```

<!-- [en] -->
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

<!-- [fr] -->
Catalogue, par architecture (`deploy_qemu.py` fait autorité) :

| Distro | Versions | amd64 | arm64 | s390x |
|---|---|:-:|:-:|:-:|
| ubuntu | `24.04` (défaut), `25.10`, `26.04` | ✔ | ✔ | ✔ |
| debian | `12` (défaut), `13` | ✔ | ✔ | ✔ (debian-installer) |
| fedora | `44` (défaut), `45` | ✔ | ✔ | ✔ |
| almalinux | `9` (défaut), `10` | ✔ | ✔ | ✔ |
| rocky | `9`, `10` (défaut) | ✔ | ✔ | ✔ |
| opensuse | `16.0` (défaut), `tumbleweed` | ✔ | ✔ | ✔ |
| arch | `latest` | ✔ | — | — |
| proxmox | `9` | ✔ | ✔ | — |

Fedora publie s390x sur une arborescence à part (`fedora-secondary`) :
ses versions s390x sont donc tenues à la main dans `ARCH_ONLY_VERSIONS`.

Debian publie deux variantes d'image cloud. `genericcloud` porte un noyau
compilé sans aucun pilote d'affichage et sans USB : une VM graphique
(`--desktop`) ou qui reçoit un périphérique USB (`--usb-hostdev`,
`--spice-usbredir`) télécharge donc `generic`, dont le noyau pilote l'écran
virtuel et le bus USB. Debian 13 ne
publie que `generic` ; Debian 12 garde `genericcloud` pour les serveurs.
Chaque variante a son propre fichier en cache.

`opensuse` recouvre deux produits distincts, pas deux versions du même. Leap
`16.0` est numérotée et stable (base SLE) : c'est le défaut. `tumbleweed` est
la rolling, gardée comme banc d'essai des ruptures à venir — sa dérive
d'instantanés est réelle, et elle impose un `zypper dup` complet avant toute
installation.

Les deux livrent un qpdf au-dessus du seuil de pikepdf : la compilation de
qpdf, une demi-heure, ne s'y déclenche jamais — ce qui compte sous émulation
s390x.

`proxmox`, c'est Proxmox VE, et il mérite un mot : il ne publie **aucune image
cloud** — son ISO est un installateur qui formate le disque. Le déploiement
fait donc ce que l'amont documente lui-même pour tous les autres cas,
*Proxmox VE sur Debian* : il télécharge l'image cloud **Debian trixie** (le
même fichier, si bien qu'un déploiement Debian 13 et un Proxmox se partagent un
seul téléchargement) et les paquets `pve` en font un hyperviseur — noyau
Proxmox, interface web sur `:8006`.

Le numéro de version est celui de Proxmox, pas de Debian : PVE 9 = trixie.
arm64 est officiel depuis PVE 9 (le Release `trixie` de l'amont annonce
`amd64 arm64`, et l'index arm64 sert bien `proxmox-ve`). s390x est absent et le
restera par cette voie : le dépôt n'a aucun index `binary-s390x` — le catalogue
le dit avant le déploiement plutôt que d'échouer au premier `apt`.

Une VM Proxmox est un hyperviseur DANS une VM : ses propres invités demandent
la virtualisation imbriquée à tous les étages. L'installation se fait par le
profil « Hyperviseur Proxmox VE (sans Odoo) » du menu de déploiement, ou à la
main dans la VM :

```bash
sudo ./script/proxmox/install_proxmox.sh --dry-run   # dit ce qu'il ferait
sudo ./script/proxmox/install_proxmox.sh             # puis : sudo reboot
```

Trois pièges de l'image cloud, tous rencontrés sur une VM réelle et traités par
le script : cloud-init tient encore le verrou d'`apt` au premier démarrage ;
`grub-pc`, tiré par les paquets `pve`, demande sur quel disque s'installer et
bloque toute la transaction sans préréponse ; et le chemin de secours UEFI
(`\EFI\BOOT\`) reçoit les binaires GRUB de Proxmox mais pas le `grub.cfg`
qui dit où trouver la configuration — sans quoi la VM s'arrête sur l'invite
`grub>`, sans menu ni noyau.

Fournissez un chemin d'image en argument positionnel pour surcharger
l'emplacement de téléchargement automatique.

Les Ubuntu `20.04` et `22.04` sont **abandonnées sur toutes les
architectures** : pikepdf réclame qpdf 12.2, dont la compilation exige C++20,
et focal livre GCC 9 — elle ne publie même pas de `g++-10` pour s390x. Python
3.8, node 10, cargo 0.67 et OpenSSL 1.1.1 avaient chacun leur contournement ;
leur accumulation, non.

## Après le déploiement

<!-- [common] -->
```bash
virsh list --all
virsh console test-vm                    # Ctrl+] to quit / pour quitter
virsh domifaddr test-vm --source lease   # find the IP / trouver l'IP
ssh erplibre@<IP>
```

<!-- [en] -->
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

<!-- [fr] -->
L'utilisateur par défaut est `erplibre` (modifiable avec `--user`).

## Via le menu TODO

Le script est intégré à l'assistant interactif. Lancez `make todo` (ou
`./script/todo/todo.py`), puis allez dans **Execute → Deploy → QEMU/KVM -
Deploy an Ubuntu VM (libvirt)**. De là, vous pouvez déployer une VM,
prévisualiser un dry-run, télécharger une image, lister les VM et afficher
l'IP d'une VM — le menu demande les paramètres et construit la commande pour
vous.

L'étape du bureau se termine en cherchant le binaire du bureau, `gnome-shell`
ou `cinnamon` : un groupe de paquets peut dire avoir réussi sans l'apporter,
et l'étape échoue alors sur une ligne qui nomme le binaire absent, avant le
gestionnaire d'affichage et l'accès distant. Sur AlmaLinux, Rocky Linux,
CentOS Stream et RHEL, l'étape active EPEL et CRB avant toute installation,
le groupe Cinnamon et xrdp venant d'EPEL ; un xrdp qui ne s'installe toujours
pas ne coûte que l'accès distant, le bureau reste.

Quand une VM est graphique, le menu propose en plus une **liste à cocher
d'outils de développement** : PyCharm Community (posé depuis l'archive
officielle JetBrains dans `/opt/pycharm`, son lanceur ouvrant le dépôt
ERPLibre — la ligne Community, car le build unifié 2025.3 s'arrête sur un
écran de licence et n'ouvre jamais de projet),
Android Studio (`/opt/android-studio`, commande `studio` ou
`android-studio` ; x86_64 seulement — Google ne publie aucune archive Linux
aarch64) et un jeu
d'extensions GNOME suggérées.

Les extensions empaquetées par la distribution sont installées sans être
activées — leur UUID n'est pas connu de façon fiable, et le gestionnaire
d'extensions est là pour choisir. Trois extensions nommées par leur UUID sont,
elles, installées **et activées**, directement depuis extensions.gnome.org :
**gTile**, **Freon** et **Tracker**. L'archive est prise pour la version de
GNOME Shell qui tourne vraiment dans la VM — le même point d'entrée sert gTile
v59 en GNOME 46 et v62 en GNOME 48, si bien qu'une URL figée poserait une
version faite pour une autre release. Une archive mal appariée n'est de toute
façon jamais chargée par GNOME : il compare `metadata.json` à sa propre
version et affiche l'extension comme obsolète plutôt que de casser la session.

Les outils sont posés **avant** le clone et l'installation d'ERPLibre, et
l'ordre compte : PyCharm écrit le `.idea/` du dépôt à la première ouverture du
projet, et l'installation qui suit y lance `pycharm_configuration.py`
(`update_env_version.pycharm_update()`, qui se tait tant qu'il n'y a pas de
`.idea`). Cette première ouverture est automatisée : PyCharm est lancé une fois sous
Xvfb — un serveur d'affichage virtuel DANS la VM invitée, si bien que l'hôte
qui orchestre n'a besoin d'aucune bibliothèque graphique — avec les fenêtres
de confiance, de confidentialité et de partage de données répondues d'avance.
Mesuré sur une VM Ubuntu 26.04 à 16 Go : le `.idea/` est écrit en 195 s, et
l'installation y ajoute ensuite ses exclusions dans le `.iml`. Sans Xvfb, ou
si l'IDE n'y arrive pas en cinq minutes, le journal le dit et l'installation
continue.

Un quatrième ne demande aucun bureau : **ERPLibre mobile (compilation)**. Il
ajoute le dépôt mobile au manifeste — additif, donc il cohabite avec une
installation Odoo 18 —, lance l'`install-android.sh` du dépôt lui-même (JDK 17,
outils en ligne de commande, licences SDK acceptées, NDK, whisper.cpp et
sentencepiece), puis compile : `npm ci`, `vite build`, `cap sync`,
`gradlew assembleDebug`, et enfin `npm test`. **Une compilation en échec fait
échouer la VM** : le code de sortie remonte au tableau de bord, et le journal
NOMME la cause probable au lieu de laisser 40 Mo de journal Gradle à relire :
disque plein, plateforme SDK absente, JDK et Gradle incompatibles, licences non
acceptées, démon Gradle tué par le noyau (avec la RAM, le swap et le compte de
l'oom-killer, parce qu'une cause « mémoire » se prouve au lieu de s'affirmer),
ou trop de fichiers d'assets pour un APK. Le détail va dans
`~/erplibre-mobile-build.log`, dans la VM, pour que le journal d'installation
reste lisible.

Cette dernière cause est corrigée, et non contournée. L'application embarque les
dépôts du manifeste pour en parcourir le code hors ligne, et un APK est un ZIP
borné à 65535 entrées — un fichier par source en réclamait 123 678, et la
compilation s'arrêtait là. Ces fichiers y entrent désormais en **packs** :
des tranches de 4 Mo, plus un `index.json` par dépôt qui dit dans quelle tranche
se trouve un fichier, à quel offset et sur quelle longueur. La lecture demande
un intervalle d'octets, et retombe sur la tranche entière quand le serveur du
WebView ignore `Range` — 4 Mo au pire, et c'est pour cela que les tranches sont
bornées. Les images matricielles restent dehors : des captures d'écran
d'addons, dans un navigateur qui montre du texte.

Les images sont empaquetées aussi, et un fichier empaqueté n'a pas d'URL propre :
le lecteur fait un blob de ses octets. Les catalogues gettext, en revanche, sont
écartés — 41 594 fichiers `.po`/`.pot` pour 857 Mo, soit 72 % du poids, d'un
contenu que Weblate maintient et que personne ne lit sur un téléphone.
`BUNDLE_KEEP_PO=1` les ramène, `BUNDLE_SKIP_IMG=1` retire les images.

Mesuré sur une VM : 139 dépôts, 80 841 fichiers en 233 tranches, un APK de
354 Mo à **2 844 entrées**, et 20 fichiers relus depuis les packs identiques
octet pour octet à leur source. L'APK ne suit pas la charge — le texte se
compresse, le PNG non : le code seul fait 331 Mo d'assets pour environ 130 Mo
d'APK. L'installation vérifie le transfert avec
`script/mobile/check_bundle_transfer.py`, qui s'exécute aussi seul, et un
transfert manqué fait échouer la VM — une application qui ne porte pas le code
qu'elle est censée montrer n'est pas l'application demandée.

Il est borné aux distributions apt, parce que cet installateur amont commence
par `sudo apt install openjdk-17-jdk`. Il n'exige PAS Android Studio — une
simple VM serveur produit l'APK — et quand Android Studio est aussi coché, les
deux partagent un seul SDK via `ANDROID_HOME`. Sans Android, la même
application tourne dans un navigateur : `npm start`.

Un cinquième, **Émulateur Android (Pixel)**, crée un AVD. Conduisez-le depuis
le menu QEMU, *Émulateur Android (démarrage, tunnel, scrcpy)* : il démarre
l'émulateur sans fenêtre, puis donne le tunnel adb et la commande scrcpy.
Préférez cette voie à une fenêtre par X11 — scrcpy reçoit du H.264 encodé PAR
l'appareil, là où `ssh -X` fait traverser chaque image en pixels bruts, en
rendu logiciel. Si vous voulez la fenêtre, le chemin doit être ABSOLU, car
`ssh hôte 'commande'` ne lit ni `~/.profile` ni `~/.bashrc` :
`ssh -XC erplibre@<ip> '$HOME/android/emulator/emulator -avd erplibre -no-audio'`.

Il ne demande aucun bureau dans la VM, mais il exige KVM dans l'invitée, donc
la virtualisation imbriquée sur l'hôte ; le journal le dit quand `/dev/kvm`
manque. Le modèle n'est pas figé : on demande au SDK ses profils et le Pixel le
plus récent au plus petit écran gagne (ni Pro, ni XL, ni pliant, ni tablette).
Le rendu est « swangle » dans le `config.ini` de l'AVD — « auto » ouvrirait un
écran noir, et « swiftshader_indirect » n'existe plus, l'émulateur répondant
`Selected GPU option ... is not valid`.

Un sixième, **Forgejo**, installe une forge git auto-hébergée — le logiciel
derrière Codeberg — depuis le binaire statique officiel du projet, et la laisse
en service sur le port 3000, avec git par SSH sur 2222. Comme la compilation
mobile, elle n'a besoin d'aucun bureau ; contrairement à elle, aucune famille de
paquets n'est exclue : le binaire est statique, donc le même fichier sert apt,
dnf, pacman et zypper. C'est ce qui la rend portable sur les plateformes
ERPLibre sans une branche par distribution. Les architectures suivent l'amont,
qui publie amd64, arm64 et arm-6 — la case se grise sur s390x plutôt que de
poser un binaire qui ne s'exécutera pas.

Le travail vit dans `script/forgejo/install_forgejo.sh`, appelable seul sur une
machine existante : `./script/forgejo/install_forgejo.sh`. Il vérifie la somme
de contrôle publiée, écrit lui-même les quatre secrets pour que le service n'ait
jamais à réécrire sa propre configuration, et garde ses données en SQLite pour
ne pas disputer PostgreSQL à Odoo sur la même VM. Le rejouer est sans risque et
bon marché — 1,5 s mesuré, tout étant en place : il saute un binaire déjà à la
bonne version, ne réécrit jamais un `app.ini` existant et ne recrée pas
l'administrateur. `FORGEJO_VERSION`, `FORGEJO_HTTP_PORT`, `FORGEJO_ADMIN_USER`
et quelques autres le règlent ; `--help` les énumère.

Un septième, **Outils d'assistance IA**, pré-configure le shell où l'on
travaille : tig, htop et vim, rtk et son hook global, starship, un agent —
Claude Code ou opencode —, les réglages git, les hooks du dépôt et les
commandes Claude. Rien là-dedans ne fait échouer la VM : chaque pose est
bornée dans le temps et privée d'entrée standard, car un « curl | sh » qui
pose une question pendrait un déploiement sans terminal pour lui répondre.

Un huitième, **nix + nixos-anywhere**, est l'inverse de NixOS choisi dans le
catalogue : il laisse une VM ordinaire capable d'INSTALLER NixOS sur une
autre machine joignable en SSH. L'installateur officiel multi-utilisateur,
les flakes activés, et `nixos-anywhere` dans le profil de l'utilisateur.
L'option est grisée sur NixOS, où nix est déjà le système, et hors
amd64/arm64.

Chaque outil est filtré VM par VM — architecture, saveur de bureau et famille
de paquets — et sa place disque s'ajoute au plan avant que rien ne soit créé.

### Compte de la VM

Un seul compte sert tout le déploiement : chaque VM qu'il crée reçoit le même
utilisateur et le même mot de passe. Les défauts sont `erplibre` /
`erplibre`, un mot de passe public, qui convient à une VM de développement
jetable et à rien d'autre.

La section **Compte de la VM** du formulaire (QEMU/KVM comme Proxmox) porte :

- l'utilisateur — en minuscules, `^[a-z_][a-z0-9_-]{0,31}$`, et pas un nom
  que porte déjà un compte ou un groupe des images (`root`, `ubuntu`, `gdm`,
  `git`, `sudo`, `wheel`…) ;
- le mot de passe, masqué, avec trois boutons : **Générer** (16 caractères,
  sans `0 O 1 l I`, une lettre en tête), **Copier** (dans le presse-papier,
  par OSC 52) et **Afficher/Masquer** ;
- **Garder le mot de passe dans la VM**, décoché par défaut.

Les invites en ligne de QEMU/KVM demandent la même chose : Entrée garde
`erplibre`, `g` génère un mot de passe et l'affiche une fois, toute autre
réponse le fait taper deux fois sans écho. La voie en ligne de Proxmox ne
demande rien et prend les défauts.

Le mot de passe en clair n'est gardé nulle part. La VM reçoit son empreinte
SHA-512 crypt (`--password-hash`) ; la spec, `session.json`, l'historique du
formulaire, les journaux et l'aperçu n'en portent rien. Un bureau GNOME a
besoin du clair pour sa connexion RDP : l'hôte l'envoie par l'entrée standard
de ssh dans un fichier lisible par root seul, GNOME Remote Desktop le lit, et
le fichier est supprimé une fois la connexion RDP vérifiée. Une installation
qui s'arrête avant laisse le fichier pour sa relance. Une VM serveur ne le
reçoit jamais. Avec **Garder le mot de passe dans la VM**, le fichier reste,
et le formulaire dit comment le lire :

```bash
sudo cat /etc/erplibre/vm-password
```

Une VM créée auparavant garde le compte de sa création. Le menu le retrouve
dans le `session.json` du suivi d'installation, puis dans `~/.ssh/config`, et
retombe sur `erplibre`. Une VM recréée d'après sa spec gardée retrouve le
même compte grâce à l'empreinte conservée. Une fois todo relancé, le clair
n'existe plus : la recréation d'un bureau GNOME le redemande, et ne l'accepte
que s'il correspond à l'empreinte. S'en passer recrée la VM sans RDP.

GNOME Remote Desktop 47 et suivants lisent le mot de passe sur leur entrée
standard. `grdctl` 46 ne le prend qu'en argument, et `pkexec`, par lequel
passe `grdctl --system`, journalise cette ligne de commande dans la VM.

### ERP et version

Les formulaires de déploiement QEMU/KVM et Proxmox VE demandent quoi
installer en deux listes : **ERP** — Odoo, Dolibarr, ERPNext, Tryton ou
Aucun —, puis **Version**. Les versions d'Odoo sont lues dans
`conf/supported_version_erplibre.json`, la plus récente d'abord, les
dépréciées marquées, celle marquée `default` (18.0) présélectionnée, suivies
de *Toutes les versions*. Dolibarr offre sa seule version épinglée, celle de
`conf/supported_version_dolibarr.json`, ERPNext une version par série de
`conf/supported_version_erpnext.json` (16), et Tryton une version par série de
`conf/supported_version_tryton.json` (8.0 LTS). *Aucun* remplace la liste des
versions par les profils qui n'installent aucun ERP : ERPLibre seul,
ERPLibre mobile, ERPLibre Home, ERPLibre Déploiement et l'hyperviseur
Proxmox VE. Un système qui impose son profil, comme Proxmox VE, l'impose
toujours.

Le choix commun est le défaut de chaque VM, et chaque rangée du plan peut
prendre son propre ERP et sa propre version. Les invites en ligne posent les
deux mêmes questions, et une question à une seule réponse n'est pas posée ;
une réponse vide garde le choix étoilé, Odoo 18 par défaut.

La spec porte le choix à côté de la commande d'installation : `app`,
`version` et `options` dans le bloc `install`, `app`, `app_version` et
`app_options` sur une VM qui a sa propre commande (la `version` d'une VM est
celle de son système). La commande se déduit de l'ERP et de sa version, et
reste dans `cmd` et `install_cmd`, que le déploiement exécute. Une spec sans
ces clés se juge sur sa commande : elle se rejoue comme avant.

Un ERP peut déclarer des applications optionnelles. ERPNext en déclare
trois — HRMS, CRM et Payments —, montrées sous la version en cases, toutes
décochées, tant que le choix commun ou une rangée installe ERPNext. Une case
vaut pour toutes les VM ERPNext du plan, choix commun comme rangées ; la
commande passe les cochées à l'installateur, et `options` les porte sous la
forme `{"hrms": false, "crm": true, …}`. L'invite en ligne pose une question
par application, *non* par défaut. La commande seule dit encore l'ERP, sa
version et ses applications : c'est ainsi qu'une spec et l'historique du
formulaire les rejouent.

### Profil Dolibarr

L'ERP **Dolibarr**, profil **Dolibarr (développement, MariaDB)**, met Dolibarr
dans la VM à la place d'Odoo. La VM clone ERPLibre dans `~/git/erplibre`, lance
`script/dolibarr/install_native.py --mode dev` sur MariaDB, puis démarre
l'instance par `script/dolibarr/run.py start` : ni Odoo, ni `erplibre.service`,
ni redémarrage. L'instance n'écoute que sur la boucle locale de la VM, sur le
port 8080. Le mot de passe admin est généré dans la VM et y reste, dans
`~/.local/share/ERPLibre/dolibarr/dolibarr/secrets.env`.

Le profil n'installe que le développement : la production ne s'y applique
pas. NixOS et un système Proxmox VE sont refusés avant que rien ne soit
créé, raison donnée (NixOS déclare plutôt `services.dolibarr`), de même
qu'un déploiement hors ligne : la source de Dolibarr n'est pas dans le cache
de téléchargement.

Le suivi d'installation interroge une telle VM par SSH, jamais sur le port
8069. `w` ouvre l'instance par un tunnel SSH du port local 18080 vers le
8080 de la VM, et n'ouvre aucune page quand ce port local est pris. Les
actions de la VM montrent l'identifiant et le mot de passe admin, lus dans la
VM, et relancent l'instance par `run.py restart`, qui l'arrête, attend la
sortie de ses démons et la redémarre ; la restauration d'une base Odoo et
la mise à jour des dépendances Python d'Odoo sont refusées avec un
message.

**Tester une VM**, dans les menus QEMU/KVM et Proxmox VE, ouvre la page
qu'ouvre `w`, d'après ce que le suivi a noté pour la VM : le port et le
tunnel de son ERP, son accès web ; une VM que le suivi n'a jamais notée
s'ouvre sur 8069. Derrière un hôte Proxmox, le tunnel passe par cet hôte.

### Profil Tryton

L'ERP **Tryton**, profil **Tryton 8.0 (PostgreSQL)**, met
Tryton dans la VM à la place d'Odoo. La VM clone ERPLibre dans
`~/git/erplibre` et lance `script/tryton/install_native.py` par le
`python3` du système, sans `make install_os` : l'installateur apporte
PostgreSQL, uv et son Python, le serveur et ses modules, nvm et Node pour le
client web sao, aux versions épinglées par
`conf/supported_version_tryton.json`, puis charge la société de
démonstration. `script/tryton/run.py start` démarre ensuite le serveur, dans
une unité systemd `--user` que linger relance au démarrage : ni Odoo, ni
`erplibre.service`, ni redémarrage. Le serveur n'écoute que sur la boucle
locale de la VM, sur le port 8000. Le mot de passe admin est généré dans la
VM et y reste, dans `~/.local/share/ERPLibre/tryton/tryton/secrets.env`.

Seules Debian 13 et Ubuntu 24.04 et suivantes, sur amd64, sont acceptées ; tout
autre système, Debian 12 et Ubuntu 22.04 compris, est refusé avant que rien ne
soit créé, nommé avec sa version. Un déploiement hors ligne est accepté :
chaque téléchargement de l'installateur est un GET HTTPS que le cache de
téléchargement garde et rejoue. Le pré-vol hors ligne nomme les archives
épinglées (sao, uv, `nvm.sh`, la roue de `trytond`) que le cache n'a jamais
servies : une première VM Tryton déployée en ligne le remplit.

Avec **Production** cochée, la VM clone ERPLibre dans `/opt/erplibre` et
lance `install_native.py --mode prod` : un compte système `tryton_tryton`,
le code dans `/opt/erplibre-tryton/tryton`, les données dans
`/var/lib/erplibre-tryton/tryton`, `trytond.conf` dans
`/etc/erplibre-tryton/tryton`, et trois unités du système activées au
démarrage après PostgreSQL : gunicorn, qui sert trytond et sao,
`trytond-cron` et `trytond-worker` (voir `script/tryton/README.fr.md`). Les
quatre accès web d'Odoo s'appliquent, HTTPS autosigné par défaut ; *Direct*
nomme le port 8000. Avec un mode nginx, gunicorn écoute sur `127.0.0.1` et
trytond croit un niveau de `X-Forwarded-*` (`[web] num_proxies = 1`) ; avec
*Direct*, il écoute sur toutes les interfaces et n'en croit aucun, avec des
workers `gthread` qu'un client muet avant ses premiers octets ne tient pas
(voir `script/tryton/README.fr.md`). Une entrée du suivi écrite quand Tryton
ne s'installait qu'en développement, sous un choix commun de production, se
lit toujours en développement : la commande que la VM a lancée tranche, et la
recréer, en QEMU/KVM comme sous Proxmox VE, la rejoue en développement.


Le suivi d'installation interroge une telle VM par SSH, sur la boucle locale
de la VM. `w` ouvre sao par un tunnel SSH du port local 18000 vers le 8000
de la VM. Les actions de la VM montrent l'identifiant et le mot de passe
admin, lus dans la VM, et relancent l'instance par `run.py restart`, qui
remplace le processus même quand le serveur répond déjà ; la restauration
d'une base Odoo, la mise à jour des dépendances Python d'Odoo et la mise à
jour git, dont `install_git_repo.sh` demande le venv d'ERPLibre, sont
refusées avec un message.

Une VM Tryton reçoit au moins 2048 Mo de RAM : le formulaire, les invites
et le déploiement relèvent une VM plus petite et le disent. Elle n'a pas le
venv d'ERPLibre : les outils de compilation mobile et d'émulateur Android,
qui en ont besoin, sont écartés de cette VM seule ; le récapitulatif, le
formulaire et le journal de la VM le disent, et les autres VM du parc les
reçoivent. Le pré-vol hors ligne ne nomme pas les dépôts d'addons Odoo sans
miroir pour un parc qui n'installe pas Odoo, et juge les archives Tryton de
la série que chaque VM installe.

### Profil ERPNext

L'ERP **ERPNext**, profil **ERPNext 16 (MariaDB)**, met un bench Frappe de
développement dans la VM à la place d'Odoo. La VM clone ERPLibre dans
`~/git/erplibre` et lance `script/erpnext/install_native.py` avec le
`python3` du système, sans `make install_os` : l'installateur apporte
MariaDB et redis, uv et Python 3.14, nvm et Node 24, yarn et frappe-bench,
puis frappe, erpnext et les applications optionnelles cochées, chacun
épinglé par étiquette et commit dans `conf/supported_version_erpnext.json`
(voir `script/erpnext/README.md`). Il crée le site, termine l'assistant de
configuration et charge les données de démonstration. `bench start` tourne
dans une unité systemd `--user` que linger relance au démarrage : ni Odoo,
ni `erplibre.service`, ni redémarrage. Le serveur de développement écoute
sur toutes les interfaces de la VM, au port 8000, avec le débogueur
interactif de Werkzeug, protégé par un PIN ; socketio écoute aussi sur
toutes les interfaces, au port 9000. Une telle VM a donc sa place sur un
réseau privé ou derrière un NAT. Le mot de passe d'`Administrator` est
généré dans la VM et y reste, dans
`~/.local/share/ERPLibre/erpnext/erpnext/secrets.env`.

Seuls Debian 13 et Ubuntu 24.04 et suivantes, en amd64, sont acceptés ; tout
autre système, Debian 12, Ubuntu 22.04 et arm64 compris, est refusé avant
que rien ne soit créé, avec son nom. Le profil n'installe encore que le
développement : la case Production se grise, raison donnée. Un déploiement
hors ligne est accepté : chaque téléchargement est un GET HTTPS que le cache
de téléchargement garde, chaque clone passe par son miroir git. Le pré-vol
hors ligne nomme les archives épinglées (uv, `nvm.sh`, la roue de
frappe-bench, yarn, les dépendances yarn prises sur codeload.github.com) que
le cache n'a jamais servies, et les dépôts de frappe, d'erpnext, des
applications cochées et de leurs dépendances git qui n'ont pas encore de
miroir : une première VM ERPNext déployée en ligne remplit les deux.

Le suivi d'installation interroge une telle VM par SSH, sur la boucle locale de
la VM. `w` ouvre le site par un tunnel SSH du port local 18800 vers le 8000 de
la VM ; un navigateur texte n'a besoin de rien d'autre. Sous `bench start`, la
page de Frappe joint son serveur socketio au port 9000 du nom d'hôte de la page
: le tunnel mène donc aussi le port local 9000 au 9000 de la VM, et les mises à
jour en temps réel passent dans un navigateur qui exécute JavaScript ; quand le
port local 9000 est pris, le suivi ouvre la page sans lui et le dit. À
`http://<adresse de la VM>:8000`, le bureau n'a pas de temps réel : socketio
nomme le site d'après l'hôte de la page et le refuse. Le guide de connexion
donne le tunnel des deux ports pour un navigateur graphique de l'hôte. Les
actions de la VM montrent le mot de passe d'`Administrator`, lu dans la VM, et
relancent l'instance par `run.py restart` ; la restauration d'une base Odoo, la
mise à jour des dépendances Python d'Odoo et la mise à jour git sont refusées
avec un message.

Une VM ERPNext reçoit au moins 4096 Mo de RAM, le plancher que frappe_docker
demande pour son environnement de développement ; l'installateur avertit
encore sous 6144 Mo. Son disque reçoit 10 Go en plus de la marge de 5 Go
d'ERPLibre, une estimation à mesurer. Elle n'a pas le virtualenv d'ERPLibre :
la compilation mobile et l'émulateur Android sont écartés de cette VM, comme
pour Tryton.

### Accès web de la production

Quand **Production** est cochée, une VM Odoo reçoit aussi un choix **Accès
web** ; les invites en ligne le posent après l'environnement. Odoo écoute
toujours sur 8069, quel que soit le mode, et le suivi l'y sonde encore.

- **HTTPS auto-signé** (défaut) : nginx devant Odoo, avec un certificat
  généré par openssl dans la VM, dans `/etc/ssl/erplibre` (clé en mode
  0600, CN le nom d'hôte de la VM, son adresse en subjectAltName). Le
  navigateur avertit sur le certificat. Le port 80 redirige vers https
  tout nom d'hôte, l'adresse de la VM comprise.
- **HTTP (TLS terminé ailleurs)** : nginx sur le port 80, pour un
  mandataire ou un répartiteur qui tient le certificat. Le
  `X-Forwarded-Proto` qu'il envoie atteint Odoo, `$scheme` à défaut, de
  même que le port de l'en-tête `Host`, celui d'un tunnel compris.
- **Let's Encrypt** : nginx, puis `certbot --nginx` pour le domaine, avec le
  courriel d'administration ; les deux champs sont vérifiés avant F5. Le
  domaine doit désigner la VM, port 80 joignable depuis Internet. Un
  domaine désigne une seule VM : plusieurs VM prennent chacune le leur, et
  un même domaine sur deux VM est refusé.
- **Direct :8069, sans nginx** : rien n'est posé devant Odoo, et le
  navigateur le joint sur le port 8069.

Le choix commun est le défaut de chaque VM, et chaque rangée du plan peut
prendre son propre accès web, avec son propre domaine et son propre
courriel Let's Encrypt ; une rangée sans domaine ou sans courriel propre
prend ceux du choix commun. Changer le choix commun y ramène les rangées
non figées. Les invites en ligne posent un seul choix pour toutes les VM :
avec des VM NixOS seulement, Direct est pris sans question ; avec quelques
VM NixOS, Direct est le défaut et un mode nginx est refusé sur-le-champ.

Le site est écrit par `script/nginx/deploy_nginx_and_certbot.py` et ses
gabarits, pour la version d'Odoo de la VM, dans `sites-available` sur Debian
et Ubuntu, dans `conf.d` ailleurs. La VM exécute la copie de l'hôte du
script et des gabarits, envoyée avec la commande d'installation, et non
celle de son clone : la branche clonée peut ne pas porter les options que
l'installation passe. `proxy_mode = True` est posé dans `config.conf`, et
`--proxy-mode` dans un complément systemd de `erplibre.service` : un
`config.conf` régénéré par `make install_odoo_<version>` garde le mode
proxy. SELinux reçoit `httpd_can_network_connect`, et firewalld ouvre http
et https quand il est là. Un paquet qui ne s'installe pas arrête
l'installation en le nommant. NixOS est refusé pour les trois modes nginx :
son `/etc` est en lecture seule. Dolibarr reste en développement seulement
et n'a pas de choix.

Pour Tryton, le même script écrit le site avec `--erp tryton`, depuis les
gabarits de Tryton : tous les chemins vont à gunicorn sur le port 8000,
sans websocket ni longpolling, et la sonde après le rechargement demande
`/`. `config.conf`, `proxy_mode` et le complément de `erplibre.service`
sont à Odoo seul : le réglage de mandataire de Tryton est écrit par son
installateur.

La spec porte `access`, et `domain` et `email` pour Let's Encrypt, dans le
bloc `install` ; une VM qui a le sien porte `access`, `access_domain` et
`access_email`, vides quand elle suit le bloc. Une spec de production sans
`access` se rejoue en Direct. `w` dans le suivi ouvre `https://<ip>/`,
`http://<ip>/` ou `https://<domaine>/` ; derrière un hôte Proxmox, le
tunnel va vers 443 (local 18443) ou 80 (local 18480) au lieu de 8069. Le
guide de connexion donne la même URL.

## Principales options

- `--distro` — `ubuntu` (défaut), `debian`, `fedora`, `almalinux`,
  `rocky`, `opensuse`, `arch`, `nixos` ou `proxmox`. NixOS est la seule
  image qu'aucune distribution ne publie : elle est rebâtie par un tiers,
  donc la version est épinglée, sa somme sha256 vérifiée à chaque
  téléchargement, et l'origine dite avant que rien ne soit créé.
- `--version` — version de la distro (défaut : celle par défaut de la distro).
- `--list-images` — affiche toutes les distros/versions et leurs specs.
- `--image-dir` — répertoire de cache des images (défaut
  `/var/lib/libvirt/images/iso`).
- `--download-only` — télécharge l'image puis quitte (sans VM).
- `--name` — nom de la VM (requis pour le déploiement).
- `--memory`, `--vcpus`, `--disk-size` — dimensionnement de la VM. Omis,
  `--memory` et `--disk-size` prennent le **minimum requis par la version**
  choisie (valeurs libosinfo, voir `--list-images` : Ubuntu 24.04+ →
  3072 Mo/20G, Debian → 1024 Mo/10G, Fedora → 2048 Mo/15G) ; `--vcpus`
  vaut 2 par défaut.
- `--ssh-key`, `--ask-password`, `--password-hash` — authentification.
- `-y` / `--assume-yes` — accepte automatiquement l'installation des
  dépendances.
- `--no-install-deps` — n'installe jamais les dépendances automatiquement.
- `--dry-run` — affiche les commandes sans rien exécuter.
- `--force` — écrase le disque de travail qcow2 existant.
- `--gpu` — accélération 3D par le GPU de l'hôte : `auto` (défaut, activée si
  l'hôte a un nœud de rendu), `on` (forcer), `off` (rendu logiciel).
- `--gpu-node` — quel nœud de rendu utiliser, sur un hôte à plusieurs cartes.
- `--lang` — langue du guide affiché à la connexion SSH, `fr` (défaut) ou
  `en`. Le menu TODO passe la sienne.
- `--erplibre-dir` — où ERPLibre sera installé dans la VM
  (`~/git/erplibre`, ou `/opt/erplibre` en production). Ajoute la section
  ERPLibre au guide de connexion ; omis, cette section est laissée de côté.
- `--erplibre-make` — la cible make qui a installé la VM
  (ex. `install_odoo_18`), reprise dans le guide pour la mettre à jour.
- `--app` — `odoo` (défaut), `dolibarr`, `erpnext` ou `tryton` :
  l'application installée dans la VM, dont le bloc remplace celui d'ERPLibre
  dans le guide de connexion.
- `--web-access`, `--web-domain` — l'accès web de production de la VM
  (`direct` par défaut, `selfsigned`, `http`, `letsencrypt`) et son domaine
  Let's Encrypt : le guide de connexion donne l'URL de nginx au lieu de
  :8069.
- `--no-git-identity` — ne recopie pas les `user.name`, `user.email` et
  `core.editor` de l'hôte dans le `~/.gitconfig` de la VM.

Lancez `./script/qemu/deploy_qemu.py --help` pour la liste complète.

## Guide de connexion (`/etc/motd` ou `profile.d`)

Chaque VM accueille celui qui s'y connecte en SSH avec les commandes de **sa**
distribution — `apt`, `dnf`, `zypper` ou `pacman` — et celles d'ERPLibre :
éditer le serveur, le redémarrer, mettre à jour des modules, mettre à jour
Odoo, inspecter l'instance, ouvrir le menu TODO. Il est écrit par cloud-init,
donc présent dès le premier démarrage : avant l'installation d'ERPLibre, et
encore là si elle échoue — le moment où l'on se connecte justement à la main.

Sur une VM du profil Dolibarr (`--app dolibarr`), un bloc Dolibarr prend la
place des commandes ERPLibre : l'état de l'instance, comment la relancer
après un redémarrage, la commande qui lit le mot de passe admin dans
`secrets.env` — jamais le mot de passe lui-même — et l'adresse où elle
écoute. Une VM du profil Tryton (`--app tryton`) reçoit un bloc Tryton du
même genre : `run.py status`, `start` et `logs`, la commande qui lit son
`secrets.env`, et son adresse sur le port 8000. En production
(`--erplibre-dir /opt/erplibre`), le bloc donne `run.py status` et
`restart`, le journal et l'état des trois unités, la commande qui lit
`trytond.conf`, et l'URL de l'accès web. Une VM du profil ERPNext (`--app
erpnext`) reçoit `run.py status`, `restart` et `logs`, la commande qui lit
son `secrets.env`, son adresse sur le port 8000, et le tunnel `ssh -L` des
ports 8000 et 9000 pour un navigateur graphique.

`--dry-run` affiche le guide généré avec le reste du user-data. Il ne
s'affiche PAS pour un `ssh hôte 'commande'` : les journaux d'installation
restent nets.

Une VM à bureau (`--desktop`), hors NixOS, ne reçoit PAS `/etc/motd` : `pam_motd` figure
dans la pile PAM générique de connexion, donc GDM afficherait le guide comme
message PAM et retarderait l'ouverture de la session graphique en proportion
de sa longueur (des dizaines de secondes). Le même texte est écrit dans
`/etc/erplibre-login-guide`, et `/etc/profile.d/erplibre-login-guide.sh`
l'affiche dans les shells de connexion interactifs d'une session SSH (un
shell de connexion imbriqué qui garde `SSH_CONNECTION`, comme `bash -l`,
l'affiche de nouveau) ; terminaux du bureau, `ssh hôte 'commande'`, `scp` et `sftp`
restent silencieux. Une VM serveur garde `/etc/motd`, NixOS aussi, bureau
compris : son sshd lit `/etc/motd`, il n'a pas de `pam_motd` et son
`/etc/profile` ne source pas `profile.d`.

L'identité git de l'hôte voyage avec lui, dans le `~/.gitconfig` de la VM :
un commit fait dans la VM porte alors votre nom plutôt que
`erplibre@<nom-de-vm>`. L'éditeur suit le même chemin — `core.editor`, la
ligne `config.conf` du guide et le paquet installé dans la VM viennent d'une
seule table, de sorte que le guide ne nomme jamais une commande absente.

<!-- [en] -->
## Managing VMs

List, stop and remove VMs (the qcow2 disk under `/var/lib/libvirt/images`
is kept unless you delete it):

<!-- [fr] -->
## Gestion des VM

Lister, arrêter et supprimer les VM (le disque qcow2 sous
`/var/lib/libvirt/images` est conservé tant que vous ne le supprimez pas) :

<!-- [common] -->
```bash
sudo virsh list --all          # toutes les VM et leur état / all VMs and state
sudo virsh shutdown <nom-vm>   # arrêt propre ACPI / graceful shutdown
sudo virsh destroy <nom-vm>    # arrêt forcé / force off (pull the plug)
sudo virsh undefine <nom-vm>   # supprime la définition / remove definition
sudo virsh domifaddr <nom-vm>  # adresse IP de la VM / VM IP address
```

<!-- [en] -->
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

<!-- [fr] -->
`destroy` ne fait qu'éteindre la VM (disque conservé) ; `undefine` supprime sa
définition. Pour recréer proprement une VM du même nom, faites `destroy` +
`undefine` d'abord, ou redéployez avec `--force`.

## Le sous-réseau des VM

Toute VM déployée ici vit dans le réseau libvirt « default », qui sert un /24 —
`192.168.122.0/24` à l'installation. Les VM y prennent une adresse par DHCP et
en sortent par le `.1`, porté par le pont. Déplacer ce /24 sous une VM allumée
lui laisse un bail qui ne mène nulle part ; abattre le réseau détache son tap
du pont, et libvirt ne l'y remet pas de lui-même.

`network_qemu.py` lit cet état, et remet le sous-réseau sous les VM :

```bash
# Ce que sert le réseau, son pont, ses VM, leurs baux — ne modifie rien
./script/qemu/network_qemu.py --status

# Remettre le sous-réseau : arrêter les VM attachées, redéfinir, relancer
./script/qemu/network_qemu.py --recreate
./script/qemu/network_qemu.py --recreate --prefix 192.168.140
./script/qemu/network_qemu.py --recreate --force-off   # VM sourdes à l'ACPI
```

Le préfixe par défaut est celui de libvirt, `192.168.122` : c'est celui que
supposent les entrées de `.ssh/config` et les notes prises avant. Un préfixe
qui recouvre ce que l'hôte route déjà est refusé — un pont qui prend l'adresse
de la passerelle de l'hôte, c'est ainsi qu'une machine perd son réseau. Une VM
qui n'obéit pas au shutdown annule la redéfinition plutôt que d'y perdre son
pont.

Les deux sont aussi au menu **TODO › Execute › Deploy › QEMU/KVM**, section
**Réseau**.

## Périphériques USB : passage et redirection SPICE (Stream Deck)

Un périphérique USB atteint une VM par l'une de deux voies, selon **l'endroit
où il est branché**. Les Stream Deck (Elgato, vendeur `0fd9`) sont toujours
listés en tête et marqués, parce qu'ERPLibre Home les pilote dans l'invité.

| Périphérique branché sur… | Voie | Ce qu'elle exige |
|---|---|---|
| l'**hôte libvirt** (ce poste, ou l'hyperviseur derrière un ProxyJump) | passage `<hostdev>`, attaché par `virsh` | un contrôleur USB dans la VM ; rien côté visionneuse |
| le **poste** qui ouvre `virt-viewer` | redirection USB SPICE (`usbredir`) | un affichage SPICE placé **avant** le VNC, des emplacements de redirection `spicevmc`, une session de visionneuse ouverte |

Prenez le passage quand le deck est sur la machine qui fait tourner la VM : il
tient sans visionneuse, peut revenir à chaque démarrage et suivre un
rebranchement. Prenez la redirection SPICE quand le deck est sur votre bureau
et la VM ailleurs : le deck suit la fenêtre de la visionneuse et revient au
poste à sa fermeture.

Un périphérique USB de l'hôte ne sert qu'**un** domaine en marche à la fois :
libvirt refuse de démarrer une seconde VM qui le tient, et
`startupPolicy='optional'` ne couvre pas un périphérique déjà pris.

### Le menu TODO

**TODO › Execute › Deploy › QEMU/KVM**, section **USB**, entrée
**Périphériques USB (Stream Deck, passage, SPICE)** :

- *Périphérique sur l'hôte libvirt* — lister les périphériques USB de cette
  machine (concentrateurs exclus) ; attacher un périphérique à une VM ; le
  détacher ; voir les périphériques USB d'une VM (chaque vue, contrôleurs
  USB, ordre des affichages, emplacements de redirection).
- *Périphérique sur ce poste (SPICE)* — ouvrir `virt-viewer` avec la
  redirection USB ; activer la redirection USB SPICE sur une VM ; la
  désactiver.
- *Rebranchement* — rattachement auto au rebranchement (règle udev,
  correspondance) ; redémarrer un périphérique USB d'une VM (détacher,
  rattacher).

La VM se choisit parmi les domaines libvirt locaux, puis les hôtes de
`~/.ssh/config` : un hôte distant est joint par son `ProxyJump` en
`qemu+ssh://<saut>/system`, et la liste des périphériques vient alors de
**cet** hyperviseur. Un hôte sans `ProxyJump` est refusé. Chaque plan est
montré — étapes sautées avec leur raison, puis les commandes — et ne s'exécute
qu'après confirmation. `sudo` ne précède `virsh` que pour un `qemu:///system`
local que le groupe `libvirt` n'ouvre pas, jamais pour `qemu+ssh`.

**La persistance se choisit à chaque attachement** :

- **live et config** — maintenant et à chaque démarrage ;
- **live seulement** — jusqu'à l'arrêt de la VM ;
- **config seulement** — à partir du prochain démarrage.

Une vue qui tient déjà le périphérique est sautée : attacher deux fois ne
change rien. La vue live est sautée quand la VM est éteinte. Une VM sans
contrôleur USB, ou au modèle `none`, est refusée. Le XML porte
`startupPolicy='optional'` : la VM démarre même deck débranché.

Deux périphériques identiques branchés rendent `VID:PID` ambigu pour
libvirt : le périphérique est alors épinglé par `BUS.DEV`, une adresse qui
change au rebranchement.

### Le CLI `script/qemu/usb_qemu.py`

Les mêmes plans, sans question — ce qui demande un accord passe par `--yes`.
Codes de sortie : `0` fait ou rien à faire, `1` échec, `2` usage, `3` accord
requis.

```bash
# Périphériques de l'hôte, decks en tête (marqués *) ; --json pour un script
./script/qemu/usb_qemu.py list
./script/qemu/usb_qemu.py list --uri qemu+ssh://<saut>/system

# Attacher : --live, --config ou les deux ; aucune n'est implicite
./script/qemu/usb_qemu.py attach <nom-vm> 0fd9:0080 --live --config
./script/qemu/usb_qemu.py attach <nom-vm> 3.5 --live    # BUS.DEV
./script/qemu/usb_qemu.py attach <nom-vm> 0fd9:0080 --live \
    --uri qemu+ssh://<saut>/system

# Détacher ; --yes relance ensuite le service deck de l'hôte
./script/qemu/usb_qemu.py detach <nom-vm> 0fd9:0080 --live --config --yes

# Options communes : --dry-run (commandes et XML, rien ne change), --no-sudo
```

Le sélecteur est `VID:PID` (préfixes `0x` admis) ou `BUS.DEV` tel que `list`
l'affiche. Un nom sysfs comme `3-5` est refusé : son second nombre est un
port, pas un numéro de périphérique. Un `VID:PID` non branché est admis pour
un détachement, et pour un attachement `--config` seul. Sur une URI distante,
`list` lit l'hyperviseur par `virsh nodedev-list`, pas le sysfs local.

### À l'installation

Le formulaire de déploiement porte la case **Attacher les Stream Deck branchés
(passage USB + SPICE)**, et les invites posent la même question ; les deux
n'apparaissent que si une VM choisie a un bureau. La cocher ajoute deux
options à `deploy_qemu.py` :

```bash
./script/qemu/deploy_qemu.py --name <nom-vm> --desktop \
    --usb-hostdev 0fd9:0080 --spice-usbredir --dry-run
```

- `--usb-hostdev VID:PID|BUS.DEV` (répétable) passe un périphérique de l'hôte
  avec `startupPolicy=optional`. Absent de l'hôte, il est ignoré avec un
  avertissement et la VM est créée quand même ; des périphériques identiques
  sont chacun épinglés par `bus.dev`.
- `--spice-usbredir` ajoute un affichage SPICE **avant** le VNC, avec ses
  emplacements de redirection : `virt-viewer` ouvre le premier affichage, et
  offre donc son menu *USB device selection*. L'affichage VNC reste pour les
  tunnels SSH et le diagnostic de console. VM graphique x86_64 seulement :
  une VM sans affichage, ou d'une autre architecture, est refusée avant tout
  téléchargement. `--usb-hostdev` est refusé sur s390x, qui n'a pas de bus
  USB.

Quand plusieurs VM se déploient d'un coup, les decks vont à la **première** VM
graphique seulement — les autres reçoivent quand même SPICE. Une VM recréée
ne retrouve les decks que si elle les avait à sa création. Avec l'outil
`erplibre_home_streamdeck`, l'installation dans l'invité reçoit toujours
`--stream-deck --autostart` : le service deck y démarre quelle que soit la
voie qui amène le deck.

### Redirection SPICE sur une VM existante

L'entrée *Activer la redirection USB SPICE sur une VM* lit la définition
enregistrée et n'ajoute que ce qui manque : un affichage SPICE déplacé ou
ajouté avant le VNC, un contrôleur `qemu-xhci`, deux emplacements `spicevmc`,
le canal de l'agent SPICE et — si vous l'acceptez — un filtre qui ne redirige
que le vendeur `0fd9`. Un changement d'affichage vaut au démarrage suivant :
une VM en marche n'est arrêtée qu'avec votre accord, redéfinie, puis
relancée. *Ouvrir virt-viewer avec la redirection USB* lance ensuite
`virt-viewer` avec le filtre de redirection automatique de `0fd9` : un deck
branché sur le poste suit la fenêtre ; les autres périphériques se choisissent
à la main dans **File › USB device selection**.

*Désactiver la redirection USB SPICE d'une VM* retire les emplacements de
redirection `spicevmc` et le filtre de vendeurs, de la même façon : au
démarrage suivant, avec votre accord pour arrêter une VM en marche.
L'affichage SPICE, le contrôleur USB et le canal de l'agent restent — ils
servent aussi l'écran et le presse-papiers —, comme tout périphérique passé
directement par un `<hostdev>`.

### Redémarrer un périphérique

Sans rattachement auto, un périphérique rebranché reste hors de la VM : son
`<hostdev>` live garde l'ancienne adresse, ou est marqué manquant.
*Redémarrer un périphérique USB d'une VM* le répare à la main, sur une VM en
marche : il détache ce `<hostdev>` par l'adresse que la VM porte, puis attache
le périphérique tel qu'il est branché maintenant — par `VID:PID` seul, épinglé
par sa nouvelle adresse seulement quand deux périphériques identiques sont
branchés. Seule la vue live change ; la définition enregistrée désigne déjà le
périphérique au prochain démarrage. Rien n'est détaché quand le périphérique
n'est pas branché sur l'hôte, ou quand la VM n'a pas de contrôleur USB pour le
reprendre. Pour un deck, le service deck de l'hôte est d'abord arrêté, avec
votre accord : il prendrait le deck entre les deux étapes.

### Rattachement automatique au rebranchement

Un rebranchement donne au périphérique un nouveau numéro, et QEMU perd le
sien. Sur l'hôte libvirt, une règle udev lance une unité systemd root qui lit
la correspondance *périphérique → VM* et rattache le périphérique **en live**
à sa VM en marche. Elle ne touche jamais la définition enregistrée — la
persistance a été choisie à l'attachement.

Au **débranchement**, libvirt garde le `<hostdev>` live à son adresse morte
et l'invité garde un périphérique fantôme. La même règle lance une seconde
unité qui le détache aussitôt en live : seulement un `<hostdev>` dont le
`VID:PID` est dans la correspondance et dont l'adresse est exactement celle
du périphérique parti, jamais un deck identique encore branché. L'événement
de retrait n'a plus les attributs sysfs : la règle lit les variables du noyau
`PRODUCT`, `BUSNUM` et `DEVNUM`, et l'instance de l'unité est `VID-BUS-DEV`
(`0fd9-003-002`). Les deux unités partagent un verrou : un débranchement suivi
d'un rebranchement rapide les fait passer l'une après l'autre.

| Fichier | Rôle |
|---|---|
| `/etc/udev/rules.d/85-erplibre-usb-passthrough.rules` | deux lignes par vendeur de la correspondance (deck toujours) : ajout et retrait |
| `/etc/systemd/system/erplibre-usb-reattach@.service` | rebranchement, `Type=oneshot`, tourne en root |
| `/etc/systemd/system/erplibre-usb-detach@.service` | débranchement, `Type=oneshot`, tourne en root |
| `/usr/local/libexec/erplibre-usb/` | une **copie** de `usb_qemu.py`, `qemu_usb.py` et `streamdeck_models.py` : les unités root n'exécutent jamais un fichier du checkout |
| `/etc/erplibre/usb-passthrough.json` | la correspondance, conservée au retrait sauf `--purge` |

Le retrait n'ôte que les répertoires que l'installation a créés : un
`/usr/local/libexec` qui existait avant reste.

Retirer la **dernière entrée d'un deck** de la correspondance, ou retirer le
rattachement alors qu'un deck y figure, rend le deck à l'hôte. Quand le
service deck d'ERPLibre Home y est installé et arrêté, la commande demande
d'abord une décision : `--yes` le relance, `--no-restart` le laisse arrêté, et
sans l'un ni l'autre elle ne change rien et sort en code 3. Le menu TODO pose
la question.

```bash
# Sur l'hôte libvirt (se relance sous sudo au besoin)
./script/qemu/usb_qemu.py install-autoreattach [--vendor VID]...
./script/qemu/usb_qemu.py mapping add <nom-vm> 0fd9:0080 [--serial SÉRIE]
./script/qemu/usb_qemu.py mapping list
./script/qemu/usb_qemu.py mapping remove 0fd9:0080 --domain <nom-vm> [--serial SÉRIE] [--yes|--no-restart]
./script/qemu/usb_qemu.py remove-autoreattach [--purge] [--yes|--no-restart]

journalctl -u 'erplibre-usb-reattach@*' -u 'erplibre-usb-detach@*'   # une ligne par décision
```

Le numéro de série ne compte que pour deux decks identiques destinés à deux
VM : une entrée dont la série correspond l'emporte sur une entrée sans. Au
retrait, sans `--serial`, toutes les entrées de ce modèle pour la VM partent,
et `--serial ""` ne retire que l'entrée sans série. Installer deux fois ne
change rien.

Pour un **hyperviseur distant**, *Rebranchement* installe depuis le menu : il
copie `usb_qemu.py` et `qemu_usb.py` dans un répertoire temporaire là-bas,
lance `ssh -t <saut> 'sudo python3 -I -B <tmp>/usb_qemu.py install-autoreattach'`,
puis efface le répertoire. Les correspondances passent ensuite par la copie
installée, `/usr/local/libexec/erplibre-usb/usb_qemu.py`, qui doit être
présente.

### Proxmox VE

Une attribution USB Proxmox (`qm set <vmid> -usbN host=…`) est **toujours
persistante** : elle est écrite dans la configuration de la VM et suit un
rebranchement par `VID:PID` sans règle udev. Il n'y a là ni choix live/config
ni voie SPICE. Le menu USB QEMU refuse un hyperviseur Proxmox et renvoie à
**TODO › Execute › Deploy › Proxmox VE**, entrée **Périphériques USB (Stream
Deck)**, décrite dans [`script/proxmox/README.fr.md`](../proxmox/README.fr.md).
La case du déploiement y existe aussi, et lit les decks du nœud à la création
de la VM.

### Le service deck de l'hôte lui-même

Un hôte qui fait tourner ERPLibre Home avec le Stream Deck tient le deck par
son unité utilisateur `erplibre-home-streamdeck.service` ; QEMU comme
spice-gtk le lui retirent. Avant un attachement live d'un deck, ou une
redirection depuis ce poste, l'outil **demande** : *non* annule, *oui* arrête
le service une fois la confirmation finale donnée ; un attachement config
seul, ou à une VM arrêtée, ne demande rien. Si l'attachement échoue ensuite,
l'outil propose de relancer le service. Un déploiement qui passe les decks à
une nouvelle VM pose la même question avant le démarrage de la VM : *non* crée
la VM sans le passage. Détacher un deck en live propose de le relancer. Le CLI s'arrête en code `3` au lieu de demander, et
`--yes` donne l'accord ; avec `--config` seul, il n'affiche qu'une note. Ce
service redémarre aussi de lui-même au rebranchement du deck : sur un hôte qui
associe un deck à une VM, coupez son démarrage automatique (**TODO › Execute ›
ERPLibre Home**, réglages du deck).

### Vérifier sur du vrai matériel

Avec un vrai Stream Deck :

1. `./script/qemu/usb_qemu.py list` sur l'hôte libvirt montre le deck en
   tête, marqué `*`.
2. Attachez-le, puis
   `sudo virsh dumpxml <nom-vm> | grep -A6 hostdev` montre le périphérique.
3. Dans l'invité, `cat /sys/bus/usb/devices/*/idVendor` liste `0fd9`, et
   `./script/install/erplibre_home_deck.sh --check`, lancé depuis le
   checkout ERPLibre de l'invité, rend 0 une fois une session graphique
   ouverte.
4. Les **boutons du deck s'affichent** depuis l'ERPLibre Home de l'invité.
5. Démarrez la VM deck débranché : elle démarre quand même.
6. Avec le rattachement auto : débranchez le deck sur l'hôte ; le journal
   de `erplibre-usb-detach@*` montre le détachement, et l'invité voit le
   deck partir. Rebranchez-le ; le journal de `erplibre-usb-reattach@*`
   montre le rattachement, et les boutons reviennent.
7. SPICE : ouvrez `virt-viewer` depuis le menu. Il ouvre l'affichage SPICE,
   pas le VNC ; **File › USB device selection** liste les périphériques du
   poste, et le deck y est coché.
8. Détachement : le deck revient à l'hôte, et la relance du service deck de
   l'hôte est proposée.

## Accès SSH depuis une autre machine (ProxyJump)

Avec le réseau NAT par défaut, la VM n'est joignable que **depuis l'hôte
KVM**. Pour l'atteindre depuis une autre machine **sans toucher au réseau**,
utilisez l'hôte comme rebond (il joint déjà la VM). Récupérez l'IP de la VM
avec `sudo virsh domifaddr <nom-vm>`, puis depuis l'autre machine :

<!-- [common] -->
```bash
# Rebond SSH vers la VM / jump through the KVM host
ssh -J user@<ip-hote> erplibre@<ip-vm>

# Tunnel d'un service, ex. Odoo 8069 / tunnel a service, then http://localhost:8069
ssh -L 8069:<ip-vm>:8069 user@<ip-hote>
```

<!-- [en] -->
To make it permanent, add this to `~/.ssh/config` on the other machine (then
just `ssh myvm`):

<!-- [fr] -->
Pour le rendre permanent, ajoutez ceci à `~/.ssh/config` sur l'autre machine
(ensuite `ssh myvm` suffit) :

<!-- [common] -->
```text
Host myvm
    HostName <ip-vm>            # ex. 192.168.122.50 (reseau NAT)
    User erplibre
    ProxyJump user@<ip-hote>    # IP LAN de l'hote KVM
```

<!-- [en] -->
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

<!-- [fr] -->
Ça marche en Wi-Fi et sans arrêter la VM — l'option la plus simple pour un
accès personnel. Préférez un pont (ci-dessous) si la VM doit être un serveur
à part entière exposé sur le LAN.

## Accélération 3D (GPU de l'hôte)

Une VM graphique sans accélération rend tout par le processeur — le bureau
comme l'émulateur Android qui tourne dedans. Le déploiement prend donc le GPU
de l'hôte **par défaut** (`--gpu auto`) : si l'hôte expose un nœud de rendu,
la VM reçoit un virtio-GPU avec `accel3d` et un affichage `egl-headless` qui
porte le contexte OpenGL **à côté** de la console VNC — il n'ouvre aucun port
et ne remplace rien. Pas de nœud de rendu, pas de 3D, et le déploiement dit
pourquoi au lieu de retomber en silence.

```bash
ls /dev/dri/renderD*             # le GPU utilisable par QEMU — vide : pas de 3D
sudo virsh dumpxml <nom-vm> | grep -A2 -E "accel3d|egl-headless"
```

Une VM déjà installée se règle depuis le menu TODO **pendant qu'elle est
éteinte** : libvirt ne lit ces réglages qu'au démarrage de QEMU. `QEMU/KVM ›
Liste des VM › [2] Changer l'état`, puis acceptez *Régler le matériel avant de
démarrer*, ou prenez `[3] Régler le matériel seulement`. En formulaire si
Textual est présent, en invites sinon, il règle :

- **vCPU, RAM, démarrage automatique** — le dimensionnement ordinaire.
- **Mode CPU** — `host-passthrough` (celui du parc) donne les instructions du
  processeur hôte telles quelles : c'est lui qui rend la virtualisation
  imbriquée possible *dans* la VM. `host-model` décrit un modèle équivalent,
  migrable vers une autre machine.
- **Écrans** — le `heads` du virtio-gpu, qui devient `max_outputs` sur la
  ligne QEMU. La `vram` n'est délibérément *pas* proposée : sur un virtio-gpu,
  libvirt l'écrit dans le XML et QEMU ne la reçoit jamais (à vérifier avec
  `virsh domxml-to-native` : seul `max_outputs` y apparaît). Seul qxl la
  consomme.
- **Réseau** — les réseaux libvirt et les ponts de l'hôte, ces derniers pour
  poser la VM sur le LAN (voir la section du pont plus bas). Le basculement
  garde l'adresse MAC et l'emplacement PCI : l'invité retrouve *sa* carte,
  donc son nom d'interface et son bail DHCP.

Deux choses à savoir :

- Un hôte qui est **lui-même une VM** n'a aucun nœud de rendu, sauf si un GPU
  lui a été transmis. Imbriqué sans passthrough, la 3D est hors d'atteinte :
  l'émulateur Android tourne alors sur SwiftShader, et aucune option n'y
  change rien.
- Quand la VM a la 3D, l'émulateur peut être essayé en `-gpu host` plutôt
  qu'en `-gpu swangle`, son défaut : `EL_EMULATOR_GPU=host ./todo.sh`. Ça
  reste un essai manuel — un émulateur dont le contexte GL échoue reste pendu
  au lieu de retomber, d'où `swangle` par défaut.

## QEMU dans QEMU (imbriqué) & exposer la VM via un pont

Si l'hôte KVM est **lui-même une VM** (QEMU dans QEMU), le déploiement ne
fonctionne que si la **virtualisation imbriquée** est activée sur l'hôte
physique et que la VM intermédiaire utilise le mode CPU `host-passthrough`.
Vérifiez depuis l'hôte KVM (la première commande doit être non vide) :

<!-- [common] -->
```bash
grep -E -o '(vmx|svm)' /proc/cpuinfo | sort -u   # extensions visibles / visible
# Sur l'hote PHYSIQUE / on the PHYSICAL host:
cat /sys/module/kvm_intel/parameters/nested      # Intel -> Y/1
cat /sys/module/kvm_amd/parameters/nested        # AMD   -> Y/1
```

<!-- [en] -->
To enable nesting on the physical host (Intel shown; use `kvm_amd` on AMD),
then recreate the middle VM with `host-passthrough`:

<!-- [fr] -->
Pour activer l'imbrication sur l'hôte physique (Intel montré ; `kvm_amd` sur
AMD), puis recréer la VM intermédiaire en `host-passthrough` :

<!-- [common] -->
```bash
echo "options kvm_intel nested=1" | sudo tee /etc/modprobe.d/kvm-nested.conf
sudo modprobe -r kvm_intel && sudo modprobe kvm_intel   # ou / or reboot
```

<!-- [en] -->
On **s390x and arm64** the parameter lives on the `kvm` module itself, not on
`kvm_intel` / `kvm_amd` — and `/sys/module/kvm/parameters/nested` does not even
exist on x86. Reading the wrong file returns a reassuring `0` that commands
nothing:

<!-- [fr] -->
Sur **s390x et arm64**, le paramètre vit sur le module `kvm` lui-même, et non
sur `kvm_intel` / `kvm_amd` — et `/sys/module/kvm/parameters/nested` n'existe
même pas sur x86. Lire le mauvais fichier renvoie un `0` rassurant qui ne
commande rien :

<!-- [common] -->
```bash
echo "options kvm nested=1" | sudo tee /etc/modprobe.d/kvm-nested.conf
sudo modprobe -r kvm && sudo modprobe kvm               # ou / or reboot
```

<!-- [en] -->
`nested` on a machine means « let MY guests run VMs ». To accelerate a VM
created on host H, the setting belongs to the hypervisor **above** H, not to H
itself. The one command that settles it, run on H:

<!-- [fr] -->
`nested` sur une machine signifie « j'autorise MES invités à faire tourner des
VM ». Pour accélérer une VM créée sur l'hôte H, le réglage appartient à
l'hyperviseur **au-dessus** de H, pas à H. La commande qui tranche, sur H :

<!-- [common] -->
```bash
ls -l /dev/kvm     # absent -> pas d'imbrication, tout sera émulé
```

<!-- [en] -->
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

<!-- [fr] -->
Mesuré sur un hôte s390x lui-même invité KVM sans imbrication : `/dev/kvm`
absent, `virsh dumpxml` affichant `<domain type='qemu'>`, et un démarrage de
7 min 30 au lieu de bien moins d'une minute. `systemd-detect-virt` dans la VM
ne prouve **pas** l'accélération — sur s390x, QEMU fabrique la réponse STSI et
annonce `kvm` même en TCG. Seul `<domain type=…>` sur l'hôte fait foi.

Si l'imbrication est indisponible, QEMU tourne quand même en émulation
logicielle (TCG) — ça marche mais c'est lent.

### Pont pour l'accès externe

Une VM en NAT est isolée ; une VM **pontée** obtient une IP directement sur le
LAN, joignable par n'importe quelle machine. Sur l'hôte KVM, créez un pont
`br0` sur la carte physique (**filaire uniquement** — le Wi-Fi ne se ponte
pas). netplan (Ubuntu serveur) — remplacez `enp3s0` par votre interface :

<!-- [common] -->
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

<!-- [en] -->
Apply safely (auto-reverts if you lose the connection) and verify — or use
NetworkManager (Ubuntu desktop):

<!-- [fr] -->
Appliquez avec filet de sécurité (annulation auto en cas de coupure) et
vérifiez — ou via NetworkManager (Ubuntu bureau) :

<!-- [common] -->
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

<!-- [en] -->
Then attach the VM to the bridge — **either at creation**:

<!-- [fr] -->
Rattachez ensuite la VM au pont — **soit à la création** :

<!-- [common] -->
```bash
sudo ./script/qemu/deploy_qemu.py --name <nom-vm> --version 24.04 \
    --ssh-key ~/.ssh/id_ed25519.pub --network bridge=br0,model=virtio -y --force
```

<!-- [en] -->
**or by editing a VM already created**: stop it, replace its `<interface>`
block (`type='network'` / `<source network='default'/>` → `type='bridge'` /
`<source bridge='br0'/>`), then start it again:

<!-- [fr] -->
**soit par édition d'une VM déjà créée** : arrêtez-la, remplacez son bloc
`<interface>` (`type='network'` / `<source network='default'/>` →
`type='bridge'` / `<source bridge='br0'/>`), puis redémarrez-la :

<!-- [common] -->
```bash
sudo virsh shutdown <nom-vm>
sudo virsh edit <nom-vm>        # mettre l'interface en bridge=br0
sudo virsh start <nom-vm>
sudo virsh domifaddr <nom-vm>   # nouvelle IP LAN / new LAN IP
```

<!-- [en] -->
The VM now gets a LAN IP from your router, reachable by other machines. From
the Internet you additionally need a port-forward on your router (or a VPN);
in a nested setup the outer host must also forward/expose the middle VM.

<!-- [fr] -->
La VM obtient maintenant une IP LAN de votre routeur, joignable par les autres
machines. Depuis Internet, il faut en plus une redirection de port sur votre
routeur (ou un VPN) ; en configuration imbriquée, l'hôte externe doit aussi
rediriger/exposer la VM intermédiaire.
