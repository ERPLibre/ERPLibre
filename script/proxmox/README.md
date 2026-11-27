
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
[7] Console d'une VM       [14] Tunnel bureau distant *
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
each **printed** with the command that would apply it. Nothing is ever
changed.

It covers pressure stall information (`/proc/pressure`), per-disk
utilisation and wait (rotational disks are judged on utilisation and wait,
SSD and NVMe on wait only), swap activity, ZFS (ARC hit ratio, pool fill,
fragmentation, health, latency) and, on a Proxmox host with cgroup v2, each
running container and VM, named from `/etc/pve`. A pool's disks are read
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
audit measures over time and changes nothing; Swap memory applies the
settings on the machine where TODO runs, and `TODO › Execute › System ›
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
keeps the raw samples; a write error on it (full disk) disables the file,
not the audit. Each one-time command (`zpool`, `zfs`, `smartctl`) is
abandoned after 20 s, even when stuck on a suspended pool, as is the
background `zpool iostat -y` 20 s after the measurement ends, and `smartctl`
leaves a disk in standby asleep. Exit codes: 0 audit done, 2 could not run
(arguments, refused profile), 130 interrupted before measuring.

**Host profile.** `--profile FILE` reads the measurement settings —
`duration`, `interval`, `no_guests`, `top`, `verbose` — from a JSON
profile, one per host, distinct from the instance profiles:
`private/production/host/local.json` for this machine,
`private/production/host/pve-<target>.json` for a remote host (characters
outside `[A-Za-z0-9_.@-]` become `_`; the prefix keeps a host alias named
`local` apart). Its content is
`{"version": 1, "host": "<local|target>", "host_perf_audit": {...}}`.
Without `--profile`, no profile is looked for: a remote host does not have
the file, and a run over ssh receives explicit arguments. The command line always wins over the
profile; `--csv`, `--json` and `--root` are not profile settings. An unknown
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
./script/proxmox/host_perf_audit.py --profile private/production/host/local.json --top 3
ssh -T root@pve.example.org python3 -I - --duration 2h < script/proxmox/host_perf_audit.py
```

## Verified

Deploying a VM inside a Proxmox that itself runs in a libvirt VM: image
downloaded on the host, internal bridge created, static address, cloud-init
user and key, disk resized, `qm start`. Then `ssh vm-essai` from the outside
reaches it through the jump — three nested levels. Resize `12G → 16G`, delete
with `--purge`, orphan scan: all checked against Proxmox VE 9.2.11.
