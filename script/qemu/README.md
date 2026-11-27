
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

At first boot, cloud-init masks `mcelog.service`. mcelog is the daemon that
collects the processor's machine-check exceptions — hardware errors reported
by the CPU, the memory and the caches — from the kernel and logs them. In a
VM, the virtual CPU exposes no machine-check reporting it can use: mcelog
refuses to start, for a reason that depends on the host's processor (on AMD,
it asks for the `edac_mce_amd` module instead), so the unit fails and only
pollutes `systemctl --failed` and the "Failed Units" line of every login. On
Fedora, AlmaLinux and Rocky the mask is set unconditionally, because the
cloud image lacks mcelog and the desktop groups bring it later (`dnf` may
then print "Failed to preset unit … is masked", which is expected); elsewhere
only where the unit exists. `sudo systemctl unmask mcelog.service` undoes it.

## Graphical VMs

A graphical VM is chosen in the TODO deploy form or its questions; the
install command then lays the desktop down, and `deploy_qemu.py` receives
`--desktop=<flavour>` for the display and the login guide. The bare
`--desktop` means `gnome`. The seven flavours are `gnome`, `cinnamon`,
`plasma` (KDE Plasma 6), `xfce`, `cosmic`, `hyprland` and `i3`. Availability is
closed per distro and version; Proxmox VE receives none. NixOS 26.05 receives
all seven through a declarative module written to
`/etc/nixos/erplibre-desktop.nix` and applied by `nixos-rebuild switch`
(which also forces `system.autoUpgrade.allowReboot = false`). The exact
per-version matrix is `_QEMU_DESKTOP_RELEASES` in
`script/todo/qemu_install.py`.

| Flavour | Ubuntu | Debian | Fedora | EL | openSUSE | Arch | NixOS |
|---|:-:|:-:|:-:|:-:|:-:|:-:|:-:|
| GNOME | ✔ | ✔ | ✔ | ✔ | ✔ | ✔ | 26.05 |
| Cinnamon | ✔ | ✔ | ✔ | 9 | 16.0 | ✔ | 26.05 |
| Plasma 6 | 26.04 | 13 | ✔ | 10 | ✔ | ✔ | 26.05 |
| Xfce | ✔¹ | ✔ | ✔ | 9 | ✔ | ✔ | 26.05 |
| COSMIC | — | — | ✔ | — | tw | ✔ | 26.05 |
| Hyprland | 26.04 | — | — | — | tw | ✔ | 26.05 |
| i3 | ✔¹ | ✔ | ✔ | 9 | ✔ | ✔ | 26.05 |

¹ Not 25.10. tw = Tumbleweed only. EL = AlmaLinux/Rocky.

Remote access per flavour (`--desktop-remote` names the server):

| Flavour | Server | Protocol | Port |
|---|---|---|---|
| GNOME | GNOME Remote Desktop | RDP | 3389 |
| Cinnamon, Xfce, i3 | xrdp | RDP | 3389 |
| Cinnamon, Xfce, i3 on Arch | TigerVNC | VNC | 5901 |
| Plasma (Fedora, EL 10, Arch, openSUSE tw, NixOS) | KRdp | RDP | 3389 |
| Plasma (Ubuntu 26.04, Debian 13) | xrdp on X11 | RDP | 3389 |
| Plasma (openSUSE Leap 16.0) | — | console only | — |
| Hyprland | wayvnc | VNC | 5900 |
| COSMIC | — | console only | — |

KRdp, wayvnc and TigerVNC authenticate through PAM with the VM account; no
separate VNC password exists. KRdp and wayvnc open the session at boot and
lock it immediately; the client unlocks it with the VM account password.
TigerVNC runs as the `vncserver@:1` service and opens its own X session. The
SSH tunnel local port is the remote port plus one: 3390 → 3389, 5902 → 5901,
5901 → 5900. KRdp before 6.8 — 6.6 on NixOS 26.05, 6.7 on EL 10 — refuses NLA
with PAM authentication: set the RDP client to TLS security. On EL 10, its
portal mode also loses about one connection in two (no image), so it runs as
`krdpserver --plasma`, which captures through KWin and has no clipboard.
Plasma VMs with KRdp never turn the screen off: a locked screen that Plasma
powers off leaves KRdp without an image. xrdp renders in software
(`DRMDevice ""` in `/etc/X11/xrdp/xorg.conf`): on the VM's virgl GPU,
xorgxrdp 0.9 reads back wrong pixels. On openSUSE, the SELinux boolean
`unconfined_service_transition_to_unconfined_user` lets xrdp open the user
session. A polkit rule lets the VM account create the colour profile and
control the network from an xrdp session, where a password prompt would
otherwise cover the desktop. GNOME's welcome dialog (the gnome-tour offer)
and Plasma's Welcome Center are marked as already seen before the first
session: an xrdp session outlives the disconnection, so a dialog nobody
closes comes back at every reconnection, and Plasma's session restore
reopens its Welcome Center at every login; its "what's new" page after a
Plasma upgrade is turned off too (`ShowUpdatePage=false`). On Ubuntu, Xfce
gets `xubuntu-wallpapers`, which ships the backdrop its xfdesktop names by
default. LightDM's GTK greeter, whose Ubuntu default background comes with
the 65 MB `ubuntu-wallpapers`, is pointed at an installed wallpaper when the
named file is missing or none is named, and at a solid colour when the
flavour installs none (i3). LightDM starts its X server with `-s 0 -dpms`
(`/etc/lightdm/lightdm.conf.d/90-erplibre-no-blank.conf`), added to the
distribution's `xserver-command`: otherwise Xorg turns the login screen black
after 600 s without input. On Ubuntu 24.04 and 25.10 and Debian 12 and 13,
Xorg draws without glamor on the VM's virtio-gpu
(`/etc/X11/xorg.conf.d/20-erplibre-virtio-no-glamor.conf`):
with glamor on the virgl GPU, the QEMU console stays black or shows a stale
image without the login box, until the VM is powered off. On Ubuntu, Plasma
gets `sddm-theme-breeze`: without it, apt satisfies SDDM's theme
recommendation with Budgie's, whose light theme then becomes the Plasma login
screen. Cinnamon is not offered on Tumbleweed, whose
packages hang it at start. The NixOS module also
turns NetworkManager off, which GNOME, Cinnamon and COSMIC would enable over
the image's network configuration.

