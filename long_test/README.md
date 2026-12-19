
# long_test — tests that create real machines

These are not unit tests. They create virtual machines, install systems on
them, and take hours. They live here and **not** in `test/`, which the unit
runner sweeps: `./script/test/run_unit_test.sh` must stay runnable in seconds
on any machine, including one without virtualisation.

Run them from the menu — `TODO › Execute › Test › Long tests` — or directly.

For the download cache, ERPLibre Home and the call infrastructure, the
menu's question on the systems or courses ends with an entry that opens a
selection screen: every item checked, the plan or the real run, `--garder`
once a single item is checked for a real run, `--extras` for ERPLibre Home
when its system is checked and, for the call infrastructure, how many
courses at once with the estimated total rewritten on each change. It
passes a subset as one list (`--only`, `--distro` or `--courses`); Escape
returns to the question, and without Textual or a terminal the menu says
so and asks the question again.

The VMs receive `~/.ssh/id_ed25519.pub`, else `~/.ssh/id_rsa.pub`. On a host
with neither, the first real run creates a key of their own,
`~/.erplibre/longtest/ssh/id_ed25519`, without a passphrase, in a 0700
directory, then reuses it: it opens only the throwaway VMs and leaves the
user's ssh identity alone. A `--dry-run` names that key and never creates it.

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

The long-test menu asks which system first: Enter runs every system the
test measures with `--distro tous`, one campaign after another, and a
number runs that one with `--distro <system>`.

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

## install_nixos.py — does ERPLibre install on NixOS?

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
(`master` by default). That is deliberate — the test measures what a user
receives, not what a local checkout holds. Say it before running: a fix still
on an unmerged branch is *not* in the VM, and the test will fail on whatever
that fix repairs.

## apertus_install.py — does Apertus actually install and answer?

The unit tests check that the install steps come out in the right order and
that their commands parse. They launch nothing. What breaks an install is not
a command's syntax: it is a package manager that does not carry the engine, a
service that will not start, a quantization repository that moved, a chat
template that lets its special tokens leak into replies. That is measured by
installing.

This script creates **no machine**. It installs on the local machine, or on
any ssh destination given with `--hote`. VM creation has its own tests, and
mixing the two would confuse a hypervisor's failure with an installer's.

The default model is the **0.5 B distilled Mini**, the smallest real download
in the family — the point is to exercise the path, not to test the network
link. `--modele 8b-q4` asks for the real one, knowingly.

```
./long_test/apertus_install.py                     # here, Ollama, Mini 0.5B
./long_test/apertus_install.py --dry-run           # the plan, nothing run
./long_test/apertus_install.py --hote <ssh-alias>  # elsewhere
./long_test/apertus_install.py --moteur llamacpp   # another engine
./long_test/apertus_install.py --detruire          # undo what the run added
```

It ends by asking the model a question with one reasonable answer and reading
the reply. Two failures are told apart there: an engine that listens but
answers nothing, and an engine that answers with `<|assistant_start|>` still
in the text — the second means the chat template is not applied, which no exit
code reports. With `--hote`, the probe goes through an ssh tunnel on a free
local port with `ExitOnForwardFailure=yes`: an engine listening on this
machine can never answer in the remote one's place, and a tunnel that dies
fails the run instead of probing.

A run that stops part-way can simply be relaunched: every step carries a
completion test, so what is already done is skipped rather than redone. Every
step has a time limit (30 min, one hour for the engine, six for the model);
going over it is that step's failure. A Ctrl-C stops the running step too,
and the report marks it as begun.

A real run writes `~/.erplibre/longtest/apertus-<timestamp>.json` before its
first command, then after each step: whether the engine, its service, its
boot activation and the model were already there or put there by the run.
`--detruire` reads every report not yet undone — a resumed run leaves several
— and merges them into one plan: what it will undo, what it keeps and why. It
asks for a typed `OUI` once, then undoes only what the runs added — the model
under Ollama, the service, the boot activation. The engine itself always
stays: it may serve other models. With no report, it touches nothing.

## install_erplibre_home.py — does ERPLibre Home run on every distribution?

One VM per distribution version, one at a time: Ubuntu 24.04, 25.10 and
26.04, Debian 13, Fedora 44 and 45, AlmaLinux 10, Rocky Linux 10, openSUSE
Leap 16.0, and the two rolling ones, Arch Linux and openSUSE Tumbleweed. The
systems GNOME 45 to 51 does not reach — Debian 12, the EL9 rebuilds — and
those without a GNOME desktop path — NixOS, Proxmox — are listed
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
   times while journald catches up), the extension stays ACTIVE, the deck
   program's own detection, `erplibre_streamdeck.dbus.available()` run by
   `.venv.streamdeck` on the session bus, finds `TileWindow` in the
   extension's introspection (`deck-detects-extension`), and a second run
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

The automatic login belongs to the VM only. This test writes the display
manager's autologin keys (`AutomaticLogin` of GDM, `DISPLAYMANAGER_AUTOLOGIN`
of openSUSE) inside each VM it creates; `install_erplibre_home.sh` and what
it sources never write them, since it runs on the user's own machine, where
an automatic login opens the session without a password. A unit test,
`test/test_install_erplibre_home.py::LAutologin`, holds that rule.

The VMs have no USB. Stage 2 proves that the udev rule is written and holds
`uaccess` and `0fd9`, not that `uaccess` grants the session user access to
a plugged-in deck: no deck, real or emulated, reaches this test's VMs, so
that grant stays unproven here. `usb_passthrough.py` below passes an
emulated deck to a VM of its own, without the ERPLibre Home install.

```
./long_test/install_erplibre_home.py                 # the whole matrix
./long_test/install_erplibre_home.py --only ubuntu:24.04,fedora:44
./long_test/install_erplibre_home.py --extras        # --with-extras on 24.04
./long_test/install_erplibre_home.py --dry-run       # the plan, nothing created
./long_test/install_erplibre_home.py --garder        # keep the VMs
./long_test/install_erplibre_home.py --detruire      # undo the last run
```

