
# long_test — tests that create real machines

These are not unit tests. They create virtual machines, install systems on
them, and take hours. They live here and **not** in `test/`, which the unit
runner sweeps: `./script/test/run_unit_test.sh` must stay runnable in seconds
on any machine, including one without virtualisation.

The two depth descents run from the menu — `TODO › Execute › Test ›
Long tests`. The two confrontations run **directly**: the menu does not
carry them, and one of them cuts this machine's network.

## lima_confront.py — the backend nobody has ever run

The Lima backend was written with no machine to test it on. Its unit tests
hold what it COMPOSES and what it PARSES, not what `limactl` does with any of
it. It therefore declares itself unproven, and this script is what will lift
that mention — not a code review.

Four questions, none deducible from the code: which SHAPE the inventory
answers in, whether it carries anything that could PROVE an identity, whether
a compound command really survives the exec channel, and whether the rendered
configuration actually starts.

It exits 20 — dependency absent — where `limactl` is not installed.

```
./long_test/lima_confront.py              # the four questions
./long_test/lima_confront.py --dry-run    # what it would do, nothing done
./long_test/lima_confront.py --detruire   # remove the trial instance
```

## egress_confront.py — the forward chain nobody has ever tried

The egress rules are tested on what they COMPOSE, and real `nft` accepts the
rendered file. None of that says the FORWARD chain catches what a container
emits: a lock hooked to the host's own output lets container traffic straight
through, and the rules read as complete while data leaves by the window.

Three questions: whether a NAMED destination is reachable from inside a
container, whether one OUTSIDE the list is refused, and whether that refusal
survives a restart of the container engine — which writes its own rules on
start-up.

**The ground is a disposable Lima instance**, and that is the default. The
ruleset loads with `policy drop` on output and forward into the tables of
whatever machine hosts it: on the host, an ssh session drops with everything
else, including the one reading the output. The instance carries all of it,
the host risks nothing, and `--detruire` removes it.

`--terrain hote` keeps the older way, for a machine already decided to be
disposable. It asks for a typed `OUI` before loading, and **that refusal stops
the trial**: with no rules, the probes measure an ordinary machine and answer
« passes » twice, which reads as a conclusive confrontation. `--dry-run`
renders the file and loads nothing.

**What made it inconclusive was the trial, not the chain.** It aimed at two
documentation addresses, and neither answers: both probes returned the same
exhausted timeout. Two listeners now ANSWER, alike but for their address, on a
network separate from the prober's so the traffic crosses forward. The verdict
is then a DIFFERENCE, and it reads without interpretation.

The exit codes, and the vocabulary is closed: `0` the trial went all the way,
`20` the tooling is missing and nothing was attempted, `30` something stopped
it before it measured — a refusal to load, listeners that do not answer.
Confusing `0` and `30` would read « conclusive » over a trial that confronted
nothing.

