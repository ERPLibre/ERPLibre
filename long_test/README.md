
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

## qemu_web_access.py — does the production web access hold, end to end?

Two Ubuntu 24.04 VMs, Odoo 18.0, Production ticked: one in **HTTPS
self-signed**, one in **HTTP (TLS terminated elsewhere)**, in parallel when
the host holds both (RAM, disk, one core per vCPU), one after the other
otherwise. Let's Encrypt needs a public domain: it is tested only by its
refusals — missing or invalid domain or email, one domain on two VMs — and
those go through `_qemu_run_spec` without creating anything.

Each VM takes the menu's path: the spec has the shape the CLI and the form
write, the creation is the line of `_qemu_deploy_parts_for` under
`sudo -n`, and the install is the command of `_qemu_erplibre_remote_cmd`,
sent as one ssh argument. Only the orchestration belongs to the test.

**What is under test is the host's code.** The guest clones `--branche`
from the public repository: the current branch when origin has it,
`develop` otherwise, and the plan names the published commit. The
generated command and the nginx kit it carries come from this checkout,
pushed or not; `run.sh`, `generate_config.sh` and the Makefile come from
the published branch.

The verdict is what nginx and Odoo answer, seen from the host. Self-signed:
`https://<ip>/web/login` gives 200, `http://<ip>/` redirects to https, the
served certificate has the host name as CN and the address as
subjectAltName, the key is 0600 and root's, `config.conf` has
`proxy_mode`, the unit and the Odoo process have `--proxy-mode`, Odoo
still answers on :8069, and `/websocket` reaches the port `config.conf`
implies and answers a handshake with 101: any other status, a 400 or a
426 included, is a failure. HTTP: `http://<ip>/web/login` gives 200, and the
`X-Forwarded-Proto` of an upstream TLS proxy reaches Odoo.

The proxy mode is proven by `web.base.url` of a probe database: Odoo writes
it at each admin login, from the URL it believes it serves. Reset to a
wrong value before each login (a reset that does not answer `UPDATE 1`
fails the check), it then reads `https://<ip>` behind the
certificate, `http://<ip>` in HTTP without a header, and
`https://<ip>:18480` with `X-Forwarded-Proto: https` and a Host with a
port. Redirects prove nothing here: Odoo 18 makes them relative.

The self-signed VM then runs the update line its login guide gives
(`git pull && make install_odoo_18` in `/opt/erplibre`), then
`script/generate_config.sh`, which rewrites `config.conf` without
`proxy_mode`; after a service restart, the process keeps `--proxy-mode`
and `web.base.url` comes back as https.

```
./long_test/qemu_web_access.py                        # two VMs
./long_test/qemu_web_access.py --dry-run              # the plan, nothing created
./long_test/qemu_web_access.py --modes http           # one VM
./long_test/qemu_web_access.py --mise-a-jour config   # no make, config only
./long_test/qemu_web_access.py --garder               # keep the VMs
./long_test/qemu_web_access.py --detruire             # undo the last run
```

It needs `sudo` without a password for the whole run (the VMs advance in
threads, without a terminal), `/dev/kvm`, `openssl`, `virsh` and an ssh
key. A failed VM stays up for inspection, and the run says how to
`--detruire` it; a successful run removes its VMs unless `--garder`. Each
VM has its log, every command with its reply, in the run's directory.

## install_tryton.py — does a Tryton VM install, and hold, in development and in production?

Three VMs, amd64, Tryton 8.0 profile: Debian 13 and Ubuntu 24.04 in
development (Production unticked), and Ubuntu 24.04 in production with the
"HTTPS self-signed" web access. They run in parallel when the host holds
them all (RAM, disk, one core per vCPU), one after the other otherwise. The systems Tryton refuses — Fedora,
Arch, NixOS, Debian 12, Ubuntu 22.04, Debian 13 on arm64 — are tested by
their refusals only: each goes through `_qemu_run_spec`, which must stop on
the reason of the descriptor's `distro_refusal` without creating anything;
Debian 13 and Ubuntu 24.04 must be accepted.

