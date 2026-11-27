<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->

<!-- [en] -->
# long_test — tests that create real machines

These are not unit tests. They create virtual machines, install systems on
them, and take hours. They live here and **not** in `test/`, which the unit
runner sweeps: `./script/test/run_unit_test.sh` must stay runnable in seconds
on any machine, including one without virtualisation.

Run them from the menu — `TODO › Execute › Test › Long tests` — or directly.

## deep_proxmox.py — how deep does Proxmox-in-Proxmox go?

The practicable nesting depth cannot be deduced, only measured — and one
measurement is not a measurement.

A manual look at one fourth-level VM found a guest **36 times slower than real
time** (583 seconds of wall clock for 16 seconds of guest time, each ACPI line
taking a second) and then a frozen kernel: identical RIP across three samples
two minutes apart, and **not one byte written** to disk.

Running this script **refuted the conclusion drawn from it**. Its own
fourth-level VM — 2 vCPU where the manual one had 12 — booted, installed, and
wrote gigabytes. What looked like a nesting ceiling was a *parallelism*
ceiling under nesting. That is exactly what the algorithm caps, and this is
how it stopped being a guess.

Which is the point of the script: a number obtained once, on one machine, in
one chain, is an anecdote.

```
./long_test/deep_proxmox.py                        # three levels, ~30 minutes
./long_test/deep_proxmox.py --dry-run              # the plan, nothing created
./long_test/deep_proxmox.py --depth 5              # ask for more, knowingly
./long_test/deep_proxmox.py --detruire             # undo it
```

### How deep is worth asking for

The depth is the only setting, and **three** is the default because three
works. Measured on a 28-core machine, one full descent per row:

| level | boot (ssh) | install | total |
|------:|-----------:|--------:|------:|
| 1 | 0 s | 200 s | 280 s |
| 2 | 37 s | 344 s | 495 s |
| 3 | 93 s | 777 s | 1 064 s |
| 4 | **15 608 s** | **26 306 s** | did not finish |

Three levels cost half an hour. The **fourth** cost 4 h 20 of boot and 7 h 18
of install on the same machine — everything there is 15 to 30 times slower, not
just one step. And it lands exactly where the hardware vendors stop: level 4 is
the *third* nested hypervisor, and AMD documents two.

A wider guest makes it worse, sharply: at level 4, one extra vCPU multiplied
the boot by 9.4 (1 664 s at two vCPU, 15 608 s at three), and at eight vCPU the
guest read 32 MiB in 106 minutes with a static instruction pointer. At levels 2
and 3 that same vCPU costs nothing.

So: three by default, five if you want to know, ten only to watch the wall.

The descent is **uniform**. Every level, the first included, goes through the
same six steps: create, wait for ssh, install Proxmox, reboot and check the
kernel, bring pmxcfs back up, check the storage. Only creation differs —
libvirt locally, `qm` afterwards.

It sends **our** `install_proxmox.sh` over scp instead of letting the VM clone
the repository: it is our code we want to exercise, and the remote is often
behind the checkout — a fix absent from the remote made the same defect "come
back" on three VMs in a row.

### The resource algorithm — sized from the bottom up

The first version handed down whatever the parent could spare, and a real
descent showed what that costs. Level 4 ended up with 44 GB of memory and
2 vCPU **on a host that had 2** — a hundred percent overcommit, at every
level, with the hypervisor itself to serve on top. Its install ran past two
and a half hours against thirteen minutes for level 3, and extrapolating that
ratio gave five years for the tenth.

So the direction is reversed for **memory and disk**. The deepest level gets
what a test Proxmox actually asks for — 4 GB of memory, 25 GB of disk — and
every parent above it adds its own overhead and nothing else: 2 GiB and 10 GB.
A ten-level descent therefore asks its first level for 22 GB and 115 GB, where
handing resources down wanted 50 GB of memory for the same depth. The
processor follows a different rule; see below.

Three budgets can bound the depth, and `script/proxmox/nesting.py` names the
one that ran out:

* **memory** — every level must run its own daemons (`pve-cluster`,
  `pvestatd`, `pvedaemon`, `pveproxy`) *and* hold its child;
* **disk** — the child's disk lives *inside* the parent's, which must also
  hold its own system;
* **processor** — it does *not* grow with depth. Every nested level keeps a
  fixed, narrow width; only the first level counts against the physical cores.
  Either the machine can carry that first level or it can carry nothing.

That third rule is measured, and it cost two descents to get right. A nested
guest at the **fourth** level freezes in early boot as soon as it is wide:
twelve vCPU the first time, eight the second — same instruction pointer at
three readings five minutes apart, 32 MiB read and not one byte more for 106
minutes. Two vCPU boots.

The first freeze was blamed on **overcommit**: that VM had twelve vCPU on a
host with two. The second measurement refuted it — eight vCPU on a parent with
**nine**, load 1.47, no overcommit at all, and the same freeze. It is the
nested guest's vCPU count, not its ratio to its host's.

At the third level, 9 vCPU boots in 117 s. The threshold sits between the
third and fourth level, so no nested level is ever made wide. An earlier
version of this algorithm gave each parent one vCPU more than its child, which
made level 4 eight wide — exactly the frozen case. The rule made wide what
must stay narrow.

Hence three fixed widths: `VCPU_METAL` for level 1 (on bare metal, no freeze
risk — eleven vCPU booted there in 42 s), `VCPU_IMBRIQUE` for the deepest, and
`VCPU_INTERMEDIAIRE` in between, wide enough to host its child without being
as narrow as it. That middle number is a **hypothesis**: two is proven to boot
at the fourth level and eight is proven to freeze, with nothing measured in
between. The descent decides.

Memory is not the lever. On that same manual VM, dropping it from 9 GB to 2 GB
moved nothing — it stopped after reading the same 32 MiB, which is simply the
size of the boot files.

The plan is printed **before** anything is created, and the script never
promises a depth it knows will not fit — better to announce six levels and
reach six than to promise ten and die at the seventh without knowing why.

## deep_qemu.py — how deep does QEMU-in-QEMU go?

The same descent, a different stack — and the pair is the point. The fourth
level's slowdown comes from the **processor**: what a VM exit costs under
nested paging. The per-level *cost*, though, comes from what you install. A
Proxmox node lays down a kernel, corosync, ceph and a web UI; a libvirt host
lays down `libvirtd` and `qemu-kvm`. Measured together, the two separate what
is due to the hardware from what is due to the stack — two things the Proxmox
measurement alone confounds.

### What this test must prove before it measures anything

`deploy_qemu.py` never passes `--cpu host-passthrough`, and when `/dev/kvm` is
missing it does **not** fail: it sets `--virt-type qemu`, warns on one line,
and creates a fully **emulated** VM. Seven and a half minutes to boot, and no
exit code says so.

Unguarded, this script would measure stacked TCG while believing it measured
nesting — and return a more flattering number that means nothing. So every
level must prove, not assume:

* `/dev/kvm` is readable;
* `/sys/module/kvm_amd|kvm_intel/parameters/nested` reads `Y`;
* the child's domain is `<domain type='kvm'>`, checked right after creation.

**What was not read counts as NO.** An absent `/sys/module` file means an
unloaded module, not a permissions problem. A level that fails these stops the
descent instead of prolonging it into the void.

## qemu_cache.py — does the download cache really serve the second VM?

Two sibling VMs, the same distribution, the same packages. The first fills the
cache, the second must be served by it.

**Zero upstream bytes is the headline, not the criterion.** Arch is a rolling
release: between the two deployments a mirror can publish a newer version,
which the second VM legitimately fetches — the cache never serves an index
while upstream answers, so the VM sees it. A criterion built on volume alone
would call the cache broken while it works.

The criterion is therefore: **no URL requested by BOTH VMs is fetched upstream
a second time.** What the second VM discovers on its own is counted, shown,
and does not fail.

`--hors-ligne` adds the counter-proof, which is what makes the test worth its
hours: it cuts the upstream of the cache SERVICE alone — by its system
account, not by a blanket rule that would take down the ssh session running
the test — and deploys a third VM, which must build from the stored index.