```
./long_test/egress_confront.py                  # inside a Lima instance
./long_test/egress_confront.py --terrain hote   # HERE, and it cuts egress
./long_test/egress_confront.py --dry-run        # what it would do
./long_test/egress_confront.py --detruire       # remove the ground
```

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
./long_test/mobile_sync.py --garder            # keep databases and servers
./long_test/mobile_sync.py --detruire          # drop templates and cache
```

It checks the mobile repository first — absent, without `node_modules`, Node
older than 22, or a test kit of another API — and says what to do. The first
run builds one template database per version (a few minutes); the next ones
copy it, and the whole suite takes about 30 seconds. A report with no test,
or no test for one version, fails: a path resolved wrong must not pass for a
green run.

`--appareil` plays four screens on the phone, against the same servers: the
target picker, the banner of a date changed on the server, typing during a
pull, and the dated note made from the calendar. They run in a separate app,
`ca.erplibre.home.synctest`, built by `-PsyncTest` from a development bundle
and cleared for each version; the user's own app is never touched. The phone
must be unlocked, with USB debugging allowed. A failure keeps a screenshot in
the run's directory, `cache/mobile_sync/runs/`.

A run kept by `--garder` is stopped and swept by the next run, or by
`--detruire`. Exit codes: 0 all green, 1 tests failed, 2 a prerequisite is
missing, 3 the infrastructure failed.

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

## setops_banc.py — does the engine hold on a disposable cluster?

The Set-OPS engine is driven from TODO's menu, and its gestures are guarded
there. Nothing says they hold against a real cluster, from the golden template
to the razing.

**The terrain is named, not guessed.** `deep_proxmox.py` serves development; the
real case is a cluster one owns. The bench takes a terrain as an argument so the
same trial serves the rehearsal and then the real case — and it touches no lab:
it lays down ITS bridge and ITS API user, and modifies neither.

**One floor is enough**, and the shallowest is the right one: a nested Proxmox
is a Proxmox, and each floor deeper runs 15 to 30 times slower. The bench tries
the engine, not the nesting.

**Two repositories, not one.** The engine reaches its cluster through the vault
of an UNDERLAY, at the hoster, and refuses without the link that names it — so a
bench with a single repository cannot materialise a VM. The bench lays down a
sibling pair, `SITE-…` for the fabric and `OPS-…` for the plan, and mounts both
through the two links the engine reads BY THEIR PATH — its playbook looks at
neither `SETOPS_UNDERLAY` nor `SETOPS_INSTANCE`. It refuses if either name is
already taken, a dangling link included: that link is an operator's, and
replacing it would aim their next gesture at the bench's ecosystem, whose razing
destroys everything the inventory names. It also poses one vault key per
repository, and undoes both LAST: a key opens the vault that carries the token,
and the token is what joins the cluster.

**The plan is activated surgically.** The shipped model declares every server
`planifie`, and the inventory files as active only what says exactly `actif` — a
plan copied without that flip yields an inventory with no active host, and the
materialising and the razing then both exit zero having done nothing, which
reads as a success. The bench flips one attribute of one line and renders the
rest of the file as it stands, comments included.

**Two passes, and they do not prove the same thing.** The first carries the token
through the ENVIRONMENT, which the engine's playbook accepts as a fallback: it
validates the CLUSTER. The second seals it in the bench ecosystem's vault and
replays the loop through TODO's own doors: it validates TODO'S PATH, whose
runner deliberately passes no `PROXMOX_*`.

Exit codes, and the vocabulary is closed: `0` the trial went all the way, `20`
the tooling is missing and nothing was attempted, `30` something stopped it
before it measured, `40` the loop went all the way — built, deployed, razed —
but the engine's own acceptance recipe, which closes its rebuild, did not hold.
The recipe that failed is named; a failure that comes before the engine's
`=== ETAPE valider` mark is a build failure and stays `30`.

**A refusal carries the CAUSE, not the stack.** When a gesture of the engine
fails, each level of `make` piles its own error on top; keeping the end of its
output returns that pile — "Error 2" three times — and says nothing of the task
that failed, cutting the cause in half when it barely overruns the window.
Ansible prints its cause on a `fatal:` line, and that line is what the bench
keeps, trimmed from the head since the message of such an object comes early.
Where there is no such line — a script's refusal — the tail is the right
fallback, and that is what is kept.

**Every step leaves its output, green or red.** A green step says nothing of
itself, and what it did exists only at the moment it does it: keeping only the
failing output means replaying an hour-long loop to answer "what did it lay
down, exactly". The bench therefore drops one file per pass and target under
`~/.erplibre/longtest/journal/`, overwritten each run — the count of files
follows the plan, never the count of sessions, and a journal that piles up ends
up unread. It says where before starting, not after, since the loop lasts an
hour. The file is `0600` inside a `0700` folder and the mode is RE-IMPOSED on
every write, because the mode protects what the bench could not name: it knows
only the secrets IT laid down, and a list of values to strip is incomplete by
construction. The token it does know is stripped as well — the two defences add
up, they do not replace each other. A lost journal does not lose the run: it is
said, and the step goes on.

**What is posed today are the DECISIONS, and they are all guarded** —
prerequisites said before anything is created, the terrain, a free bridge, the
shape of the token, the order of the undoing, the footprint. The verbs that
create need a cluster to be proven, so a real run refuses and says so rather
than running code nothing has checked.

The menu of long trials offers it too, and the confirmation comes from the
same place as the others: the plan asks nothing, since it creates nothing, and a
prompt one learns to confirm without reading protects nothing the day it counts.
The terrain can be NAMED there — the bench deduces the last floor the lab laid,
which serves the rehearsal, while a cluster one owns is designated.

```
./long_test/setops_banc.py --dry-run          # the plan, nothing created
./long_test/setops_banc.py --detruire         # undo what was laid down
./long_test/setops_banc.py --terrain <alias>  # a cluster one owns
./long_test/setops_banc.py --passe env        # token through the environment
./long_test/setops_banc.py --batir-gabarit     # build the template if absent
./long_test/setops_banc.py --planifier 02:30   # every night, user timer
./long_test/setops_banc.py --rapport           # the last launch's report
./long_test/setops_banc.py --deplanifier       # remove the nightly launch
./long_test/setops_banc.py --garder-la-flotte  # last pass leaves its fleet up
./long_test/setops_banc.py --erplibre ssh      # add the ERPLibre host (P14)
```

**The token's secret crosses memory only.** The cluster shows it once, at
creation, and never again. It goes to two places — the environment of a gesture,
or the tool that encrypts it, reached through standard input — and to nothing
else: written in clear and encrypted afterwards, it would stay in the freed
blocks and in any backup taken between the two gestures. Anything the bench
prints or logs is redacted first, and the command line never carries it, since a
command line is readable in the machine's process table by any account.

**The tenant's secrets are forged, not asked for.** The engine's base model
declares none, and each of its roles asserts its own non-empty: the deployment
stops on the name of a secret without saying who should have posed it. The bench
forges them and seals them in the TENANT's vault, which is not the hoster's —
the latter carries the token and wins where both are read, the former carries
what its roles demand and never leaves its repository. A SHAPE is forged, not a
length: the assertion measures only a length, so a random string where a role
presents an ssh key passes it and fails three roles later, on a message about
the key format that says nothing of its origin. A shape the bench cannot forge
makes it refuse BY NAME rather than seal something at random.

**A vlan-aware bridge separates, it does not route.** The tenant's hosts come up
with a tagged NIC in a broadcast domain where no address answers: their gateway
stays mute, they reach only their neighbours under the same tag, and the failure
looks like a firewall. So the bench poses one ROUTED interface per zone, and it
does not compute which — the engine derives each zone's tag and gateway from the
plan's single index, and the bench reads them from the GENERATED inventory. A
second derivation written in the bench would diverge the day the engine's rule
changes, and the bench would then route domains where nobody lives. A host
missing one of the three values refuses the whole read: routing one zone out of
two leaves half the fleet unreachable, and nothing in the inventory says which.

**The bridge's stanza is judged before anything is created, because it alone
says what a reboot brings back.** The pose replays `ifup` or its fallback on
every launch, and the bridge comes up for THAT run; but it never writes over a
stanza already declared. A stanza that lacks the address, the fixed hardware
address or the VLAN filtering therefore survives every launch, and drops the
bridge again at the terrain's next reboot. A stanza not declared yet passes:
the pose will write it. Once posed, the bridge must also CARRY its address and
its hardware address, not only be up and filtering — `ifup` can return 0 and
leave it without an address, and the fallback swallows a failed
`ip addr add`.

**The golden template is required after the pose, and the bench builds it only
when asked and only when it is absent.** The engine's procedure installs it from the ISO on purpose: `genericcloud` ships
configured for the legacy PCI chipset, and converting it afterwards does not
change a setting — it replaces the virtual hardware under a system that believes
it knows its own. Predictable interface names derive from the PCI path, so the
machine loses its network; disk paths move; each of the failures that follow
looks like something other than its cause. A machine is born `q35` or it will
never be so cleanly. The bench therefore MEASURES: is a VM of the declared name
there, is it converted to a template, and does it carry the hardware the
procedure requires — the very check the procedure calls "the last moment when the
correction is free". A missing key counts as non-conforming, because the
configuration only prints what differs from the default and the defaults are
exactly what the procedure refuses. Every refusal names the procedure: a
template that is there but wrong is not repaired by the bench, it is
reinstalled.

With `--batir-gabarit`, an ABSENT template is built without a screen:
debian-installer boots straight from its kernel and initrd, its answers slipped
INTO the initrd, and the VM is born `q35` with OVMF. Cloud-Init then gives it
the account and key every clone inherits — the engine lays none at cloning.
Before the engine's cleanup the bench checks what the procedure has verified
before hand-over — an ext4 root alone, no swap, an EFI boot, the packages the
engine takes over from — and, before conversion, the virtual hardware. It does
not play the engine's `preparer-modele` and `verifier-modele`: the first
requires an artefact server and a resolver that the bench's site plan does not
declare, and the second judges what the first laid down. A failed build removes
its draft, since a VM of the template's name that is not a template would
refuse every later launch; the name is checked first, and a template is never
removed. What was built is then measured by the same reader as a template the
operator built, never on the build's word.

It is required AFTER the site is posed, and not among the prerequisites,
because the template is an artefact OF the site: the preparation the engine
applies to it demands an artefact server and a resolver that the SITE's plan
declares, and the site exists only once posed. Requiring it first would refuse
on the opening round what only that round makes possible. The state is READ
again on the cluster at that point, never carried over from a measure taken
before the pose — in between, the operator may have built it. A refusal there
leaves the pose standing, which `--detruire` takes back, and answers "not
conclusive" rather than "nothing was attempted": the loop is what did not run.

The tenant's placement — the file the cloning reads to know WHERE it lands —
names the template's VMID, so it is written at that same moment. A VMID taken
from anywhere else, the first FREE one of the range for instance, is free
PRECISELY because the template occupies the one before it; the engine then
refuses on "no node holds the template", and nothing says the number came
from there.

**The terrain is reached as an ordinary account, and that decides everything.**
A hypervisor's tools live in `/usr/sbin`, which a non-interactive ssh session's
PATH does not carry, and its cluster daemon only talks to root. Played without
elevation, a command does not say "refused": it says "command not found", or
complains about its communication channel — a diagnosis that sends you looking
for a broken daemon where there is only an account without rights. The bench
measures once whether the session is already root and whether `sudo` answers
WITHOUT a password: a session with no terminal cannot type one, and an
interactive sudo does not fail, it WAITS until the deadline. Every command then
carries that decision, and the executor refuses to run anything without one.

**The loop is the engine's own, not a recomposition of its pieces.**
`reconstruire` chains the flows, the fleet's creation, the wait, the socle's
bootstrap and then the layered deployment. The order matters there: without the
flows FIRST, the derived-rules directory is empty and the socle lays a firewall
that denies by default WITH NO RULE AT ALL — the fleet comes up, ssh answers
from administration, and everything else is a wall, a failure that shows up
neither at creation nor in an exit code. So the bench calls the target and reads
its verdict; it does not re-sequence the steps, which is how it would drop that
one the day the engine adds another.

**The acceptance recipe is replayed after a first backup.** `reconstruire` ends
with the engine's acceptance recipe, which restores a snapshot of every backed-up
host — and a fleet just born has none, its timer running at night. The bench
therefore ADDS two engine targets after it, removing nothing:
`sauvegarder-maintenant`, then `valider`. The replayed recipe judges the same
fleet more completely; when it holds, it replaces the earlier recipe failure,
which is still printed. For that recipe to have something to judge, the bench
adds a backup target (`backup-01`, the host `client_backup` aims at) and the
public half of the backup key it forges, and names its bootstrap account after
the mailbox the mail recipe writes to — the only person account the engine
creates. Restoring a previous incarnation stays switched off: the bench's fleet
is always born new. So does the report the backup target sends to monitoring,
which the bench does not lay down: the replayed recipe restores a snapshot
itself, which is stronger than reading metadata. Finally, the bench turns on
TLS for internal delivery on the sender side, as a tenant does in its
`group_vars`: the mail store requires it on its LMTP port, the shipped model
does not set it, and without it no message reaches a mailbox.

**The bench exposes a federated identity, so the HTTPS recipe judges
something.** The shipped model exposes no application: the recipe reads the
virtual hosts the edge serves, finds none under the internal domain, and passes
on an empty list. The bench therefore adds Keycloak, the service every exposed
application presumes, exposed itself through the edge under the internal
domain, federated to the directory the model already carries, and placed in
the directory's zone. Its PostgreSQL database sits on the same host, declared
the way the role resolves it, and the database server accepts the tenant's
supernet — the role's default network does not contain it. On the same host
the bench exposes a Forgejo forge declared as an OIDC client of the identity:
in SQLite, the engine's dependency contract asks it for nothing but the edge,
which the model already carries. The host's size is capped at two cores and
4 GiB: the engine sums the cores of a host's roles, and the five it would
derive exceed a whole nested terrain. The engine's own plan validators, and
its proof that every OIDC return address aims at an exposed name, judge what
the bench writes. Last, every host that holds state carries `client_backup`, the
directory's included: the engine proves it of the plan, and the replayed
recipe restores each one — for the directory, it also checks that the restored
LDIF replays. A green recipe is not enough: the engine answers "not
applicable" or "to be confirmed" when it cannot conclude, which is fair at
an operator's but not on a fleet the bench just raised with everything those
checks need. The bench therefore demands "OK" from the HTTPS, identity,
OIDC-client and directory-account verdicts — those the engine's recipe knows
how to render — and a missing one counts as a recipe that did not hold.

**The bench adds observability, so the metrics recipe judges every target.**
Prometheus, Loki and Grafana share one host, capped at two cores and 3 GiB:
Prometheus accepts only the loopback, where the co-located Grafana reads it.
Their presence switches on the metrics exporter and the log agent on every
host, and Grafana is exposed through the edge as a second OIDC client of the
identity — the clients' file is now derived from the registry, one per exposed
application whose role names an OIDC client. Prometheus scrapes a role's
exporter as soon as its group is in the plan, while the role lays it down only
when its secret exists: the bench seals that secret, otherwise the target
stays down. The bench demands "OK" from every verdict the engine's recipe
declares. Last, the fleet speaks TLS end to end like a real tenant's: the
database, the metrics and the logs switch by pairs, both ends of a link
together — one end alone talks clear text to the other, which waits for a
handshake.

**The bench adds supervision, so health reports are judged too.** Icinga, its
web console and the identity gateway in front of the console share the
observability host: the console listens on the identity's port, and only
Icinga adds the package repository it needs. Their presence switches on the
health report on every host and gives the backup repository back its report
to monitoring. Each secret the plan's roles read is sealed — a missing one
rarely fails its role, it fails the first login. To fit a nested terrain,
every host that declares no memory is brought down to the engine's floor: it
derives a 20 % margin above the sum of a host's roles, and on a terrain that
carries the whole fleet those margins add up. And nothing is taken back: each
host's balloon floor (`memoire_min`) equals its memory. Such a terrain crosses
the threshold where Proxmox reclaims guest memory; its huge pages give it
almost nothing back, while the guest is left with a fraction of its own.

**Every pass proves disaster recovery.** Once the replayed recipe holds, the
bench backs up, razes every host but the backup target, and rebuilds with
restoration on. The backup target is kept because its repository IS the data:
razed and redeployed first, it would answer "no repository", which the engine
reads as a first life, and everything would come back empty without a
failure. The engine judges and the bench demands: every data set must read
`restaure`, every witness IDENTICAL or CONFORMING, and the certificate
authority's root must keep its fingerprint — "not applicable" is not a
recovery. Restoration goes back off whatever happens, and the recipe is
replayed on the restored fleet.

**The bench runs without anyone watching.** A real launch refuses while
another long test runs: two launches would lay the same bridge and raze the
same fleet. Each launch leaves `banc-rapport.txt` beside its step journals —
its time span, its code, every verdict of each pass, and the tail of its
output, which carries the cause — so a night's launch reads the next morning
with `--rapport`. `--planifier HH:MM` lays a user systemd timer that runs the
bench every night with `--batir-gabarit`, on the terrain frozen at scheduling
time; a user timer, because the bench runs with the operator's keys and
vaults. Without `loginctl enable-linger`, it only runs while a session is
open, and that choice stays the operator's.

**The fleet lives behind the terrain, so the bench hands ssh the jump.** The
fleet's addresses are those of the internal network the bench laid, and the
station does not route to them: the wait that pings the fleet would run its
whole deadline and then call it unreachable, while it answers and the terrain
reaches it. The jump goes into `ANSIBLE_SSH_ARGS`, APPENDED to the `ssh_args`
the engine's own configuration declares — read there, never copied here, since
posting the jump alone drops the engine's key-only restriction and a host that
asked for a password would hold the deadline instead of failing at once.

The bootstrap derives ITS hosts from the plan — the certificate authority first,
then what enrols with it — so the bench reads that list instead of writing one.
Two hosts of the shipped model are therefore activated, and the rest of the fleet
stays planned: `reconstruire` only creates the VMs of ACTIVE hosts.

**The bench declares the bootstrap resolver, because the model declares none.**
Capturing the template EMPTIES `/etc/resolv.conf`; the socle writes it at
deployment from the `dns_amorcage` input, before the first `apt`. Without that
input the task is skipped, and the apt cache then fails without a word about
the name it could not resolve. The bench reads the address the terrain itself
resolves through — LOOPBACK EXCLUDED, since a local resolver's address sends
the fleet back to itself — and declares it in a group_vars file of its own,
numbered after the model's so that it adds rather than rewrites.

The plan announces what each step costs, and **says when a duration is only
announced**: ~30 s for the bridge, ~10 s for the token, ~25 min for the golden
template when it is built (~5 s to measure it otherwise), then per pass ~5 s for each of the two inventory gestures — both
measured — and, still to be timed, ~45 min for the reconstruction and ~2 min for
the razing. A plan that gave both in the same tone would promise a time nobody
has clocked.

## Starting from a host you already have

The three scripts take `--hote`. Creating a head VM to host a hypervisor you
already own costs five minutes *and* one level of nesting — that is, slowness,
which is the very thing being measured.

```
./long_test/deep_proxmox.py --hote root@203.0.113.5      # an existing Proxmox
./long_test/deep_qemu.py --hote erplibre@203.0.113.7     # an existing libvirt host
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