Each VM takes the menu's path: the creation is the line of
`_qemu_deploy_parts_for` under `sudo -n`, with `--app tryton` and the
development checkout `~/git/erplibre` (production: `/opt/erplibre` and
`--web-access selfsigned`), and the install is the command of
`_qemu_erplibre_remote_cmd`, sent as one ssh argument; in production it
carries the descriptor's production command (`--mode prod --web proxy`)
then nginx. The probes are the monitor's: `guest_probe_argv` in the
guest, the page `web_target` opens — the `guest_tunnel_argv` tunnel from
local port 18000 in development, `https://<address>/` in production —,
`restart_cmd_for` and the descriptor's `credentials_cmd`.

**What runs in the VM comes from the published branch.** The guest clones
`--branche` from the public repository — the current branch when origin
has it, `develop` otherwise — so `install_native.py`, `run.py` and
`demo_data.py` are those of the published commit; the plan names it, and
warns when the local HEAD or `script/tryton/` differ from it. Only the
generated command, the nginx kit it embeds and the probes come from this
checkout.

The verdict, per VM: the install exits 0; the descriptor's probe answers;
sao's page comes through the monitor's way in (200 and sao's signature);
JSON-RPC `common.db.list` names the instance database and
`common.db.login` of `admin` succeeds there, with the password read by
`credentials_cmd` and never printed nor written to a log or the report;
the company is in CAD, the `demo_data.TAXES` taxes exist at their rates
(5 % and 9.975 %), each on its own account (`demo-taxes-comptes`: 6.3.12
and 6.3.13) and on two distinct accounts
(`demo-taxes-comptes-distincts`), the categories' default expense account
is 5.1.1, an income-statement expense account (`demo-compte-charges`: the
chart also gives the "Expenses" type to 2.2.1, a liability), a fiscal
year covers today.

In development, the systemd user unit is enabled and active, and linger
is on. In production, the three system units are enabled and active
(`trytond-*`, `trytond-cron-*`, `trytond-worker-*` checks):
`erplibre-tryton-tryton.service` (gunicorn), `…-cron.service` and
`…-worker.service`;
`https://<address>/` serves sao, `http://<address>/` redirects there with
a 301, gunicorn does not answer on the VM address, the served certificate
carries the host name as CN and the name and address as subjectAltName,
and its key is 0600 and owned by root.

Then the operations tools run in the guest, from its clone: `backup.py
create` writes an archive (`sauvegarde`), `backup.py restore --force` puts
it back on the instance (`restauration`), after which the probe, sao and
the login must answer as before, and `doctor.py` must exit 0
(`bilan-doctor`). They come from the published commit like the rest: the
plan warns when it does not carry them.

The monitor's restart must leave the server answering, and
`restart-relance-vraiment` compares the server's main PID before and
after: it fails when the restart command leaves the same process running;
in production, `restart-relance-cron-worker` requires the same of cron and
worker. The command is `run.py restart` (`systemctl --user restart` in
development, `sudo systemctl restart` of the three units in production),
which replaces the processes even when the server already answers. A
guest reboot must bring back the probe, the units and the login (over
HTTPS in production).

The development tunnel takes local port 18000, the monitor's: one
development VM at a time, and the run refuses to start when something
already listens there. The production VM opens no tunnel: a run of
`ubuntu2404-prod` alone does not need that port.

```
./long_test/install_tryton.py                         # three VMs
./long_test/install_tryton.py --dry-run               # the plan, nothing created
./long_test/install_tryton.py --cibles debian13-dev   # one VM
./long_test/install_tryton.py --cibles ubuntu2404-prod  # production only
./long_test/install_tryton.py --sequentiel            # one VM after the other
./long_test/install_tryton.py --garder                # keep the VMs
./long_test/install_tryton.py --detruire             # undo the last run
```

It needs `sudo` without a password for the whole run, `/dev/kvm`, `virsh`
and an ssh key. A failed VM stays up for inspection, and the run says how
to `--detruire` it; a successful run removes its VMs unless `--garder`.
Each VM has its log in the run's directory.

## install_erpnext.py — does an ERPNext VM install, and hold, in development and in production?

Three VMs, amd64, ERPNext 16 profile: Debian 13 in development without an
optional app, Ubuntu 24.04 in development with hrms, crm and payments
ticked, and Ubuntu 24.04 in production with the "HTTPS self-signed" web
access. Each VM gets the descriptor's `min_ram_mb` (4096 MB), so
`raise_app_ram` has nothing to raise, and the menu adds ERPLibre's margin
and the descriptor's 15 GB to its 20 GB disk. They run in parallel when the
host holds them all (RAM, disk, one core per vCPU), one after the other
otherwise. The systems ERPNext refuses — Fedora, Arch, NixOS, Debian 12,
Ubuntu 22.04, Debian 13 on arm64 — are tested by their refusals only,
through `_qemu_run_spec`, without creating anything; Debian 13 and Ubuntu
24.04 must be accepted.

Each VM takes the menu's path, the same as `install_tryton.py`: both share
`long_test/lib_erp_vm.py` (spec, creation line, install command, VM name,
layout on the host, refused systems, prerequisites, undo, the run itself),
and this test reuses Tryton's VM machinery: the creation line of
`_qemu_deploy_parts_for` with `--app erpnext`, the install command of
`_qemu_erplibre_remote_cmd` (in production `--mode prod --web proxy` then
nginx), the ticked apps carried by the descriptor's command
(`--apps hrms,crm,payments`). The probes are the monitor's: the guest
probe, the page `web_target` opens — the tunnel from local port 18800 in
development, `https://<address>/` in production —, `restart_cmd_for` and
the descriptor's `credentials_cmd`. What runs in the VM comes from the
published branch; the plan names its commit and warns when the local HEAD
or `script/erpnext/` differ from it.

The verdict, per VM: the install exits 0; the descriptor's probe answers;
the socketio server answers the Engine.IO handshake inside the guest;
through the monitor's way in, `frappe.ping` answers `pong`, `/assets`
serves an image of frappe, and `/api/method/login` of `Administrator`
succeeds with the password read by `credentials_cmd`, never printed nor
written to a log or the report. Under that session the REST API reads the
System Settings (Canada, language fr, CAD), the demo company (CAD,
Canada), a fiscal year that covers today, the sales taxes template of
`demo_data` — TPS 5 % and TVQ 9.975 %, each on its own tax account
(`demo-taxes-comptes`) and on two distinct accounts
(`demo-taxes-comptes-distincts`) — and the apps installed on the site:
frappe, erpnext and exactly the ticked ones (`apps-installees`). socketio,
where the desk reaches it — local port 9000, which the monitor's tunnel
forwards, in development; nginx's `/socket.io` in production — accepts the
Engine.IO handshake (`socketio-poignee`), then the connection to the site's
namespace under the Administrator session (`socketio-espace`).

In development, the systemd user unit is enabled and active, and linger
is on. In production, the seven system units (gunicorn, socketio, two
workers, the scheduler, two redis) are enabled and active;
`http://<address>/` redirects to `https://<address>/` with a 301, neither
gunicorn (8000) nor socketio (9000) answers on the VM address, the served
certificate carries the host name as CN and the name and address as
subjectAltName, its key is 0600 and owned by root.

Then the operations tools run in the guest, from its clone: `backup.py
create` writes an archive (`sauvegarde`), `backup.py restore --force` puts
it back on the instance (`restauration`: safety backup, `bench restore`,
`bench migrate`, Administrator password set again), after which the probe,
the page and the login must answer as before, and `doctor.py` must exit 0
(`bilan-doctor`). They come from the published commit like the rest: the
plan warns when it does not carry them.

The monitor's restart (`run.py restart`) must leave the site answering
and replace the main process of every unit (`restart-relance-vraiment`,
and `restart-relance-autres-unites` in production). A guest reboot must
bring back the probe, the units and the login. The memory and the disk
used after the install and after the reboot go to the report
(`ressources`), the first measures of what an ERPNext VM needs.

```
./long_test/install_erpnext.py                         # three VMs
./long_test/install_erpnext.py --dry-run               # the plan, nothing created
./long_test/install_erpnext.py --cibles debian13-dev   # one VM
./long_test/install_erpnext.py --cibles ubuntu2404-prod  # production only
./long_test/install_erpnext.py --sequentiel            # one VM after the other
./long_test/install_erpnext.py --garder                # keep the VMs
./long_test/install_erpnext.py --detruire              # undo the last run
```

It needs `sudo` without a password for the whole run, `/dev/kvm`, `virsh`
and an ssh key; a development VM needs local ports 18800 and 9000 free (the
page and socketio). The restart waits for the slowest unit to stop, the
long worker's `TimeoutStopSec`, then for the ping. A failed VM
stays up for inspection; a successful run removes its VMs unless
`--garder`. Each VM has its log in the run's directory.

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
