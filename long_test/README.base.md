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

<!-- [fr] -->
# long_test — des tests qui créent de vraies machines

Ce ne sont pas des tests unitaires. Ils créent des machines virtuelles, y
installent des systèmes, et durent des heures. Ils vivent ici et **non** dans
`test/`, que le lanceur unitaire balaie : `./script/test/run_unit_test.sh`
doit rester lançable en quelques secondes, sur n'importe quelle machine, y
compris sans virtualisation.

Les deux descentes se lancent depuis le menu — `TODO › Execute › Test ›
Tests longs`. Les deux confrontations se lancent **directement** : le menu
ne les porte pas, et l'une d'elles coupe le réseau de cette machine.

## lima_confront.py — le backend que personne n'a jamais lancé

Le backend Lima a été écrit sans machine pour l'éprouver. Ses tests unitaires
tiennent ce qu'il COMPOSE et ce qu'il ANALYSE, pas ce que « limactl » en fait.
Il se déclare donc non éprouvé, et ce script est ce qui lèvera la mention —
pas une relecture.

Quatre questions dont aucune ne se déduit du code : sous quelle FORME
l'inventaire répond, s'il porte de quoi PROUVER une identité, si une suite de
commandes traverse vraiment le canal d'exec, et si la configuration rendue
démarre.

Il rend 20 — dépendance absente — là où « limactl » n'est pas installé.

```
./long_test/lima_confront.py              # les quatre questions
./long_test/lima_confront.py --dry-run    # ce qui serait fait, rien de fait
./long_test/lima_confront.py --detruire   # retirer l'instance d'essai
```

## egress_confront.py — la chaîne forward que personne n'a jamais tentée

Les règles de sortie sont éprouvées sur ce qu'elles COMPOSENT, et le vrai
`nft` accepte le fichier rendu. Rien de cela ne dit que la chaîne FORWARD
attrape ce qu'un conteneur émet : un verrou accroché à la sortie de l'hôte
laisse passer le trafic d'un conteneur, et les règles affichent complet
pendant que la donnée sort par la fenêtre.

Trois questions : une destination NOMMÉE est-elle joignable depuis un
conteneur, une destination HORS LISTE est-elle refusée, et ce refus survit-il
au redémarrage du moteur de conteneurs — qui écrit ses propres règles à son
démarrage.

**Le terrain est une instance Lima jetable**, et c'est le défaut. Le jeu de
règles se charge en `policy drop` sur output et forward dans les tables de la
machine qui l'accueille : sur l'hôte, une session ssh tombe avec le reste, y
compris celle qui lit la sortie. L'instance porte donc tout, l'hôte ne risque
rien, et `--detruire` la retire.

`--terrain hote` garde l'ancienne voie, pour une machine dont on a décidé
qu'elle est jetable. Elle demande un `OUI` tapé avant de charger, et **ce
refus arrête l'épreuve** : sans règles, les sondes mesurent une machine
ordinaire et rendent deux fois « passe », ce qui se lit comme une
confrontation concluante. `--dry-run` rend le fichier et ne charge rien.

**Ce qui la rendait non concluante était l'épreuve, pas la chaîne.** Elle
visait deux adresses de documentation, et ni l'une ni l'autre ne répond : les
deux sondes rendaient le même délai épuisé. Deux écouteurs RÉPONDENT
maintenant, à un adressage près identiques, sur un réseau séparé de celui du
sondeur pour que le trafic traverse forward. Le verdict est alors une
DIFFÉRENCE, qui se lit sans interprétation.

Les sorties, et le vocabulaire est clos : `0` l'épreuve est allée au bout,
`20` l'outillage manque et rien n'a été tenté, `30` quelque chose l'a arrêtée
avant qu'elle mesure — un refus de charger, des témoins qui ne répondent pas.
Confondre `0` et `30` ferait lire « concluant » sur une épreuve qui n'a rien
confronté.

```
./long_test/egress_confront.py                  # dans une instance Lima
./long_test/egress_confront.py --terrain hote   # ICI, et ça coupe la sortie
./long_test/egress_confront.py --dry-run        # ce qui serait fait
./long_test/egress_confront.py --detruire       # retirer le terrain
```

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

Le clone vient du dépôt **publié**, sur la branche demandée (`master` par
défaut). C'est voulu : le test mesure ce qu'un utilisateur reçoit, pas ce
qu'un checkout local contient. À dire avant de lancer : un correctif encore
sur une branche non fusionnée n'est *pas* dans la VM, et le test échouera sur
ce que ce correctif répare.

## install_erplibre_home.py — ERPLibre Home tourne-t-il sur chaque distribution ?

Une VM par version de distribution, l'une après l'autre : Ubuntu 24.04, 25.10
et 26.04, Debian 13, Fedora 44 et 45, AlmaLinux 10, Rocky Linux 10, openSUSE
Leap 16.0, et les deux roulantes, Arch Linux et openSUSE Tumbleweed. Les
systèmes que GNOME 45 à 51 n'atteint pas — Debian 12, les reconstructions
EL9 — et ceux sans chemin de bureau GNOME — NixOS, Proxmox — sont listés
`UNSUPPORTED` et n'ont pas de VM.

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
   que journald écrive), l'extension reste ACTIVE, la détection propre au
   programme du deck, `erplibre_streamdeck.dbus.available()` lancée par
   `.venv.streamdeck` sur le bus de la session, trouve `TileWindow` dans
   l'introspection de l'extension (`deck-detects-extension`), et une
   seconde exécution ne change rien, unité et réglages compris ;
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