```
./long_test/qemu_cache.py                 # two VMs
./long_test/qemu_cache.py --dry-run       # the plan, nothing created
./long_test/qemu_cache.py --hors-ligne    # + the third VM, upstream cut
./long_test/qemu_cache.py --detruire      # undo it
```

It needs the cache installed and running — `TODO › Deployment › QEMU cache` —
and it refuses to create anything before saying which prerequisite is missing.
Among those prerequisites: the rules must target the subnet libvirt actually
serves, which is not always 192.168.122.0/24.

What governs the duration is the FIRST VM's download, everything else being
boot and install: minutes on a machine with nested KVM and a nearby mirror,
much longer on a slow link. The second VM does not download at all — that is
what is being measured.

One limit the counter-proof exposes: with upstream cut, the repository
database SIGNATURES are missing from the cache, the mirror answering 404 for
them, so the cache returns its named 504. pacman treats them as optional and
carries on. A distribution that required them would stop there.
## install_nixos.py — ERPLibre s'installe-t-il sur NixOS ?

Not a depth: one machine, one binary question. The other two measure how far
nesting goes; this one asks whether the path the menu takes reaches the end on
a **declarative** system, where nothing is installed one command at a time.

It sends the menu's own remote command, `_qemu_erplibre_remote_cmd`, taken as
it is. A test that installed by its own means would prove *its* path, not the
product's — and that is exactly where the failures hid: a bootstrap with no
nix branch, a Makefile assuming `/bin/bash`, compile paths read from a session
older than the module it had just applied.

The block goes in **one** ssh session, as the deployment does. That is the
condition that exposes the first-pass failure: the session opens before
`make install_os` applies the module, so before `pam_env` sets `CPATH`, and
the packages with no upstream wheel stopped there. Replaying the install in a
fresh session succeeds and proves the wrong thing.

The verdict is the **state of the machine**, not a return code:
`nixos-rebuild switch` returns 4 on a system that is nonetheless activated,
and every tool block of the menu returns 0 by construction. So it checks what
`envfs` makes (`/bin/bash`, `/usr/bin/env`, `/usr/bin/python3.x`), the venv,
the four modules that have no wheel and must compile — psycopg2, python-ldap,
pycups, mysqlclient — the absence of the HTML manuals, and Odoo answering.

```
./long_test/install_nixos.py                 # create the VM, install, judge
./long_test/install_nixos.py --dry-run       # the plan and the commands
./long_test/install_nixos.py --hote nixos-1  # on a machine you already have
./long_test/install_nixos.py --detruire      # undo it
```

`--hote` expects a machine that **already runs NixOS**: the script installs
ERPLibre there, it does not install the system.

It clones from the **published** repository, on the branch asked for
(`develop` by default). That is deliberate — the test measures what a user
receives, not what a local checkout holds. Say it before running: a fix still
on an unmerged branch is *not* in the VM, and the test will fail on whatever
that fix repairs.

## install_erplibre_home.py — does ERPLibre Home run on every distribution?

One VM per distribution version, one at a time: Ubuntu 24.04, 25.10 and
26.04, Debian 13, Fedora 44 and 45, AlmaLinux 10, Rocky Linux 10, openSUSE
Leap 16.0, and the two rolling ones, Arch Linux and openSUSE Tumbleweed. The
systems GNOME 45 to 51 does not reach — Debian 12, the EL9 rebuilds —,
NixOS, whose packages are declared and which `install_erplibre_home.sh`
therefore refuses, and Proxmox VE, a hypervisor host, are listed
`UNSUPPORTED` and get no VM.

Each VM gets the GNOME desktop through the menu's own remote command, then
the code of **this checkout**, sent as a `git bundle` of `HEAD`: the VM never
reaches GitHub for it. A modified tracked file makes the run refuse to
start, since it would not be in the VM. Then `install_erplibre.sh` lays down
`.venv.erplibre`, whose `repo` the installer uses, unattended with
`EL_INSTALL_MISE=1`: with neither a terminal nor a C compiler on the image,
mise brings a precompiled Python (a failure stops the VM at
`erplibre-venv`), `install_erplibre_home.sh` installs the ERPLibre Home
base, GDM logs the user in automatically, and the VM reboots.

The verdict is what GNOME Shell answers, not a return code: `GetExtensionInfo`
must report state `1` and an empty `error`. Being listed in
`enabled-extensions` is not enough — an extension that throws in `enable()`
stays listed, in ERROR. The extension's own `ListPaths` and `ListDevices`
must answer too. ACTIVE does not prove the top bar either: the extension
catches an indicator constructor's exception and keeps running, so the
`extension-indicators` check reads the user journal: it requires the
`[ERPLibreHome] enabled` line that ends `enable()`, so an unread journal
fails too, and it fails on any `[ERPLibreHome] mount <id> failed` line.
Every read of the user journal (this check, `reinstall-indicators`,
`service-condition`, the failure diagnostic) falls back to
`sudo -n journalctl _UID=$(id -u)` when `journalctl --user` prints nothing:
with volatile journald storage (EL 10 cloud images) the user's entries live
in the system journal only, which a user outside `systemd-journal` or
`wheel` cannot read through `--user`. Two empty reads still fail.

That is the first of five stages, run in order on the same VM:

1. **base**: the checks above, then neither the udev rule nor
   `.venv.streamdeck` exists, and a second base install changes nothing;
2. **stream-deck**: `--stream-deck --deck-program=tiler --autostart`
   writes the udev rule, the venv imports what the deck programs import,
   the deck service unit runs this checkout's entry point and is enabled,
   `systemctl --user start` skips it since a VM has no deck (inactive,
   `Result=exec-condition`, or `success` on some systemd versions,
   `ExecMainStartTimestampMonotonic=0`, and the entry point's "no Stream
   Deck plugged in" line in the unit's journal written since that start,
   so an earlier skip at login does not count; the read is retried a few
   times while journald catches up), the extension stays ACTIVE, and a
   second run
   changes nothing, unit and settings included;
3. **partial-uninstall**: `--uninstall --stream-deck` removes the rule,
   the venv, the unit, its `graphical-session.target.wants` link and its
   settings, `systemctl --user is-enabled` says `not-found`, and the
   extension stays linked, enabled and ACTIVE;
4. **uninstall**: `--uninstall` leaves neither link, nor UUID in
   `enabled-extensions`, nor rule, nor venv, nor unit, nor settings. Stage
   3 already removed the deck service, so this stage only checks that a
   full uninstall leaves it gone; no stage runs `--uninstall` on a
   system that still has the unit;
5. **reinstall**: the base again, then a reboot: the extension comes back
   ACTIVE with every indicator mounted, without the rule or the venv.

A stage command that fails, or the first failed check, names the verdict
(`FAILED(install-stream-deck)`, `FAILED(reinstall-no-udev)`…): every name is
unique, so it tells which stage stopped.

```
./long_test/install_erplibre_home.py                 # the whole matrix
./long_test/install_erplibre_home.py --only ubuntu:24.04,fedora:44
./long_test/install_erplibre_home.py --extras        # --with-extras on 24.04
./long_test/install_erplibre_home.py --dry-run       # the plan, nothing created
./long_test/install_erplibre_home.py --garder        # keep the VMs
./long_test/install_erplibre_home.py --detruire      # undo the last run
```

A real run needs `sudo` for its whole duration: each VM is created by
`sudo deploy_qemu.py`, and destroyed through `sudo -n virsh`. Either allow
`virsh` and `deploy_qemu.py` without a password, or keep a sudo session
alive for the run. Only one VM lives at a time: when a VM survives its
destroy, even after `sudo -v`, the run stops, marks the remaining systems
`FAILED(previous-vm-still-up)` and exits 1; `--detruire` undoes it.
`--garder` keeps every VM running, 4 GiB each: pair it with `--only`.

The report lists one line per system, with the GNOME version expected and
the one measured: the matrix in the script is corrected from those lines. On
Arch and Tumbleweed, `UNSUPPORTED` means GNOME moved past 51, and it is the
expected signal to update `metadata.json`. Each system's log — installer
output, user journal, `gnome-extensions info` — is a `.log` in the run's
sub-directory. It proves every check: a `── contrôle <name> : réussi` or
`ÉCHEC` line per command and check, followed by each command it ran, and on
a failure by that command's raw reply.

