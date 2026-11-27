<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->

<!-- [en] -->
# Deploying VMs on a Proxmox VE host

<!-- [fr] -->
# Déployer des VM sur un hôte Proxmox VE

<!-- [en] -->
Two different things live in this directory:

- `install_proxmox.sh` turns a Debian into a Proxmox hypervisor. See
  `script/qemu/README.md`, which documents the `proxmox` distro of the
  deployment catalog.
- `proxmox_deploy.py` deploys VMs **on** such a host, from
  `TODO › Execute › Deploy › Proxmox VE`, right under `QEMU/KVM`.
- `host_perf_audit.py` measures, read-only, what limits the performance of
  such a host (or of any Linux server). See
  [Host performance audit](#host-performance-audit-read-only).

<!-- [fr] -->
Deux choses différentes vivent dans ce répertoire :

- `install_proxmox.sh` transforme une Debian en hyperviseur Proxmox. Voir
  `script/qemu/README.fr.md`, qui documente la distro `proxmox` du catalogue
  de déploiement.
- `proxmox_deploy.py` déploie des VM **sur** un tel hôte, depuis
  `TODO › Execute › Deploy › Proxmox VE`, juste sous `QEMU/KVM`.
- `host_perf_audit.py` mesure, en lecture seule, ce qui limite les
  performances d'un tel hôte (ou de tout serveur Linux). Voir
  [Audit de performance de l'hôte](#audit-de-performance-de-lhôte-lecture-seule).

<!-- [en] -->
## The whole difference: the hypervisor is elsewhere

With QEMU/KVM, the hypervisor is the machine running the script. With Proxmox
it is somewhere else, so the first question is **which host** — and the answer
is remembered for the session. Three ways, all offered by the menu:

1. **From the local QEMU VMs** — a `proxmox` VM deployed here. Its address
   comes from the DHCP lease, nothing to retype.
2. **By address** — `user@host`, plus an optional SSH jump.
3. **From `~/.ssh/config`** — the alias already carries user, port and
   ProxyJump; nothing else is asked.

<!-- [fr] -->
## Toute la différence : l'hyperviseur est ailleurs

Avec QEMU/KVM, l'hyperviseur est la machine qui exécute le script. Avec
Proxmox il est ailleurs : la première question est donc **quel hôte** — et la
réponse est retenue pour la session. Trois voies, toutes proposées par le menu :

1. **Depuis les VM QEMU locales** — une VM `proxmox` déployée ici. Son adresse
   vient du bail DHCP, rien à retaper.
2. **Par adresse** — `utilisateur@hôte`, plus un rebond SSH facultatif.
3. **Depuis `~/.ssh/config`** — l'alias porte déjà l'utilisateur, le port et le
   ProxyJump ; on ne demande rien d'autre.

<!-- [en] -->
The chosen host is then **checked**, not assumed: `pveversion` proves it is a
Proxmox, `id -u` and `sudo -n true` decide whether commands need `sudo`, and an
unknown SSH host key is offered for recording (with `ssh-keyscan`, never by
disabling the check — a hypervisor is not a throwaway VM).

<!-- [fr] -->
L'hôte choisi est ensuite **vérifié**, pas supposé : `pveversion` prouve que
c'en est un, `id -u` et `sudo -n true` décident s'il faut `sudo`, et une clé
d'hôte inconnue est proposée à l'enregistrement (par `ssh-keyscan`, jamais en
désactivant la vérification — un hyperviseur n'est pas une VM jetable).

<!-- [common] -->
```bash
# Ce que l'outil envoie, et qu'on peut rejouer à la main :
ssh erplibre@pve1 sudo sh -c 'qm list'
ssh erplibre@pve1 sudo sh -c 'pvesm status --content images'
```

<!-- [en] -->
## Why SSH and `qm`, not the REST API

The API needs a token or a ticket to create and renew. `qm` is the path every
Proxmox administrator knows, the repository already manages SSH access
(`~/.ssh/config`, ProxyJump, keys), and the commands stay readable in the log —
so they can be replayed by hand. That is how every failure of this module was
diagnosed.

`sudo sh -c '<whole command>'` and not `sudo <command>`: these commands are
sequences and redirections. Prefixing with sudo would elevate only the first
word, and the redirection would still be the unprivileged shell's.

<!-- [fr] -->
## Pourquoi SSH et `qm`, pas l'API REST

L'API demande un jeton ou un ticket à créer et à renouveler. `qm` est la voie
que tout administrateur Proxmox connaît, le dépôt sait déjà gérer des accès SSH
(`~/.ssh/config`, ProxyJump, clés), et les commandes restent lisibles dans le
journal — donc rejouables à la main. C'est ainsi que chaque panne de ce module
a été diagnostiquée.

`sudo sh -c '<toute la commande>'` et non `sudo <commande>` : ces commandes sont
des suites et des redirections. Préfixer par sudo n'élèverait que le premier
mot, et la redirection resterait celle du shell non privilégié.

<!-- [en] -->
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

<!-- [fr] -->
## Quatre pièges rencontrés sur un hôte réel

Une Proxmox installée **sur Debian** n'a aucun `vmbr0` — l'installateur ISO en
crée un, cette procédure non. Or `qm create` exige un pont.

Le menu propose alors un pont **interne** (`vmbr0`, `10.10.10.1/24`, NAT par la
sortie). Ne jamais ajouter l'interface physique à un pont est un choix : cela
déplace l'adresse de l'hôte et coupe la session SSH en cours — à distance, sans
retour. Pour un pont donnant sur le LAN, la strophe est affichée, à appliquer
depuis une console.

Sur un pont interne, aucun DHCP ne répond : l'adresse est donc **fixe**, dérivée
du VMID — donc connue avant que la VM ne démarre. La chercher ensuite était
absurde.

L'image cloud Debian n'embarque pas `qemu-guest-agent`, et Proxmox ne connaît
pas l'adresse d'un invité en DHCP : il ne distribue pas les baux. Le repli est
le voisinage de l'hôte (`ip neigh`), qui ne demande rien à l'invité.

<!-- [en] -->
## The menu, entry by entry

The seventeen QEMU/KVM entries have their counterpart. Four of them are the
**same code**, because it is the same work: reopening the install monitoring,
the remote desktop tunnel, the Android emulator and the image catalog. They
reach Proxmox guests through the `~/.ssh/config` entries that entry 13 writes,
with the Proxmox host as ProxyJump.

<!-- [fr] -->
## Le menu, entrée par entrée

Les dix-sept entrées de QEMU/KVM ont leur équivalent. Quatre sont le **même
code**, parce que c'est le même travail : rouvrir le suivi d'installation, le
tunnel bureau distant, l'émulateur Android et le catalogue d'images. Elles
atteignent les invités Proxmox par les entrées `~/.ssh/config` que l'entrée 13
écrit, avec l'hôte Proxmox en ProxyJump.

<!-- [common] -->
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

<!-- [en] -->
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

<!-- [fr] -->
## Périphériques USB (Stream Deck)

L'entrée 16 passe à une VM un périphérique USB branché sur le **nœud**
Proxmox : elle liste les périphériques du nœud par
`pvesh get /nodes/<nœud>/hardware/usb` (les Stream Deck d'Elgato en tête),
prend le premier port `usbN` libre et montre la commande `qm set` avant de la
lancer. La même entrée liste et détache les ports `usbN` de la VM.

Contrairement à libvirt, il n'y a pas de choix live/config : `qm set -usbN`
écrit la configuration de la VM, l'attachement est donc toujours persistant.
Une VM en marche reçoit le périphérique tout de suite quand son option
`hotplug` contient `usb` (le défaut), sinon à son prochain démarrage.
`host=VID:PID` suit le périphérique d'un rebranchement à l'autre, donc aucune
règle udev n'est nécessaire sur le nœud ; deux périphériques identiques se
départagent par leur port physique (`host=BUS-PORT`).

Une VM dispose de `usb0` à `usb13` depuis PVE 8, de `usb0` à `usb4` avant.

<!-- [common] -->
```bash
qm set 100 -usb0 host=0fd9:0080,usb3=1   # attacher
qm set 100 -delete usb0                  # détacher
```

<!-- [en] -->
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

<!-- [fr] -->
### Un deck branché sur le poste (SPICE)

Quand le deck est branché sur le poste qui affiche la VM plutôt que sur le
nœud, la même entrée le redirige par SPICE, le pendant du `usbredir` de
libvirt. Elle donne à la VM un affichage SPICE (`vga: qxl` quand l'actuel
n'est ni `qxl`, ni `virtio`, ni `virtio-gl`) et un port `usbN: spice` par deck
branché ici, en un seul `qm set` confirmé. Un changement d'affichage s'applique
au prochain démarrage de la VM : le menu propose `qm reboot`, qui applique la
configuration en attente (un redémarrage depuis l'invité ne le fait pas).

Elle ouvre ensuite un tunnel ssh vers le proxy SPICE du nœud (port 3128) par
le chemin ssh du menu, obtient un billet par `pvesh create
/nodes/<nœud>/qemu/<vmid>/spiceproxy`, l'écrit dans un fichier `.vv` privé
(mode 0600, effacé dès que `remote-viewer` l'a lu) et lance `remote-viewer`
avec le filtre qui redirige tous les Stream Deck. Le mot de passe du billet
expire trente secondes après que `pvesh` l'a rendu. Le service deck ERPLibre
Home du poste est arrêté, après confirmation, juste avant le lancement de
`remote-viewer` ; il est relancé si `remote-viewer` ne démarre pas. Sans
affichage, le menu affiche la commande `remote-viewer` à lancer sur le poste.

<!-- [common] -->
```bash
qm set 100 -vga qxl -usb1 spice          # affichage SPICE, un port redirigé
qm reboot 100                            # applique l'affichage
```

<!-- [en] -->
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

<!-- [fr] -->
## Audit de performance de l'hôte (lecture seule)

`host_perf_audit.py` échantillonne `/proc` et `/sys` toutes les
`--interval` secondes (5 par défaut) pendant `--duration` (`60`, `30s`,
`10m`, `2h`, `1h30m` ; de 1 seconde à 7 jours), puis rend un verdict par
ressource — `ok`, `watch` ou `limiting` — pour le processeur, la mémoire,
les disques et le réseau, la réponse à « des disques SSD sont-ils
justifiés ? », et les réglages à envisager (compression et atime ZFS,
maximum de l'ARC, `vm.swappiness`, options des disques de VM…), chacun
**affiché** avec la commande qui l'appliquerait. Sans `--apply`, aucun
réglage n'est jamais modifié : en root, l'audit n'écrit que son propre
fichier d'état (voir plus bas), et avec `--io-latency`,
`kernel.task_delayacct` le temps de la mesure.

Il couvre la pression (PSI, `/proc/pressure`), l'utilisation et l'attente
de chaque disque (un disque rotatif est jugé sur son utilisation et son
attente, un SSD ou un NVMe sur son attente seulement), l'activité du swap,
ZFS (taux de succès de l'ARC, remplissage, fragmentation, santé, latence
des pools) et, sur un hôte Proxmox en cgroup v2, chaque conteneur et VM en
marche, nommés d'après `/etc/pve` ; `--no-guests` saute cette mesure par
invité, et `--top N` fixe le nombre d'invités du rapport texte, les plus
actifs sur les disques d'abord (8 par défaut). Les disques d'un pool sont
lus dans ses
propres vdev (`zpool status -P -L`) : un HDD de sauvegarde oisif, hors de
tout pool, ne fait jamais répondre « oui, des SSD ».

**Invités sur ZFS.** ZFS ne passe pas par la couche bloc : l'`io.stat` du
cgroup d'un invité y reste à zéro. Le débit, les lectures et les écritures
par seconde d'un invité viennent donc des compteurs `objset` de ses
datasets et zvols (`/proc/spl/kstat/zfs/<pool>/objset-*`), quatre nombres
par invité quel que soit son nombre de disques. Ces compteurs sont
logiques — succès de l'ARC compris, écritures avant compression — : ils
montrent ce que l'invité demande au pool. Les invités sont triés par
opérations, ceux hors de ZFS ensuite par débit, et la réponse SSD ne nomme
un invité que s'il a une activité mesurée sur un pool rotatif. Les
attentes des pools viennent de `zpool iostat -y`, lancé en arrière-plan
sur la mesure elle-même, jamais des moyennes depuis l'import du pool.

**Fiabilité et perte de données.** Sans aucun état entre deux passages,
l'audit juge aussi : des compteurs READ, WRITE ou CKSUM non nuls et une
ligne `errors:` autre que « No known data errors » dans `zpool status`,
même sur un pool ONLINE ; un dernier scrub de plus de 40 jours ou aucun
scrub mené à terme ; un RAID logiciel dégradé dans `/proc/mdstat` ; les
attributs SMART bruts 5, 187, 197 et 198 (`smartctl -n standby -H -A`, un
disque en veille laissé endormi). En root sans `smartctl`, il note que la
santé des disques n'est pas vérifiée et affiche
`apt install smartmontools`. Dans `/etc/pve`, il signale ce qui perd des
données à la première panne : un point de montage `mpN` de conteneur sans
`backup=1`, un disque de VM en `backup=0` ou en `cache=unsafe` (relevé en
high), un invité en marche hors de tout job vzdump (`jobs.cfg`, ou
`vzdump.cron` sur un hôte plus ancien ; un job réservé à un autre nœud ne
compte pas), aucune sauvegarde réussie depuis
7 jours (index des tâches), et plus de mémoire promise aux invités en
marche que l'hôte n'en a. Les modèles sont ignorés. Un invité resté
verrouillé par une tâche interrompue ne se voit proposer `pct unlock` ou
`qm unlock` que si `/var/log/pve/tasks/active` ne montre aucune tâche de
lui en cours, aucune sauvegarde de plusieurs invités et aucun clonage ;
`suspended` (VM hibernée) et `mounted` ne reçoivent jamais d'unlock.
`iothread=1` est conseillé avec le changement de contrôleur quand `scsihw`
n'est pas `virtio-scsi-single`, et `sync=standard` sur un pool rotatif sans
périphérique de log s'accompagne du conseil d'ajouter d'abord un log SSD en
miroir.

**Quand les disques font attendre.** L'attente est répartie par cgroup de
premier niveau (`lxc`, `qemu.slice`, `system.slice`, `user.slice`, d'après
le delta d'`io.pressure`) et les tâches de l'hôte qui chargent les disques
— vzdump, zfs send ou scrub, rsync, compression — sont nommées, vues au
début ou à la fin de la mesure. Un invité n'est nommé comme celui qui a le
plus attendu qu'à partir de 0,05 % de son temps ; en dessous, pendant que
l'hôte attend, le rapport place l'attente dans les tâches de l'hôte
lui-même. Sur trois heures complètes ou plus (une heure entamée ou finie
pendant la mesure ne compte pas), quand le pire quart des heures porte
60 % de l'attente et que les autres heures restent sous 5 %, la réponse SSD
devient « pas toute la journée » (`not_whole_day` en JSON), avec ces heures
et les tâches Proxmox qui y ont tourné : une sauvegarde nocturne ne
justifie pas des SSD pour la journée.

**Espace, instantanés et sauvegardes.** Chaque pool reçoit son espace
libre et utilisé (dataset racine), la place des instantanés avec leur
nombre et le plus ancien, et ses plus gros datasets. Un dataset à
`refquota` dont moins de 10 % est libre (ou moins de 2 Gio et de 30 %) est
signalé, en high sous 5 % : sur un disque de conteneur, le conseil nomme le
point de montage et affiche `pct resize ID rootfs|mpN +NG`. La place
laissée par le quota vaut `refquota - referenced` : les disques à court de
place seulement parce que leur pool est presque plein reçoivent un conseil
par pool, sans `pct resize`, qui ne libérerait rien. Les instantanés
d'invités de plus de 60 jours — hors réplication (`__…`) et `vzdump` — sont
listés par invité avec les commandes `pct delsnapshot` ou `qm delsnapshot`
(aucune tant que l'invité est verrouillé) et `zpool list` à comparer avec
le FREE d'avant ; la place libérée est donnée comme un minimum, la somme de
leurs `used`, car aucune destruction ZFS, même simulée, n'est lancée. Seuls
les instantanés que la configuration de l'invité liste en section
`[nom]` reçoivent ces commandes ; les autres, faits hors de Proxmox (à la
main, par un outil d'instantanés automatiques), reçoivent un conseil à
part, avec `zfs list` seulement. Le dossier PostgreSQL de chaque conteneur
(`/var/lib/postgresql`) est vérifié pour `recordsize=16K`, `[OK]` ou la
commande `zfs set` : sur chaque `mpN` monté dessous (un dossier de données
comme `16/main`), sinon sur le plus long point de montage `rootfs` ou
`mpN` qui le contient ; le dossier est lu sans suivre aucun lien que
l'invité y aurait posé. La section BACKUPS lit `storage.cfg`, `jobs.cfg`
et `/etc/vzdump.conf`, parcourt chaque dossier dump (3 niveaux, 20000
entrées au plus, aucun lien suivi) et donne les sauvegardes par invité
(les protégées comptées à part), la rétention en vigueur, les autres gros
fichiers et les dossiers laissés par une sauvegarde interrompue, les jobs
et les sauvegardes des 3 derniers jours. La rétention en vigueur suit
l'ordre de vzdump : celle du job, puis celle du stockage, puis celle de
`/etc/vzdump.conf` ; un job à `keep-all=1` garde tout. Un stockage
désactivé n'est pas parcouru, ni un stockage en réseau (NFS, CIFS,
GlusterFS, CephFS, ou un dossier sur un tel montage) dont le `stat -f` ne
répond pas en 10 s. Les sauvegardes gardées dans un sous-dossier que
`pvesm list` ne voit pas — où la rétention ne s'applique jamais — sont
signalées avec leurs chemins, comme celles au-delà d'une rétention
`keep-last` (jamais une protégée, ni quand plusieurs jobs aux rétentions
différentes écrivent sur le stockage) et celles d'invités qu'aucun nœud
du cluster ne connaît (`/etc/pve/nodes/*`) ; aucun fichier n'est écrit et
aucune commande de suppression n'est proposée. Des sauvegardes sans
rétention, qui remplissent un pool plein ou partagent le pool des invités
(lu dans `/proc/mounts` : un partage NFS sous une racine ZFS n'est sur
aucun pool) donnent aussi un conseil. Les attentes des pools viennent d'une ligne de
`zpool iostat -y` par intervalle d'échantillon : moyennes pondérées par les
opérations, 95e centile et pic de l'attente en lecture, `watch` quand 5 %
des intervalles ont attendu 25 ms ou plus. Un invité qui fait le quart des
écritures des invités sur un pool rotatif pendant que l'hôte attend reçoit
la commande qui trouve l'écrivain à l'intérieur. Chaque `zdN` du tableau
des disques est nommé par son dataset et son invité (`/dev/zvol`). Au-delà
de la perte de données, la configuration des invités est vérifiée pour
`onboot`, un conteneur privilégié ou non confiné, l'agent QEMU,
`discard=on` sur un disque d'un stockage `zfspool`, une carte réseau émulée et une mémoire promise
au-delà de 80 % de la RAM sur ZFS ; la section GUEST CONFIGURATIONS donne
une ligne `[OK]` par invité sain et des notes (dossier de l'hôte monté,
disques inutilisés, aucune limite de cœurs, petit conteneur sans swap,
grosse VM sans ballooning, verrou tenu par une tâche en cours).

**Swappiness.** Le conseil suit le swap en service, lu dans `/proc/swaps`.
Avec une zram, il recommande 100 quand la valeur est sous 60, comme
`TODO › Exécution › Système › Mémoire Swap` ; avec un swap sur disque seul,
utilisé au-delà de 512 Mio, il recommande 10, qui garde les invités en RAM
sur un hôte ZFS. Il nomme le fichier de `sysctl.d` qui fixe la valeur au
démarrage, dans l'ordre de systemd — le dernier nom l'emporte, donc
`99-zz-swap.conf` écrase un fichier en `90-` — et modifie ce fichier quand
il est sous `/etc`, sinon crée `/etc/sysctl.d/99-zz-swap.conf`, celui
qu'écrit Mémoire Swap. systemd-sysctl ne lit jamais `/etc/sysctl.conf`
sans lien de `sysctl.d` qui y mène : sur un tel hôte, ce fichier ne compte
que pour `sysctl --system`, qui l'applique en dernier, et l'audit le nomme à
part et le modifie aussi. L'audit mesure dans la durée et, sans
`--apply`, ne change rien (avec, la valeur en marche seulement) ; Mémoire
Swap applique les réglages, fichier de démarrage compris, sur le poste où
tourne TODO, et
`TODO › Exécution › Système › Diagnostic du système` décrit ce poste à un
instant.

C'est un seul fichier, bibliothèque standard seulement, lançable par le
`python3` d'un hôte dès Debian 10. L'entrée `[20]` de ce menu l'envoie à
l'hôte retenu par `ssh -T`, le fichier sur stdin, ou le lance sur ce
poste ; `TODO › Exécution › Production › Audit de l'hôte` et `TODO ›
Exécution › Système › Audit de performance de ce poste` le lancent aussi en
local, avec le profil d'hôte `local`. Ctrl-C
arrête la mesure plus tôt et donne quand même le rapport quand le script
tourne sur l'hôte lui-même ; par ssh, un Ctrl-C local ferme la connexion
et le rapport est perdu. `--json` produit un document aux clés stables,
`--csv FICHIER` garde les échantillons bruts (sur l'hôte mesuré) ; une
erreur d'écriture (disque plein) coupe ce fichier, pas l'audit. L'entrée
`[21]` de ce menu et `TODO › Exécution › Production › Audit de l'hôte ›
Rapport JSON` lancent l'audit avec `--json` et gardent sa sortie sur ce
poste, dans
`private/production/audit/<local|pve-cible>-AAAAMMJJ-HHMMSS.json` (mode
0600, jamais par-dessus un fichier existant ; retiré quand l'audit n'a rien
écrit), la progression restant sur le terminal. Chaque commande lancée une
fois (`zpool`, `zfs`, `smartctl`) est abandonnée après 20 s, même bloquée
sur un pool suspendu (`pvesm list` après 60 s), comme `zpool iostat -y` en
arrière-plan 20 s après la fin de la mesure, et `smartctl` laisse dormir un disque en veille.
Codes de sortie : 0 audit
fait, 2 impossible (arguments, profil refusé), 130 interrompu avant la
mesure, 4 `--apply` arrêté par un échec après un premier changement.

**État entre deux passages.** En root, chaque audit et chaque `--health`
gardent les compteurs qui annoncent une panne — attributs SMART, erreurs
READ/WRITE/CKSUM des pools — dans `/var/lib/erplibre-host-audit/state.json`
(dossier 0700, fichier 0600, remplacé d'un seul renommage), et le passage
suivant signale tout compteur qui a augmenté, pour le même modèle de
disque ; aucune mesure de performance n'y est gardée. `--no-state` ne le
lit ni ne l'écrit, `--remove-state` le retire et s'arrête (`TODO ›
Exécution › Production › Audit de l'hôte › Retirer le fichier d'état`, ou
l'entrée `[22]` de ce menu pour l'hôte distant).

**Autres modes.** L'entrée `[22]` de ce menu, et les entrées qui suivent
le rapport JSON dans `TODO › Exécution › Production › Audit de l'hôte`, les
lancent sur l'hôte distant ou sur ce poste :

- `--health` : l'état de l'hôte en quelques secondes, sans mesure :
  verdict et compteurs de panne SMART (5, 187, 197, 198 dès qu'ils
  quittent 0 ; 188 et 199 seulement quand ils augmentent), usure et
  réserve NVMe, température des disques, état des pools, erreurs,
  fichiers endommagés, âge du scrub et remplissage, RAID logiciel dégradé,
  messages du noyau des dernières 24 h sur un disque ou une tâche bloquée,
  racine presque pleine, disques de conteneurs presque pleins, sauvegardes
  en échec sur 3 jours ou aucune en 2 jours alors qu'un job est actif, et
  `smartmontools` ou `zfs-zed` inactif. Code de sortie 0 sain, 1 à
  surveiller, 3 problème (2 reste « impossible ») ; le menu propose sudo.
- `--raw-state` : l'état brut de l'hôte en Markdown sur stdout — la sortie
  de commandes de lecture (`zpool`, `zfs`, `df`, `lsblk`, `pvesm`,
  `pct`/`qm list`, minuteries, journal du noyau de 3 jours, processus,
  `smartctl -a` en root), `/proc/mdstat`, PSI, ARC, paramètres du module
  ZFS, `storage.cfg`, `jobs.cfg`, `vzdump.conf`, tâches Proxmox de 7
  jours, la configuration de chaque invité et le fichier d'état —, toute
  valeur qui ressemble à un mot de passe, un jeton ou une clé masquée
  (`***`). Rien n'est mesuré. Les menus ne la gardent que sur ce poste,
  dans `private/production/audit/<local|pve-cible>-AAAAMMJJ-HHMMSS.md`
  (0600) : elle décrit l'hôte et ses invités.
- `--inside` (root sur l'hôte Proxmox, sudo exigé depuis le menu) : un
  script `sh` de lecture, constante du fichier, tourne dans chaque invité
  en marche — `pct exec` pour un conteneur, `qm guest exec` seulement
  quand la VM active l'agent — et signale un conteneur Docker qui
  redémarre en boucle ou vient d'échouer, les services en échec (sans les
  échecs normaux dans un conteneur), une unité qui écrit 300 lignes de
  journal en 10 minutes, un journal de 2 Gio, un système de fichiers plein
  à 90 % et les processus qui écrivent le plus ; 30 invités au plus, 900 s
  en tout. Dans chaque conteneur qui fait tourner PostgreSQL, les
  compteurs de `pg_statio_user_tables`, et `pg_stat_statements` quand il
  est chargé, sont lus au début et à la fin de la mesure sous `postgres`,
  dans des transactions en lecture seule, et le rapport nomme les tables et
  les requêtes normalisées qui ont lu le disque ; le SQL qui activerait
  `track_io_timing` ou `pg_stat_statements` est seulement affiché.
- `--io-latency` (root) : l'attente des E/S bloc de chaque processus et de
  chaque invité pendant la mesure, par la comptabilité des délais du noyau
  — `kernel.task_delayacct` passe à 1 le temps de la mesure s'il valait 0,
  et revient par un `finally`, même sur Ctrl-C, SIGTERM ou SIGHUP — et,
  quand ils sont installés, les outils eBPF `biolatency` (libbpf-tools
  d'abord, puis bcc ; un disque dont 1 % des opérations prennent 128 ms ou
  plus est à surveiller) et `zfsslower`. Un outil absent est sauté avec
  une note ; un bcc qui ne compile pas sa sonde pour le noyau en marche
  est expliqué.
- `--parent-files` (réglage du profil) : les fichiers posés à même un
  dataset ZFS parent, hors de tout disque d'invité, situés par un parcours
  borné (60 000 entrées ou 12 s, même système de fichiers, liens non
  suivis).
- `--collect` (réglage du profil) : les commandes de lecture que le code
  attache à certains conseils (`zpool status -v`, `smartctl -a`, `mdadm
  --detail`, `zfs list -o space`) sont lancées une fois chacune, 60 s
  chacune et 240 s en tout, et leurs 40 dernières lignes ajoutées au
  rapport. Ce sont des listes d'arguments construites par le code, jamais
  un texte de commande analysé pour décider de ce qui s'exécute.

**Réglages réversibles (`--apply`, root).** Après le rapport, `--apply`
applique les conseils qui se remettent exactement, et eux seuls :
`vm.swappiness` (sysctl), le `zfs_arc_max` du module ZFS, l'ordonnanceur
d'E/S d'un disque — valeurs en marche, rendues à celle du démarrage au
redémarrage suivant — et les propriétés ZFS `compression`, `atime`,
`sync` et `recordsize` d'un dataset, qui restent. Chaque valeur précédente
est lue d'abord (`zfs get` en donne aussi la source), et la liste montre
chaque changement en `ancienne -> nouvelle`, avec les conseils écartés et
leur raison : une valeur déjà en place, une valeur précédente illisible,
le disque d'un invité en marche — ou de tout invité quand le cgroup v2 ne
permet pas de le savoir —, un dataset parent dont un tel disque hérite la
propriété (`zfs get -r` les liste), `sync=standard` sur un pool rotatif encore
sans périphérique de journal. UNE confirmation au terminal suit, `--yes`
la saute ; une réponse négative ou vide, ou l'absence de terminal, ne
change rien et n'écrit rien. Les valeurs sont relues après la réponse et
rien n'est fait si l'une a bougé entre-temps. Le script d'annulation,
`/var/lib/erplibre-host-audit/undo-AAAAMMJJ-HHMMSS.sh` (0700, dans le
dossier du fichier d'état), est écrit avant le premier changement et son
chemin affiché : il remet chaque valeur, dernier changement d'abord —
`zfs set` d'une valeur locale, `zfs inherit` d'une valeur héritée ou par
défaut, `zfs inherit -S` d'une valeur reçue, et pour `zfs_arc_max` la
limite de l'ARC en vigueur (`c_max`), car réécrire 0 laisse la nouvelle
limite en place. Chaque changement est relu ;
le premier échec arrête la suite et redonne la commande d'annulation
(code de sortie 4). Jamais de suppression, d'installation de paquet,
d'unité systemd ni de fichier de démarrage (`sysctl.d`, `modprobe.d`,
initramfs : ces commandes restent affichées). `TODO › Exécution ›
Production › Audit de l'hôte › Appliquer les réglages réversibles` le
lance sur ce poste sous sudo, sans `--yes` : la liste tient lieu de
simulation, la question vient de l'audit lui-même. Par `ssh -T`, l'hôte
n'a pas de terminal : lire la liste d'un premier passage, puis relancer
avec `--apply --yes`.

**Profil d'hôte.** `--profile FICHIER` lit les réglages de la mesure —
`duration`, `interval`, `no_guests`, `top`, `verbose`, `no_state`,
`parent_files`, `collect` — dans un profil JSON,
un par hôte, distinct des profils d'instance :
`private/production/host/local.json` pour ce poste,
`private/production/host/pve-<cible>.json` pour un hôte distant (les
caractères hors de `[A-Za-z0-9_.@-]` deviennent `_` ; le préfixe sépare un
alias d'hôte nommé `local`). Son contenu est
`{"version": 1, "host": "<local|cible>", "host_perf_audit": {...}}`. Sans
`--profile`, aucun profil n'est cherché : un hôte distant n'a pas le
fichier, et un lancement par ssh reçoit des arguments explicites. La ligne de commande gagne toujours sur le
profil ; `--csv`, `--json`, `--root`, les modes (`--health`,
`--raw-state`, `--inside`, `--io-latency`, `--remove-state`), `--apply`
et `--yes` ne sont pas des réglages du profil.
Une clé inconnue est signalée sur stderr puis ignorée. Un profil
inscriptible par tous, un lien symbolique, un caractère de contrôle, une
version plus récente que 1 ou une valeur que l'option refuserait elle-même
finit en code 2. Les valeurs prises du profil sont annoncées sur stderr
avant la mesure (`--duration 600 (profile)`) et notées dans le rapport. Le
fichier reste unique : il applique les règles de `script/lib_ops/profil.py`
sans l'importer.

<!-- [common] -->
```bash
./script/proxmox/host_perf_audit.py --duration 10m
sudo ./script/proxmox/host_perf_audit.py --duration 24h --csv /var/tmp/perf.csv
sudo ./script/proxmox/host_perf_audit.py --health
sudo ./script/proxmox/host_perf_audit.py --duration 30m --inside --io-latency
./script/proxmox/host_perf_audit.py --profile private/production/host/local.json --top 3
ssh -T root@pve.example.org python3 -I - --duration 2h < script/proxmox/host_perf_audit.py
```

<!-- [en] -->
## Verified

Deploying a VM inside a Proxmox that itself runs in a libvirt VM: image
downloaded on the host, internal bridge created, static address, cloud-init
user and key, disk resized, `qm start`. Then `ssh vm-essai` from the outside
reaches it through the jump — three nested levels. Resize `12G → 16G`, delete
with `--purge`, orphan scan: all checked against Proxmox VE 9.2.11.

<!-- [fr] -->
## Vérifié

Déploiement d'une VM dans une Proxmox qui tourne elle-même dans une VM
libvirt : image téléchargée sur l'hôte, pont interne créé, adresse fixe,
utilisateur et clé par cloud-init, disque redimensionné, `qm start`. Puis
`ssh vm-essai` depuis l'extérieur l'atteint par le rebond — trois niveaux
imbriqués. Redimensionnement `12G → 16G`, effacement avec `--purge`, recherche
d'orphelins : tout contrôlé contre Proxmox VE 9.2.11.