A real run needs no `sudo`, provided the `libvirt` group is ACTIVE in the
session (`virsh -c qemu:///system list` answers without sudo; after
`usermod -aG libvirt`, open a new session) and the `default` and `iso`
pools are active. Each VM is created by `deploy_qemu.py`, which writes the
disk, the seed and the image cache through libvirt's volume API, and
destroyed through `virsh --connect qemu:///system`. Only a command that
truly needs root asks for sudo, by itself: a missing package or service,
or the nftables exception of a `--cache-bypass` VM. Without the socket,
every `virsh` goes through sudo. Only one VM lives at a time:
when a VM survives its destroy, even after `sudo -v` when sudo is needed,
the run stops, marks the remaining systems `FAILED(previous-vm-still-up)`
and exits 1; `--detruire` undoes it.
`--garder` keeps every VM running, 4 GiB each: pair it with `--only`.
The long-test menu asks which system first: Enter keeps every system, a
number runs that one with `--only`, and only a real run of one system offers
`--garder`.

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

## qemu_memory.py — does a running VM's RAM move, by the balloon then virtio-mem?

A real Debian 13 (the `generic` image, standard kernel) is deployed by
`deploy_qemu.py` with a balloon and a virtio-mem device: 2 GiB at boot,
3 GiB of boot RAM (the balloon's ceiling), 6 GiB reachable while it runs.
Every stage goes through what the menu runs — `live_memory_state`,
`live_memory_plan`, `hw_plan`, `build_want` in `qemu_hardware.py` — and
not a copy of their logic; only the confirmation is skipped:

1. **deploy**: the VM is created, named in the report with its UUID, and
   answers over ssh;
2. **xml**: `maxMemory` 6 GiB with one slot, one NUMA cell of 3 GiB, the
   3 GiB virtio-mem device (2 MiB block, nothing requested), the virtio
   balloon;
3. **guest**: the guest's `virtio_mem` driver holds the device, and
   `auto_online_blocks` puts hot-added memory online;
4. **stats**: the balloon's collection period, armed, publishes the
   guest's counters; `MemTotal` sets the kernel's reserve;
5. **plug**: 2 → 5 GiB, the balloon deflated first, then 2 GiB plugged;
   `<current>` is followed until the requested size, the definition keeps
   it, and the guest's `MemTotal` follows;
6. **unplug-partial**: 5 → 4 GiB;
7. **unplug-full**: 4 → 3 GiB, one leftover block tolerated;
8. **balloon**: 3 → 2 GiB, by the balloon alone;
9. **refusals**: 7 GiB (above the device), 256 MiB (below the memory the
   guest uses), then 2 GiB once 1 GiB is plugged (4 GiB in all) — each
   refused with its reason, compared in the language TODO speaks;
10. **reboot**: `virsh reboot` keeps the requested size, and the guest
    plugs it again;
11. **form**: the VM shut off, the hardware form raises the ceiling to
    8 GiB, removes the device (`maxMemory` and the cell stay), then adds
    it back at 4 GiB; the VM starts again and plugs 1 GiB;
12. **plat**: the VM shut off and flattened (no NUMA cell, no `maxMemory`,
    no device), the hardware form's console prompts ask **RAM hotplug
    (virtio-mem)** with the RAM left empty; the answer adds the cell,
    `maxMemory` and the device in three `virt-xml` calls, and the VM starts
    and plugs 1 GiB.

A failed stage stops those that depend on it (the live stages follow one
another; `form` and `plat` need only `xml` and `stats`), and the verdict names the
first check that fell: `FAILED(plug-current)`. The balloon's collection
period is armed again after every start and reboot: libvirt sets it live
only. Cleanup runs anyway, and is a verdict too.

```
./long_test/qemu_memory.py               # the twelve stages
./long_test/qemu_memory.py --dry-run     # the plan and the commands
./long_test/qemu_memory.py --garder      # keep the VM after the run
./long_test/qemu_memory.py --detruire    # undo the last run
```

It needs passwordless `sudo`, `/dev/kvm`, an x86_64 host, `virt-xml`
reachable with the system `PATH`, a `virsh` that knows
`update-memory-device`, an ssh public key, and enough `MemAvailable` on the
host for the highest plug, the plan's margin, and 1 GiB for the host
itself. The report names the VM before creating it, then its UUID:
`--detruire` destroys that domain only while it still carries that UUID,
and drops its `~/.ssh/config` entry.

## pve_memory.py — does a running Proxmox VM's RAM grow, modules plugged and seen?

It borrows an EXISTING Proxmox VE node (`--hote`, `--jump`) and deploys one
Debian 13 VM on it with the deploy menu's own commands, **Memory hotplug**
ticked: 2 GiB at first. Every gesture goes through the menu's code —
`_pve_vm_commands`, `_pve_balloon_live`, `_pve_memory_check` — and its
questions get answers chosen from the text of the prompt: a prompt the test
does not know fails the stage, so a menu that changed is seen.

1. **node**: the node joined (sudo deduced), `pveversion`, its name, an
   images storage that takes cloud-init snippets (the freest, or
   `--stockage`), a bridge, the free memory; the VMID in the report;
2. **deploy**: `qm create` carries `--numa 1` and `--hotplug …,memory`, and
   the running VM has that configuration in effect;
3. **guest**: the guest agent answers; `MemTotal` sets the kernel's reserve;
4. **raise**: 2 → 3 GiB through the menu, with the balloon; the config,
   nothing pending, and the guest's `MemTotal`, which proves the modules
   were put online and not only plugged;
5. **revert**: 512 MiB sent by hand, which Proxmox refuses (below 1 GiB)
   and leaves pending; the menu offers the revert and the pending value
   goes away;
6. **noballoon**: the VM stopped, `--balloon 0`, started again; the menu
   says there is no balloon, still asks the size, and 4 GiB go through the
   modules alone.

```
./long_test/pve_memory.py --hote ALIAS                 # the six stages
./long_test/pve_memory.py --hote ALIAS --dry-run       # the plan, nothing run
./long_test/pve_memory.py --hote ALIAS --creer-pont    # a node with no bridge
./long_test/pve_memory.py --hote ALIAS --garder        # keep the VM
./long_test/pve_memory.py --detruire                   # undo the last run
```

A node with no bridge is refused unless `--creer-pont` is given: it then
gets the internal bridge the deploy menu offers (no physical port, NAT
through the uplink). The report names the node, the VMID and the VM's name
before the first command that creates it; `--detruire` reads the node from
the report alone and destroys that VMID only while it still carries that
name, with its cloud-init snippet. The downloaded image and a bridge
created by `--creer-pont` stay on the node, as its infrastructure.

## mobile_sync.py — does the mobile app sync with Odoo 16, 17 and 18?

No VM here: throwaway Odoo databases and servers, and the phone when one is
plugged in. The app's own sync code (`mobile/erplibre_home_mobile`, through
its versioned test kit `src/testing/syncTestKit.ts`) runs under Vitest against
real servers: tasks, conflicts, opportunities, invoices, activities, messages,
proposed dates, two companies, files, a cut network or a lost answer, deleted
records, one note on three servers. Each scenario checks the result in Odoo,
and a proxy between the app and each server records what crossed the wire.