## usb_passthrough.py — does a deck reach a VM, and come back, without a deck?

No Stream Deck is needed. A configfs gadget bound to the UDC of
`dummy_hcd` stands in for one: `0fd9:0080`, "Stream Deck MK.2", an
invented serial, a 64-byte HID function. The host kernel enumerates it as a
plugged deck, `usbhid` takes it, and emptying the gadget's `UDC` file is
the udev event of a pulled cable, with a new device number at each replug.

Six stages, each with its verdict, run what the repository runs —
`usb_qemu.py`, `qemu_usb.py`, `deploy_qemu.py`, `erplibre_home_status.py` —
and not a copy of their logic:

1. **emulated-deck**: modules loaded, gadget bound, `host_usb_devices()`
   and `usb_qemu.py list` put it first;
2. **libvirt-mechanics**: on a throwaway domain with no OS and no disk,
   `attach --live`, `--config` and both, each one twice, then `detach`;
   QEMU's `info usb` must agree with the live XML, and the host's
   `usbhid` takes the deck back;
3. **spice**: `spice_usbredir_xml` on a shut-off VNC domain, defined, then
   started: SPICE first, two `spicevmc` slots, the vendor filter, and a
   second plan that changes nothing;
4. **auto-reattach**: `install-autoreattach`, `mapping add`, an unplug —
   the dead-address `<hostdev>` leaves through the unplug unit, read in its
   journal — a replug, reattached at the new number, then
   `remove-autoreattach` leaves nothing, `/usr/local/libexec` as it was;
5. **guest**: a real Debian 13 (the `generic` image: the cloud kernel has
   no USB) deployed with `--usb-hostdev 0fd9:0080`; the deck is in its
   sysfs, the host's own `plugged_decks()` copied into it sees it, and it
   leaves then returns with an unplug and a replug;
6. **host-status**: `erplibre_home_status` says the deck is passed to that
   VM.

A failed stage stops those that depend on it (`spice` depends on nothing;
`host-status` on `guest`), and the verdict names the first check that fell:
`FAILED(unplug-detached)`. Cleanup runs anyway, and is a verdict too.

```
./long_test/usb_passthrough.py                 # the six stages
./long_test/usb_passthrough.py --sans-invite   # stages 1 to 4, seconds
./long_test/usb_passthrough.py --dry-run       # the plan and the commands
./long_test/usb_passthrough.py --garder        # keep domains, gadget, rule
./long_test/usb_passthrough.py --detruire      # undo the last run
```

It needs passwordless `sudo`, `/dev/kvm`, an x86_64 host and the
`dummy_hcd`, `libcomposite` and `usb_f_hid` modules. The report names,
before creating them, the gadget, the modules it loaded (those already
loaded are not its own), the auto-reattach it installed and each domain
with its UUID: `--detruire` undoes exactly that. The run refuses to start
when the host already carries what it would remove or what would skew the
verdict: an installed auto-reattach, a non-empty mapping, a real deck, the
`dummy_hcd` UDC held by another gadget, a running deck service.

## Starting from a host you already have

The three scripts take `--hote`. Creating a head VM to host a hypervisor you
already own costs five minutes *and* one level of nesting — that is, slowness,
which is the very thing being measured.

```
./long_test/deep_proxmox.py --hote root@10.0.0.5      # an existing Proxmox
./long_test/deep_qemu.py --hote erplibre@10.0.0.7     # an existing libvirt host
```

Three things follow, and they are not decorative:

* the plan is sized on the **root**, read over ssh — sizing it on the local
  machine while the levels live elsewhere would announce levels that do not
  fit;
* the delays count **absolute** depth: a level-1 child placed in a root that
  is already at the third level is really at the fourth;
* the root is **never** a level reached, and **never** destroyed. A borrowed
  host has no local libvirt UUID, so `--detruire` refuses to fall back on its
  name — `virsh undefine --remove-all-storage` erases a disk for good.

The menu offers the host already chosen without searching for it, and undoes
each stack separately: they share the report directory, but each knows only
its own reports.

## qemu_desktops.py — does every desktop install, reboot and open remotely?

One VM per (flavour, distribution, version) of `_QEMU_DESKTOP_RELEASES`: the
**whole table** by default, about seventy VMs, about four hours at four in
parallel. Each VM is deployed, receives its desktop, **reboots**, and is then
judged from the host. The menu offers it under `Desktop matrix`, as a plan
or for real, and asks which flavours and distributions to keep (blank: the
whole table); it also runs directly.

```
./long_test/qemu_desktops.py                          # the whole matrix
./long_test/qemu_desktops.py --dry-run                # the plan, nothing created
./long_test/qemu_desktops.py --saveurs plasma --distros fedora,rocky
./long_test/qemu_desktops.py --saveurs i3 --versions 16.0   # one combination
./long_test/qemu_desktops.py --parallele 2 --garder   # keep the VMs
./long_test/qemu_desktops.py --bilan DIR              # re-read a results dir
./long_test/qemu_desktops.py --detruire               # undo
```