The application store question (distribution packages only, Flatpak tooling
without a remote, or snap) is asked only when the fleet holds a graphical
Ubuntu VM, and applies to Ubuntu and Debian alone. With Flatpak, Plasma gets
Discover and its Flatpak backend, GNOME and Cinnamon the GNOME Software
plugin, the other flavours the `flatpak` command only. Elsewhere each family
keeps its own defaults: Fedora adds its `fedora` Flatpak remote, Arch imports
Flathub the first time `flatpak` runs, and the Plasma and COSMIC packages of
Fedora, Arch and Tumbleweed already bring Flatpak and their store.

## Via the TODO menu

The script is integrated into the interactive assistant. Run `make todo` (or
`./script/todo/todo.py`), then go to **Execute → Deploy → QEMU/KVM - Deploy an
Ubuntu VM (libvirt)**. From there you can deploy a VM, preview a dry-run,
download an image, list VMs and show a VM IP address — the menu asks for the
parameters and builds the command for you.

The desktop step ends by looking for the flavour's own binary (`gnome-shell`,
`cinnamon`, `plasmashell`, `xfce4-session`, `cosmic-session`, `Hyprland`,
`i3`): a package group can report success without bringing it, and the step
then fails on one line naming the missing binary, before the display manager
and the remote access. On AlmaLinux, Rocky Linux, CentOS Stream and RHEL, the
step enables EPEL and CRB before installing anything, since EPEL carries xrdp
and the EL desktops other than GNOME; an xrdp that still does not install only
costs the remote access, the desktop stays.

When a VM is graphical, the menu also offers a **check list of development
tools**: PyCharm Community (installed from the official
JetBrains archive into `/opt/pycharm`, its launcher opening the ERPLibre
checkout — the Community line, because the unified 2025.3 build stops on a
licence screen and never opens a project), Android
Studio (`/opt/android-studio`, command `studio` or `android-studio`; x86_64
only — Google publishes no Linux aarch64 build) and, for GNOME only, a set of
suggested extensions.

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
relaunch. No other flavour needs it: KRdp (Plasma), wayvnc (Hyprland) and
xrdp authenticate through PAM against the account's crypt hash. Plasma (KRdp)
and Hyprland open the session at boot and lock it immediately so the server is
reachable from the first connection. A server VM, and any desktop that is not
GNOME, never receives the clear password. With **Keep the password in the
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

## Main options

- `--distro` — `ubuntu` (default), `debian`, `fedora`, `almalinux`,
  `rocky`, `opensuse`, `arch`, `nixos` or `proxmox`. NixOS is the one
  image no distribution publishes: it is rebuilt by a third party, so the
  release is pinned and its sha256 verified at every download, and the
  origin is printed before anything is created. That image carries 25.11:
  at first boot the VM switches its root channel to the chosen version
  (26.05) and rebuilds. Its daily automatic upgrade is kept, but it
  rebuilds `/etc/nixos` — ERPLibre included — from the official channel,
  without rebooting, instead of the third party's flake; the setting lives
  in `/etc/nixos/erplibre-vm.nix`, rewritten at each deployment.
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
- `--no-preflight` — skip the firmware preflight. By default, before any
  download or disk write, a throwaway domain with no disk and no network is
  started with the VM's boot settings, then removed: a UEFI firmware that
  libvirt or AppArmor refuses stops the deployment there, with the firmware
  descriptor order. Skipped for `--bios`, s390x and `--dry-run`. A probe
  domain left by a killed deployment (`erplibre-fwprobe-…`) is offered for
  removal by the TODO QEMU cleanup.
