
# Deploying VMs on a Proxmox VE host

Two different things live in this directory:

- `install_proxmox.sh` turns a Debian into a Proxmox hypervisor. See
  `script/qemu/README.md`, which documents the `proxmox` distro of the
  deployment catalog.
- `proxmox_deploy.py` deploys VMs **on** such a host, from
  `TODO › Execute › Deploy › Proxmox VE`, right under `QEMU/KVM`.
- `host_perf_audit.py` measures, read-only, what limits the performance of
  such a host (or of any Linux server). See
  [Host performance audit](#host-performance-audit-read-only).

## The whole difference: the hypervisor is elsewhere

With QEMU/KVM, the hypervisor is the machine running the script. With Proxmox
it is somewhere else, so the first question is **which host** — and the answer
is remembered for the session. Three ways, all offered by the menu:

1. **From the local QEMU VMs** — a `proxmox` VM deployed here. Its address
   comes from the DHCP lease, nothing to retype.
2. **By address** — `user@host`, plus an optional SSH jump.
3. **From `~/.ssh/config`** — the alias already carries user, port and
   ProxyJump; nothing else is asked.

The chosen host is then **checked**, not assumed: `pveversion` proves it is a
Proxmox, `id -u` and `sudo -n true` decide whether commands need `sudo`, and an
unknown SSH host key is offered for recording (with `ssh-keyscan`, never by
disabling the check — a hypervisor is not a throwaway VM).

```bash
# Ce que l'outil envoie, et qu'on peut rejouer à la main :
ssh erplibre@pve1 sudo sh -c 'qm list'
ssh erplibre@pve1 sudo sh -c 'pvesm status --content images'
```

## Why SSH and `qm`, not the REST API

The API needs a token or a ticket to create and renew. `qm` is the path every
Proxmox administrator knows, the repository already manages SSH access
(`~/.ssh/config`, ProxyJump, keys), and the commands stay readable in the log —
so they can be replayed by hand. That is how every failure of this module was
diagnosed.

`sudo sh -c '<whole command>'` and not `sudo <command>`: these commands are
sequences and redirections. Prefixing with sudo would elevate only the first
word, and the redirection would still be the unprivileged shell's.

## Four traps met on a real host

A Proxmox installed **on Debian** has no `vmbr0` — the ISO installer creates
one, that procedure does not. And `qm create` requires a bridge.

The menu offers an **internal** bridge (`vmbr0`, `10.10.10.1/24`, NAT through
the uplink). Never adding the physical NIC to a bridge is deliberate: that
moves the host address and cuts the SSH session in progress — remotely, there
is no way back. A LAN-facing bridge is printed as a stanza to apply from a
console.

On an internal bridge no DHCP answers, so the address is **static**, derived
from the VMID — and therefore known before the VM boots. Looking for it
afterwards was absurd.

The Debian cloud image does not ship `qemu-guest-agent`, so Proxmox cannot tell
the address of a DHCP guest: it does not hand out the leases. The fallback is
the host's own neighbour table (`ip neigh`), which needs nothing from the guest.

## The menu, entry by entry

The seventeen QEMU/KVM entries have their counterpart. Four of them are the
**same code**, because it is the same work: reopening the install monitoring,
the remote desktop tunnel, the Android emulator and the image catalog. They
reach Proxmox guests through the `~/.ssh/config` entries that entry 13 writes,
with the Proxmox host as ProxyJump.

```text
[1] Déployer une VM        [8]  Redimensionner un disque   [15] Émulateur Android *
[2] Prévisualiser          [9]  Effacer des VM             [16] Périphériques USB
[3] Télécharger une image  [10] Nettoyer (orphelins)       [17] Catalogue d'images *
[4] Rouvrir le suivi *     [11] Tester une VM (Odoo)       [18] Exemple (dry-run)
[5] Lister (qm list)       [12] Statistiques               [19] Changer d'hôte
[6] Adresse IP d'une VM    [13] Configuration SSH          [20] Audit de performance
[7] Console d'une VM       [14] Tunnel bureau distant *   [21] Rapport JSON de l'audit
                                                           [22] Modes de l'audit
                                        * code partagé avec le menu QEMU/KVM
```

## USB devices (Stream Deck)

Entry 16 passes a USB device plugged into the Proxmox **node** to a VM: it
lists the node's devices with `pvesh get /nodes/<node>/hardware/usb`
(Elgato Stream Decks first), takes the first free `usbN` port and shows the
`qm set` command before running it. The same entry lists and detaches the
`usbN` ports of the VM.

Unlike libvirt, there is no live/config choice: `qm set -usbN` writes the VM
configuration, so the attachment is always persistent. A running VM gets the
device at once when its `hotplug` option includes `usb` (the default),
otherwise at its next start. `host=VID:PID` follows the device across
replugs, so no udev rule is needed on the node; two identical devices are
told apart by their physical port (`host=BUS-PORT`).

A VM gets `usb0` to `usb13` on PVE 8 and later, `usb0` to `usb4` before.

```bash
qm set 100 -usb0 host=0fd9:0080,usb3=1   # attacher
qm set 100 -delete usb0                  # détacher
```

### A deck plugged into the workstation (SPICE)

When the deck is plugged into the workstation that shows the VM rather than
into the node, the same entry redirects it over SPICE, the counterpart of the
libvirt `usbredir`. It gives the VM a SPICE display (`vga: qxl` when the
current one is not `qxl`, `virtio` or `virtio-gl`) and one `usbN: spice` port
per deck plugged in here, in a single confirmed `qm set`. A display change
applies at the next start of the VM: the menu offers `qm reboot`, which
applies the pending configuration (a reboot from inside the guest does not).

It then opens an ssh tunnel to the node's SPICE proxy (port 3128) along the
menu's ssh path, fetches a ticket with `pvesh create
/nodes/<node>/qemu/<vmid>/spiceproxy`, writes it as a private `.vv` file
(mode 0600, deleted as soon as `remote-viewer` has read it) and starts
`remote-viewer` with the filter that redirects every Stream Deck. The ticket's
password expires thirty seconds after `pvesh` returns it. The workstation's
ERPLibre Home deck service is stopped, after confirmation, just before
`remote-viewer` starts; it is restarted if `remote-viewer` cannot start.
Without a display, the menu prints the `remote-viewer` command to run on the
workstation.

```bash
qm set 100 -vga qxl -usb1 spice          # affichage SPICE, un port redirigé
qm reboot 100                            # applique l'affichage
```

## Host performance audit (read-only)

`host_perf_audit.py` samples `/proc` and `/sys` every `--interval` seconds
(5 by default) for `--duration` (`60`, `30s`, `10m`, `2h`, `1h30m`; 1 second
to 7 days), then gives a verdict per resource — `ok`, `watch` or
`limiting` — for the processor, memory, disks and network, the answer to
"are SSD disks justified?", and the settings worth considering (ZFS
compression and atime, ARC maximum, `vm.swappiness`, VM disk options…),
each **printed** with the command that would apply it. Without `--apply`,
no setting is ever changed: as root, the audit writes only its own state
file (see below), and with `--io-latency`, `kernel.task_delayacct` for the
length of the measurement.

It covers pressure stall information (`/proc/pressure`), per-disk
utilisation and wait (rotational disks are judged on utilisation and wait,
SSD and NVMe on wait only), swap activity, ZFS (ARC hit ratio, pool fill,
fragmentation, health, latency) and, on a Proxmox host with cgroup v2, each
running container and VM, named from `/etc/pve`; `--no-guests` skips that
per-guest measurement, and `--top N` sets how many guests the text report
shows, busiest on the disks first (8 by default). A pool's disks are read
from its own vdevs (`zpool status -P -L`): an idle backup HDD outside any
pool never makes the answer "yes, buy SSD".

**Guests on ZFS.** ZFS bypasses the block layer, so a guest's cgroup
`io.stat` stays at zero there: the throughput, reads/s and writes/s of a
guest come from the `objset` counters of its datasets and zvols
(`/proc/spl/kstat/zfs/<pool>/objset-*`), four numbers per guest whatever
its number of disks. These counters are logical — ARC hits included,
writes before compression — so they show what the guest asks of the pool.
Guests are sorted by operations, those off ZFS after them by throughput,
and the SSD answer names a guest only when it has measured activity on a
rotational pool. The pool waits come from `zpool iostat -y`, run in the
background over the measurement itself, never from averages since the pool
was imported.

**Reliability and data loss.** Without any state between runs, the audit
also judges: non-zero READ, WRITE or CKSUM counters and an `errors:` line
other than "No known data errors" in `zpool status`, even on an ONLINE
pool; a last scrub older than 40 days or no completed scrub; a degraded
software RAID in `/proc/mdstat`; the raw SMART attributes 5, 187, 197 and
198 (`smartctl -n standby -H -A`, a disk in standby left asleep). Run as
root without `smartctl`, it notes that disk health is not checked and shows
`apt install smartmontools`. From `/etc/pve` it reports what loses data at
the first failure: a container mount point `mpN` without `backup=1`, a VM
disk in `backup=0` or `cache=unsafe` (raised to high), a running guest in no
vzdump job (`jobs.cfg`, or `vzdump.cron` on older hosts; a job restricted
to another node does not count), no successful
backup in the last 7 days (task index), and more memory promised to the
running guests than the host has. Templates are skipped. A guest left
locked by an interrupted task is offered `pct unlock` or `qm unlock` only
when `/var/log/pve/tasks/active` shows no task of it running, no backup of
several guests and no clone; `suspended` (a hibernated VM) and `mounted`
are never offered an unlock. `iothread=1` is
advised with the controller change when `scsihw` is not `virtio-scsi-single`,
and `sync=standard` on a rotational pool without a log device comes with
the advice to add a mirrored SSD log first.

**When the disks wait.** Waiting is split by top-level cgroup (`lxc`,
`qemu.slice`, `system.slice`, `user.slice`, from the delta of
`io.pressure`) and the host tasks that load the disks — vzdump, zfs send or
scrub, rsync, compression — are named, seen at the start or the end of the
measurement. A guest is named as the one that waited most only from 0.05 %
of its time; under that, while the host waits, the report places the wait
in the host's own tasks. Over three full hours or more (an hour started or
ended during the measurement does not count), when the worst quarter
of the hours carries 60 % of the wait and the other hours stay under 5 %,
the SSD answer becomes "not for the whole day" (`not_whole_day` in JSON)
with those hours and the Proxmox tasks that ran in them: a nightly backup
does not justify SSD for the day.

**Space, snapshots and backups.** Each pool gets its free and used space
(root dataset), the room held by snapshots with their number and the
oldest one, and its largest datasets. A dataset with a `refquota` and less
than 10 % of it free (or under 2 GiB and 30 %) is reported, high under
5 %: on a container disk the advice names the mount point and shows
`pct resize ID rootfs|mpN +NG`. The room left by the quota is
`refquota - referenced`: disks that lack room only because their pool is
nearly full get one advice per pool, without `pct resize`, which would
free nothing. Guest snapshots older than 60 days — replication (`__…`) and
`vzdump` ones excluded — are listed per guest with `pct delsnapshot` or
`qm delsnapshot` commands (none while the guest is locked) and
`zpool list` to compare with the FREE shown before; the room they free is
given as a minimum, the sum of their `used`, since no ZFS destroy, not
even a dry run, is ever started. Only the snapshots that the guest
configuration lists as a `[name]` section get these commands; the others,
made outside Proxmox (by hand, by an automatic snapshot tool), get a
separate advice with `zfs list` only. The PostgreSQL folder of each
container (`/var/lib/postgresql`) is checked for `recordsize=16K`, `[OK]`
or the `zfs set` command: on each `mpN` mounted below it (a data folder
such as `16/main`), otherwise on the longest `rootfs` or `mpN` mount point
that holds it; the folder is read without following any link the guest
may have put there. The BACKUPS section reads `storage.cfg`, `jobs.cfg`
and `/etc/vzdump.conf`, walks each dump folder (3 levels, 20000 entries at
most, no link followed) and gives the backups per guest (protected ones
counted apart), the retention in force, other large files and folders
left by an interrupted backup, the jobs and the backups of the last 3
days. The retention in force follows vzdump's order: the job's, then the
storage's, then `/etc/vzdump.conf`'s; a job with `keep-all=1` keeps
everything. A disabled storage is not walked, nor is a network storage
(NFS, CIFS, GlusterFS, CephFS, or a folder on such a mount) whose
`stat -f` does not answer within 10 s. Backups kept in a sub-folder that
`pvesm list` does not see — where the retention never applies — are
reported with their paths, as are those beyond a `keep-last` retention
(never a protected one, nor when several jobs with different retentions
write to the storage) and those of guests that no node of the cluster
knows (`/etc/pve/nodes/*`); no file is written and no removal command is
offered.
Backups without retention, filling a full pool or sharing the guests' pool
(read in `/proc/mounts`: a NFS share under a ZFS root is on no pool) also
give advice. The pool waits come from one `zpool iostat -y` line per
sample interval: averages weighted by operations, the 95th percentile and
the peak of the read wait, `watch` when 5 % of the intervals waited 25 ms
or more. A guest making a quarter of the guests' writes on a rotational
pool while the host waits gets the command that finds the writer inside
it. Each `zdN` of the disk table is named by its dataset and guest
(`/dev/zvol`). Beyond data loss, the guest configuration is checked for
`onboot`, a privileged or unconfined container, the QEMU guest agent,
`discard=on` on a disk of a `zfspool` storage, an emulated network card and memory promised beyond
80 % of the RAM on ZFS; the GUEST CONFIGURATIONS section gives one `[OK]`
line per healthy guest and notes (host folder mounted, unused disks, no
core limit, small container without swap, large VM without ballooning, a
lock held by a running task).

**Swappiness.** The advice follows the swap in use, read from
`/proc/swaps`. With a zram swap it recommends 100 when the value is under
60, as `TODO › Execute › System › Swap memory` does; with a disk swap
alone, used beyond 512 MiB, it recommends 10, which keeps the guests in RAM
on a ZFS host. It names the `sysctl.d` file that sets the value at boot, in
systemd's order — the last name wins, so `99-zz-swap.conf` overrides a
`90-` file — and edits that file when it lies under `/etc`, otherwise
creates `/etc/sysctl.d/99-zz-swap.conf`, the file Swap memory writes.
systemd-sysctl never reads `/etc/sysctl.conf` unless a `sysctl.d` link
leads to it: on such a host that file only counts for `sysctl --system`,
which applies it last, so the audit names it apart and edits it as well. The
audit measures over time and, without `--apply`, changes nothing (with
it, only the running value); Swap memory applies the settings, boot file
included, on the machine where TODO runs, and `TODO › Execute › System ›
System diagnostic` describes that machine at one instant.

It is a single file, standard library only, runnable by the `python3` of a
host from Debian 10 on. Entry `[20]` of this menu sends it to the
remembered host over `ssh -T` with the file on stdin, or runs it on this
machine; `TODO › Execute › Production › Host audit` and `TODO › Execute ›
System › Performance audit of this machine` also run it locally, with the
`local` host profile. Ctrl-C stops
the measurement early and still prints the report when the script runs on
the host itself; over ssh, a local Ctrl-C closes the connection and the
report is lost. `--json` prints a document with stable keys, `--csv FILE`
keeps the raw samples (on the measured host); a write error on it (full
disk) disables the file, not the audit. Entry `[21]` of this menu and
`TODO › Execute › Production › Host audit › JSON report` run the audit
with `--json` and keep its output on this machine, in
`private/production/audit/<local|pve-target>-YYYYMMDD-HHMMSS.json` (mode
0600, never over an existing file; removed when the audit wrote nothing),
the progress staying on the terminal. Each one-time command (`zpool`, `zfs`, `smartctl`) is
abandoned after 20 s, even when stuck on a suspended pool (`pvesm list`
after 60 s), as is the background `zpool iostat -y` 20 s after the
measurement ends, and `smartctl` leaves a disk in standby asleep. Exit codes: 0 audit done, 2 could not run
(arguments, refused profile), 130 interrupted before measuring, 4
`--apply` stopped by a failure after a first change.

**State between runs.** As root, each audit and each `--health` keeps the
counters that announce a failure — SMART attributes, READ/WRITE/CKSUM
errors of the pools — in `/var/lib/erplibre-host-audit/state.json`
(directory 0700, file 0600, replaced in one rename), and the next run
reports any counter that grew, for the same disk model; no performance
measurement is kept there. `--no-state` neither reads nor writes it,
`--remove-state` removes it and exits (`TODO › Execute › Production ›
Host audit › Remove the audit state file`, or entry `[22]` of this menu
for the remote host).

**More modes.** Entry `[22]` of this menu, and the entries after the JSON
report in `TODO › Execute › Production › Host audit`, run them on the
remote host or on this machine:

- `--health`: the state of the host in a few seconds, without measuring:
  SMART verdict and failure counters (5, 187, 197, 198 as soon as they
  leave 0; 188 and 199 only when they grow), NVMe wear and spare, disk
  temperature, pool state, errors, damaged files, scrub age and fill,
  degraded software RAID, kernel disk or blocked-task messages of the last
  24 h, an almost full root, container disks almost full, failed backups
  over 3 days or none in 2 days while a job is active, and an inactive
  `smartmontools` or `zfs-zed`. Exit code 0 healthy, 1 something to watch,
  3 a problem (2 stays "could not run"); the menu offers sudo.
- `--raw-state`: the raw state of the host as Markdown on stdout — the
  output of read-only commands (`zpool`, `zfs`, `df`, `lsblk`, `pvesm`,
  `pct`/`qm list`, timers, kernel journal of 3 days, processes, `smartctl
  -a` as root), `/proc/mdstat`, PSI, ARC, ZFS module parameters,
  `storage.cfg`, `jobs.cfg`, `vzdump.conf`, Proxmox tasks of 7 days, each
  guest configuration and the state file — with every value that looks
  like a password, token or key masked (`***`). Nothing is measured. The
  menus keep it on this machine only, in
  `private/production/audit/<local|pve-target>-YYYYMMDD-HHMMSS.md` (0600):
  it describes the host and its guests.
- `--inside` (root on the Proxmox host, sudo required from the menu): a
  read-only `sh` script, a constant of the file, runs in each running
  guest — `pct exec` for a container, `qm guest exec` only when the VM
  enables the agent — and reports a Docker container restarting in a loop
  or just failed, failed services (the failures normal in a container left
  out), a unit writing 300 journal lines in 10 minutes, a journal of 2 GiB,
  a file system 90 % full and the processes writing the most; 30 guests at
  most, 900 s in all. In each container running PostgreSQL, the
  `pg_statio_user_tables` counters, and `pg_stat_statements` when it is
  loaded, are read at the start and the end of the measurement as
  `postgres`, in read-only transactions, and the report names the tables
  and normalized queries that read the disk; the SQL that would enable
  `track_io_timing` or `pg_stat_statements` is only printed.
- `--io-latency` (root): the block I/O wait of each process and guest over
  the measurement, from the kernel's delay accounting —
  `kernel.task_delayacct` is set to 1 for the measurement when it is 0,
  and set back by a `finally`, also on Ctrl-C, SIGTERM or SIGHUP — and,
  when they are installed, the eBPF tools `biolatency` (libbpf-tools
  first, then bcc; a disk with 1 % of its operations at 128 ms or more is
  to watch) and `zfsslower`. Missing tools are skipped with a note; a bcc
  that cannot compile its probe for the running kernel is explained.
- `--parent-files` (profile setting): files stored directly on a parent
  ZFS dataset, outside any guest disk, located by a bounded walk (60,000
  entries or 12 s, same file system, links not followed).
- `--collect` (profile setting): the read-only commands the code attaches
  to some suggestions (`zpool status -v`, `smartctl -a`, `mdadm --detail`,
  `zfs list -o space`) are run once each, 60 s each and 240 s in all, and
  their last 40 lines added to the report. They are argument lists built
  by the code, never a command text parsed to decide what runs.

**Reversible tunings (`--apply`, root).** After the report, `--apply`
applies the suggestions that can be put back exactly, and only those:
`vm.swappiness` (sysctl), the ZFS module's `zfs_arc_max`, the I/O
scheduler of a disk — running values, back to the boot value at the next
reboot — and the ZFS `compression`, `atime`, `sync` and `recordsize` of a
dataset, which stay. Each previous value is read first (`zfs get` gives
its source too), and the list shows every change as `old -> new`, with
the suggestions left aside and why: a value already in place, a previous
value that cannot be read, the disk of a running guest — or of any guest
when cgroup v2 cannot tell —, a parent dataset whose property such a disk
inherits (`zfs get -r` lists them), `sync=standard` on a rotational pool still
without a log device. ONE confirmation on the terminal follows, `--yes`
skips it; a negative or empty answer, or no terminal, changes nothing and
writes nothing. The values are read again after the answer and nothing is
done if one moved meanwhile. The undo script,
`/var/lib/erplibre-host-audit/undo-YYYYMMDD-HHMMSS.sh` (0700, in the
directory of the state file), is written before the first change and its
path printed: it puts back each value, last change first — `zfs set` of
a local value, `zfs inherit` of an inherited or default one, `zfs inherit
-S` of a received one, and for `zfs_arc_max` the ARC limit in force
(`c_max`), since writing back 0 leaves the new limit in place. Each change
is read back; the first failure stops
the rest and prints the undo command (exit code 4). Never a deletion, a
package installation, a systemd unit nor a boot file (`sysctl.d`,
`modprobe.d`, initramfs: those commands stay printed). `TODO › Execute ›
Production › Host audit › Apply the reversible tunings` runs it on this
machine under sudo, without `--yes`: the list is the simulation, the
question comes from the audit itself. Over `ssh -T` the host has no
terminal: read the list of a first run, then run again with `--apply
--yes`.

**Host profile.** `--profile FILE` reads the measurement settings —
`duration`, `interval`, `no_guests`, `top`, `verbose`, `no_state`,
`parent_files`, `collect` — from a JSON
profile, one per host, distinct from the instance profiles:
`private/production/host/local.json` for this machine,
`private/production/host/pve-<target>.json` for a remote host (characters
outside `[A-Za-z0-9_.@-]` become `_`; the prefix keeps a host alias named
`local` apart). Its content is
`{"version": 1, "host": "<local|target>", "host_perf_audit": {...}}`.
Without `--profile`, no profile is looked for: a remote host does not have
the file, and a run over ssh receives explicit arguments. The command line always wins over the
profile; `--csv`, `--json`, `--root`, the modes (`--health`,
`--raw-state`, `--inside`, `--io-latency`, `--remove-state`), `--apply`
and `--yes` are not profile settings. An unknown
key is reported on stderr and ignored. A profile writable by every account,
a symbolic link, a control character, a version newer than 1 or a value
the option itself would refuse ends with code 2. The values taken from the
profile are announced on stderr before the measurement
(`--duration 600 (profile)`) and noted in the report. The file stays a
single file: it applies the rules of `script/lib_ops/profil.py` without
importing it.

```bash
./script/proxmox/host_perf_audit.py --duration 10m
sudo ./script/proxmox/host_perf_audit.py --duration 24h --csv /var/tmp/perf.csv
sudo ./script/proxmox/host_perf_audit.py --health
sudo ./script/proxmox/host_perf_audit.py --duration 30m --inside --io-latency
./script/proxmox/host_perf_audit.py --profile private/production/host/local.json --top 3
ssh -T root@pve.example.org python3 -I - --duration 2h < script/proxmox/host_perf_audit.py
```

## Verified

Deploying a VM inside a Proxmox that itself runs in a libvirt VM: image
downloaded on the host, internal bridge created, static address, cloud-init
user and key, disk resized, `qm start`. Then `ssh vm-essai` from the outside
reaches it through the jump — three nested levels. Resize `12G → 16G`, delete
with `--purge`, orphan scan: all checked against Proxmox VE 9.2.11.