L'ouverture de session automatique n'appartient qu'à la VM. Ce test écrit
les clés d'autologin du gestionnaire de connexion (`AutomaticLogin` de GDM,
`DISPLAYMANAGER_AUTOLOGIN` d'openSUSE) dans chaque VM qu'il crée ;
`install_erplibre_home.sh` et ce qu'il source ne les écrivent jamais,
puisqu'il tourne sur le poste même de l'utilisateur, où une ouverture
automatique ouvre la session sans mot de passe. Un test unitaire,
`test/test_install_erplibre_home.py::LAutologin`, tient cette règle.

Les VM n'ont pas d'USB. L'étape 2 prouve que la règle udev est écrite et
porte `uaccess` et `0fd9`, pas que `uaccess` donne à l'utilisateur de la
session l'accès à un deck branché : aucun deck, réel ou émulé, n'atteint
les VM de ce test, si bien que cet accès reste non prouvé ici.
`usb_passthrough.py`, plus bas, passe un deck émulé à une VM à lui, sans
l'installation d'ERPLibre Home.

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

## qemu_memory.py — la RAM d'une VM allumée bouge-t-elle, par le ballon puis par virtio-mem ?

Une vraie Debian 13 (l'image `generic`, noyau standard) est déployée par
`deploy_qemu.py` avec un ballon et un périphérique virtio-mem : 2 Gio au
démarrage, 3 Gio de RAM de démarrage (le plafond du ballon), 6 Gio
atteignables VM allumée. Chaque étape passe par ce que le menu lance —
`live_memory_state`, `live_memory_plan`, `hw_plan`, `build_want` dans
`qemu_hardware.py` — et non par une copie de leur logique ; seule la
confirmation est sautée :

1. **deploy** : la VM est créée, nommée au rapport avec son UUID, et
   répond en ssh ;
2. **xml** : `maxMemory` 6 Gio à un emplacement, une cellule NUMA de
   3 Gio, le virtio-mem de 3 Gio (bloc 2 Mio, rien de demandé), le ballon
   virtio ;
3. **guest** : le pilote `virtio_mem` de l'invité tient le périphérique,
   et `auto_online_blocks` met en ligne la mémoire ajoutée ;
4. **stats** : la période de collecte du ballon, armée, publie les
   compteurs de l'invité ; `MemTotal` fixe la réserve du noyau ;
5. **plug** : 2 → 5 Gio, le ballon dégonflé d'abord, puis 2 Gio
   branchés ; `<current>` est suivi jusqu'à la taille demandée, la
   définition la garde, et le `MemTotal` de l'invité suit ;
6. **unplug-partial** : 5 → 4 Gio ;
7. **unplug-full** : 4 → 3 Gio, un bloc restant toléré ;
8. **balloon** : 3 → 2 Gio, par le ballon seul ;
9. **refusals** : 7 Gio (au-dessus du périphérique), 256 Mio (sous la
   mémoire occupée de l'invité), puis 2 Gio quand 1 Gio est branché (4 Gio
   en tout) — chacun refusé avec sa raison, comparée dans la langue de
   TODO ;
10. **reboot** : `virsh reboot` garde la taille demandée, et l'invité la
    rebranche ;
11. **form** : la VM éteinte, le formulaire matériel relève le plafond à
    8 Gio, retire le périphérique (`maxMemory` et la cellule restent), puis
    le repose à 4 Gio ; la VM redémarre et branche 1 Gio ;
12. **plat** : la VM éteinte et aplatie (ni cellule NUMA, ni `maxMemory`,
    ni périphérique), les invites en console du formulaire matériel
    demandent **RAM à chaud (virtio-mem)**, la RAM laissée vide ; la
    réponse pose la cellule, `maxMemory` et le périphérique en trois appels
    `virt-xml`, et la VM démarre et branche 1 Gio.

Une étape qui échoue arrête celles qui en dépendent (les étapes à chaud
se suivent ; `form` et `plat` ne demandent que `xml` et `stats`), et le verdict nomme
le premier contrôle tombé : `FAILED(plug-current)`. La période de collecte
du ballon est réarmée après chaque démarrage et chaque redémarrage :
libvirt ne la pose qu'à chaud. Le nettoyage passe quand même, et il a lui
aussi son verdict.

```
./long_test/qemu_memory.py               # les douze étapes
./long_test/qemu_memory.py --dry-run     # le plan et les commandes
./long_test/qemu_memory.py --garder      # garder la VM après la course
./long_test/qemu_memory.py --detruire    # défaire la dernière course
```

Il demande `sudo` sans mot de passe, `/dev/kvm`, un hôte x86_64, `virt-xml`
joignable avec le `PATH` du système, un `virsh` qui connaît
`update-memory-device`, une clé ssh publique, et assez de `MemAvailable`
sur l'hôte pour le plus haut branchement, la marge du plan, et 1 Gio pour
l'hôte lui-même. Le rapport nomme la VM avant de la créer, puis son
UUID : `--detruire` ne détruit ce domaine que s'il porte encore cet UUID,
et retire son entrée `~/.ssh/config`.

## pve_memory.py — la RAM d'une VM Proxmox allumée monte-t-elle, modules branchés et vus ?

Il emprunte un nœud Proxmox VE EXISTANT (`--hote`, `--jump`) et y déploie
une Debian 13 avec les commandes mêmes du menu de déploiement, case
**Mémoire à chaud** cochée : 2 Gio au départ. Chaque geste passe par le
code du menu — `_pve_vm_commands`, `_pve_balloon_live`,
`_pve_memory_check` — et ses questions reçoivent des réponses choisies
d'après le texte de l'invite : une invite que le test ne connaît pas fait
tomber l'étape, et un menu qui a changé se voit.

1. **node** : le nœud joint (sudo déduit), `pveversion`, son nom, un
   stockage d'images qui accepte les extraits cloud-init (le plus libre, ou
   `--stockage`), un pont, la mémoire libre ; le VMID au rapport ;