- `--force` — overwrite the existing working qcow2 disk. Refused while a
  libvirt domain of that name exists, as long as virsh can read it (cached
  sudo ticket or `libvirt` group membership). A failed deployment removes the disk,
  the seed and, when it boots in UEFI, the NVRAM it created itself, never a
  file that existed before the run.
- `--desktop[=FLAVOUR]` — graphical VM: configures a virtio-GPU display served
  by VNC on `127.0.0.1`; on Debian, downloads the `generic` image. `FLAVOUR`
  (default `gnome`) titles the Desktop block of the login guide. The TODO menu
  always passes `--desktop=<flavour>`; packages are installed by the TODO
  install command, not here.
- `--desktop-remote {grd,x11,krdp,wayvnc,console}` — remote access server for
  this desktop, reflected in the login guide. Resolved by the TODO menu from
  the flavour, distro and version.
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
- `--no-git-identity` — do not copy the host's `user.name`, `user.email`
  and `core.editor` into the VM's `~/.gitconfig`.
- `--no-ip-reservation`, `--no-keep-lease` — turn off one of the two
  mechanisms that keep the VM's address across reboots (both on by
  default); `--ip-reservation-only --name VM` adds the reservation to an
  existing VM. See [A stable IP across reboots](#a-stable-ip-across-reboots).

Run `./script/qemu/deploy_qemu.py --help` for the full list.

## Login guide (`/etc/motd` or `profile.d`)

Every VM greets you, at each interactive SSH login, with the commands of
**its own** distribution — `apt`, `dnf`, `zypper` or `pacman` — plus the
ERPLibre ones (edit the server, restart it, update modules, update Odoo,
inspect the instance, open the TODO menu). It is written by cloud-init, so
it is there from the first boot: before ERPLibre is installed, and still
there if that installation fails, which is exactly when you log in by hand.

`--dry-run` prints the generated guide along with the rest of the user-data.
The guide is not shown to `ssh host 'command'`, so it never pollutes an
installation log.

When a desktop is installed, a **Desktop** block appears in the guide, titled
with the flavour name. It shows the display-manager state, the tunnel command
for the remote access server and, for KRdp (Plasma) and wayvnc (Hyprland), a
note that the session is locked at boot.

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
it first, then redeploy with `--force` to overwrite its kept disk: while the
domain is still defined, the deployment is refused, even with `--force`.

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

## A stable IP across reboots

A VM can come back from a reboot with another address: `systemd-networkd`
(Ubuntu, Debian, Arch) sends a DHCPRELEASE when it stops, libvirt's dnsmasq
forgets the lease, and the next boot is offered whatever address is free.
The `.ssh/config` entry and `known_hosts` then point at the wrong place. Two
independent mechanisms close that door, **both on by default**:

| | Where it lives | What it does | Limit |
|---|---|---|---|
| **DHCP reservation** (`--ip-reservation`) | host: the libvirt network | once the VM answers on its first lease, `virsh net-update … add ip-dhcp-host` reserves MAC → IP; dnsmasq gives that address to that MAC only, whatever client id the guest sends | exists on this host only; a VM outside a libvirt network (host bridge) gets none |
| **Kept lease** (`--keep-lease`) | guest: cloud-init | `/usr/local/sbin/erplibre-keep-lease` adds `SendRelease=no` to the `.network` file networkd really applies, then reloads it; the lease outlives the shutdown and the server offers the same address | holds only while nobody takes the address during the shutdown; NetworkManager guests (Fedora, EL, openSUSE) already keep their lease and get nothing |

The reservation is the strong guarantee; the kept lease is what still works
when the VM is copied to another host or its reservation is gone. Re-running
a deployment or `--ip-reservation-only` is harmless: an exact reservation is
left as is, a stale one of the same VM — or of a VM that no longer exists —
is replaced, and one held by another existing VM is never touched.

With `--no-wait-ip` (what the TODO menu uses) the deployment returns at once
and a detached process waits up to 30 minutes for the first lease, then
reserves it; it stops at once, reserving nothing, if the VM is deleted
meanwhile. That process has no terminal: run as a non-root user whose sudo
asks for a password, the deployment does not start it and prints the
`--ip-reservation-only` command to run once the VM is up.
The reservation is removed by every deletion path of the
project — **Delete VM(s)**, ghost cleanup, delete or recreate from the
installation monitor, SMS reset, and the `long_test/` teardowns — *before*
`undefine`, the last moment the VM's MAC is known. A VM removed by hand with
`virsh undefine` leaves its reservation behind. **TODO › Execute › Deploy ›
QEMU/KVM › Troubleshoot › Remove orphan DHCP reservations** lists, on every
libvirt network, the reservations whose MAC and name belong to no defined
VM, then removes the selected ones — or all — after confirmation, live and
in the network definition (the definition only for a stopped network).
Nothing is removed automatically. By hand, one reservation:

```bash
virsh -c qemu:///system net-update default delete ip-dhcp-host \
  "<host mac='52:54:00:xx:xx:xx'/>" --live --config
```

The TODO deploy form asks once for the whole fleet: both (default),
reservation only, kept lease only, or neither.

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