```
./long_test/mobile_sync.py                     # 16, 17 and 18
./long_test/mobile_sync.py --versions 18       # one version
./long_test/mobile_sync.py --filtre conflit    # tests whose name matches
./long_test/mobile_sync.py --dry-run           # the plan, nothing created
./long_test/mobile_sync.py --appareil          # also on the plugged phone
./long_test/mobile_sync.py --appareil --toucher-volet  # empty test phone only
./long_test/mobile_sync.py --appareil --batterie-reelle  # empty test phone only
./long_test/mobile_sync.py --garder            # keep databases and servers
./long_test/mobile_sync.py --detruire          # drop templates and cache
```

It checks the mobile repository first — absent, without `node_modules`, Node
older than 22, or a test kit of another API — and says what to do. The first
run builds one template database per version (a few minutes); the next ones
copy it, and the whole suite takes about 30 seconds. A report with no test,
or no test for one version, fails: a path resolved wrong must not pass for a
green run.

Chat is tested on Odoo 18 only, where Discuss and the websocket bus exist.
The 18 template adds what those scenarios need: the `erplibre_mobile_chat`
module from the ERPLibre addons, a second user, `chat_user`, and a group
channel « ms chat » where he and the app's user talk, with no unread message
for chat_user at the start. `chat.test.ts` covers the load and its counters,
a post that reaches chat_user once, a lost answer with the module and with
the marker alone, the offline queue keeping its order, history paging, and
the read mark seen on the server. `chatRealtime.test.ts` covers the bus
delivering a message and the typing of chat_user, the counters of the first
connection, and a cut socket that delivers on reconnect. `chatManage.test.ts`
covers managing conversations against the real server, reading each result
back from it: a direct message made once and reused, a group created offline
then the app restarted with the create's answer lost (one group, its posts
once and in order, with the module's uuid dedupe and without it, by
fingerprint), the access groups of a new channel, a join, an invite, rename
and description, a leave with a post still queued, a hidden direct message
shown again when the other user writes, a mute and a global mute (one queued
past its end unmutes), and a removal by the administrator told on the removed
user's bus, which a non-administrator is refused. The scenario of a group that
chat_user creates and fills runs as `mc_user`, the two-company user, whom no
other file's conversation involves, so every `/mail/data` through its proxy
is its own and the later messages must arrive by the bus with no reload.
Every template, the 16, 17 and 18 ones alike, creates the settings of every
internal user ahead (two simultaneous first requests would otherwise both
create them and hit the uniqueness of `res.users.settings`), and the 18 one's
module is the 1.4, which dedupes creates and uploads, guards edits, searches the
member channels, sets a star instead of toggling it and dedupes the posts of
every record.
`--appareil` adds the « clavardage » screen and a group created from the
phone. To run only these:

```
./long_test/mobile_sync.py --versions 18 --filtre chat
./long_test/mobile_sync.py --versions 18 --filtre chat --appareil
```

`chatAttachments.test.ts` covers the files of a message against the real
server, each case read back from it. Where it says « on both routes », it
runs once on the module's route and once with the module ignored, on
Odoo's own. A lost upload answer leaves one attachment in one message (the
module's route returns the first one for the same `client_uuid`, Odoo's is
searched for and reused, a photo it stored resized to another size included); a lost post answer with two files posts one message
holding both; a voice file arrives as `audio/mpeg` with its voice metadata;
and an expired session answers 404 once, then the upload goes through. The
module's route keeps a photo's original (same checksum as the source file)
where Odoo's reduces it to 1920 px. A limit lowered before the app reads it
refuses the file at staging, and lowered after queueing refuses it with the
server's 413: the text is posted without it and the user is told once. On a
mobile network nothing leaves until Wi-Fi returns. A peer's image costs one
preview request of 512 px at most and downloads its original only when
opened, and a history of 20 attachments makes no file request at all. The
cases that lower the server's upload limit bound every request of the shared
server, so they live in `*.serial.test.ts` files, which run in a second pass,
one file at a time, after the parallel pass; the two reports merge into one
verdict. `--appareil` adds the « pièces jointes du clavardage » screen: a
file sent from the composer reaches the server once with its original
checksum, the attach and microphone buttons sit above the navigation bar, a
real tap records a voice message that arrives as MP3, a peer's photo shows its
preview and opens in the viewer, and a peer's voice message plays. The camera
and the system pickers are the vendor's screens and stay outside the run. The
device run also reads the `lastUpdateTime` of the user's own app before and
after, and fails if it changed or cannot be read. The kit's harness checks
(the API versions of the kit and of the device hook, the scenario list) run
with the unit tests of the platform; the standard library's `test` package
shadows `test/`, so the file is found by discovery:

```
.venv.erplibre/bin/python -m unittest discover -s test -p test_mobile_sync_harness.py
```

`chatActions.test.ts` covers the actions on a message against the real server,
each result read back from it. A reaction whose answer is lost leaves one row
after the retry; one added then removed offline sends no request; and
chat_user's reaction and edit reach the app by the bus with no reload. Where it
says « on both routes », the edit runs once on the module's guarded route and
once with the module ignored, on Odoo's: an edit of a message with two files
changes the text and keeps both files; an edit whose answer is lost, its body
opening on a mention that Odoo stores wrapped, counts as done on its replay,
and a correction made meanwhile follows it with no notice; a late edit, made
after chat_user edited or deleted the message in the browser, is refused with
the app's text kept for « Reprendre » and the server's body untouched; a delete
empties the body and removes the files, hidden in the app and for chat_user; a
reply keeps its parent on the server, a reply whose parent chat_user deletes
meanwhile is posted on it and quoted as deleted, and a reply to a message of
another conversation is posted as a plain message. `chatWriting.test.ts` covers
what the app writes: a mention of chat_user in a channel gives him a
notification (only a partner with an email address and inbox notifications is
notified of a channel mention, so the file gives him both for its run),
`@everyone` puts every member in `partner_ids`, `#channel` is stored as Odoo's
channel link, and a body that starts with a mention is stored in a `<span>`.
The round trip takes every case of the composer goldens, posts it, and has
chat_user's browser save it again: the body is stored as it was, the edited
span aside.

The goldens are produced by Odoo's own formatter, not written by hand.
`long_test/mobile_sync_composer.py` opens a session on an Odoo 18 in a
headless Chromium, loads Discuss, runs `prettifyMessageContent` of
`@mail/utils/common/format` on each case of `composer-cases.json` (with the
mentions `getMentionsFromText` keeps) and writes `composer-golden.json` next
to it, in the mobile repository's `src/__tests__/fixtures/`. It refuses a
server that is not an Odoo 18; the function runs in the page, so any Odoo 18
gives the same bodies.

```
./long_test/mobile_sync_composer.py http://127.0.0.1:8069 admin admin --base my_database
./long_test/mobile_sync.py --versions 18 --filtre chat
```

The « actions du clavardage » scenario of `--appareil` runs on Odoo 18 on the
phone: a long press of 700 ms opens the message menu and the click that ends
it chooses nothing, the native text selection of a bubble gives way to the
menu, a tap on a suggestion keeps the keyboard open with the text field
visible, a quote scrolls to its original, the « (modifié) » mark follows the
text, and the composer stays within 16 px above the navigation bar in every
chat scenario, the keyboard open or not.

`chatFinding.test.ts` covers finding things against the real server, as the
app's user. Where it says « the module and the module ignored », the search
runs on the module's route and on the `search_read` fallback. A server search
sees only the channels the user is a member of, never a public channel not
joined and never chat_user's private chat with someone else, and marks nothing
read; a term holding `&` or `%` finds the same messages on the module, on the
fallback and on the phone's own search; opening a hit older than the loaded
history pages older messages with `around` only and marks nothing read; a pin
whose answer is lost leaves `pinned_at` set and one pin notice; chat_user's pin
reaches the pinned list; a star whose answer is lost is starred once after the
retry, on the module and with it ignored; and a star made in the user's browser
since the load, then starred on the phone, stays starred.

`chatInbox.test.ts` covers the inbox against the real server, as `inbox_user`,
a user the template seeds for it: internal, a project user, with
`notification_type` written explicitly to `inbox` (the group alone leaves a new
user on email), a member of « ms chat », and with an email address, because a
channel mention notifies only a partner that has one. His tests run in order.
A mention, a comment on a followed task and an assignment fill the three kinds
of item; a server search for the mentioned word leaves the mention unread; one
item marked read is `is_read` on the server; mark all tapped offline while
chat_user mentions again leaves the newer mention unread; a reply as a note
with a photo is one note holding the photo and sends no email, a reply as a
message is one comment and one email to the follower notified by email (counted
as `mail.mail`), and a reply whose upload answer, then post answer, are lost
posts one message with one attachment, on the module and with it ignored; two
comments and a mention reach the open inbox by the bus, with no
conversation page read; and a user notified by email is told why the inbox is
empty, switches to the inbox, and the server reads `inbox`. The follower
notified by email is a user the file creates, because another file switches
chat_user's preference for the whole run.

The test servers' SMTP points at a closed local port of the machine. Odoo
sends notification emails right after the commit, and the host may run a mail
server of its own: without this, a test mail would leave the machine, and a
sent mail is deleted, so there would be no `mail.mail` to count. With it, the
mail stays in `mail.mail` in the `exception` state, counted and never
delivered.

The « recherche et boîte du clavardage » scenario of `--appareil` runs on
Odoo 18 on the phone: a message is sent, edited and deleted, then the search
index passes SQLite's integrity check once (or the phone uses the LIKE
fallback); a search from the list opens the conversation at the hit,
highlighted; a long press then Pin, confirmed in the native dialog, sets
`pinned_at` on the server; the star action stars it; the inbox of an email-notified
user shows the explanation, the switch writes `inbox`, a mention of chat_user
appears and « Marquer comme lu » reads it; a reply on a task with a photo
posts it; in a group, the second bubble of a run of one author's messages
shows neither name nor avatar, while the first shows the author's name and
avatar (an author check on the rendered bubbles); and an old hit, followed by
more unread messages than the thread first renders, opens the conversation at
it while the user's seen message on the server stays where it was.