2. **deploy** : `qm create` porte `--numa 1` et `--hotplug …,memory`, et la
   VM tourne avec cette configuration en vigueur ;
3. **guest** : l'agent invité répond ; `MemTotal` fixe la réserve du noyau ;
4. **raise** : 2 → 3 Gio par le menu, avec le ballon ; la config, rien en
   attente, et le `MemTotal` de l'invité, qui prouve les modules mis en
   ligne et pas seulement branchés ;
5. **revert** : 512 Mio envoyés à la main, que Proxmox refuse (sous 1 Gio)
   et laisse en attente ; le menu propose l'annulation et la valeur en
   attente disparaît ;
6. **noballoon** : la VM arrêtée, `--balloon 0`, relancée ; le menu dit
   qu'il n'y a pas de ballon, demande quand même la taille, et 4 Gio
   passent par les seuls modules.

```
./long_test/pve_memory.py --hote ALIAS                 # les six étapes
./long_test/pve_memory.py --hote ALIAS --dry-run       # le plan, rien lancé
./long_test/pve_memory.py --hote ALIAS --creer-pont    # un nœud sans pont
./long_test/pve_memory.py --hote ALIAS --garder        # garder la VM
./long_test/pve_memory.py --detruire                   # défaire la dernière course
```

Un nœud sans pont est refusé, sauf avec `--creer-pont` : il reçoit alors le
pont interne que propose le menu de déploiement (sans port physique, NAT
par l'uplink). Le rapport nomme le nœud, le VMID et le nom de la VM avant
la première commande qui la crée ; `--detruire` relit le nœud dans le seul
rapport et ne détruit ce VMID que s'il porte encore ce nom, avec son extrait
cloud-init. L'image téléchargée et un pont créé par `--creer-pont` restent
sur le nœud, comme son infrastructure.

## mobile_sync.py — l'app mobile se synchronise-t-elle avec Odoo 16, 17 et 18 ?

Pas de VM ici : des bases et des serveurs Odoo jetables, et le téléphone
quand il est branché. Le code de synchro de l'app (`mobile/erplibre_home_mobile`,
par son kit de test versionné `src/testing/syncTestKit.ts`) tourne sous Vitest
contre de vrais serveurs : tâches, conflits, opportunités, factures, activités,
messages, dates proposées, deux sociétés, fichiers, réseau coupé ou réponse
perdue, enregistrements supprimés, une note sur trois serveurs. Chaque scénario
vérifie le résultat dans Odoo, et un proxy entre l'app et chaque serveur trace
ce qui passe sur le fil.

```
./long_test/mobile_sync.py                     # 16, 17 et 18
./long_test/mobile_sync.py --versions 18       # une seule version
./long_test/mobile_sync.py --filtre conflit    # les tests dont le nom correspond
./long_test/mobile_sync.py --dry-run           # le plan, rien de créé
./long_test/mobile_sync.py --appareil          # aussi sur le téléphone branché
./long_test/mobile_sync.py --garder            # garder bases et serveurs
./long_test/mobile_sync.py --detruire          # supprimer gabarits et cache
```

Elle vérifie d'abord le dépôt mobile — absent, sans `node_modules`, Node
antérieur à 22, ou kit de test d'une autre API — et dit quoi faire. Le premier
passage construit un gabarit par version (quelques minutes) ; les suivants le
copient, et la suite entière prend une trentaine de secondes. Un rapport sans
test, ou sans test pour une version, échoue : un chemin mal résolu ne doit pas
passer pour une course verte.

`--appareil` joue quatre écrans sur le téléphone, contre les mêmes serveurs :
le sélecteur de cibles, le bandeau d'une date changée sur le serveur, la saisie
pendant un pull, et la note datée créée depuis le calendrier. Ils tournent
dans une app à part, `ca.erplibre.home.synctest`, construite par `-PsyncTest`
depuis un paquet de développement et effacée à chaque version ; l'app de
l'utilisateur n'est jamais touchée. Le téléphone doit être déverrouillé, le
débogage USB autorisé. Un échec garde une capture d'écran dans le répertoire
de la course, `cache/mobile_sync/runs/`.