It sends **what the menu sends**: the deployment command from
`_qemu_build_deploy_parts`, the remote command from
`_qemu_erplibre_remote_cmd` (the menu's desktop-only path), GNOME's clear
password through `vm_login_push_cmd`. The only addition is
`--no-git-identity`: a test VM has no use for the host's git identity. The
timezone and locale are those a VM of the menu's form receives: the host's
timezone through `_qemu_host_timezone`, and `deploy_qemu.py`'s default
locale, which the form does not set. Both are written in the command, so the
plan replayed from another host creates the same VMs.

### What is checked, per VM

| step | passes when |
|---|---|
| deployment | `deploy_qemu.py` returns 0 and the VM gets an address |
| first boot | `cloud-final.service` is `active` |
| desktop install | return code 0 and no `⚠` (NixOS's `nixos-rebuild` rc 4 excused, see below) |
| reboot | ssh comes back, at the **same** address: a changed address fails the VM |
| display manager | `display-manager.service` active |
| failed units | none, except `EXCUSES_UNITES` (`mcelog`): any other failed unit fails the VM, desktop-related or not |
| seat0 | KRdp: automatic login, session locked (`LockedHint=yes`); wayvnc: automatic login and `hyprlock` running |
| ports | the remote port listens, and the login guide announces it — `/etc/erplibre-login-guide`, `/etc/motd` on NixOS (none for a console-only desktop) |
| console | the QEMU console is captured as the user sees it; its colours are recorded, not judged |
| xrdp, KRdp | a **real** connection: good password accepted with no PAM failure in the journal, bad one refused with one; screenshot with at least 32 colours; xrdp: the session process runs during the connection |
| GNOME Remote Desktop | `/auth-only`: good accepted, bad refused |
| TigerVNC, wayvnc | VeNCrypt (X509Plain or TLSPlain): good accepted, bad refused, good password's screenshot taken; TigerVNC: that screenshot has at least 32 colours, as for RDP, and `vncserver@:1` is active |
| KRdp on Fedora and EL | four failures, then the good password still accepted (`pam_faillock`) |

The remote checks run **from the host**, the VM's firewall included. The RDP
client is FreeRDP 3 in a podman container (Xvfb, xwd, xdotool), built from
`long_test/qemu_desktops_client/Containerfile` under the fixed name
`erplibre-rdpclient`; the RFB servers are reached by
`qemu_desktops_image.py`.

The image starts from a **dated** Arch Linux tag (`base-YYYYMMDD.0.N`), not
`latest`, whose content changes while the Containerfile does not. It carries
the Containerfile's SHA-256 as a label: an image built from another
Containerfile is rebuilt before the first VM. `pacman -Syu` still brings the
packages of the build day, Arch not supporting partial upgrades;
`--reconstruire-client` rebuilds without the layer cache, which would
otherwise replay the previous build unchanged.

### Why these checks, and not simpler ones

* **The image is judged by its colours, not its size.** An i3 bar on black
  weighs a few kilobytes for hundreds of anti-aliased colours; a black screen
  or the bare xrdp login box counts one to sixteen, and can weigh more. The
  same 32-colour floor applies to the TigerVNC screenshot, an X desktop. The
  hyprlock screen wayvnc serves is a flat background, one to a few dozen
  colours on a healthy VM: colours cannot tell it from an empty screen, so
  only a successful capture is required there.
* **Strict on failed units and on the address.** A failed unit outside
  `EXCUSES_UNITES` fails the VM even when it has nothing to do with the
  desktop: a red unit on a fresh VM is a defect of the deployment. An address
  that changes at reboot fails it too, since the `~/.ssh/config` entry the
  menu writes keeps the first one; distributions that release their lease
  at shutdown can hit it until the stable-address work (branch
  `dev/qemu_stable_ip`) is merged.
* **The session process is found by executable name**, in a `ps` listing
  read on the host. A `pgrep -f` sent over ssh finds the shell carrying it,
  whose command line contains the pattern: the session looked alive when it
  was not.
* **GNOME served by xrdp** — its fallback where `grdctl` has no system mode —
  is judged by a real connection. xrdp has no NLA: `/auth-only` succeeds there
  whatever the password.
* **KRdp before 6.8** cannot find the account through NLA ("Could not find
  user in SAM database"): the client uses `/sec:tls` for the versions listed
  in `KRDP_BEFORE_6_8`. KRdp is judged after a minute locked, when Plasma has
  turned the screen off: that is the case its wake-up must cover.
* **Each container gets a private Xvfb** (`-nolisten local`). With
  `--network host`, abstract sockets are shared between containers: two
  drawing the same display number made the second Xvfb die and its client
  join the other one's screen.
* **NixOS's rc 4** — `nixos-rebuild switch` cannot reload dbus-broker live —
  is announced by an intended `⚠` and the system is then checked. Those `⚠`
  are excused only when the journal carries that cause.
* **Expected gaps are named.** `ATTENDUS` lists per combination the verdict
  key it excuses: Leap 16 has no `i3status`, so its i3 screen has no bar and
  almost no colour. The summary shows them as notes, not as green silence.

### Resources

Four VMs at a time by default, 4 GB each. The plan reads the host's
*available* memory, keeps 4 GB of it for the host and QEMU's overhead, and
warns when `--parallele` exceeds the rest: VMs whose nominal memory adds up
to all of it run the host out of memory, and the kernel then kills a VM
unrelated to the desktop under test. Each VM is destroyed right after its
checks unless `--garder` is given; kept VMs add up on the disk, and the plan
warns about that too.

### Prerequisites

`virsh` on `qemu:///system`, `podman`, `openssl`, an ssh key, and `sudo`: the
password is asked once at start, the deployments then run with `sudo -n` and
a thread keeps the ticket alive. The download cache's authority is used when
the host has one, an exception per VM otherwise. The test refuses to start
when another long test is alive or when a VM name of the plan already
exists, and says what to do.

### Results

* `~/.erplibre/longtest/qemu_desktops-STAMP.log` — the journal;
* `~/.erplibre/longtest/qemu_desktops-STAMP.json` — the VMs and their UUIDs,
  written as soon as each exists;
* `~/.erplibre/longtest/qemu_desktops-STAMP/NAME/` — `result.txt`
  (`key=value`, written step by step), `deploy.log`, `install.log`,
  `guest.txt`, the journals of each connection, `console.png`,
  `rdp_good.png` or `vnc_good.png`;
* `bilan.txt` in the same directory: one line per VM, OK or FAIL with its
  reasons.

The exit code is 0 only when every VM of the plan is OK.

`--detruire` undoes the VMs named by the reports — their UUID checked before
anything is erased — and **every** domain named `PREFIX-*` (`ldesk` by
default, `--prefixe` to change it), named by a report or not: those are what
a run killed before writing its report leaves behind. It lists them all,
asks for `OUI`, and does nothing while a long test is alive; `--prefixe`
refuses prefixes shorter than three characters. The menu's `Undo` entry runs
it with the other long tests, a dry list first. The desktop run keeps the
lock the long tests share (`descente.SCRIPTS`) both ways: its preflight and
its `--detruire` refuse while another one runs, and while it runs, theirs
refuse too. The shell or the `timeout` that launched it is not another
run.

<!-- [fr] -->
# long_test — des tests qui créent de vraies machines

Ce ne sont pas des tests unitaires. Ils créent des machines virtuelles, y
installent des systèmes, et durent des heures. Ils vivent ici et **non** dans
`test/`, que le lanceur unitaire balaie : `./script/test/run_unit_test.sh`
doit rester lançable en quelques secondes, sur n'importe quelle machine, y
compris sans virtualisation.

Ils se lancent depuis le menu — `TODO › Execute › Test › Tests longs` — ou
directement.

## deep_proxmox.py — jusqu'à quel étage un Proxmox dans un Proxmox tient-il ?

La profondeur d'imbrication praticable ne se déduit pas, elle se mesure — et
une mesure n'est pas une mesure.

Un examen à la main d'UNE VM du quatrième étage a trouvé un invité **36 fois
plus lent que le temps réel** (583 secondes d'horloge pour 16 secondes de
temps invité, chaque ligne d'ACPI prenant une seconde), puis un noyau gelé :
même RIP à trois relevés deux minutes d'écart, et **pas un octet écrit** sur
le disque.

Lancer ce script a **réfuté la conclusion qu'on en avait tirée**. Sa propre VM
du quatrième étage — 2 vCPU là où celle de la main en avait 12 — a démarré,
s'est installée, et a écrit des gigaoctets. Ce qui ressemblait à un plafond
d'imbrication était un plafond de *parallélisme* sous imbrication. C'est
précisément ce que l'algorithme borne, et c'est ainsi qu'il a cessé d'être une
supposition.

D'où le script : un chiffre obtenu une fois, sur une machine, dans une chaîne,
est une anecdote.

```
./long_test/deep_proxmox.py                        # trois étages, ~30 minutes
./long_test/deep_proxmox.py --dry-run              # le plan, rien de créé
./long_test/deep_proxmox.py --depth 5              # en demander plus, sciemment
./long_test/deep_proxmox.py --detruire             # défaire
```

### Quelle profondeur vaut la peine d'être demandée

La profondeur est le seul réglage, et **trois** est le défaut parce que trois
marche. Mesuré sur une machine à 28 cœurs, une descente complète par ligne :

| étage | amorçage (ssh) | installation | total |
|------:|---------------:|-------------:|------:|
| 1 | 0 s | 200 s | 280 s |
| 2 | 37 s | 344 s | 495 s |
| 3 | 93 s | 777 s | 1 064 s |
| 4 | **15 608 s** | **26 306 s** | n'a pas abouti |

Trois étages coûtent une demi-heure. Le **quatrième** a coûté 4 h 20
d'amorçage et 7 h 18 d'installation sur la même machine — tout y est 15 à 30
fois plus lent, pas une seule étape. Et cela tombe précisément là où les
fabricants s'arrêtent : le quatrième étage est le *troisième* hyperviseur
imbriqué, et AMD en documente deux.

Un invité plus large aggrave brutalement : au quatrième étage, un vCPU de plus
a multiplié l'amorçage par 9,4 (1 664 s à deux vCPU, 15 608 s à trois), et à
huit vCPU l'invité a lu 32 Mio en 106 minutes, pointeur d'instruction
immobile. Aux étages 2 et 3, ce même vCPU ne coûte rien.

Donc : trois par défaut, cinq pour savoir, dix seulement pour voir le mur.

La descente est **uniforme**. Chaque étage, le premier compris, passe par les
mêmes six étapes : créer, attendre le ssh, installer Proxmox, redémarrer et
vérifier le noyau, remettre pmxcfs debout, contrôler le stockage. Seule la
création diffère — libvirt en local, `qm` ensuite.

Il envoie **notre** `install_proxmox.sh` par scp au lieu de laisser la VM
cloner le dépôt : c'est notre code qu'on veut éprouver, et le dépôt distant
est souvent en retard sur le checkout — un correctif absent du distant a fait
« revenir » le même défaut sur trois VM de suite.

### L'algorithme de ressources — dimensionné depuis le bas

La première version cédait à l'enfant ce que le parent pouvait céder, et une
descente réelle a montré ce que cela coûte. L'étage 4 se retrouvait avec 44 Go
de mémoire et 2 vCPU **sur un hôte qui en avait 2** — cent pour cent de
surengagement, à chaque étage, avec l'hyperviseur lui-même à servir par-dessus.
Son installation dépassait deux heures et demie contre treize minutes pour
l'étage 3, et l'extrapolation de ce rapport donnait cinq ANS pour le dixième.

Le sens est donc inversé pour la **mémoire et le disque**. Le plus profond
reçoit ce qu'un Proxmox de test demande vraiment — 4 Go de mémoire, 25 Go de
disque — et chaque parent au-dessus ajoute son propre surcoût, rien d'autre :
2 Gio et 10 Go. Une descente à dix étages demande ainsi 22 Go et 115 Go à son
premier étage, là où la cession de haut en bas voulait 50 Go de mémoire pour la
même profondeur. Le processeur, lui, suit une autre règle — voir plus bas.

Trois budgets peuvent borner la profondeur, et `script/proxmox/nesting.py`
nomme celui qui a manqué :

* **la mémoire** — chaque étage doit faire tourner ses propres démons
  (`pve-cluster`, `pvestatd`, `pvedaemon`, `pveproxy`) *et* héberger son
  enfant ;
* **le disque** — le disque de l'enfant vit *dans* celui du parent, qui doit
  aussi contenir son propre système ;
* **le processeur** — il ne croît *pas* avec la profondeur. Tout étage
  imbriqué garde une largeur fixe et étroite ; seul le premier compte sur les
  cœurs physiques. Ou la machine peut porter ce premier étage, ou elle ne peut
  rien.

Cette troisième règle est mesurée, et il a fallu deux descentes pour la poser
juste. Un invité imbriqué au **quatrième** étage gèle en tout début de
démarrage dès qu'il est large : douze vCPU la première fois, huit la seconde —
même pointeur d'instruction à trois relevés espacés de cinq minutes, 32 Mio lus
et plus un octet pendant 106 minutes. Deux vCPU démarrent.

Le premier gel avait été imputé au **surengagement** : cette VM à douze vCPU
tournait sur un hôte qui en avait deux. La seconde mesure l'a réfuté — huit
vCPU sur un parent qui en avait **neuf**, charge 1,47, aucun surengagement, et
le même gel. C'est le nombre de vCPU de l'invité imbriqué, et non son rapport à
celui de son hôte.

Au troisième étage, 9 vCPU démarrent en 117 s. Le seuil est entre le troisième
et le quatrième étage : aucun étage imbriqué n'est donc rendu large. Une version
précédente de cet algorithme donnait un vCPU de plus à chaque parent, ce qui
rendait l'étage 4 large de huit — exactement le cas gelé. La règle rendait large
ce qui doit rester étroit.

D'où trois largeurs fixes : `VCPU_METAL` pour l'étage 1 (sur le métal, aucun
risque de gel — onze vCPU y ont démarré en 42 s), `VCPU_IMBRIQUE` pour le plus
profond, et `VCPU_INTERMEDIAIRE` entre les deux, juste assez large pour héberger
son enfant sans être aussi étroit que lui. Ce nombre du milieu est une
**hypothèse** : deux démarre au quatrième étage, huit gèle, et rien n'est mesuré
entre les deux. C'est la descente qui tranche.

La mémoire n'est pas le levier. Sur cette même VM examinée à la main, la faire
passer de 9 Go à 2 Go n'a rien déplacé : elle s'arrêtait après avoir lu les
mêmes 32 Mio, c'est-à-dire simplement la taille des fichiers d'amorçage.

Le plan est affiché **avant** que quoi que ce soit ne soit créé, et le script
ne promet jamais une profondeur qu'il sait irréalisable — mieux vaut annoncer
six étages et en réussir six que d'en promettre dix et mourir au septième sans
savoir pourquoi.

## deep_qemu.py — jusqu'à quel étage une QEMU dans une QEMU tient-elle ?

La même descente, une autre pile — et c'est le couple qui compte. Le
ralentissement du quatrième étage vient du **processeur** : de ce que coûte une
sortie de VM sous pagination imbriquée. Le *coût* par étage, lui, vient de ce
qu'on installe. Un nœud Proxmox pose un noyau, corosync, ceph et une interface
web ; un hôte libvirt pose `libvirtd` et `qemu-kvm`. Mesurées ensemble, les
deux séparent ce qui tient au matériel de ce qui tient à la pile — deux choses
que la seule mesure Proxmox confond.

### Ce que ce test doit prouver avant de mesurer quoi que ce soit

`deploy_qemu.py` ne passe jamais `--cpu host-passthrough`, et quand
`/dev/kvm` manque il n'échoue **pas** : il pose `--virt-type qemu`, avertit sur
une ligne, et crée une VM entièrement **émulée**. Sept minutes et demie de
démarrage, et aucun code de retour ne le dit.

Sans garde, ce script mesurerait de la TCG empilée en croyant mesurer de
l'imbrication — et rendrait un chiffre plus flatteur qui ne veut rien dire.
Chaque étage doit donc prouver, et non supposer :

* `/dev/kvm` est lisible ;
* `/sys/module/kvm_amd|kvm_intel/parameters/nested` vaut `Y` ;
* le domaine de l'enfant est `<domain type='kvm'>`, vérifié juste après sa
  création.

**Ce qui n'a pas été lu vaut NON.** Un fichier `/sys/module` absent, c'est un
module non chargé, pas un problème de permission. Un étage qui échoue à cela
arrête la descente au lieu de la prolonger dans le vide.

## qemu_cache.py — le cache de téléchargement sert-il vraiment la seconde VM ?

Deux machines sœurs, la même distribution, les mêmes paquets. La première
remplit le cache, la seconde doit être servie par lui.

**« Zéro octet d'amont » est la manchette, pas le critère.** Arch est une
publication continue : entre les deux déploiements, un miroir peut publier une
version neuve, que la seconde VM tire légitimement — le cache ne sert jamais
un index tant que l'amont répond, donc elle la voit. Un critère fondé sur le
seul volume déclarerait le cache en panne alors qu'il fonctionne.

Le critère est donc : **aucune URL demandée par les DEUX VM n'est retirée de
l'amont une seconde fois.** Ce que la seconde découvre seule est compté,
montré, et n'échoue pas.

« --hors-ligne » ajoute la contre-épreuve, qui fait la valeur de ces heures :
elle coupe l'amont du SEUL service du cache — par son compte système, non par
une règle générale qui emporterait la session ssh depuis laquelle le test se
lance — et déploie une troisième VM, qui doit se bâtir sur l'index stocké.

```
./long_test/qemu_cache.py                 # deux VM
./long_test/qemu_cache.py --dry-run       # le plan, rien de créé
./long_test/qemu_cache.py --hors-ligne    # + la troisième VM, amont coupé
./long_test/qemu_cache.py --detruire      # défaire
```

Il exige le cache installé et actif — « TODO › Déploiement › Cache QEMU » — et
refuse de rien créer avant d'avoir dit lequel des préalables manque. Parmi
eux : les règles doivent viser le sous-réseau que libvirt sert vraiment, qui
n'est pas toujours 192.168.122.0/24.

Ce qui gouverne la durée est le téléchargement de la PREMIÈRE VM, le reste
n'étant que démarrage et installation : quelques minutes sur une machine à
KVM imbriqué et miroir proche, bien davantage sur une liaison lente. La
seconde VM ne télécharge rien — c'est précisément ce qu'on mesure.

Une limite que la contre-épreuve met au jour : amont coupé, les SIGNATURES
des bases de dépôt manquent au cache, le miroir y répondant 404, et le cache
rend donc son 504 nommé. pacman les traite comme optionnelles et poursuit.
Une distribution qui les exigerait s'arrêterait là.
## install_nixos.py — ERPLibre s'installe-t-il sur NixOS ?

Pas une profondeur : une machine, une question binaire. Les deux autres
mesurent jusqu'où l'imbrication tient ; celui-ci demande si le chemin que le
menu emprunte aboutit sur un système **déclaratif**, où rien ne s'installe
commande par commande.

Il envoie la commande distante du menu, `_qemu_erplibre_remote_cmd`, prise
telle quelle. Un test qui installerait par ses propres soins prouverait *son*
chemin, pas celui du produit — et c'est justement là que se cachaient les
pannes : un amorçage sans branche nix, un Makefile qui présumait `/bin/bash`,
des chemins de compilation lus d'une session plus vieille que le module
qu'elle venait d'appliquer.

Le bloc part en **une** session ssh, comme le déploiement le fait. C'est la
condition qui expose la panne du premier passage : la session est ouverte
avant que `make install_os` n'applique le module, donc avant que `pam_env` ne
pose `CPATH`, et les paquets sans roue amont s'y arrêtaient. Rejouer
l'installation dans une session neuve réussit et donne raison à tort.

Le verdict est l'**état de la machine**, pas un code de retour :
`nixos-rebuild switch` rend 4 sur un système pourtant activé, et chaque bloc
d'outil du menu rend 0 par construction. On contrôle donc ce que fabrique
`envfs` (`/bin/bash`, `/usr/bin/env`, `/usr/bin/python3.x`), le venv, les
quatre modules sans roue qui doivent se compiler — psycopg2, python-ldap,
pycups, mysqlclient —, l'absence des manuels HTML, et Odoo qui répond.

```
./long_test/install_nixos.py                 # crée la VM, installe, juge
./long_test/install_nixos.py --dry-run       # le plan et les commandes
./long_test/install_nixos.py --hote nixos-1  # sur une machine qu'on a déjà
./long_test/install_nixos.py --detruire      # défaire ce qui a été posé
```

`--hote` attend une machine qui porte **déjà** NixOS : le script y installe
ERPLibre, il n'y installe pas le système.

Le clone vient du dépôt **publié**, sur la branche demandée (`develop` par
défaut). C'est voulu : le test mesure ce qu'un utilisateur reçoit, pas ce
qu'un checkout local contient. À dire avant de lancer : un correctif encore
sur une branche non fusionnée n'est *pas* dans la VM, et le test échouera sur
ce que ce correctif répare.

## install_erplibre_home.py — ERPLibre Home tourne-t-il sur chaque distribution ?

Une VM par version de distribution, l'une après l'autre : Ubuntu 24.04, 25.10
et 26.04, Debian 13, Fedora 44 et 45, AlmaLinux 10, Rocky Linux 10, openSUSE
Leap 16.0, et les deux roulantes, Arch Linux et openSUSE Tumbleweed. Les
systèmes que GNOME 45 à 51 n'atteint pas — Debian 12, les reconstructions
EL9 —, NixOS, dont les paquets se déclarent et que
`install_erplibre_home.sh` refuse donc, et Proxmox VE, hôte d'hyperviseur,
sont listés `UNSUPPORTED` et n'ont pas de VM.

Chaque VM reçoit le bureau GNOME par la commande distante du menu, puis le
code de **ce checkout**, envoyé en `git bundle` de `HEAD` : la VM ne joint
jamais GitHub pour lui. Un fichier suivi et modifié fait refuser la course,
puisqu'il ne serait pas dans la VM. Puis `install_erplibre.sh` pose
`.venv.erplibre`, dont l'installateur prend `repo`, sans interaction et avec
`EL_INSTALL_MISE=1` : sans terminal ni compilateur C sur l'image, mise
apporte un Python précompilé (un échec arrête la VM à `erplibre-venv`),
`install_erplibre_home.sh` installe la base d'ERPLibre Home, GDM ouvre la
session de l'utilisateur tout seul, et la VM redémarre.

Le verdict est ce que GNOME Shell répond, pas un code de retour :
`GetExtensionInfo` doit rendre l'état `1` et une `error` vide. Figurer dans
`enabled-extensions` ne suffit pas — une extension qui lève dans `enable()` y
reste listée, en ERREUR. Les `ListPaths` et `ListDevices` de l'extension
doivent répondre aussi. ACTIVE ne prouve pas non plus la barre du haut :
l'extension attrape l'exception du constructeur d'un indicateur et continue,
alors le contrôle `extension-indicators` lit le journal utilisateur : il
exige la ligne `[ERPLibreHome] enabled` qui clôt `enable()`, si bien qu'un
journal non lu échoue aussi, et il échoue sur toute ligne
`[ERPLibreHome] mount <id> failed`.
Toute lecture du journal utilisateur (ce contrôle, `reinstall-indicators`,
`service-condition`, le diagnostic d'échec) retombe sur
`sudo -n journalctl _UID=$(id -u)` quand `journalctl --user` n'imprime rien :
avec un stockage journald volatil (images cloud EL 10), les entrées de
l'utilisateur ne vivent que dans le journal système, que `--user` ne lit pas
hors des groupes `systemd-journal` ou `wheel`. Deux lectures vides échouent
toujours.

C'est la première de cinq étapes, menées dans l'ordre sur la même VM :

1. **base** : les contrôles ci-dessus, puis ni la règle udev ni
   `.venv.streamdeck` n'existent, et une seconde installation de la base ne
   change rien ;
2. **stream-deck** : `--stream-deck --deck-program=tiler --autostart`
   écrit la règle udev, le venv importe ce qu'importent les programmes du
   deck, l'unité du service du deck lance le point d'entrée de ce checkout
   et est activée, `systemctl --user start` la saute faute de deck dans
   une VM (inactive, `Result=exec-condition`, ou `success` selon la version
   de systemd, `ExecMainStartTimestampMonotonic=0`, et la ligne « no Stream
   Deck plugged in » du point d'entrée dans le journal de l'unité écrit
   depuis ce démarrage, si bien qu'un saut antérieur à l'ouverture de
   session ne compte pas ; la lecture est reprise quelques fois, le temps
   que journald écrive), l'extension reste ACTIVE, et une seconde exécution
   ne change rien, unité et réglages compris ;
3. **partial-uninstall** : `--uninstall --stream-deck` retire la règle,
   le venv, l'unité, son lien `graphical-session.target.wants` et ses
   réglages, `systemctl --user is-enabled` répond `not-found`, et
   l'extension reste liée, activée et ACTIVE ;
4. **uninstall** : `--uninstall` ne laisse ni lien, ni UUID dans
   `enabled-extensions`, ni règle, ni venv, ni unité, ni réglages.
   L'étape 3 a déjà retiré le service du deck : celle-ci vérifie seulement
   qu'une désinstallation complète le laisse parti ; aucune étape ne lance
   `--uninstall` sur un système qui porte encore l'unité ;
5. **reinstall** : la base de nouveau, puis un redémarrage : l'extension
   revient ACTIVE avec chaque indicateur monté, sans la règle ni le venv.

Une commande d'étape qui échoue, ou le premier contrôle tombé, nomme le
verdict (`FAILED(install-stream-deck)`, `FAILED(reinstall-no-udev)`…) :
chaque nom est unique, il dit donc quelle étape s'est arrêtée.

```
./long_test/install_erplibre_home.py                 # toute la matrice
./long_test/install_erplibre_home.py --only ubuntu:24.04,fedora:44
./long_test/install_erplibre_home.py --extras        # --with-extras sur 24.04
./long_test/install_erplibre_home.py --dry-run       # le plan, rien de créé
./long_test/install_erplibre_home.py --garder        # garder les VM
./long_test/install_erplibre_home.py --detruire      # défaire la dernière course
```

Une course réelle a besoin de `sudo` du début à la fin : chaque VM est
créée par `sudo deploy_qemu.py`, et détruite par `sudo -n virsh`. Soit
`virsh` et `deploy_qemu.py` sont permis sans mot de passe, soit une session
sudo reste ouverte toute la course. Une seule VM vit à la fois : quand une
VM survit à son défaire, même après `sudo -v`, la course s'arrête, marque
les systèmes restants `FAILED(previous-vm-still-up)` et rend 1 ;
`--detruire` la défait. `--garder` laisse chaque VM tourner, 4 Gio chacune :
l'associer à `--only`.

Le rapport porte une ligne par système, avec la version de GNOME attendue et
celle mesurée : c'est d'après ces lignes que la matrice du script se
corrige. Sur Arch et Tumbleweed, `UNSUPPORTED` veut dire que GNOME a dépassé
51, et c'est le signal attendu pour mettre `metadata.json` à jour. Le
journal de chaque système — sortie de l'installateur, journal utilisateur,
`gnome-extensions info` — est un `.log` dans le sous-dossier de la course.
Il prouve chaque contrôle : une ligne `── contrôle <nom> : réussi` ou
`ÉCHEC` par commande et par contrôle, suivie de chaque commande lancée, et,
sur un échec, de la réponse brute de cette commande.

## usb_passthrough.py — un deck rejoint-il une VM, et en revient-il, sans deck ?

Aucun Stream Deck n'est requis. Un gadget configfs lié à l'UDC de
`dummy_hcd` en tient lieu : `0fd9:0080`, « Stream Deck MK.2 », une série
inventée, une fonction HID de 64 octets. Le noyau de l'hôte l'énumère
comme un deck branché, `usbhid` le prend, et vider le fichier `UDC` du
gadget est l'événement udev d'un câble qu'on tire, avec un nouveau numéro
de périphérique à chaque rebranchement.

Six étapes, chacune avec son verdict, lancent ce que le dépôt lance —
`usb_qemu.py`, `qemu_usb.py`, `deploy_qemu.py`, `erplibre_home_status.py` —
et non une copie de leur logique :

1. **emulated-deck** : modules chargés, gadget lié, `host_usb_devices()`
   et `usb_qemu.py list` le mettent en tête ;
2. **libvirt-mechanics** : sur un domaine jetable sans système ni disque,
   `attach --live`, `--config` et les deux, chacun deux fois, puis
   `detach` ; le `info usb` de QEMU doit s'accorder au XML live, et
   `usbhid` de l'hôte reprend le deck ;
3. **spice** : `spice_usbredir_xml` sur un domaine VNC arrêté, défini puis
   démarré : SPICE en tête, deux emplacements `spicevmc`, le filtre de
   vendeur, et un second plan qui ne change rien ;
4. **auto-reattach** : `install-autoreattach`, `mapping add`, un
   débranchement — le `<hostdev>` d'adresse morte part par l'unité de
   débranchement, lue dans son journal —, un rebranchement, rattaché au
   nouveau numéro, puis `remove-autoreattach` ne laisse rien,
   `/usr/local/libexec` tel qu'il était ;
5. **guest** : une vraie Debian 13 (l'image `generic` : le noyau cloud n'a
   pas l'USB) déployée avec `--usb-hostdev 0fd9:0080` ; le deck est dans son
   sysfs, le `plugged_decks()` de l'hôte, copié dedans, l'y voit, et il
   part puis revient avec un débranchement et un rebranchement ;
6. **host-status** : `erplibre_home_status` dit le deck passé à cette VM.

Une étape qui échoue arrête celles qui en dépendent (`spice` ne dépend de
rien ; `host-status` dépend de `guest`), et le verdict nomme le premier
contrôle tombé : `FAILED(unplug-detached)`. Le nettoyage passe quand même,
et il a lui aussi son verdict.

```
./long_test/usb_passthrough.py                 # les six étapes
./long_test/usb_passthrough.py --sans-invite   # étapes 1 à 4, des secondes
./long_test/usb_passthrough.py --dry-run       # le plan et les commandes
./long_test/usb_passthrough.py --garder        # garder domaines, gadget, règle
./long_test/usb_passthrough.py --detruire      # défaire la dernière course
```

Il demande `sudo` sans mot de passe, `/dev/kvm`, un hôte x86_64 et les
modules `dummy_hcd`, `libcomposite` et `usb_f_hid`. Le rapport nomme, avant
de les créer, le gadget, les modules qu'il charge (ceux déjà chargés ne lui
appartiennent pas), le rattachement automatique qu'il pose et chaque
domaine avec son UUID : `--detruire` défait exactement cela. La course
refuse de partir quand l'hôte porte déjà ce qu'elle retirerait ou ce qui
fausserait le verdict : un rattachement automatique posé, une
correspondance non vide, un deck réel, l'UDC de `dummy_hcd` pris par un
autre gadget, un service deck qui tourne.

## Partir d'un hôte qu'on possède déjà

Les trois scripts acceptent `--hote`. Créer une VM de tête pour héberger un
hyperviseur qu'on a sous la main coûte cinq minutes *et* un étage
d'imbrication — donc de la lenteur, puisque c'est justement elle qu'on mesure.

```
./long_test/deep_proxmox.py --hote root@10.0.0.5      # un Proxmox existant
./long_test/deep_qemu.py --hote erplibre@10.0.0.7     # un hôte libvirt existant
```

Trois choses en découlent, et elles ne sont pas décoratives :

* le plan se dimensionne sur la **racine**, lue par ssh — le dimensionner sur
  la machine locale quand les étages vivent ailleurs annoncerait des étages qui
  ne tiennent pas ;
* les délais comptent la profondeur **absolue** : un enfant de niveau 1 posé
  dans une racine déjà au troisième étage est en réalité au quatrième ;
* la racine n'est **jamais** un étage atteint, et **jamais** détruite. Un hôte
  emprunté n'a pas d'UUID libvirt local, donc `--detruire` refuse de se rabattre
  sur son nom — `virsh undefine --remove-all-storage` efface un disque pour de
  bon.

Le menu propose l'hôte déjà retenu sans le rechercher, et défait chaque pile
séparément : elles partagent le dossier des rapports, mais chacune ne connaît
que les siens.

## qemu_desktops.py — chaque bureau s'installe-t-il, redémarre-t-il, s'ouvre-t-il à distance ?

Une VM par couple (saveur, distribution, version) de
`_QEMU_DESKTOP_RELEASES` : **toute la table** par défaut, environ soixante-dix
VM, environ quatre heures à quatre en parallèle. Chaque VM est déployée,
reçoit son bureau, **redémarre**, puis est jugée depuis l'hôte. Le menu le
propose sous `Matrice des bureaux`, en plan ou pour de vrai, et demande
quelles saveurs et distributions garder (vide : toute la table) ; il se
lance aussi directement.

```
./long_test/qemu_desktops.py                          # toute la matrice
./long_test/qemu_desktops.py --dry-run                # le plan, rien de créé
./long_test/qemu_desktops.py --saveurs plasma --distros fedora,rocky
./long_test/qemu_desktops.py --saveurs i3 --versions 16.0   # une combinaison
./long_test/qemu_desktops.py --parallele 2 --garder   # garder les VM
./long_test/qemu_desktops.py --bilan DOSSIER          # relire des résultats
./long_test/qemu_desktops.py --detruire               # défaire
```

Il envoie **ce que le menu envoie** : la commande de déploiement de
`_qemu_build_deploy_parts`, la commande distante de
`_qemu_erplibre_remote_cmd` (le chemin « bureau seul » du menu), le mot de
passe en clair de GNOME par `vm_login_push_cmd`. Seul ajout :
`--no-git-identity`, une VM de test n'ayant que faire de l'identité git de
l'hôte. Le fuseau et la locale sont ceux que reçoit une VM du formulaire du
menu : le fuseau de l'hôte par `_qemu_host_timezone`, et la locale par
défaut de `deploy_qemu.py`, que le formulaire ne fixe pas. Les deux sont
écrits dans la commande : le plan rejoué depuis un autre hôte crée les mêmes
VM.

### Ce qui est contrôlé, VM par VM

| étape | réussit quand |
|---|---|
| déploiement | `deploy_qemu.py` rend 0 et la VM reçoit une adresse |
| premier démarrage | `cloud-final.service` est `active` |
| installation du bureau | code de retour 0 et aucun `⚠` (rc 4 de `nixos-rebuild` excusé, voir plus bas) |
| redémarrage | ssh revient, à la **même** adresse : une adresse changée fait échouer la VM |
| gestionnaire d'affichage | `display-manager.service` actif |
| unités en échec | aucune, hors `EXCUSES_UNITES` (`mcelog`) : toute autre unité en échec fait échouer la VM, qu'elle touche au bureau ou non |
| seat0 | KRdp : ouverture automatique, session verrouillée (`LockedHint=yes`) ; wayvnc : ouverture automatique et `hyprlock` actif |
| ports | le port distant écoute, et le guide de connexion l'annonce — `/etc/erplibre-login-guide`, `/etc/motd` sur NixOS (aucun pour un bureau sans accès distant) |
| console | la console QEMU est capturée telle que l'utilisateur la voit ; ses teintes sont notées, pas jugées |
| xrdp, KRdp | une **vraie** connexion : bon mot de passe accepté sans échec PAM au journal, mauvais refusé avec un échec ; capture d'au moins 32 teintes ; xrdp : le processus de session tourne pendant la connexion |
| GNOME Remote Desktop | `/auth-only` : bon accepté, mauvais refusé |
| TigerVNC, wayvnc | VeNCrypt (X509Plain ou TLSPlain) : bon accepté, mauvais refusé, capture du bon mot de passe prise ; TigerVNC : cette capture a au moins 32 teintes, comme pour RDP, et `vncserver@:1` est actif |
| KRdp sur Fedora et EL | quatre échecs, puis le bon mot de passe encore accepté (`pam_faillock`) |

Les contrôles d'accès distant partent **de l'hôte**, pare-feu de la VM
compris. Le client RDP est FreeRDP 3 dans un conteneur podman (Xvfb, xwd,
xdotool), construit depuis `long_test/qemu_desktops_client/Containerfile`
sous le nom fixe `erplibre-rdpclient` ; les serveurs RFB sont joints par
`qemu_desktops_image.py`.

L'image part d'une étiquette Arch Linux **datée** (`base-AAAAMMJJ.0.N`), et
non de `latest`, dont le contenu change sans que le Containerfile change.
Elle porte en étiquette le SHA-256 du Containerfile : une image construite
d'un autre Containerfile se reconstruit avant la première VM.
`pacman -Syu` apporte tout de même les paquets du jour de la construction,
Arch ne prenant pas en charge une mise à jour partielle ;
`--reconstruire-client` reconstruit sans le cache des couches, qui sinon
rejouerait la construction précédente telle quelle.

### Pourquoi ces contrôles, et pas de plus simples

* **L'image se juge à ses teintes, pas à sa taille.** Une barre i3 sur fond
  noir pèse quelques kilo-octets pour des centaines de teintes lissées ; un
  écran noir ou la seule boîte de connexion d'xrdp en compte de une à seize,
  et peut peser davantage. Le même plancher de 32 teintes vaut pour la
  capture TigerVNC, un bureau X. L'écran de hyprlock que sert wayvnc est un
  fond uni, d'une à quelques dizaines de teintes sur une VM saine : les
  teintes ne le distinguent pas d'un écran vide, seule une capture réussie y
  est exigée.
* **Strict sur les unités en échec et sur l'adresse.** Une unité en échec
  hors `EXCUSES_UNITES` fait échouer la VM même sans rapport avec le
  bureau : une unité rouge sur une VM neuve est un défaut du déploiement.
  Une adresse qui change au redémarrage la fait échouer aussi, l'entrée
  `~/.ssh/config` que le menu écrit gardant la première ; les distributions
  qui rendent leur bail à l'arrêt peuvent y tomber tant que le travail sur
  l'adresse stable (branche `dev/qemu_stable_ip`) n'est pas fusionné.
* **Le processus de session se cherche par le nom de l'exécutable**, dans une
  liste `ps` lue sur l'hôte. Un `pgrep -f` envoyé par ssh trouve le shell qui
  le porte, dont la ligne de commande contient le motif : la session
  paraissait vivante sans l'être.
* **GNOME servi par xrdp** — son repli là où `grdctl` n'a pas de mode
  système — se juge par une vraie connexion. xrdp n'a pas de NLA :
  `/auth-only` y réussit quel que soit le mot de passe.
* **KRdp avant 6.8** ne trouve pas le compte par NLA (« Could not find user
  in SAM database ») : le client passe en `/sec:tls` pour les versions de
  `KRDP_BEFORE_6_8`. KRdp se juge après une minute de verrou, quand Plasma a
  éteint l'écran : c'est le cas que son réveil doit couvrir.
* **Chaque conteneur a son Xvfb privé** (`-nolisten local`). En
  `--network host`, les sockets abstraites sont partagées entre conteneurs :
  deux tirages du même numéro d'écran faisaient mourir le second Xvfb, et son
  client rejoignait l'écran de l'autre.
* **Le rc 4 de NixOS** — `nixos-rebuild switch` ne peut recharger
  dbus-broker à chaud — est annoncé par un `⚠` voulu, puis le système est
  vérifié. Ces `⚠`-là ne sont excusés que lorsque le journal porte cette
  cause.
* **Les écarts attendus sont nommés.** `ATTENDUS` liste par combinaison la
  clé de verdict qu'il excuse : Leap 16 n'a pas `i3status`, son écran i3 n'a
  donc pas de barre et presque aucune teinte. Le bilan les montre en note,
  pas en vert silencieux.

### Ressources

Quatre VM à la fois par défaut, 4 Go chacune. Le plan lit la mémoire
*disponible* de l'hôte, en garde 4 Go pour lui et le surcoût de QEMU, et
prévient quand `--parallele` dépasse le reste : des VM dont la mémoire
nominale l'occupe toute mettent l'hôte en manque, et le noyau tue alors une
VM sans rapport avec le bureau éprouvé. Chaque VM est
détruite sitôt ses contrôles faits, sauf `--garder` ; les VM gardées
s'additionnent sur le disque, et le plan le dit aussi.

### Préalables

`virsh` sur `qemu:///system`, `podman`, `openssl`, une clé ssh, et `sudo` :
le mot de passe est demandé une fois au départ, les déploiements partent
ensuite en `sudo -n` et un fil entretient le ticket. L'autorité du cache de
téléchargement sert quand l'hôte en a une, une exception par VM sinon. Le
test refuse de partir quand un autre test long tourne ou qu'un nom de VM
du plan existe déjà, et dit quoi faire.

### Résultats

* `~/.erplibre/longtest/qemu_desktops-HORODATAGE.log` — le journal ;
* `~/.erplibre/longtest/qemu_desktops-HORODATAGE.json` — les VM et leurs
  UUID, écrits dès que chacune existe ;
* `~/.erplibre/longtest/qemu_desktops-HORODATAGE/NOM/` — `result.txt`
  (`clé=valeur`, écrit étape par étape), `deploy.log`, `install.log`,
  `guest.txt`, les journaux de chaque connexion, `console.png`,
  `rdp_good.png` ou `vnc_good.png` ;
* `bilan.txt` dans le même dossier : une ligne par VM, OK ou FAIL avec ses
  raisons.

Le code de sortie ne vaut 0 que si chaque VM du plan est OK.

`--detruire` défait les VM que les rapports nomment — leur UUID vérifié
avant que rien ne soit effacé — et **tout** domaine nommé `PREFIXE-*`
(`ldesk` par défaut, `--prefixe` pour le changer), qu'un rapport le nomme ou
non : ce sont les restes d'une course tuée avant d'écrire son rapport. Il
les liste tous, demande `OUI`, et ne fait rien tant qu'un test long
tourne ; `--prefixe` refuse un préfixe de moins de trois caractères.
L'entrée `Défaire` du menu le lance avec les autres tests longs, liste à
blanc d'abord. La course des bureaux tient le verrou que partagent les tests
longs (`descente.SCRIPTS`) dans les deux sens : ses préalables et son
`--detruire` refusent tant qu'un autre tourne, et tant qu'elle tourne, ceux
des autres refusent aussi. Le shell ou le `timeout` qui l'a lancée n'est pas
une autre course.