`--appareil` plays its screens on the phone, against the same servers: the
target picker, the banner of a date changed on the server, typing during a
pull, the dated note made from the calendar, and, on Odoo 18 only, the chat
(the tile opens the list within 2 s, and the composer of « ms chat » within
2 s too, three messages typed there in a row reach the server once each,
the keyboard staying open from one send to the next, chat_user's reply shows through the native websocket) and a
group created from the phone with chat_user, which exists once on the server
under its name, whose info screen lists chat_user among the members and in
which messages go both ways. They
run in a separate app,
`ca.erplibre.home.synctest`, built by `-PsyncTest` from a development bundle
and cleared for each version; the user's own app is never touched. The phone
must be unlocked, with USB debugging allowed. A failure keeps a screenshot in
the run's directory, `cache/mobile_sync/runs/`.

A run kept by `--garder` is stopped and swept by the next run, or by
`--detruire`. Exit codes: 0 all green, 1 tests failed, 2 a prerequisite is
missing, 3 the infrastructure failed.

### The chat push tests — notifications while the app is closed

The run starts its own `ntfy serve`, on `127.0.0.1` and a free port, with a
temporary `server.yml`, access file and cache under the run directory; it never
touches the ntfy of the machine (every `ntfy` call carries `--config`, placed
before the subcommand for `user` and `token`). The phone's access is created
the way this menu creates it:
`TODO › Deploy › Call infrastructure › Prepare ntfy for ERPLibre mobile`,
anonymous write-only on `up*`, a read-only user on its prefix, a token. The
ntfy stops with the run (kept with the servers by `--garder`).

`--filtre push` plays the tests whose name matches: the four push shapes
decrypted from the ntfy cache, a muted conversation that is not pushed, a token
that reads only its own prefix, the unregistration when an account is removed,
the move to a new topic when a new link comes, and, alone in a serial file, the
VAPID keys drawn again, which the next load heals.

Two more files play the second lot of the notifications. `chatPushModule.test.ts`
plays module 1.5: a device marked through `/erplibre_mobile_chat/push/device`
gets the message id and the channel type, an unmarked one gets Odoo's own
payload, a read in the browser or the author's own post sends a « read » push
to the app's devices only, an inbox read sends `inbox_done` with the record,
and a device marked quiet hears nothing while a browser is online.
`chatPushActions.test.ts` plays what the app does with an action the phone
handed over: a reply is posted once, or not at all when Odoo already holds it,
a read marks the conversation read with read receipts off, a mute lasts the
hour that is left, and a reply's answer shows the message in the cache.

`chatPushPrefs.test.ts` plays the third lot, module 1.6 on the run's Odoo:
the general channel setting set in the app reaches Odoo (« mentions » stored
as false), the general setting and a channel's setting changed in the browser
reach the app by the bus, a channel set to mentions in the app pushes no plain
post while a group ignores that setting, the browser mode set in the app marks
the device (mode and payload v 2), a call of the route in its 1.5 form marks
quiet and keeps payload v 1, and the payload v 2 says whether the recipient is
mentioned (a mention, `@everyone`) and whether a browser of theirs is active:
a browser whose last presence is over 65 s old is not, even with its websocket
still open. The test browser sends the bus's `update_presence`, the event Odoo
18's web client sends on connect and, under module 1.6's client patch, every
60 s.

With `--appareil`, the notifications scenario runs on the phone, on Odoo 18,
against that ntfy sent to the phone by `adb reverse`: at level 1 the app is
connected and shows one permanent notification; a message from another user
rings within a few seconds under its conversation's tag, with its text in clear
and, in the lock-screen version, only « Nouveau message — <server> » or no
lock-screen version at all, whichever Android's setting calls for; the
process killed (`am crash`, since SELinux refuses `run-as kill` on Android 11),
the service comes back and the next message stacks in the same notification;
opening it the way a tap does opens the conversation and clears it; in the foreground nothing shows; with
« Never shown » the text is not in the notification; with the ntfy removed, the
Odoo-direct summary reads « 2 nouveaux messages » and nothing is marked read on
the server. The scenario never locks the phone: the lock-screen form is read
from `dumpsys notification --noredact`. It restores what it changes: the
`stay_on_while_plugged_in` setting, the battery-optimisation entry of the test
app and the `adb reverse` ports.

A second device scenario, « chat actions, app killed », runs with the module
on the run's Odoo: the app killed, a message shows with three buttons;
« Reply » posts once and the author's read push clears the notification; « Mark read » reads the conversation up to the message; « 👍 »
reacts and the notification stays, « Mute 1 h » taking its place and muting for
an hour; a read in the browser clears the notification; with « Never shown »
the notification says « Nouveau message » only, with the same buttons; with the
phone's session copy broken the reply is handed to the app, which posts it once
when the handoff notification is opened; a device the module does not know gets
Odoo's payload without a message id and « Mute 1 h » as the third button.

A third device scenario, « préférences du clavardage, app fermée », runs with
module 1.6, the app in the background at level 1 and its device marked
« wait » with payload v 2. It checks that « Rien de ce serveur » shows no
message; that « Mentions et messages directs » hides a plain post of a channel
the app set to « Tous les messages » and shows a mention and a group message;
that with the inbox off a record comment does not show, except the one that
mentions the user once the record-mentions switch is on; that under
« Attendre 10 s », with a browser of the user open, a message read in the
browser within 5 s never shows and an unread one shows between 9 and 15 s;
that under « Sonner tout de suite », with the browser still open, a message
shows within 3 s; that back under « Attendre 10 s », once the browser is
closed and silent for more than 65 s, a message shows within 3 s; that
inside quiet hours the notification shows without alerting, and alerts
outside them (`GROUP_ALERT_ALL`). The open browser is imitated by what module
1.6's client patch sends: one presence on opening, then one every 60 s from a
thread while it stays open, through the bus's HTTP route that leads to the
same server code as the web client's websocket event. It then climbs through
the test door: 12 % on battery gives level 3, reason `below_two`, the
permanent notification gone, the climb job never running in a loop nor
scheduled (the phone stays on USB power) and the « En ce moment » line in the
options, captured; plugged in, level 1 and the service back; battery saver at
80 %, level 3, reason `saver`.

Battery and power are simulated by default: the door takes a broadcast of kind
`power` (`plugged`, `saver`, `pct`, or `clear`) and writes a power state that
only the `-PsyncTest` build reads in place of Android's; the scenario clears it
at its start and at its end, since a killed run would leave it otherwise.
Nothing changes battery or power for the whole phone. `--batterie-reelle`
adds the real step, for an empty test phone only: it refuses to start when the
user's own app is installed, records `low_power` and the screen-off timeout,
raises the timeout (unplugged, the phone is no longer kept awake by USB), then
`dumpsys battery unplug` and level 12 (level 3, `below_two`, the climb job
pending) and the battery saver at 80 % (level 3, `saver`). It restores, success
or failure and in this order, the power mode and `low_power` to the recorded
values, the battery (`dumpsys battery reset`) and the timeout; plugged back,
the permanent service must come back through the climb job, which is then no
longer scheduled. The recorded values are written to
`cache/mobile_sync/batterie_notee.json` before anything is touched: a run
killed before its restore leaves the file, and the next `--batterie-reelle`
run restores from it first, then deletes it, or stops when a restore fails.
`--detruire` keeps the file and names it, in its dry run too; a run without
`--batterie-reelle` leaves it and prints one line naming it.
Every restore runs even when another fails; a failed one is printed with the
command to rerun by hand and counts as one more failure.

By default these three scenarios never touch the notification shade, so they can
run on a phone that also carries the user's own apps. A notification's buttons
are read from `dumpsys notification --noredact` (« Reply », « Mark read », then
« 👍 » or « Mute 1 h »), and each action is fired at the test app through its
test door: a receiver packaged only in the `-PsyncTest` build, reachable only
with the `DUMP` permission that the adb shell holds and that an app has only
if it was granted through `adb shell pm grant`. The door
looks up the test app's own notification by its tag and sends the very
PendingIntent a finger would send (the reply text filled in as its
RemoteInput result, the content intent for an open), so the app's receivers
and the server see a real action; what is not exercised is the gesture itself,
SystemUI drawing and handling the tap, nor the lock-screen authentication
gating of the buttons (`setAuthenticationRequired`). An open goes through
`contentIntent.send()`, which relies on Android 11 background-start rules;
Android 14+ requires the sender's opt-in, to revisit for another test phone.

`--toucher-volet` puts the finger back, for an empty test phone only: buttons,
reply field and send are tapped in the shade with `input tap` and the reply
typed with `input text`. On Android 11 every node of a shade dump belongs to
SystemUI, so the package says nothing about the app: the row is tied to the
test app by the app name in its header (or in its group's header),
« ERPLibre (test) », together with the line it must show — the run's unique
token in most steps; exactly one such row must carry both, or nothing is
tapped. A tap waits for two screen dumps in a row, the second taken just before
it, that agree on the row and the node; a post after the second dump can still
move a row, which is why this mode is kept for a phone with nothing else on its
shade.

## call_infra.py — do coturn and ntfy install, check and uninstall on real machines?

One VM per course — a system, a scenario and, for the containers, an
engine — named after it: `long-call-infra-debian-dev` (Debian 13),
`long-call-infra-arch-prod` (Arch, the current image),
`long-call-infra-debian-conteneur-docker`, all created by `deploy_qemu.py`
with the download cache flags. Every product step is the
one of the menu `Deploy › Call infrastructure`, without its questions: the
answers are written in the script, and the probe, plan, install script,
firewall, host state, check and uninstall all come from
`script/todo/call_infra.py`. Each product step runs in its own ssh session,
as the menu runs each script with its own call.

Debian covers adoption and the firewall:

1. ufw is installed, `22/tcp` allowed, then ufw is enabled;
2. ntfy is first installed the old way, `install_ntfy.sh` run alone (a
   configuration without the tool's marker), and a phone account is added
   with `access_script`;
3. the tool installs both services in development mode, with a certificate
   from a local authority (`local_cert`) for the VM address, and adds its
   firewall rules: ntfy is ADOPTED;
4. the check, from this machine: `turn-udp`, `turn-tcp`, `turn-tls`
   (real allocations), `ntfy-health` (verified against the local
   authority), `firewall` and both services must be green, and the phone
   account is still listed;
5. a second install with the same answers changes nothing;
6. a REST secret is added to coturn's database with `turnadmin -s`, then a
   REST allocation and one with the check account are tried: the result is
   reported as `melange-ok` or `melange-refuse`, as information, never as a
   failure;
7. the uninstall, data included: no coturn unit, no `/etc/erplibre-call`,
   no ufw `erplibre-call` rule, the adopted `server.yml` restored as it was,
   ntfy still active with its phone account, and the tool's ports closed
   from this machine; a second uninstall finds nothing to do.

Arch covers the http path without a firewall: the menu's pacman
preparation, both services in http, the check (`turn-udp`, `turn-tcp`,
`ntfy-health`), the uninstall and its ports, then a second uninstall.

These are the development scenario (`--scenario dev`). The production
scenario (`--scenario prod`) runs on each system, on a new VM of the same
name:

1. the VM, ssh and cloud-init (Arch: the pacman preparation; Debian: ufw
   enabled after `ufw allow 22/tcp`);
2. an invented authority (`local_cert`) issues a certificate for
   `ntfy.call.exemple.test`, `turn.call.exemple.test` and the VM address,
   then a second one with another serial number;
3. the tool installs both services in production with the first
   certificate as a supplied one, behind an nginx it installs (Arch: its
   include line adopted in `nginx.conf`), and adds its firewall rules;
4. the check from this machine with the authority: `turn-udp`,
   `turn-tcp`, `turn-tls` (name `turn.call.exemple.test`),
   `private-denied`, `ntfy-health` through nginx on 443 (name
   `ntfy.call.exemple.test`), `cert-expiry`, `cert-issuer`, `firewall`
   (Debian) and both services must be green;
5. the product's deploy hook run by hand with `RENEWED_LINEAGE`, the
   second certificate placed as a fake lineage in
   `/etc/letsencrypt/live/erplibre-call/`. No ACME authority reaches a VM
   under an invented name, so the install keeps a supplied certificate,
   under which the hook leaves coturn alone and reloads nginx. The test
   then marks coturn as Let's Encrypt in the state, the record a Let's
   Encrypt install writes: the hook copies the lineage and coturn serves
   the new serial number with the same `MainPID` (SIGUSR2, no restart).
   The first certificate goes back the same way, then the state is
   restored and the fake lineage removed. nginx keeps serving the
   supplied certificate: its site reads that file, not the lineage. Every
   serial number is read from the two certificates;
6. the check again, then a second install with the same answers changes
   nothing;
7. the uninstall, data included: no nginx site, link or include line, no
   hook, no `/etc/erplibre-call`, nginx purged (the tool installed it), no
   coturn unit, the ports closed from this machine; a second uninstall
   finds nothing to do.

The Odoo servers scenario (`--scenario odoo`) runs on Debian only. It
plugs three databases of a local Odoo 18 into one coturn with the bricks
of `Add an Odoo server` and `Remove an Odoo server`, reaching each
database by its web API. The databases `call_infra_odoo_<run>_a`, `_b`
and `_c` are copies of the Odoo 18 template of `mobile_sync_odoo.py`,
whose addons path holds `erplibre_turn`; each one gets its own server on
free ports of 127.0.0.1. Every allocation goes from this machine to the
VM, with the credentials Odoo hands to a user (`join_call_ice`) or to a
guest who came in through an invitation link (`join_call_ice_guest`):

1. the VM, ssh, cloud-init and ufw, then the harness: template, three
   databases, three servers. Each database enters the report before it
   exists;
2. coturn and ntfy in development mode with a supplied certificate for
   the VM address. The ntfy exempt address is this machine's address as
   the VM sees it: the menu's proposal, the loopback address of a harness
   Odoo, is dropped and the address is typed;
3. A, the module installable but declined: a fixed account, three
   `mail.ice.server` rows, coturn in `lt-cred-mech`; the two `turn:` URLs
   allocate. A removed: rows gone, exempt address removed, and the
   credentials handed before get a 401;
4. B, the module installed by the tool: coturn switches to
   `use-auth-secret` and restarts once (its `MainPID` changes); a user and
   a guest both allocate `turn:` and `turns:`;
5. C, the module installed, on the same coturn: no restart (same
   `MainPID`), B and C both allocate; then the check of the menu, its
   `turn-*` lines under the check secret and `odoo-1`, `odoo-2` under each
   Odoo's own secret;
6. B added again: a new secret, B allocates with its new credentials, and
   those handed before the rotation still allocate (the old secret's
   grace), without a restart;
7. C removed: B still allocates, C's credentials get a 401 and its secret
   is gone from coturn's database, the exempt address B shares stays;
8. A without the module again: refused for the mode, the host unchanged;
9. B removed (the module stays installed), the uninstall, data included;
   the harness servers are stopped and their databases dropped with their
   filestore, even after a failure. `--detruire` drops the
   `call_infra_odoo_*` databases a killed run left in its report, then
   destroys the VMs; when no report names a VM any more, it drops the
   databases alone, after the same « OUI » confirmation.

The containers scenario (`--scenario conteneur`) runs on Debian only, one
course per engine, each on a new VM: `docker`, `podman` (Podman as root)
and `podman-rootless` (Podman under the `erplibre-call` account), the three
by default, one with `--moteur docker|podman|podman-rootless`. Each course
takes the menu's path with the method « containers »:

1. the VM, ssh, cloud-init and ufw; no engine on the host, so the menu
   offers the distribution's packages (`engine_offer`), and the test
   accepts; the install records them in the state (`@@ENGINE_PACKAGE`);
2. coturn and ntfy in development mode in their containers, with a
   supplied certificate for the VM address, then the check from this
   machine: real TURN allocations over udp, tcp and TLS, ntfy's health,
   and both containers running under the uid the state records. coturn's
   database and ntfy's user database belong to the state's account, never
   to a subordinate uid of a user namespace;
3. Docker only: the REST secret replay of the development scenario, while
   coturn 4.18 still runs fixed accounts, as information;
4. a first invented Odoo server (only coturn's side of « Add an Odoo
   server », through `odoo_add_script`) switches coturn to secret mode:
   the container is recreated once, and a REST allocation with that
   server's secret succeeds. A second one recreates nothing: the
   container's start date stays the same. Under the first secret, a
   relay toward a private address is granted, as development allows;
5. the deploy hook run by hand on a fake lineage, as in production: it
   sends SIGUSR2 to `erplibre-call-coturn`, the container keeps its PID,
   and coturn serves the new certificate;
6. the VM is rebooted: both containers run again, brought back by
   `docker.service`, by `podman-restart.service`, or for rootless Podman
   by the account's own `podman-restart.service` and its linger;
7. a second install changes nothing; with ntfy's container stopped by
   hand, a third goes through `up -d` over the containers already there
   and ntfy runs again; the uninstall, data and the tool's additions
   included, leaves no container, image, volume, compose file,
   account or engine package, and the ports are closed from this machine;
8. the `podman` course then installs coturn alone in production on the
   same VM, with a supplied certificate and TURN over TLS on 443: 443 is
   held by `turnserver` under a non-root uid; the production check (relay
   toward a private address refused included), then the uninstall.

The migration scenario (`--scenario migration`) runs on Debian only: coturn
and ntfy from packages in development mode, one database of a local Odoo 18
plugged with `erplibre_turn` (its name ends in `_a`, its run identifier is
its own, `--detruire` drops it like the others) and a phone account. The
host then moves to containers under Podman as root: no Odoo server has to
be plugged again, the `turn_secret` rows are identical, the check is green,
the Odoo still relays through its own ICE list, and the phone is still
listed by the container's CLI. Back to packages: done when the host has no
ntfy binary older than the image, otherwise refused as designed
(`call_infra_ntfy_downgrade`), and the Odoo still relays. The Odoo is
removed, then the uninstall; the database is dropped even after a failure.

Docker Hub limits anonymous pulls. An image refused by that limit
(`@@PULL_FAILED <service> rate-limit`) stops the course with the verdict
`limite-registre`, printed « limite du registre, réessayer plus tard »: it
is neither green nor a failure, and the run exits with 2 when nothing else
failed.

```
./long_test/call_infra.py                  # Debian, then Arch, each scenario
./long_test/call_infra.py --distro arch    # one system
./long_test/call_infra.py --scenario prod  # one scenario
./long_test/call_infra.py --scenario odoo  # the Odoo servers, Debian
./long_test/call_infra.py --scenario conteneur --moteur podman-rootless
./long_test/call_infra.py --scenario migration   # packages ↔ containers
./long_test/call_infra.py --courses debian:dev,arch:prod   # a list
./long_test/call_infra.py --courses debian:conteneur,arch:dev --paralleles 2
./long_test/call_infra.py --paralleles 3   # the nine courses, three at once
./long_test/call_infra.py --dry-run        # the plan, nothing created
./long_test/call_infra.py --garder --distro debian --scenario dev  # keep it
./long_test/call_infra.py --detruire       # undo the last run
```

`--courses` names a list of courses, `system:scenario[:engine]` separated
by commas; `tous` stands for every value of a field, and an omitted engine
means the three engines, as `--moteur` does. A course named twice runs
once. It replaces `--distro`, `--scenario` and `--moteur`, which still
work. One report covers every course of the launch.

The courses run one after the other by default. `--paralleles N` runs up
to N at once, longest first, inside this one process: it holds the
long-test lock (another long test running refuses the launch), and every
VM of every course goes to the same report. N is capped to the VMs the
host can hold (2 GiB of RAM and 6 GB of written disk each, the margins
counted once); more vCPUs than cores only warn, because every course then
slows down. Each VM writes its own `~/.ssh/config` entry under one lock,
the Odoo 18 template and the local Odoo servers of the `odoo` and
`migration` courses are prepared one harness at a time, and each server
gets a folder named after its database. Ctrl-C ends the launch: a course
run in the main thread stops with it, courses running in parallel are
abandoned where they stand, and the local Odoo servers, started in their
own session, keep running. `--detruire` undoes the VMs and Odoo databases
already in the report and stops those servers; a VM still being created
at that moment can stay outside the report.

Several courses at once share one sudo authorisation: each course runs
its own `deploy_qemu.py`, which may go through sudo, and several password
prompts on one terminal would mix. Before the first course leaves, outside
root and when sudo exists, `sudo -n true` checks whether the token is
already valid; otherwise `sudo -v` asks for the password once, explaining
why. A refusal (wrong password, Ctrl-C, no terminal) does not stop the
launch: the courses then run one after the other, each prompt on its own.
While they run, a background thread renews the token every 60 s with
`sudo -n -v`, silent when it fails. The plan (`--dry-run`) asks for
nothing.

The plan (`--dry-run`) and the long-test menu show the estimated total
duration: each course takes the first free place, in launch order. A
course's duration is the `duree_s` of the latest report where it was
green, otherwise the order of magnitude of `DUREES_SCENARIO` in the
script (dev 25 min, prod 35, odoo 50, conteneur 40, migration 55); the
output says how many durations come from each source.

A VM that a previous report still names (kept by `--garder`, or left by
an interrupted run) makes the next launch refuse until `--detruire`.
`--garder` keeps the VM of ONE course: it is refused with several. The
long-test menu asks which courses first: Enter keeps all of them, a
number runs that one with its `--distro`, its `--scenario` and, for a
containers course, its `--moteur`, and the entry after them takes
several numbers and passes them as `--courses`. For several courses it prints the
estimated total for one to four at once and asks how many, 1 by default,
passed as `--paralleles`. Only running one course for real offers
`--garder`.

Each run's log is a `<scenario>-<system>.log` in the run's sub-directory,
`conteneur-<engine>-debian.log` for a containers course; the secrets the
scripts print (ntfy's admin password, the check account key, the phone's
ntfy token) are masked there. With several courses at once, each line of
the screen and of the launch log carries its course's label. The
report gives a verdict per system and scenario, `OK`, `ECHEC(<first
failed step>)` or `limite-registre`, with each step, its duration
(`duree_s`), the check lines and, for the hook, the expected and served
serial numbers.

## mobile_bench_smoke.py — does the mobile test bench hold, from database to login?

The lifecycle of the bench's Odoo, on real PostgreSQL databases and a real
Odoo 18, with no phone and no adb: export `erplibre_mobile_chat` from
`ERPLibre/18.0_mobile_chat`, build the `mobile_bench_tpl` template when it
is missing or stale, copy `mobile_bench` from it, start Odoo, log in over
JSON-RPC as `bench_peer`, reset the database, log in again, then drop both
databases — even after a failure. It prints the time of each step.

It needs a checkout that holds `odoo18.0/` (a git worktree has none), named
by `--root`; the code that runs stays the one of the checkout holding the
script. It refuses to start when `mobile_bench` already exists or when
something listens on the bench's Odoo port.

```
.venv.erplibre/bin/python long_test/mobile_bench_smoke.py --root <checkout>
```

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