Une course gardée par `--garder` est arrêtée et balayée par la course
suivante, ou par `--detruire`. Codes de sortie : 0 tout vert, 1 des tests
échouent, 2 un prérequis manque, 3 l'infrastructure a échoué.

## mobile_bench_smoke.py — le banc d'essai mobile tient-il, de la base à la connexion ?

Le cycle de vie de l'Odoo du banc, sur de vraies bases PostgreSQL et un
vrai Odoo 18, sans téléphone ni adb : exporter `erplibre_mobile_chat` de
`ERPLibre/18.0_mobile_chat`, construire le gabarit `mobile_bench_tpl`
quand il manque ou est périmé, en copier `mobile_bench`, démarrer Odoo,
s'y connecter par JSON-RPC en `bench_peer`, remettre la base à zéro, s'y
connecter de nouveau, puis supprimer les deux bases — même après un échec.
Il affiche la durée de chaque étape.

Il lui faut un checkout qui porte `odoo18.0/` (un worktree git n'en a pas),
nommé par `--root` ; le code exécuté reste celui du checkout qui porte le
script. Il refuse de partir quand `mobile_bench` existe déjà ou que quelque
chose écoute le port de l'Odoo du banc.

```
.venv.erplibre/bin/python long_test/mobile_bench_smoke.py --root <checkout>
```

## setops_banc.py — le moteur tient-il sur une grappe jetable ?

Le moteur Set-OPS se pilote depuis le menu de TODO, et ses gestes y sont gardés.
Rien ne dit qu'ils tiennent contre une vraie grappe, du gabarit doré au rasage.

**Le terrain se désigne, il ne se devine pas.** `deep_proxmox.py` sert au
développement ; le cas réel est une grappe qu'on possède. Le banc prend un
terrain en argument, pour que la même épreuve serve à la répétition puis au cas
réel — et il ne touche à aucun labo : il pose SON pont et SON utilisateur d'API,
et n'en modifie aucun.

**Un seul étage suffit**, et c'est le moins profond : un Proxmox imbriqué est un
Proxmox, et chaque étage de plus tourne 15 à 30 fois plus lentement. Le banc
éprouve le moteur, pas l'imbrication.

**Deux dépôts, pas un.** Le moteur joint sa grappe par la voûte d'un UNDERLAY,
chez l'hébergeur, et refuse sans le lien qui le désigne : un banc à un seul
dépôt ne peut donc pas matérialiser de VM. Le banc pose une paire de dossiers
frères, `SITE-…` pour la fabric et `OPS-…` pour le plan, et monte les deux par
les liens que le moteur lit PAR LEUR CHEMIN — son playbook ne regarde ni
`SETOPS_UNDERLAY` ni `SETOPS_INSTANCE`. Il refuse si l'un des deux noms est déjà
pris, lien brisé compris : ce lien est celui d'un exploitant, et le remplacer
dirigerait son geste suivant vers l'écosystème du banc, dont le rasage détruit
tout ce que l'inventaire nomme. Il pose aussi une clé de voûte par dépôt, et les
défait EN DERNIER : une clé ouvre la voûte qui porte le jeton, et c'est le jeton
qui joint la grappe.

**Le plan s'active chirurgicalement.** Le modèle livré déclare tous ses serveurs
`planifie`, et l'inventaire ne range parmi les actifs que ce qui porte
exactement `actif` : un plan recopié sans la bascule produit un inventaire sans
aucun hôte actif, et la matérialisation comme le rasage sortent alors à zéro
sans avoir rien fait — ce qui se lit comme une réussite. Le banc bascule un
attribut d'une ligne et rend le reste du fichier tel quel, commentaires
compris.

**Deux passes, et elles ne prouvent pas la même chose.** La première porte le
jeton par l'ENVIRONNEMENT, ce que le playbook du moteur accepte en repli : elle
valide la GRAPPE. La seconde le chiffre dans la voûte de l'écosystème de banc et
rejoue la boucle par les portes de TODO : elle valide LE CHEMIN DE TODO, dont
l'exécuteur ne transmet exprès aucun `PROXMOX_*`.

Codes de sortie, et le vocabulaire est clos : `0` l'épreuve est allée au bout,
`20` l'outillage manque et rien n'a été tenté, `30` quelque chose l'a arrêtée
avant qu'elle mesure, `40` la boucle est allée au bout — bâtie, déployée,
rasée — mais la recette d'acceptation du moteur, qui clôt sa reconstruction,
n'a pas tenu. La recette en échec est nommée ; un échec qui précède la marque
`=== ETAPE valider` du moteur est celui de la construction, et reste `30`.

**Un refus porte la CAUSE, et non la pile.** Quand un geste du moteur échoue,
chaque niveau de `make` empile son erreur par-dessus ; garder la fin de sa
sortie rend cette pile — « Error 2 » trois fois — et ne dit rien de la tâche qui
a échoué, coupant la cause en deux quand elle dépasse à peine la fenêtre.
Ansible imprime la sienne sur une ligne `fatal:`, et c'est elle que le banc
garde, coupée par la tête puisque le message d'un tel objet vient tôt. Là où il
n'y a pas de telle ligne — le refus d'un script — la queue est le bon repli, et
c'est elle qui est gardée.

**Chaque étape laisse sa sortie, verte ou rouge.** Une étape verte ne dit rien
d'elle-même, et ce qu'elle a fait n'existe qu'au moment où elle le fait : garder
la sortie du seul échec oblige à rejouer une boucle d'une heure pour répondre à
« qu'a-t-elle posé, au juste ». Le banc dépose donc un fichier par passe et par
cible sous `~/.erplibre/longtest/journal/`, écrasé à chaque lancement — le
nombre de fichiers suit le plan, jamais le nombre de séances, et un journal qui
s'accumule finit par n'être plus lu. Il dit où AVANT de partir, pas après,
puisque la boucle dure une heure. Le fichier est en `0600` dans un dossier en
`0700`, et le mode est RÉIMPOSÉ à chaque écriture, parce que le mode protège ce
que le banc n'a pas su nommer : il ne connaît que les secrets QU'IL a posés, et
une liste de valeurs à retirer est par construction incomplète. Le jeton qu'il
connaît est retiré aussi — les deux défenses se cumulent, elles ne se
remplacent pas. Un journal perdu ne perd pas le lancement : on le dit, et
l'étape continue.

**Ce qui est posé aujourd'hui, ce sont les DÉCISIONS, et elles sont toutes
gardées** — préalables dits avant toute création, terrain, pont libre, forme du
jeton, ordre de la défaite, empreinte. Les verbes qui créent exigent une grappe
pour être prouvés : un lancement réel refuse en le disant, plutôt que d'exécuter
du code que rien n'a vérifié.

Le menu des épreuves longues le propose aussi, et la confirmation vient du
même endroit que pour les autres : le plan ne demande rien, puisqu'il ne crée
rien, et une invite qu'on apprend à confirmer sans lire ne protège plus rien le
jour où elle compte. Le terrain s'y NOMME — le banc déduit le dernier étage posé
par le labo, ce qui sert à la répétition, là où une grappe qu'on possède se
désigne.

```
./long_test/setops_banc.py --dry-run          # le plan, rien de créé
./long_test/setops_banc.py --detruire         # défaire ce qui a été posé
./long_test/setops_banc.py --terrain <alias>  # une grappe qu'on possède
./long_test/setops_banc.py --passe env        # jeton par l'environnement
./long_test/setops_banc.py --batir-gabarit     # bâtir le gabarit s'il manque
./long_test/setops_banc.py --planifier 02:30   # chaque nuit, minuteur
./long_test/setops_banc.py --rapport           # le rapport du dernier lancement
./long_test/setops_banc.py --deplanifier       # retirer le lancement de nuit
./long_test/setops_banc.py --garder-la-flotte  # la dernière passe laisse sa flotte debout
./long_test/setops_banc.py --erplibre ssh      # ajouter l'hôte ERPLibre (P14)
```

**Le secret du jeton ne traverse que la mémoire.** La grappe ne l'affiche qu'une
fois, à sa création, et jamais plus. Il ne va qu'à deux endroits — l'environnement
d'un geste, ou l'outil qui le chiffre, atteint par l'entrée standard — et nulle
part ailleurs : écrit en clair puis chiffré, il resterait dans les blocs libérés
et dans toute sauvegarde prise entre les deux gestes. Ce que le banc affiche ou
journalise est expurgé d'abord, et la ligne de commande ne le porte jamais — une
ligne de commande se lit dans la table des processus, par n'importe quel compte.

**Les secrets du locataire se forgent, ils ne se demandent pas.** Le modèle de
base du moteur n'en déclare aucun, et chacun de ses rôles assertionne le sien
non vide : le déploiement s'arrête sur le nom d'un secret sans dire qui aurait
dû le poser. Le banc les forge et les scelle dans la voûte du LOCATAIRE, qui
n'est pas celle de l'hébergeur — la seconde porte le jeton et l'emporte là où
les deux sont lues, la première porte ce qu'exigent ses rôles et ne sort pas de
son dépôt. Une FORME se forge, pas une longueur : l'assertion ne mesure qu'une
longueur, si bien qu'une chaîne au hasard là où un rôle présente une clé ssh la
passe et échoue trois rôles plus loin, sur un message qui parle du format de la
clé et jamais de sa source. Une forme que le banc ne sait pas forger le fait
refuser EN LA NOMMANT, plutôt que sceller au hasard.

**Un pont conscient des VLAN sépare, il ne route pas.** Les hôtes du locataire
démarrent avec une carte étiquetée dans un domaine de diffusion où aucune adresse
ne répond : leur passerelle reste muette, ils ne joignent que leurs voisines de
la même étiquette, et la panne ressemble à un pare-feu. Le banc pose donc une
interface ROUTÉE par zone, et il ne calcule pas lesquelles — le moteur dérive
l'étiquette et la passerelle de chaque zone du seul index du plan, et le banc les
LIT dans l'inventaire généré. Une seconde dérivation écrite dans le banc
divergerait de la sienne le jour où sa règle change, et le banc routerait alors
des domaines où personne n'habite. Un hôte à qui manque l'une des trois valeurs
fait refuser toute la lecture : router une zone sur deux laisse la moitié de la
flotte injoignable, et rien dans l'inventaire ne dit laquelle.

**La strophe du pont est jugée avant toute création, parce qu'elle seule dit
ce qu'un redémarrage ramène.** La pose rejoue `ifup` ou son repli à chaque
lancement, et le pont monte pour CETTE exécution ; mais elle n'écrit jamais
par-dessus une strophe déjà déclarée. Une strophe à qui manque l'adresse,
l'adresse matérielle fixe ou le filtrage des VLAN survit donc à tous les
lancements, et refait tomber le pont au redémarrage suivant du terrain. Une
strophe pas encore déclarée passe : la pose l'écrira. Une fois posé, le pont
doit aussi PORTER son adresse et son adresse matérielle, pas seulement être
debout et filtrant — `ifup` peut rendre 0 en le laissant sans adresse, et le
repli avale l'échec d'un `ip addr add`.

**Le gabarit doré est exigé après la pose, et le banc ne le bâtit que sur
demande et sur absence.** La
procédure du moteur l'installe depuis l'ISO exprès : `genericcloud` est livrée
configurée pour le chipset PCI hérité, et la convertir après coup ne change pas
un réglage — elle remplace le matériel virtuel sous un système qui croit
connaître le sien. Les noms d'interfaces prédictibles dérivent du chemin PCI,
donc la machine perd son réseau ; les chemins de disques bougent ; et chacune des
pannes qui suivent ressemble à autre chose qu'à sa cause. Une machine naît `q35`
ou ne le sera jamais proprement. Le banc MESURE donc : une VM du nom déclaré
est-elle là, est-elle convertie en modèle, et porte-t-elle le matériel que la
procédure exige — la vérification même que la procédure appelle « le dernier
moment où la correction est gratuite ». Une clé absente compte comme non
conforme, la configuration n'imprimant que ce qui diffère du défaut et les
défauts étant justement ce que la procédure refuse. Chaque refus nomme la
procédure : un gabarit présent mais faux ne se répare pas par le banc, il se
réinstalle.

Avec `--batir-gabarit`, un gabarit ABSENT se bâtit sans écran :
debian-installer amorcé directement par son noyau et son initrd, ses réponses
glissées DANS l'initrd, et la VM naît `q35` avec OVMF. Cloud-Init lui donne
ensuite le compte et la clé dont chaque clone hérite — le moteur n'en pose
aucun au clonage. Avant le nettoyage du moteur, le banc constate ce que la
procédure fait vérifier avant la remise — une racine ext4 seule, aucun
échange, un amorçage EFI, les paquets par lesquels le moteur prend le relais —
et, avant la conversion, le matériel virtuel. Il ne joue ni `preparer-modele`
ni `verifier-modele` du moteur : le premier exige un serveur d'artefacts et un
résolveur que le plan du site du banc ne déclare pas, et le second juge ce que
le premier a posé. Une fabrication manquée retire son ébauche, une VM du nom
du gabarit qui n'est pas un modèle faisant refuser chaque lancement suivant ;
le nom est vérifié d'abord, et un modèle n'est jamais retiré. Ce qui a été
bâti est ensuite mesuré par le même lecteur qu'un gabarit bâti par
l'exploitant, jamais sur la parole de la fabrication.

Il est exigé APRÈS la pose du site, et non parmi les préalables, parce que le
gabarit est un artefact DU site : la préparation que le moteur lui applique
réclame un serveur d'artefacts et un résolveur que le plan du SITE déclare, et
le site n'existe qu'une fois posé. L'exiger avant refuserait au premier tour ce
que ce tour est seul à rendre possible. L'état est RELU sur la grappe à ce
moment-là, jamais repris d'une mesure d'avant-pose — entre les deux,
l'exploitant a pu le bâtir. Un refus y laisse la pose en place, que `--detruire`
reprend, et rend « non concluante » plutôt que « rien n'a été tenté » : c'est la
boucle qui n'a pas joué.

Le placement du locataire — le fichier que le clonage lit pour savoir OÙ il se
pose — nomme le VMID du gabarit, et s'écrit donc au même moment. Un VMID pris
ailleurs, le premier LIBRE de la plage par exemple, est libre PRÉCISÉMENT parce
que le gabarit occupe celui d'avant ; le moteur refuse alors sur « aucun nœud ne
détient le gabarit », et rien ne dit que le numéro venait de là.

**Le terrain se joint par un compte ordinaire, et cela décide de tout.** Les
outils d'un hyperviseur vivent dans `/usr/sbin`, que le PATH d'une session ssh
non interactive ne porte pas, et son démon de grappe ne parle qu'à root. Jouée
sans élévation, une commande ne dit pas « refusé » : elle dit « commande
introuvable », ou se plaint de son canal de communication — un diagnostic qui
envoie chercher un démon en panne là où il n'y a qu'un compte sans droits. Le
banc mesure une fois si la session est déjà root et si `sudo` répond SANS mot de
passe : une session sans terminal ne peut pas en taper un, et un sudo interactif
n'échoue pas, il ATTEND jusqu'à la borne. Chaque commande porte ensuite cette
décision, et l'exécuteur refuse de rien jouer sans elle.

**La boucle est celle du moteur, pas une recomposition de ses morceaux.**
`reconstruire` enchaîne les flux, la création de la flotte, l'attente,
l'amorçage du socle puis le déploiement par couches. L'ordre y compte : sans les
flux D'ABORD, le dossier des règles dérivées est vide et le socle pose un
pare-feu en refus par défaut SANS AUCUNE RÈGLE — la flotte monte, ssh répond
depuis l'administration, et tout le reste est mur, une panne qui ne se voit ni à
la création ni dans un code de retour. Le banc appelle donc la cible et lit son
verdict ; il ne réordonne pas les étapes, ce qui est la façon de laisser tomber
celle-là le jour où le moteur en ajoute une.

**La recette d'acceptation est rejouée après une première sauvegarde.**
`reconstruire` se clôt sur la recette d'acceptation du moteur, qui restaure un
instantané de chaque hôte sauvegardé — et une flotte qui vient de naître n'en a
aucun, son minuteur ne passant que la nuit. Le banc AJOUTE donc deux cibles du
moteur après elle, sans rien retirer : `sauvegarder-maintenant`, puis
`valider`. La recette rejouée juge la même flotte plus complètement ; quand elle
tient, elle remplace l'échec de recette d'avant, qui reste affiché. Pour qu'elle
ait de quoi juger, le banc ajoute une cible de sauvegarde (`backup-01`, l'hôte
que `client_backup` vise) et la moitié publique de la clé de sauvegarde qu'il
forge, et donne à son compte d'amorçage le nom de la boîte où la recette du
courriel écrit — le seul compte de personne que le moteur crée. La restauration
d'une incarnation précédente reste coupée : la flotte du banc naît toujours
neuve. Le rapport que la cible de sauvegarde envoie à la supervision l'est
aussi, le banc n'en posant pas : la recette rejouée restaure elle-même un
instantané, ce qui est plus fort que relire des métadonnées. Enfin, le banc
active le TLS de la remise interne du côté de l'émetteur, comme le pose un
locataire dans ses `group_vars` : le magasin l'exige sur son port LMTP, le
modèle livré ne le pose pas, et sans lui aucun message n'atteint une boîte.

**Le banc expose une identité fédérée, pour que la recette HTTPS juge quelque
chose.** Le modèle livré n'expose aucune application : la recette lit les hôtes
virtuels que sert l'edge, n'en trouve aucun sous le domaine interne, et passe
sur une liste vide. Le banc ajoute donc Keycloak, le service que toute
application exposée suppose, exposé lui-même par l'edge sous le domaine
interne, fédéré à l'annuaire que le modèle porte déjà, et placé dans la zone de
l'annuaire. Sa base PostgreSQL vit sur le même hôte, déclarée comme le rôle la
résout, et le serveur de bases accepte le supernet du locataire — le réseau par
défaut du rôle ne le contient pas. Sur le même hôte, le banc expose une forge
Forgejo déclarée cliente OIDC de l'identité : en SQLite, le contrat de
dépendances du moteur ne lui demande que l'edge, que le modèle porte déjà. La
taille de l'hôte est plafonnée à deux cœurs et 4 Gio : le moteur somme les
cœurs des rôles d'un hôte, et les cinq qu'il dériverait dépassent tout un
terrain imbriqué. Les validateurs du plan du moteur, et sa preuve que chaque
adresse de retour OIDC vise un nom exposé, jugent ce que le banc écrit. Enfin,
tout hôte qui détient un état porte `client_backup`, l'annuaire compris : le
moteur le prouve du plan, et la recette rejouée restaure chacun — pour
l'annuaire, elle vérifie aussi que le LDIF restauré se rejoue. Une recette
verte ne suffit pas : le moteur répond « sans objet » ou « à confirmer » quand
il ne peut pas conclure, ce qui est juste chez un exploitant, pas sur une
flotte que le banc vient de faire naître avec tout ce que ces contrôles
demandent. Le banc exige donc « OK » des verdicts HTTPS, d'identité, des
clients OIDC et du compte de l'annuaire — ceux que la recette du moteur sait
rendre —, et un verdict absent compte comme une recette non tenue.

**Le banc ajoute l'observabilité, pour que la recette des métriques juge
chaque cible.** Prometheus, Loki et Grafana partagent un hôte, plafonné à deux
cœurs et 3 Gio : Prometheus n'accepte que la boucle locale, d'où le Grafana
co-localisé le lit. Leur présence active l'exportateur de métriques et l'agent
de journaux sur chaque hôte, et Grafana est exposé par l'edge comme second
client OIDC de l'identité — le fichier des clients dérive désormais du
registre, un par application exposée dont le rôle nomme un client OIDC.
Prometheus relève l'exportateur d'un rôle dès que son groupe est au plan,
alors que le rôle ne le pose que si son secret existe : le banc scelle ce
secret, sans quoi la cible reste éteinte. Le banc exige « OK » de chaque
verdict que la recette du moteur déclare. Enfin, la flotte parle TLS de bout
en bout comme celle d'un locataire réel : la base, les métriques et les
journaux basculent par paires, les deux bouts d'un lien ensemble — un bout
seul parle en clair à l'autre, qui attend une poignée de main.

**Le banc ajoute la supervision, pour que les rapports de santé soient jugés
aussi.** Icinga, sa console web et la passerelle d'identité devant la console
partagent l'hôte de l'observabilité : la console écoute sur le port de
l'identité, et seul Icinga ajoute le dépôt de paquets qu'elle exige. Leur
présence active le rapport de santé sur chaque hôte et rend au dépôt de
sauvegarde le rapport à la supervision. Chaque secret que lisent les rôles du
plan est scellé — un secret absent fait rarement échouer son rôle, il fait
échouer la première connexion. Pour tenir sur un terrain imbriqué, tout hôte
qui ne déclare pas sa mémoire est ramené au plancher du moteur : il dérive une
marge de 20 % au-dessus de la somme des rôles d'un hôte, et sur un terrain qui
porte toute la flotte, ces marges s'additionnent. Et rien n'est repris : le
plancher de ballon de chaque hôte (`memoire_min`) vaut sa mémoire. Un tel
terrain passe le seuil où Proxmox reprend la mémoire de ses invités ; ses pages
géantes ne lui en rendent presque rien, et l'invité garde une fraction de la
sienne.

**Chaque passe prouve la reprise après sinistre.** Une fois la recette
rejouée tenue, le banc sauvegarde, rase chaque hôte sauf la cible des
sauvegardes, et reconstruit avec la restauration active. La cible des
sauvegardes est gardée parce que son dépôt EST la donnée : rasée puis
redéployée la première, elle répondrait « aucun dépôt », que le moteur lit
comme une première vie, et tout reviendrait vide sans échec. Le moteur juge,
le banc exige : chaque jeu doit dire `restaure`, chaque témoin IDENTIQUE ou
CONFORME, et la racine de l'autorité de certification garder son empreinte —
« sans objet » n'est pas une reprise. La restauration revient à faux quoi
qu'il arrive, et la recette est rejouée sur la flotte restaurée.

**Le banc tourne sans qu'on le regarde.** Un lancement réel refuse pendant
qu'une autre épreuve longue tourne : deux lancements poseraient le même pont
et raseraient la même flotte. Chaque lancement dépose `banc-rapport.txt` à
côté des journaux de ses étapes — ses bornes horaires, son code, chaque
verdict de chaque passe, et la fin de sa sortie, qui porte la cause —, si bien
qu'un lancement de nuit se relit le matin par `--rapport`. `--planifier HH:MM`
pose un minuteur systemd de session qui lance le banc chaque nuit avec
`--batir-gabarit`, sur le terrain figé à la planification ; de session, parce
que le banc tourne avec les clés et les voûtes de l'exploitant. Sans
`loginctl enable-linger`, il ne tourne que pendant une session ouverte, et ce
choix reste à l'exploitant.

**La flotte vit derrière le terrain, donc le banc tend le saut à ssh.** Ses
adresses sont celles du réseau interne que le banc a posé, et la station n'y
route pas : l'attente qui interroge la flotte jouerait sa borne entière puis la
déclarerait injoignable, alors qu'elle répond et que le terrain la joint. Le
saut se pose dans `ANSIBLE_SSH_ARGS`, AJOUTÉ aux `ssh_args` que la configuration
du moteur déclare — lus chez lui, jamais recopiés ici, parce que poser le seul
saut perdrait sa restriction aux clés et qu'un hôte qui demanderait un mot de
passe tiendrait la borne au lieu d'échouer tout de suite.

L'amorçage dérive SES hôtes du plan — l'autorité de certification d'abord, puis
ce qui s'enrôle auprès d'elle — et le banc lit cette liste au lieu d'en écrire
une. Deux hôtes du modèle livré sont donc activés, et le reste de la flotte
demeure planifié : `reconstruire` ne crée que les VM des hôtes ACTIFS.

**Le banc déclare le résolveur d'amorçage, parce que le modèle n'en déclare
aucun.** La capture du gabarit VIDE `/etc/resolv.conf` ; le socle l'écrit au
déploiement depuis l'intrant `dns_amorcage`, avant le premier `apt`. Sans cet
intrant la tâche est sautée, et le cache apt échoue ensuite sans un mot sur le
nom qu'il n'a pas résolu. Le banc lit l'adresse par laquelle le terrain
lui-même résout — LA BOUCLE EXCLUE, l'adresse d'un résolveur local renvoyant la
flotte vers elle-même — et la déclare dans un fichier de group_vars qui est le
sien, numéroté après celui du modèle pour ajouter au lieu de réécrire.

Le plan annonce ce que chaque étape coûte, et **dit quand une durée n'est
qu'annoncée** : ~30 s pour le pont, ~10 s pour le jeton, ~25 min pour le gabarit
doré quand il est bâti (~5 s pour le mesurer sinon), puis par passe ~5 s pour chacun des deux gestes d'inventaire — les deux
chronométrés — et, encore à relever, ~45 min pour la reconstruction et ~2 min
pour le rasage. Un plan qui donnerait les deux du même ton promettrait un temps
que personne n'a chronométré.

## Partir d'un hôte qu'on possède déjà

Les trois scripts acceptent `--hote`. Créer une VM de tête pour héberger un
hyperviseur qu'on a sous la main coûte cinq minutes *et* un étage
d'imbrication — donc de la lenteur, puisque c'est justement elle qu'on mesure.

```
./long_test/deep_proxmox.py --hote root@203.0.113.5      # un Proxmox existant
./long_test/deep_qemu.py --hote erplibre@203.0.113.7     # un hôte libvirt existant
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
