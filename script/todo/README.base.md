<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->

<!-- [en] -->
TODO is an assistant robot to use ERPLibre
Execute it with `./script/todo/todo.py` or `make todo`.

For a new project, copy todo_example.json to private/todo/todo_override.json | private/todo/todo_override_private.json and edit it.

The `mail/` package is the mail client reachable from `Assistant > Mail`:
several IMAP/SMTP accounts, a local cache, and a Textual TUI. See
[../../doc/EMAIL.md](../../doc/EMAIL.md).

## Session log

Each run writes a log under `~/.local/state/erplibre/todo/`
(`$XDG_STATE_HOME/erplibre/todo/` when set); TODO prints its path on entry
and on exit. It keeps what TODO prints — menus, verdicts, reports — with the
colour codes removed, a menu shown again written once, and a full-screen
display left out; the loggers' messages, the DEBUG ones of the repository's
own scripts included, which the console does not show; and, for every command
TODO runs, the command, its output and its exit code, or only the command and
its exit code when the command needs the terminal, its output then staying on
screen. What is typed at a prompt is not recorded, though a line TODO prints
back with an answer in it is. Everything in it, log messages and crash
traceback included, goes through the masking the screen uses: secret options
and variables, configuration lines such as `admin_passwd = …`,
credentials in a URL, GitHub and GitLab tokens, JSON keys, `odoo-bin -w`,
`sshpass -p`, `curl -u` and private keys. Masking is a last line of defence,
not a guarantee: a secret printed in an unknown form stays, so the file is
private (0600, in a 0700 directory). The 30 most recent logs are kept;
`ERPLIBRE_TODO_LOG=0` turns it off.

## Where the code lives

`todo.py` carries the menus and the general helpers. Everything around a
single subject sits in its own file, and the whole thing is assembled by
mixins on the `TODO` class — one file, one subject, its header states its
boundary.

| File | What it owns |
|------|--------------|
| `todo.py` | the menus, the configuration, the general helpers |
| `qemu_menu.py` | the QEMU/KVM menu, the image catalogue, the statistics |
| `qemu_deploy.py` | deciding then running a deployment |
| `qemu_install.py` | the recipes run inside a VM |
| `qemu_manage.py` | lifecycle, disks, hardware, cleanup, addresses |
| `qemu_access.py` | SSH, tunnels, consoles, Android emulator |
| `proxmox_menu.py` | the same, on a REMOTE Proxmox VE host |
| `erplibre_target.py`, `erplibre_target_menu.py` | Execute › Deploy › [1]: putting an ERPLibre on a free path here or on a host of `~/.ssh/config`, the probe that refuses an occupied path, and the runner that reaches a target |
| `system_menu.py` | the System menu, grouped in sections: overview, disk, memory, process resources, incidents and logs |
| `system_fd.py`, `system_fd_menu.py` | open file descriptors per process, watching, `prlimit` and the session default limit |
| `system_journal.py`, `system_journal_menu.py` | `journalctl` queries, grouping, ready searches, journal persistence |
| `system_crash.py`, `system_crash_menu.py` | coredumps recorded by systemd-coredump, descriptors at the crash, `coredumpctl info` and `debug` |
| `system_io.py`, `system_io_menu.py` | IO pressure, disk and per-process throughput, the external tools (iotop, pidstat, iostat, btop) |
| `system_aide.py` | the command cheat sheet, a pure table by theme |
| `system_watch.py`, `system_watch_copie.py`, `system_watch_service.py`, `system_watch_menu.py` | the background watch: one pass and its notifications, the standalone copy it runs from, the user units and install plans, the System menu entry [14] |
| `system_plan_menu.py`, `system_conf.py`, `system_rapport.py`, `system_sudo.py` | the shared confirm-and-run protocol, the systemd configuration precedence, reports saved under `private/diagnostic/`, the sudo flow of the programs that read as root |
| `mobile_adb.py`, `mobile_menu.py` | the Mobile menu: Android devices over adb, adb over Wi-Fi set up through the cable or paired without one, phone logs filtered on the Stream Deck or the ERPLibre Home app, copied under `private/mobile/` |
| `mobile_call_probe.py` | the app checkouts that carry the call probe, or that read `CALL_VOICE`, read from `git worktree list --porcelain`, the commands that build the bench APK with the probe or with voice calls on, and the check that a bench launch is ignored |
| `mobile_app_top.py` | the RAM and CPU ranking of a phone's apps, read from `dumpsys meminfo` and `top` (or `dumpsys cpuinfo`), entry [18] of the Mobile menu |
| `mobile_app_ports.py` | the network ports of a phone and the app that holds each, read from `ss`, else `netstat`, else `/proc/net`, the uid matched to its package by `list packages -U`, the export of a reading with its public addresses masked and the comparison of two readings, entry [19] of the Mobile menu |
| `mobile_media_push.py` | music and videos pushed from the computer into an album folder of a phone: each file recognised by its first bytes (the table of the app's `MediaSniff`), names cleaned and kept unique without case, the free space read by `df`, every `adb shell` line quoted, entry [37] of the Mobile menu |
| `mobile_bench.py` | the test bench's pure core: names, ports, URLs, the Odoo conf and ntfy `server.yml`, `state.json` and `bench.env`, the LAN address choice, the run.py summary parsing |
| `mobile_bench_server.py` | the bench's PostgreSQL databases, module export, Odoo, the two proxies, ntfy, STUN and the web peer as processes with pidfiles and health checks |
| `mobile_bench_stun.py` | the bench's STUN responder: RFC 5389 Binding only, over UDP |
| `mobile_bench_callpeer.py` | the web peer for calls: the real Odoo 18 web client in a headless Chromium per peer, driven by a loopback control server |
| `mobile_emulator.py` | the computer's Android emulators: SDK and tools, AVDs read from their `.ini` files, running emulators and their process, start and stop, rendering mode and renderer, environment checks, system images, AVD creation, deletion and data wipe, the app on a ready emulator (APK ABIs, launch, screenshot, Play Store WebView page), snapshots and network and battery simulation through the emulator console, entries [21] to [35] of the Mobile menu |
| `mobile_bench_phone.py` | the bench on a device: APK variant, CA push, push prerequisites, WebView floor, emulators, scenario runs and their logs |
| `mobile_bench_control.py`, `mobile_bench_tui.py` | the `Bench` facade and the Textual screen that drives it, entry [20] of the Mobile menu |
| `ntfy_mobile.py` | the ntfy accesses and the setup link of the chat push |

The two deployment forms — libvirt here, Proxmox over there — ask the same
questions, so they share a foundation rather than each holding a copy:

| File | What it owns |
|------|--------------|
| `deploy_form_lib.py` | pure logic (sizes, plan, totals, spec), the shared CSS, the resource-row factory, the progress view |
| `deploy_form_plan.py` | the plan's gestures: overrides, locks, copies, renaming, free values |
| `qemu_deploy_form.py` | what QEMU/KVM adds: desktops, tools, branches, install profiles |
| `proxmox_deploy_form.py` | what Proxmox adds: host, storage, bridge, VMID, address |

A form inherits `PlanMixin` and provides three hooks: which presets each
resource offers, the name a VM would fall back to, and what a lock freezes.
`test_todo_deploy_form_lib.py` fails if a form redefines a gesture the
foundation already carries — that is what keeps the architecture from drifting
back into two copies.

## Call probe build

`TODO › Execute › Mobile › [7] Mobile - Compile the call probe (bench)`
first asks which bench to build: `[1]`, Enter's default, the phase 0
call probe, described below; `[2]`, the real app with voice calls on, at
the end of this section. The probe build makes the bench APK with the
app's phase 0 call probe:
`compile_and_run.sh --bench --call-probe`, without manifest repos or the
workspace root, whisper.cpp included. It offers only the app checkouts
that carry the probe, `src/call_probe/` and `android/app/src/callspike/`
both present: the main one, `mobile/erplibre_home_mobile`, which Enter
takes, then the app's other git worktrees, each shown with its branch.
It then asks for the device as the regular build does. The probe stays
off in the APK until `Options › About & maintenance › Call probe (bench)`
switches it on, in developer mode, effective at the next app start.

After the device comes the action: `[1]`, Enter's default, builds and
installs; `[2]` checks, without building, that a bench launch is ignored.
It says first that it closes the app, then stops it (`adb shell am
force-stop <package>`), which cuts off a call in progress, so the launch
is always a cold start; a stop that fails launches nothing. It then clears
the phone's log, runs `am start -n <package>/.MainActivity --es
spike_join <channel>` (channel 4 on Enter, the bench's direct
conversation), then reads `logcat -d` for up to 10 s. When the log cannot
be cleared, only the lines dated after the phone's time read before the
launch count. `join_ignored` with its reason, `not_debuggable` or
`probe_off`, is the expected answer; a page line such as `boot_join`, or
an `activity_create` without `join_ignored`, says the launch joins the
call, a debuggable build with the probe on. Nothing seen means an APK
without the probe or an app that did not start.

The bench `[2]` builds the real app with voice calls on, the APK that
`long_test/mobile_bench_calls_spike.py --measure m5 --app call` measures:
`CALL_VOICE=1 compile_and_run.sh --bench`, without manifest repos or the
workspace root. It offers only the app checkouts whose `vite.config.ts`
reads `CALL_VOICE`, the main one first, then asks for a ready device; it
asks no action, and after a build that succeeds it gives the m5 command
on that device. A bench build, never a release: under `CALL_VOICE=1`,
`compile_and_run.sh` refuses to build without `--bench`, and runs the web
build in development mode (`npm run build:dev`), which keeps the page's
`[call]` lines that m5 reads.

## uiautomator tests

The uiautomator tests section of `TODO › Execute › Mobile` runs the
scenarios of `test-uiautomator/run.py`, in the mobile app's repository,
on the phone it picks; each scenario that writes, to a server, to the
phone or to a card, says what it writes and runs only on a yes.
`[13] Run every scenario` runs `run.py` without a scenario name, which
runs every scenario except the semi-automatic ones. Before asking, it
says what each one that writes on the phone leaves there: `nfc_ui`
creates an NFC card template, then deletes it; `qr_generate` adds
« QR généré » rows to the NFC history, kept; `note_share` creates a note,
opens Android's share chooser without sharing, then deletes the note;
`maps` changes the active map source, put back at the end, downloads
an offline zone from OpenFreeMap, then deletes it, and records two GPS
tracks into notes, then deletes those notes.
Every launch, the test bench included, passes the TODO's language to
`run.py` as `UIA_LANG` (`fr` or `en`): its output is in that one
language, whatever the configuration file says.

`[14] Semi-automatic tests (NFC card)` lists the semi-automatic
scenarios, `nfc_card` and `nfc_read_actions`, and runs the one whose
number is typed; Enter runs nothing. `nfc_read_actions` writes a Wi-Fi
network with an invented password on the card, reads it, shares it as
text without its password and makes a QR code of it; the read stays in
the NFC history with a « QR généré » row. Both need a
person holding a test NFC card. The command says so first: the card stays away
from the phone until the terminal says to hold it, since a card near the
phone makes Android offer an app choice; the scenario first waits for
Enter, read from the TODO's own terminal, then each step waits up to 60 s
for the card at the back of the phone; the card is rewritten, never
locked nor erased; a note is created on the phone, then deleted. It runs
only on a yes. The
scenario acts only when `UIA_NFC_CARD` reads as on (`1`, `true`, `yes`
or `oui`); otherwise the command offers to turn it on for this run only,
through the environment of `run.py` (`UIA_NFC_CARD=1`), and the
configuration file is never written. `[15] Configure the tests` shows the
key but does not ask for it: to keep it on, write `UIA_NFC_CARD=1` in
the file by hand. `run.py nfc_card --serial <serial>`
runs in the terminal, its prompts shown as they come, and its exit code
gets the same line as the other scenarios.

## RAM and CPU ranking of the phone's apps

`TODO › Execute › Mobile › [18] Mobile - RAM and CPU ranking of the phone's
apps` takes the only ready device, or asks for one by number, then prints
two tables of the 15 heaviest apps, each process folded into its package
(`com.example.app:remote` counts for `com.example.app`). The RAM table, in
MB, reads the « Total PSS by process » section of `adb shell dumpsys
meminfo`, else « Total RSS by process », both forms of Android included
(`123,456K:` and `123456 kB:`), followed by the phone's total and used RAM.
The CPU table is one iteration of `top -b -n 1 -o
PID,USER,%CPU,%MEM,RES,NAME`, an instant sample where 100 % is one full
core; when top refuses these options, `dumpsys cpuinfo` takes over, the
average of Android's last measurement window. top runs first, so that the
meminfo walk does not show in the CPU sample; that walk, where Android
collects the PSS of every process, is the costly part of a reading, and
the last line gives the time each reading took. Enter reads again, 0 goes
back.

## Network ports of the apps

`TODO › Execute › Mobile › [19] Mobile - Network ports of the apps (adb)`
takes the only ready device, or asks for one by number, then lists its
listening sockets, the exposed ones first, and its established
connections: protocol, local address and port, remote address for a
connection, the uid and the app that owns it. The list comes from `ss
-tuanpe`, else toybox `netstat -tuanWep`, else `/proc/net/tcp`, `tcp6`,
`udp` and `udp6` read with `cat`; the line under the tables names the
source. The uid leads to its package through `cmd package list packages
-U`, else `pm list packages -U`: an app id under 10000 is a system uid
(`root`, `system`, `shell`…), an app uid no package holds stays unknown.
A system uid carries its name: the one `ps` gives on the phone, else the
`AID_*` list of AOSP's `android_filesystem_config.h` as of
`android-15.0.0_r1` (`mdnsr`, `network_stack`, `mediacodec`…).
A listening socket bound to every address (`0.0.0.0`, `::`, `*`) or to
one of the phone's addresses is exposed (a link-local one only on a
shared link, see below): other machines on that network can try to
connect; one bound to the loopback (`127.0.0.1`, `::1`) is
reachable from the phone alone, by any app allowed to use the network.
Known ports carry their name (5555 adb over TCP, 5353 mDNS, 443 HTTPS,
8069 Odoo…). Advice lines follow: adb over TCP listening on 5555, and a
root or system process exposing a listening socket, which Android's
network security best practices advise against.

The network interfaces of the phone come first, the one of Android's
default network at the top: one row per interface that carries an
address or a default route, its kind (Wi-Fi, mobile, VPN, tethering,
Ethernet), the gateways of its default routes, its DNS servers and its
addresses, the link-local ones only when it has no other. The addresses
come from `ip -o addr`, the default routes from every routing table,
since Android gives each network its own table and leaves the main one
empty; `dumpsys connectivity` adds the transport of each network Android
knows, its DNS servers and the default network. `lo` and Android's
`dummy0` carry no traffic and are left out. A listening socket bound to
one address names in its exposure the interface that carries it:
`network: one address · Wi-Fi (wlan0)`, `link-local · mobile data
(rmnet_data0)`; one bound to every address stays `network: every
address`. A link-local address (`fe80::/10`, `169.254.0.0/16`) is
reachable from its own link only: it counts as exposed on Wi-Fi
(Wi-Fi Direct and Wi-Fi Aware included), tethering or Ethernet, where
other devices share the link, not on mobile data, whose other end is the
operator's equipment, nor on a VPN. The advice against root and system
processes leaves those out; a line of its own names the system sockets
on the link-local address of mobile data, the operator's VoLTE/IMS calls
most likely. A link-local address no interface read carries reads
`link-local · unknown interface`, is not counted as exposed, and a line
of its own names its ports, since its link may be shared.

Then a table by app, the most exposed first: one row per package
(the packages of a shared uid together), per system uid or per unknown
uid, with its uids, its listening ports, the ones exposed, its
established connections and its distinct remote hosts. Sockets in a state
the phone does not name (`UNKNOWN` from netstat, a code outside the
kernel's TCP states from `/proc/net`) stay out of the port tables: the
table by app counts them per owner in an `Unnamed state` column, shown
only when there are any, and a line under the tables gives their total.
Enter reads again, `u`, offered only when there are
such sockets, lists them from the same reading, one row per protocol,
local address, raw state, uid and app with the ports as ranges; 0 goes
back.

The traffic of each app follows the table by app: the bytes received and
sent since the phone started, over Wi-Fi and over the mobile network,
then over the other networks (Ethernet, Bluetooth…) when there are any,
with the number of the app's sockets in the tables beside them, the
largest first. They come from the `UID stats` section of `dumpsys
netstats --uid`, which writes the network type as a name or as a number
depending on the Android version; Android updates this count at
intervals, not live. Two rows can stand for no app: `uninstalled apps`
and `tethering`. The table keeps its first ten rows; `t`, offered only
when it is cut, shows it whole from the same reading.

Each established connection names the network of its remote host:
`loopback`, `local network` (a network of one of the phone's interfaces,
a private range, a link-local or multicast address) or `Internet`, and a
line under the tables counts the distinct remote hosts of each. Remote
hosts keep their address, without a name: TODO makes no DNS query, and
Android keeps its DNS cache in the `dnsresolver` service, which gives
none of its entries to an adb shell.

The processes come from `ps -A -o UID,PID,USER,NAME`: a line under the
tables counts the system and unknown uids that run one and their
processes, and `p` lists them from the same reading, the uids that hold
sockets first. Each block gives the uids, the owner, the number of
processes and sockets, then the process names, `×n` for a name that runs
n times, and the number of kernel threads. Under a system uid several
daemons can hold a socket: the list says which run, when neither `ss` nor
`netstat` names the process. The processes of a package stay out, its
name already says whose they are.

The last line gives how long the ports, the package list, the traffic,
the interfaces and the processes took to read; each adb command has its
timeout, and one that expires counts as a refusal: the traffic, the
interfaces or the processes are then not read, and the screen says so
without stopping. Without
`dumpsys connectivity`, the DNS column reads `?`.

Enter reads the phone again and compares the new reading with the
previous one since the entry opened: a first column `+` marks the
listening ports and the connections that appeared, and a line under the
tables counts the new ports and connections, the closed ports and the
gone connections, then names the closed ports and the gone connections,
ten of each at most, with the app the previous reading gave them. A
socket stays the same from one reading to the next when its protocol,
local address and port, uid and, for a connection, remote host and port
match; the process name does not
count, `ss` giving it for some sockets only. Two readings from different
sources are not compared, each source writing the sockets its own way,
and a reading that gave nothing does not replace the previous one.

`e` exports the reading on screen, without reading the phone again, to
two files: a `.txt` with the screen, the whole traffic table, the
sockets in an unnamed state and the processes, and a `.json` with the
same data under English keys, for a script. The path is asked without
its extension; Enter writes under `cache/mobile_ports/ports_<date>` at
the root of the repository, which git ignores, and both paths are
printed. Neither file carries the serial number. The public addresses,
those outside the loopback, the private ranges, link-local and
multicast, are masked unless the answer is `n`: each becomes
`public-1`, `public-2`…, the same address keeping the same label, so
distinct hosts stay distinct and each remote host keeps the network it
was read on. The `.json` names the packages of the uids the reading
shows only, not every app installed. A file that already exists is
replaced only on `y`; the files are written 0600, a folder created for
them 0700.

## Mobile test bench

`TODO › Execute › Mobile › [20] Mobile test bench (TUI)` opens a Textual
screen in its own process. It runs a disposable server stack on this
computer for the uiautomator scenarios of the mobile app, which the phone
reaches over Wi-Fi; a test run needs no confirmation, and a broken state is
fixed by a reset.

- **What it starts**: Odoo 18.0 on the database `mobile_bench`, copied from
  the template `mobile_bench_tpl` (`mail`, `project`, `crm`,
  `erplibre_mobile_chat`, no demo data, users `bench_phone`, `bench_peer`
  and `bench_emu`, the group « Bench chat », the channel « Bench channel »
  and two direct chats); two reverse proxies in front of it, http and
  https; ntfy from its binary, never the system service; a STUN responder,
  the only `mail.ice.server` row of the database; the web peer for calls.
  `erplibre_mobile_chat` is
  exported from `ERPLibre/18.0_mobile_chat` with `git archive`; that repo is
  only fetched on request, never checked out or reset. Only these two
  database names can be dropped or reset.
- **Ports**: Odoo `18069` on loopback only; http `18080`, https `18443`,
  ntfy http `18090` and https `18453`, STUN UDP `3478`, on the LAN address
  only, never `0.0.0.0`. Without a LAN IPv4 the bench refuses to start. The
  default scheme is https; http sends passwords in clear on the LAN.
- **The web peer for calls**: one headless Chromium per peer (`a`, `b`…),
  each logged in as a bench user and running the real Odoo web client on
  `http://127.0.0.1:18069`; its microphone is a 440 Hz tone, and mDNS host
  names are off so a phone reaches its host candidates. Its control server
  listens on `127.0.0.1` only, on the port written to
  `cache/mobile_bench/callpeer/port`, and every command needs
  `Authorization: Bearer <BENCH_CALLPEER_TOKEN>` from `bench.env`:
  `POST /peer/<name>/<command>` with JSON arguments (`login`, `open`,
  `call`, `accept`, `decline`, `hangup`, `mute`, `state`, `stats`,
  `capture`, `mail_data`). The passwords and the token reach it through its
  environment, never its command line. It uses Selenium only when
  `chromedriver` is in PATH, otherwise the DevTools protocol directly;
  Selenium Manager never runs. A peer that does not start leaves the bench
  degraded.
- **Calls smoke test**: `long_test/mobile_bench_calls_smoke.py --root
  <checkout> [--capture <dir>]`, on a started bench whose database has
  `bench_emu` (`r` rebuilds an older one): two web peers, `bench_peer` and
  `bench_emu`, call, answer, exchange audio, mute, hang up, then ring and
  decline in a direct chat. `--capture` writes the seventeen reference
  files of the call protocol, SDP shortened and IP addresses replaced by
  documentation addresses. Exit 0 pass, 1 fail, 2 refused.
- **Files**: secrets in `private/mobile_bench/` (0700, gitignored, secret
  files 0600), working data in `cache/mobile_bench/`. The scenarios read
  `private/mobile_bench/uiautomator.env`; `private/mobile/uiautomator.env`
  is never written.
- **The CA, installed once**: the https certificate comes from a separate
  CA, « ERPLibre mobile bench test CA ». Key `i` pushes `ca.crt` to the
  phone's Download folder and shows the steps: Settings › Security ›
  Encryption & credentials › Install a certificate › CA certificate (Android
  requires a screen lock). Only the certificate leaves the computer, never
  its key. The bench APK (`b`, `compile_and_run.sh --bench`) trusts user
  CAs; the normal build does not.
- **Retiring the CA**: a user CA can sign any name, so when the bench is no
  longer used, remove « ERPLibre mobile bench test CA » from Settings ›
  Security › User credentials.
- **Never uninstalls**: the APK goes through `adb install -r` only, which
  keeps the app's data. An app signed with another key answers
  `INSTALL_FAILED_UPDATE_INCOMPATIBLE`; the bench then stops with its
  message, and never uninstalls nor clears the app's data. It never edits or
  deletes an application already added in the app.

Tabs `1`–`5`: Server (create, reset, drop, start/stop, scheme, certificate,
module, users), Phone (Wi-Fi, pairing, APK, `bench_setup`, push
prerequisites, CA), Tests (target, scenarios, results), Emulators, Log. On
quit, the screen asks whether to stop the servers or leave them running.

A status line under the header follows the action in progress, one at a
time: a spinner, its name, the elapsed time, its step and its last output
line. The APK build shows the step of `compile_and_run.sh` (web bundle,
Capacitor sync, Gradle with its current task, `adb install -r`); Gradle's
output is piped, so it prints no percentage and the current task is the
only progress shown. A scenario run shows the scenario and check under way
with its OK and FAIL counts. When the action ends, the line keeps ✅, ❌
with its reason, or ⏹ until the next one. Another action key is refused
while one runs; `Escape` cancels the APK build or a scenario run (its
process group is stopped), the other actions run to their end, and
quitting during an action asks whether to wait for it. The cancel is bound
to the action it was asked for and never reaches the next one; ⏹ shows
only when the bench confirms it stopped something, otherwise the action
ends on its real outcome.

During a scenario run, the Tests results table gains a row as soon as a
check starts (⏳ with its elapsed time), turned into ✅, ❌ or ⏭ with its
duration and detail when its status arrives; a check still open when the
run ends turns into ⏹ cancelled if the bench confirmed the cancel, ⚠
interrupted otherwise (timeout, crash, early exit). run.py's closing
summary adds no row. Each run (`Enter` on Tests, `a` for `bench_setup`) keeps its own
log, `cache/mobile_bench/runs/<YYYYmmdd-HHMMSS>-<scenarios>.log` with the
scenarios joined by `+` (folder 0700, file 0600): the run.py command
line, every output line as it came with the bench's secrets masked, then a
summary (each check with its status and detail, totals, duration, exit
meaning, screenshots). The 50 newest are kept. The Tests tab shows the path of the
last one, `g` opens it, and the end of the status line names it; when the
screen starts, the last one is the newest log of that folder.

## Emulators

`TODO › Execute › Mobile › [21] Emulator status` reads, without starting or
stopping anything, one line per AVD of the AVD directory
(`$ANDROID_AVD_HOME`, else `~/.android/avd`): API, ABI, Play Store, device
profile, size on disk; the running ones come first with their adb serial,
booting or ready state, PID, uptime, memory, WebView version and screen
size. A Graphics rendering line per AVD follows: for a running emulator,
the rendering mode it was started with, read from its command line
(`/proc/<pid>/cmdline`: `-gpu host` is hardware, `swiftshader*` or
`swangle*` software, no `-gpu` auto, any other value shown as is), then
the renderer a ready emulator really uses, read from the `GLES:` line of
`dumpsys SurfaceFlinger` (`GPU auto → software (SwiftShader)`,
`GPU hardware → <host GPU>`, `?` when it cannot be read, `–` while it
boots); for a stopped AVD, the mode remembered for its next start, else
auto (`GPU auto, at the next start`). The environment checks
follow — `/dev/kvm`, the SDK, `emulator`, `sdkmanager`, `avdmanager`, adb,
the host GPU (a `/dev/dri/renderD*` render node), free space under the SDK
— each failure with the step that fixes it.

`[22] Start an emulator` picks a stopped AVD, asks for a window or headless,
a cold or quick boot and the rendering mode: auto (no `-gpu`, the AVD's
`hw.gpu.mode` decides), hardware (`-gpu host`, the computer's GPU through
its OpenGL driver, window only, through XWayland with
`QT_QPA_PLATFORM=xcb` in a Wayland session, hence offered there only when
`DISPLAY` is set) or software
(`-gpu swiftshader_indirect`); Enter keeps the AVD's last choice, else
auto. It starts it detached, its log in
`private/mobile/emulators/<avd>.log`; a progress line follows the boot, and
Ctrl+C returns to the menu while it keeps booting. `[23] Stop an emulator`
stops it through its console (`adb emu kill`), waits for its process, then
sends SIGTERM to that PID only once `ps` shows it still runs that AVD.
`[24] Restart an emulator` stops it and starts it again with the options of
its last start, rendering mode included, or asks; a remembered hardware
mode that cannot be used (no window, or Wayland without XWayland) gives
way to auto, which it says. `[25] Stop all emulators` asks first.

`[26] Create an emulator` imposes no device profile: it copies the
reference phone, the only phone ready over USB, otherwise the only one over
adb Wi-Fi; an emulator never is one. With several phones or none, it lists
the reachable phones (model, serial reduced to its last 4 characters, link)
and the avdmanager profiles, with no default, and Enter alone creates
nothing. A Wi-Fi serial is reduced on its mDNS name before `._adb`, or on
its host with its `:port` kept whole. A typed avdmanager profile, the only
choice when no phone is reachable, is used as is, without copying a
screen. The phone is only read (`getprop`, `wm size`, `wm density`, the
override value before the physical one): its model gives the avdmanager
profile (`Pixel 9 Pro` → `pixel_9_pro`) when avdmanager lists it, otherwise
the closest generic phone profile (`medium_phone`, `small_phone`) is taken
and `config.ini` receives the phone screen (`hw.lcd.width`, `hw.lcd.height`,
`hw.lcd.density`). The reference, its screen, density, API and profile are
shown, then confirmed (Yes by default). It then picks an installed system
image, the one of the phone API offered on Enter, and asks the name
(`ERPLibre_API_<n>`, `_play` for the Play Store), the navigation from API
29 (3 buttons or gestures), the RAM and the data partition, each with a
default on Enter; `avdmanager create avd` runs without the terminal, then
`config.ini` receives the RAM, the data partition and `hw.mainKeys=no`.
The navigation is set through `cmd overlay` at the first ready start from
the menu.
`[27] Download a system image` shows the package id, its size from the
sdkmanager cache and the free space, asks, then leaves `sdkmanager` on the
terminal, which asks for a licence not yet accepted.
`[28] Delete an emulator` (`avdmanager delete avd`) and `[29] Wipe the data
of an emulator` (`emulator -wipe-data`) only take a stopped AVD, and only
once its name is typed again; the wipe starts it with its remembered
rendering mode, with the same fallback to auto. Only `emulator-<port>` serials receive a
command. A phone only receives the read-only commands that describe it
(`getprop`, `wm size`, `wm density`) when it is the reference of a creation.

The App on an emulator section works on a ready emulator, the only one
taken as is. `[30] Install the app on an emulator` installs the debug APK
(`mobile/erplibre_home_mobile/android/app/build/outputs/apk/debug/app-debug.apk`)
with `adb install -r` only, which keeps the app data, once it carries the
native libraries of the emulator ABI (`lib/x86_64/`), which a build with
`ALL_ABIS=1` gives; otherwise it says how to build one and offers the
build. An app signed with another key is never uninstalled.
`[31] Launch the app on an emulator` runs `am start -n
ca.erplibre.home/.MainActivity`. `[32] Screenshot of an emulator` saves
`private/mobile/screenshots/<avd>-<timestamp>.png` (directory 0700, file
0600) and prints its path. `[33] WebView of an emulator` shows the WebView
version against the minimum of the app; on a Play Store image it opens the
WebView page of the Play Store on the emulator, which asks once for a
Google account sign-in; without the Play Store the image cannot update its
WebView, and a `google_apis_playstore` image is the way out.

The Snapshots and simulation section works on a ready emulator too.
`[34] Snapshots of an emulator` lists the snapshots of its console
(`adb emu avd snapshot list`) and the one loaded in the session, then
saves one (`avd snapshot save`) under a name of letters, digits, `_` and
`-`, loads one (`avd snapshot load`) after a yes, and replaces or deletes
one (`avd snapshot delete`) only once its name is typed again.
`[35] Simulate network and battery on an emulator` shows the airplane
mode, Wi-Fi, mobile data, speed, latency, battery level and charger, then
turns Wi-Fi and mobile data on or off (`svc wifi`, `svc data`), the
airplane mode on or off (`cmd connectivity airplane-mode`), sets a gsm,
edge, umts, lte or full profile (`network speed`, `network delay`), a
battery level (`power capacity`), plugs or unplugs the charger
(`power ac`, `power status`), or resets everything to normal; the state
is shown again after each action. Speed, latency and battery last until
the emulator stops; network and airplane mode are Android settings,
which stay.


## Push music and videos to an album

`TODO › Execute › Mobile › [37] Mobile - Push music and videos to an album
(adb)` takes the only ready device, or asks for one by number, then
opens a browser of the computer to pick the files or folders to send, a
folder giving the files of its top level. It starts in the home folder,
or where the last pick of the session was made, and dims the files
without a media extension. Each file is
checked by its first 512 bytes with the table of the app's `MediaSniff`
(MP3, FLAC, WAV, AMR, Ogg Opus, Vorbis or FLAC, the MP4 family, Matroska
and WebM, MPEG-TS, AAC): a page or a document renamed `.mp3` is left out,
so is a file whose bytes contradict its extension, and a file over 4 GiB,
the largest a FAT32 card holds. A name without a media extension gets the
one its bytes give. A sending holds at most 500 files. A second browser
then walks the folders of the phone over adb, from `/sdcard/Music`: it
goes no higher than the shared storage `/sdcard` (also
`/storage/emulated/0`) and the cards `/storage/XXXX-XXXX`, listed above
them, and counts the files of a folder without listing them. `s` chooses
the folder shown as the album, never the top of a volume; `n` names a new
album there, whose name is refused, never changed, when it is over 240
bytes, starts with a dot or holds `" * / : < > ? \ |`; `r` reads the
folder again. Each folder is read once by `ls`, and a folder that cannot
be read, or a device gone, shows a line in the list. A new album whose
name matches an
existing folder without case joins that folder, as FAT and the phone's
shared storage compare names without case, and is created only after the
confirmation of the sending. The free space `df` reads must cover the
files plus 512 MiB, else nothing is sent.

| Key | Files of the computer | Folders of the phone |
|-----|-----------------------|----------------------|
| ↑ ↓, Page Up/Down | move | move |
| Enter | open a folder, mark a file, confirm on the « ✓ » line | open a folder, choose on the « ✓ » line |
| Space | mark or unmark a file or a folder | |
| ← or Backspace | parent folder | parent folder, then the volumes |
| `s` | confirm the marked entries | choose the folder shown |
| `n` | | name a new album here |
| `r` | | read the folder again |
| `t` | type the paths instead | type the folder instead |
| `q` or Esc | cancel | cancel |

`t`, a terminal without urwid, or an input that is not a terminal bring
back the questions: paths typed or dragged into the terminal, then the
folder of the albums (`/sdcard/Music` on Enter, or another folder under
`/sdcard/` or `/storage/`) and an album by its number, or `n` for a new
one.

After a confirmation, each file goes by `adb push`, its progress shown.
`adb push` overwrites a file of the same name silently, so the names of
the folder are read on the phone first: a name already there, compared
without case, keeps both files, the new one getting « (2) », « (3) »…
Each file sent is announced to Android's media scanner. Ctrl+C during a
push removes that partial file from the phone and stops, the files
already sent staying; a failed push is removed too, and the next file
goes on. A new album left empty is removed. The entry cannot read the
app's library folders: Media › Rescan in the app lists the album when its
folder lies in one of them, or with « All phone media » turned on.


<!-- [fr] -->
TODO est un robot assistant pour utiliser ERPLibre
Exécutez-le avec `./script/todo/todo.py` ou `make todo`.

Pour un nouveau projet, copiez todo_example.json vers private/todo/todo_override.json | private/todo/todo_override_private.json et modifiez-le.

Le paquet `mail/` est le client courriel accessible depuis
`Assistant > Courriel` : plusieurs comptes IMAP/SMTP, un cache local, et un
TUI Textual. Voir [../../doc/EMAIL.fr.md](../../doc/EMAIL.fr.md).

## Journal de session

Chaque lancement écrit un journal sous `~/.local/state/erplibre/todo/`
(`$XDG_STATE_HOME/erplibre/todo/` s'il est défini) ; TODO en affiche le
chemin à l'entrée et à la sortie. Il garde ce qu'affiche TODO — menus,
verdicts, rapports — sans les codes de couleur, un menu réaffiché écrit une
seule fois et un affichage plein terminal laissé de côté ; les messages des
loggers, y compris le DEBUG des scripts du dépôt, que la console ne montre
pas ; et, pour chaque commande que TODO lance, la commande, sa sortie et son
code de retour, ou seulement la commande et son code quand elle a besoin du
terminal, sa sortie restant alors à l'écran. Ce qu'on tape aux invites n'y
est pas écrit, mais une ligne que TODO réaffiche avec une réponse l'est. Tout
y passe, messages des loggers et traceback d'un plantage compris, par le
caviardage de l'écran : options et variables de secret, lignes de
configuration comme `admin_passwd = …`, identifiants dans une URL, jetons
GitHub et GitLab, clés JSON, `odoo-bin -w`, `sshpass -p`, `curl -u` et clés
privées. Le caviardage est un dernier rempart, pas une garantie : un secret
imprimé sous une forme inconnue reste, d'où un fichier privé (0600, dans un
dossier 0700). Les 30 journaux les plus récents restent ;
`ERPLIBRE_TODO_LOG=0` le coupe.

## Où vit le code

`todo.py` porte les menus et les aides générales. Tout ce qui tourne autour
d'un même sujet vit dans son fichier, et l'ensemble est assemblé par des
mixins sur la classe `TODO` — un fichier, un sujet, son en-tête dit sa
frontière.

| Fichier | Ce qu'il porte |
|---------|----------------|
| `todo.py` | les menus, la configuration, les aides générales |
| `qemu_menu.py` | le menu QEMU/KVM, le catalogue d'images, les statistiques |
| `qemu_deploy.py` | décider puis exécuter un déploiement |
| `qemu_install.py` | les recettes exécutées DANS une VM |
| `qemu_manage.py` | cycle de vie, disques, matériel, nettoyage, adresses |
| `qemu_access.py` | SSH, tunnels, consoles, émulateur Android |
| `proxmox_menu.py` | la même chose, sur un hôte Proxmox VE DISTANT |
| `erplibre_target.py`, `erplibre_target_menu.py` | Exécution › Déployer › [1] : poser un ERPLibre sur un chemin libre d'ici ou d'un hôte de `~/.ssh/config`, la sonde qui refuse un chemin occupé, et l'exécuteur qui atteint une cible |
| `system_menu.py` | le menu Système, rangé en sections : vue d'ensemble, disque, mémoire, ressources des processus, incidents et journaux |
| `system_fd.py`, `system_fd_menu.py` | les descripteurs ouverts par processus, la surveillance, `prlimit` et la limite par défaut de la session |
| `system_journal.py`, `system_journal_menu.py` | les requêtes `journalctl`, le regroupement, les recherches prêtes, la persistance du journal |
| `system_crash.py`, `system_crash_menu.py` | les plantages enregistrés par systemd-coredump, les descripteurs au plantage, `coredumpctl info` et `debug` |
| `system_io.py`, `system_io_menu.py` | la pression d'IO, les débits des disques et des processus, les outils externes (iotop, pidstat, iostat, btop) |
| `system_aide.py` | l'aide-mémoire des commandes, une table pure rangée par thème |
| `system_watch.py`, `system_watch_copie.py`, `system_watch_service.py`, `system_watch_menu.py` | la surveillance en arrière-plan : un passage et ses notifications, la copie autonome qui le lance, les unités utilisateur et leurs plans d'installation, l'entrée [14] du menu Système |
| `system_plan_menu.py`, `system_conf.py`, `system_rapport.py`, `system_sudo.py` | le protocole commun de confirmation, la priorité des configurations systemd, les rapports sauvés dans `private/diagnostic/`, le flux sudo des programmes qui lisent en root |
| `mobile_adb.py`, `mobile_menu.py` | le menu Mobile : les appareils Android par adb, adb par Wi-Fi configuré par le câble ou appairé sans câble, les journaux du téléphone filtrés sur le Stream Deck ou l'application ERPLibre Home, copiés dans `private/mobile/` |
| `mobile_call_probe.py` | les dépôts de l'application qui portent la sonde d'appel, ou qui lisent `CALL_VOICE`, lus dans `git worktree list --porcelain`, les commandes qui construisent l'APK du banc avec la sonde ou aux appels vocaux allumés, et l'épreuve qui vérifie qu'un lancement du banc est ignoré |
| `mobile_app_top.py` | le classement RAM et CPU des applications d'un téléphone, lu dans `dumpsys meminfo` et `top` (ou `dumpsys cpuinfo`), l'entrée [18] du menu Mobile |
| `mobile_app_ports.py` | les ports réseau d'un téléphone et l'application qui tient chacun, lus par `ss`, sinon `netstat`, sinon `/proc/net`, l'uid rapproché de son paquet par `list packages -U`, l'export d'un relevé aux adresses publiques masquées et la comparaison de deux relevés, l'entrée [19] du menu Mobile |
| `mobile_media_push.py` | la musique et les vidéos envoyées de l'ordinateur dans un dossier d'album d'un téléphone : chaque fichier reconnu à ses premiers octets (la table de `MediaSniff` de l'application), les noms nettoyés et gardés uniques sans casse, l'espace libre lu par `df`, chaque ligne `adb shell` citée, l'entrée [37] du menu Mobile |
| `mobile_bench.py` | le cœur pur du banc d'essai : noms, ports, URL, la conf Odoo et le `server.yml` de ntfy, `state.json` et `bench.env`, le choix de l'adresse LAN, la lecture du résumé de run.py |
| `mobile_bench_server.py` | les bases PostgreSQL du banc, l'export du module, Odoo, les deux mandataires, ntfy, STUN et le pair web en processus avec pidfiles et vérifications de santé |
| `mobile_bench_stun.py` | le répondeur STUN du banc : Binding seul (RFC 5389), en UDP |
| `mobile_bench_callpeer.py` | le pair web d'appel : le vrai client web d'Odoo 18 dans un Chromium sans écran par pair, piloté par un serveur de contrôle sur la boucle locale |
| `mobile_emulator.py` | les émulateurs Android du poste : SDK et outils, AVD lus dans leurs `.ini`, émulateurs en marche et leur processus, démarrage et arrêt, mode et moteur de rendu, vérifications de l'environnement, images système, création, suppression et effacement des données d'un AVD, l'application sur un émulateur prêt (ABI de l'APK, lancement, capture d'écran, page WebView du Play Store), les instantanés et la simulation du réseau et de la batterie par la console de l'émulateur, les entrées [21] à [35] du menu Mobile |
| `mobile_bench_phone.py` | le banc sur un appareil : variante d'APK, envoi de l'autorité, prérequis du push, plancher WebView, émulateurs, passages des scénarios et leurs journaux |
| `mobile_bench_control.py`, `mobile_bench_tui.py` | la façade `Bench` et l'écran Textual qui la pilote, l'entrée [20] du menu Mobile |
| `ntfy_mobile.py` | les accès ntfy et le lien de configuration du push du clavardage |

Les deux formulaires de déploiement — libvirt ici, Proxmox ailleurs — posent
les mêmes questions : ils partagent donc un socle au lieu d'en garder chacun
une copie.

| Fichier | Ce qu'il porte |
|---------|----------------|
| `deploy_form_lib.py` | la logique pure (tailles, plan, totaux, spec), le CSS commun, la fabrique des rangées de ressources, la vue de progression |
| `deploy_form_plan.py` | les gestes du plan : surcharges, verrous, exemplaires, renommage, valeurs libres |
| `qemu_deploy_form.py` | ce que QEMU/KVM ajoute : bureaux, outils, branches, profils d'installation |
| `proxmox_deploy_form.py` | ce que Proxmox ajoute : hôte, stockage, pont, VMID, adresse |

Un formulaire hérite de `PlanMixin` et fournit trois crochets : les
préréglages de chaque ressource, le nom auquel une VM retombe, et ce qu'un
verrou fige. `test_todo_deploy_form_lib.py` échoue si un formulaire redit un
geste que le socle porte déjà — c'est ce qui empêche l'architecture de
retomber en deux copies.

## Compilation de la sonde d'appel

`TODO › Exécution › Mobile › [7] Mobile - Compiler la sonde d'appel (banc)`
demande d'abord quel banc compiler : `[1]`, défaut d'Entrée, la sonde
d'appel de la phase 0, décrite ci-dessous ; `[2]`, la vraie application
aux appels vocaux allumés, à la fin de cette section. La compilation de la
sonde construit l'APK du banc avec la sonde d'appel de la phase 0 de
l'application : `compile_and_run.sh --bench --call-probe`, sans dépôt du
manifeste ni racine du workspace, whisper.cpp compris. Elle ne propose que
les dépôts de l'application qui portent la sonde, `src/call_probe/` et
`android/app/src/callspike/` tous deux présents : le principal,
`mobile/erplibre_home_mobile`, que prend Entrée, puis les autres worktrees
git de l'application, chacun avec sa branche. Elle demande ensuite
l'appareil comme la compilation ordinaire. La sonde reste éteinte dans
l'APK tant que `Options › À propos & maintenance › Sonde d'appel (banc)`
ne l'allume pas, en mode développeur, au prochain démarrage de
l'application.

Après l'appareil vient l'action : `[1]`, défaut d'Entrée, compile et
installe ; `[2]` vérifie, sans rien compiler, qu'un lancement du banc est
ignoré. Elle annonce d'abord qu'elle ferme l'application, puis l'arrête
(`adb shell am force-stop <paquet>`), ce qui coupe un appel en cours : le
lancement part toujours d'un démarrage à froid, et un arrêt qui échoue ne
lance rien. Elle vide ensuite le journal du téléphone, lance `am start -n
<paquet>/.MainActivity --es spike_join <canal>` (canal 4 sur Entrée, la
conversation directe du banc), puis lit `logcat -d` pendant 10 s au plus.
Quand le journal ne se vide pas, seules comptent les lignes datées après
l'heure du téléphone lue avant le lancement. `join_ignored` avec sa
raison, `not_debuggable` ou `probe_off`, est la réponse attendue ; une
ligne de la page comme `boot_join`, ou un `activity_create` sans
`join_ignored`, dit que le lancement rejoint l'appel, une compilation
débogable avec la sonde allumée. Rien de vu : un APK sans la sonde ou une
application qui n'a pas démarré.

Le banc `[2]` construit la vraie application aux appels vocaux allumés,
l'APK que mesure `long_test/mobile_bench_calls_spike.py --measure m5 --app
call` : `CALL_VOICE=1 compile_and_run.sh --bench`, sans dépôt du manifeste
ni racine du workspace. Il ne propose que les dépôts de l'application dont
`vite.config.ts` lit `CALL_VOICE`, le principal d'abord, puis demande un
appareil prêt ; il ne pose pas de question d'action et, après une
compilation réussie, donne la commande de m5 sur cet appareil. Une
compilation de banc, jamais une version publiée : sous `CALL_VOICE=1`,
`compile_and_run.sh` refuse de compiler sans `--bench` et fait la
compilation web en mode développement (`npm run build:dev`), qui garde les
lignes `[call]` de la page que lit m5.

## Tests uiautomator

La section Tests uiautomator de `TODO › Exécution › Mobile` lance les
scénarios de `test-uiautomator/run.py`, dans le dépôt de l'application
mobile, sur le téléphone qu'elle choisit ; un scénario qui écrit, sur un
serveur, sur le téléphone ou sur une carte, dit ce qu'il écrit et ne part
que sur un oui. `[13] Lancer tous les scénarios` lance `run.py` sans nom
de scénario, ce qui les lance tous sauf les semi-automatiques. Avant de
demander, il dit ce que chacun de ceux qui écrivent sur le téléphone y
laisse : `nfc_ui` crée un modèle de carte NFC, puis le supprime ;
`qr_generate` ajoute des lignes « QR généré » à l'historique NFC,
gardées ; `note_share` crée une note, ouvre le choix de partage d'Android
sans rien partager, puis supprime la note ; `maps` change la source de
carte active, remise à la fin, télécharge une zone hors ligne
d'OpenFreeMap, puis la supprime, et enregistre deux traces GPS dans des
notes, puis supprime ces notes. Chaque lancement, banc d'essai compris, passe la langue du TODO
à `run.py` par `UIA_LANG` (`fr` ou `en`) : sa sortie est dans cette seule
langue, quoi que dise le fichier de configuration.

`[14] Tests semi-automatiques (carte NFC)` liste les scénarios
semi-automatiques, `nfc_card` et `nfc_read_actions`, et lance celui dont
le numéro est tapé ; Entrée ne lance rien. `nfc_read_actions` écrit sur
la carte un réseau Wi-Fi au mot de passe inventé, la lit, la partage en
texte sans son mot de passe et en fait un QR code ; la lecture reste dans
l'historique NFC avec une ligne « QR généré ». Les deux demandent une
personne tenant une carte NFC de test. La commande le dit d'abord : la carte
reste loin du téléphone jusqu'à ce que le terminal dise de la tenir, car
une carte près du téléphone fait proposer par Android un choix d'app ; le
scénario attend d'abord la touche Entrée, lue sur le terminal même du
TODO, puis chaque étape attend la carte au dos du téléphone 60 s au plus ;
la carte est réécrite, jamais verrouillée ni effacée ; une note est créée
sur le téléphone, puis supprimée. Il ne part que sur un oui. Le scénario
n'agit que si
`UIA_NFC_CARD` se lit allumé (`1`, `true`, `yes` ou `oui`) ; sinon, la
commande propose de l'allumer pour ce lancement seulement, par
l'environnement de `run.py` (`UIA_NFC_CARD=1`), et le fichier de
configuration n'est jamais écrit. `[15] Configurer les tests` montre la
clé sans la demander : pour la garder allumée, écrire `UIA_NFC_CARD=1`
à la main dans le fichier. `run.py nfc_card --serial <série>`
tourne dans le terminal, ses invites affichées au fil de l'eau, et son
code de sortie reçoit la même ligne que les autres scénarios.

## Classement RAM et CPU des applis du téléphone

`TODO › Exécution › Mobile › [18] Mobile - Classement RAM et CPU des applis
du téléphone` prend le seul appareil prêt, ou le demande par son numéro,
puis affiche deux tableaux des 15 applications les plus lourdes, chaque
processus replié sur son paquet (`com.example.app:remote` compte pour
`com.example.app`). Le tableau de la RAM, en Mo, lit la section « Total
PSS by process » de `adb shell dumpsys meminfo`, sinon « Total RSS by
process », les deux formes d'Android comprises (`123,456K:` et
`123456 kB:`), suivi de la RAM totale et utilisée du téléphone. Le
tableau du CPU est une itération de `top -b -n 1 -o
PID,USER,%CPU,%MEM,RES,NAME`, un instantané où 100 % vaut un cœur entier ;
quand top refuse ces options, `dumpsys cpuinfo` prend le relais, la
moyenne de la dernière fenêtre de mesure d'Android. top passe d'abord,
pour que le parcours de meminfo ne paraisse pas dans l'instantané du CPU ;
ce parcours, où Android relève le PSS de chaque processus, est la part
coûteuse d'une lecture, et la dernière ligne donne la durée de chacune.
Entrée relit, 0 revient.

## Ports réseau des applis

`TODO › Exécution › Mobile › [19] Mobile - Ports réseau des applis (adb)`
prend le seul appareil prêt, ou le demande par son numéro, puis liste ses
sockets à l'écoute, les exposés d'abord, et ses connexions établies :
protocole, adresse et port locaux, adresse distante d'une connexion,
l'uid et l'application qui le tient. La liste vient de `ss -tuanpe`,
sinon du `netstat -tuanWep` de toybox, sinon de `/proc/net/tcp`, `tcp6`,
`udp` et `udp6` lus par `cat` ; la ligne sous les tableaux nomme la
source. L'uid mène à son paquet par `cmd package list packages -U`, sinon
`pm list packages -U` : un appId sous 10000 est un uid du système
(`root`, `system`, `shell`…), un uid d'application qu'aucun paquet ne
porte reste inconnu. Un uid du système porte son nom : celui que `ps`
donne sur le téléphone, sinon la liste `AID_*` du
`android_filesystem_config.h` d'AOSP à `android-15.0.0_r1` (`mdnsr`,
`network_stack`, `mediacodec`…). Un socket à l'écoute lié à toutes les adresses
(`0.0.0.0`, `::`, `*`) ou à l'une des adresses du téléphone est exposé
(une adresse de lien local seulement sur un lien partagé, voir plus bas) :
les autres machines de ce réseau peuvent tenter de s'y connecter ; un
socket lié à la boucle locale (`127.0.0.1`, `::1`) n'est joignable que
depuis le téléphone, par toute application qui a le droit d'utiliser le
réseau. Les ports connus portent leur nom (5555 adb par TCP, 5353 mDNS,
443 HTTPS, 8069 Odoo…). Des avis suivent : adb par TCP à l'écoute sur
5555, et un processus root ou system qui expose un socket à l'écoute, ce
que déconseillent les bonnes pratiques de sécurité réseau d'Android.

Les interfaces réseau du téléphone viennent d'abord, celle du réseau par
défaut d'Android en tête : une ligne par interface qui porte une adresse
ou une route par défaut, son genre (Wi-Fi, mobile, VPN, partage de
connexion, Ethernet), les passerelles de ses routes par défaut, ses
serveurs DNS et ses adresses, celles de lien local seulement quand elle
n'en a pas d'autre. Les adresses viennent de `ip -o addr`, les routes par
défaut de toutes les tables de routage, car Android donne à chaque réseau
sa propre table et laisse la principale vide ; `dumpsys connectivity`
ajoute le transport de chaque réseau qu'Android connaît, ses serveurs DNS
et le réseau par défaut. `lo` et le `dummy0` d'Android ne portent aucun
trafic et sont écartés. Un socket à l'écoute lié à une adresse nomme dans
son exposition l'interface qui la porte : `réseau : une adresse · Wi-Fi
(wlan0)`, `lien local · données mobiles (rmnet_data0)` ; un socket lié à
toutes les adresses reste `réseau : toutes les adresses`. Une adresse de
lien local (`fe80::/10`, `169.254.0.0/16`) ne se joint que depuis son
propre lien : elle compte comme exposée sur le Wi-Fi (Wi-Fi Direct et
Wi-Fi Aware compris), le partage de connexion ou l'Ethernet, où d'autres
appareils partagent le lien, pas sur les données mobiles, dont l'autre
bout est l'équipement de l'opérateur, ni sur un VPN. L'avis contre les
processus root et system les laisse de côté ; une ligne à part nomme les
sockets du système sur l'adresse de lien local des données mobiles, les
appels VoLTE/IMS de l'opérateur le plus probablement. Une adresse de lien
local qu'aucune interface lue ne porte se lit `lien local · interface
inconnue`, ne compte pas comme exposée, et une ligne à part nomme ses
ports, son lien pouvant être partagé.

Puis un tableau par appli, les plus exposées d'abord : une ligne
par paquet (les paquets d'un uid partagé ensemble), par uid du système ou
par uid inconnu, avec ses uid, ses ports à l'écoute, ceux exposés, ses
connexions établies et ses hôtes distants distincts. Les sockets dans un
état que le téléphone ne nomme pas (`UNKNOWN` de netstat, un code hors des
états TCP du noyau dans `/proc/net`) restent hors des tableaux des
ports : le tableau par appli les compte par propriétaire dans une colonne
`État sans nom`, montrée seulement quand il y en a, et une ligne en donne
le total sous les tableaux. Entrée relit, `u`, offert seulement quand il y en a, les
liste à partir du même relevé, une ligne par protocole, adresse locale,
état brut, uid et appli, les ports en plages ; 0 revient.

Le trafic de chaque appli suit le tableau par appli : les octets reçus et
envoyés depuis le démarrage du téléphone, en Wi-Fi et sur le réseau
mobile, puis sur les autres réseaux (Ethernet, Bluetooth…) quand il y en
a, avec à côté le nombre de sockets de l'appli dans les tableaux, les plus
gros d'abord. Ils viennent de la section `UID stats` de `dumpsys netstats
--uid`, qui écrit le type de réseau en nom ou en nombre selon la version
d'Android ; Android met ce décompte à jour par intervalles, pas en direct.
Deux lignes ne sont à aucune appli : `applis désinstallées` et `partage de
connexion`. Le tableau garde ses dix premières lignes ; `t`, offert
seulement quand il est coupé, le montre en entier à partir du même
relevé.

Chaque connexion établie nomme le réseau de son hôte distant : `boucle
locale`, `réseau local` (un réseau d'une des interfaces du téléphone, une
plage privée, une adresse de lien local ou de multidiffusion) ou
`Internet`, et une ligne sous les tableaux compte les hôtes distants
distincts de chacun. Les hôtes distants gardent leur adresse, sans nom :
TODO ne fait aucune requête DNS, et Android tient son cache DNS dans le
service `dnsresolver`, qui n'en livre aucune entrée à un shell adb.

Les processus viennent de `ps -A -o UID,PID,USER,NAME` : une ligne sous
les tableaux compte les uid du système et inconnus qui en font tourner et
leurs processus, et `p` les liste à partir du même relevé, les uid qui
tiennent des sockets d'abord. Chaque bloc donne les uid, le propriétaire,
le nombre de processus et de sockets, puis les noms des processus, `×n`
pour un nom qui tourne n fois, et le nombre de fils du noyau. Sous un uid
du système, plusieurs démons peuvent tenir un socket : la liste dit
lesquels tournent, quand ni `ss` ni `netstat` ne nomment le processus. Les
processus d'un paquet n'y figurent pas, son nom dit déjà à qui ils sont.

La dernière ligne donne la durée de lecture des ports, de la liste des
paquets, du trafic, des interfaces et des processus ; chaque commande adb
a son délai, et un délai dépassé vaut un refus : le trafic, les
interfaces ou les processus ne sont alors pas lus, et l'écran le dit sans
s'arrêter. Sans `dumpsys connectivity`,
la colonne DNS porte `?`.

Entrée relit le téléphone et compare le nouveau relevé au précédent
depuis l'ouverture de l'entrée : une première colonne `+` marque les
ports à l'écoute et les connexions apparus, et une ligne sous les
tableaux compte les nouveaux ports et connexions, les ports fermés et
les connexions parties, puis nomme les ports fermés et les connexions
parties, dix de chaque au plus, avec l'appli que leur donnait le relevé
précédent. Un socket reste le même d'un relevé à l'autre quand son
protocole, son adresse et son port locaux, son uid et, pour une
connexion, son hôte et son port distants concordent ; le nom du
processus ne compte pas, `ss` ne le donnant que pour certains sockets.
Deux relevés de sources différentes ne se comparent pas, chaque source
écrivant les sockets à sa façon, et un relevé qui n'a rien donné ne
remplace pas le précédent.

`e` exporte le relevé affiché, sans relire le téléphone, dans deux
fichiers : un `.txt` avec l'écran, le tableau du trafic entier, les
sockets dans un état sans nom et les processus, et un `.json` avec les
mêmes données sous des clés anglaises, pour un script. Le chemin se
demande sans extension ; Entrée écrit sous `cache/mobile_ports/ports_<date>`
à la racine du dépôt, que git ignore, et les deux chemins s'impriment.
Aucun des deux fichiers ne porte le numéro de série. Les adresses
publiques, celles hors de la boucle locale, des plages privées, du lien
local et de la multidiffusion, sont masquées sauf réponse `n` : chacune
devient `public-1`, `public-2`…, la même adresse gardant la même
étiquette, si bien que les hôtes distincts restent distincts et que
chaque hôte distant garde le réseau où il a été lu. Le `.json` ne nomme
que les paquets des uid que montre le relevé, pas toutes les applis
installées. Un fichier qui existe déjà ne se remplace que sur `o` ; les
fichiers s'écrivent en 0600, un dossier créé pour eux en 0700.

## Banc d'essai mobile

`TODO › Exécution › Mobile › [20] Banc d'essai mobile (TUI)` ouvre un
écran Textual dans son propre processus. Il fait tourner sur cet ordinateur
une pile de serveurs jetable pour les scénarios uiautomator de
l'application mobile, que le téléphone joint par le Wi-Fi ; un passage ne
demande aucune confirmation, et un état cassé se répare par une remise à
zéro.

- **Ce qu'il démarre** : Odoo 18.0 sur la base `mobile_bench`, copiée du
  gabarit `mobile_bench_tpl` (`mail`, `project`, `crm`,
  `erplibre_mobile_chat`, sans données de démonstration, utilisateurs
  `bench_phone`, `bench_peer` et `bench_emu`, le groupe « Bench chat », le
  canal « Bench channel » et deux conversations directes) ; deux
  mandataires inverses devant lui, http et https ; ntfy lancé depuis son
  binaire, jamais le service système ; un répondeur STUN, seule rangée
  `mail.ice.server` de la base ; le pair web d'appel.
  `erplibre_mobile_chat` est exporté de `ERPLibre/18.0_mobile_chat` par
  `git archive` ; ce dépôt n'est récupéré que sur demande, jamais extrait ni
  remis à zéro. Seuls ces deux noms de base peuvent être supprimés ou remis
  à zéro.
- **Ports** : Odoo `18069` sur la boucle locale seulement ; http `18080`,
  https `18443`, ntfy http `18090` et https `18453`, STUN UDP `3478`, sur
  l'adresse LAN seulement, jamais `0.0.0.0`. Sans IPv4 LAN, le banc refuse
  de démarrer. Le schéma par défaut est https ; http envoie les mots de
  passe en clair sur le réseau local.
- **Le pair web d'appel** : un Chromium sans écran par pair (`a`, `b`…),
  chacun connecté sous un utilisateur du banc et faisant tourner le vrai
  client web d'Odoo sur `http://127.0.0.1:18069` ; son micro est une
  tonalité de 440 Hz, et les noms d'hôte mDNS sont coupés pour qu'un
  téléphone joigne ses candidats d'hôte. Son serveur de contrôle n'écoute
  que `127.0.0.1`, au port écrit dans `cache/mobile_bench/callpeer/port`,
  et chaque commande exige `Authorization: Bearer <BENCH_CALLPEER_TOKEN>`
  de `bench.env` : `POST /peer/<nom>/<commande>` avec ses arguments en
  JSON (`login`, `open`, `call`, `accept`, `decline`, `hangup`, `mute`,
  `state`, `stats`, `capture`, `mail_data`). Les mots de passe et le jeton
  lui arrivent par son environnement, jamais par sa ligne de commande. Il
  passe par Selenium seulement quand `chromedriver` est dans le PATH, sinon
  directement par le protocole DevTools ; Selenium Manager ne part jamais.
  Un pair qui ne démarre pas laisse le banc dégradé.
- **Essai de fumée des appels** : `long_test/mobile_bench_calls_smoke.py
  --root <checkout> [--capture <dossier>]`, sur un banc démarré dont la
  base porte `bench_emu` (`r` reconstruit une base plus ancienne) : deux
  pairs web, `bench_peer` et `bench_emu`, appellent, décrochent, échangent
  de l'audio, coupent le micro, raccrochent, puis sonnent et refusent dans
  une conversation directe. `--capture` écrit les dix-sept fichiers de
  référence du protocole d'appel, le SDP raccourci et les adresses IP
  remplacées par des adresses de documentation. Code 0 réussite, 1 échec,
  2 refus.
- **Fichiers** : les secrets dans `private/mobile_bench/` (0700, ignoré par
  git, fichiers secrets en 0600), les données de travail dans
  `cache/mobile_bench/`. Les scénarios lisent
  `private/mobile_bench/uiautomator.env` ; `private/mobile/uiautomator.env`
  n'est jamais écrit.
- **L'autorité, installée une fois** : le certificat https vient d'une
  autorité à part, « ERPLibre mobile bench test CA ». La touche `i` envoie
  `ca.crt` dans le dossier Download du téléphone et affiche les étapes :
  Paramètres › Sécurité › Chiffrement et identifiants › Installer un
  certificat › Certificat CA (Android exige un verrouillage d'écran). Seul
  le certificat quitte l'ordinateur, jamais sa clé. L'APK du banc (`b`,
  `compile_and_run.sh --bench`) fait confiance aux autorités de
  l'utilisateur ; la compilation normale, non.
- **Retirer l'autorité** : une autorité de l'utilisateur peut signer
  n'importe quel nom ; quand le banc ne sert plus, supprimer « ERPLibre
  mobile bench test CA » dans Paramètres › Sécurité › Identifiants de
  l'utilisateur.
- **Jamais de désinstallation** : l'APK passe par `adb install -r`
  seulement, qui garde les données de l'application. Une application signée
  par une autre clé répond `INSTALL_FAILED_UPDATE_INCOMPATIBLE` ; le banc
  s'arrête alors sur son message, et ne désinstalle ni n'efface jamais les
  données de l'application. Il ne modifie ni ne supprime jamais une
  application déjà ajoutée dans l'app.

Onglets `1` à `5` : Serveur (créer, remettre à zéro, supprimer,
démarrer/arrêter, schéma, certificat, module, utilisateurs), Téléphone
(Wi-Fi, appairage, APK, `bench_setup`, prérequis du push, autorité), Tests
(cible, scénarios, résultats), Émulateurs, Journal. En quittant, l'écran
demande s'il faut arrêter les serveurs ou les laisser tourner.

Une ligne de suivi, sous l'en-tête, suit l'action en cours, une seule à la
fois : un indicateur qui tourne, son nom, le temps écoulé, son étape et sa
dernière ligne de sortie. La compilation de l'APK montre l'étape de
`compile_and_run.sh` (bundle web, synchronisation Capacitor, Gradle avec sa
tâche en cours, `adb install -r`) ; la sortie de Gradle passe par un tube,
il n'affiche donc aucun pourcentage et la tâche en cours est le seul
avancement montré. Un run de scénarios montre le scénario et la
vérification en cours avec ses comptes d'OK et d'échecs. À la fin, la ligne
garde ✅, ❌ avec sa raison, ou ⏹ jusqu'à l'action suivante. Une autre
touche d'action est refusée pendant ce temps ; `Échap` annule la
compilation de l'APK ou un run de scénarios (son groupe de processus est
arrêté), les autres actions vont à leur terme, et quitter pendant une
action demande s'il faut l'attendre. L'annulation est liée à l'action pour
laquelle on l'a demandée et n'atteint jamais la suivante ; ⏹ ne s'affiche
que quand le banc confirme avoir arrêté quelque chose, sinon l'action finit
sur son issue réelle.

Pendant un run de scénarios, le tableau des résultats de l'onglet Tests
gagne une ligne dès qu'une vérification commence (⏳ et son temps écoulé),
qui devient ✅, ❌ ou ⏭ avec sa durée et son détail quand son statut
arrive ; une vérification encore ouverte à la fin du run devient ⏹ annulé
si le banc a confirmé l'annulation, ⚠ interrompue sinon (échéance,
plantage, sortie prématurée). Le résumé final de run.py n'ajoute aucune
ligne. Chaque run
(`Entrée` sur Tests, `a` pour `bench_setup`) garde son propre journal,
`cache/mobile_bench/runs/<AAAAmmjj-HHMMSS>-<scénarios>.log`, les scénarios
joints par `+` (dossier en 0700, fichier en 0600) : la ligne de commande de run.py,
chaque ligne de sortie à son arrivée avec les secrets du banc masqués, puis
un résumé (chaque vérification avec son statut et son détail, totaux,
durée, signification de la sortie, captures). Les 50 plus récents restent.
L'onglet Tests montre le chemin du dernier, `g` l'ouvre, et la fin de la
ligne de suivi le nomme ; au lancement de l'écran, le dernier est le
journal le plus récent de ce dossier.

## Émulateurs

`TODO › Exécution › Mobile › [21] État des émulateurs` lit, sans rien
démarrer ni arrêter, une ligne par AVD du dossier des AVD
(`$ANDROID_AVD_HOME`, sinon `~/.android/avd`) : API, ABI, Play Store, profil
d'appareil, taille sur le disque ; ceux qui tournent viennent d'abord, avec
leur numéro de série adb, leur état (démarre ou prêt), leur PID, leur durée,
leur mémoire, leur version de WebView et leur taille d'écran. Suit une
ligne de Rendu graphique par AVD : pour un émulateur en marche, le mode
de rendu avec lequel il a démarré, lu dans sa ligne de commande
(`/proc/<pid>/cmdline` : `-gpu host` est matériel, `swiftshader*` ou
`swangle*` logiciel, sans `-gpu` auto, toute autre valeur montrée telle
quelle), puis le moteur de rendu qu'emploie réellement un émulateur prêt,
lu dans la ligne `GLES:` de `dumpsys SurfaceFlinger`
(`GPU auto → logiciel (SwiftShader)`, `GPU matériel → <GPU de l'hôte>`,
`?` quand il ne se lit pas, `–` pendant qu'il démarre) ; pour un AVD
arrêté, le mode retenu pour son prochain démarrage, sinon auto
(`GPU auto, au prochain démarrage`). Suivent les vérifications de
l'environnement — `/dev/kvm`, le SDK, `emulator`, `sdkmanager`,
`avdmanager`, adb, le GPU de l'ordinateur (un nœud de rendu
`/dev/dri/renderD*`), l'espace libre sous le SDK —, chaque échec avec le
geste qui le corrige.

`[22] Démarrer un émulateur` choisit un AVD arrêté, demande avec fenêtre ou
sans, un démarrage à froid ou rapide et le mode de rendu : auto (sans
`-gpu`, le `hw.gpu.mode` de l'AVD décide), matériel (`-gpu host`, le GPU de
l'ordinateur par son pilote OpenGL, avec fenêtre seulement, par XWayland
avec `QT_QPA_PLATFORM=xcb` dans une session Wayland, donc proposé là
seulement quand `DISPLAY` est posé) ou logiciel
(`-gpu swiftshader_indirect`) ; Entrée garde le dernier choix de l'AVD,
sinon auto. Il le lance détaché, son journal dans
`private/mobile/emulators/<avd>.log` ; une ligne de progression suit le
démarrage, et Ctrl+C rend la main au menu pendant qu'il continue de
démarrer. `[23] Arrêter un émulateur` l'arrête par sa console
(`adb emu kill`), attend son processus, puis envoie SIGTERM à ce seul PID
une fois que `ps` montre qu'il porte encore cet AVD. `[24] Redémarrer un
émulateur` l'arrête et le relance avec les options de son dernier
démarrage, mode de rendu compris, ou les demande ; un mode matériel
retenu qui ne peut pas servir (sans fenêtre, ou Wayland sans XWayland)
cède la place à auto, ce qu'il dit. `[25] Arrêter tous les émulateurs`
demande d'abord.

`[26] Créer un émulateur` n'impose aucun profil d'appareil : il copie le
téléphone de référence, le seul prêt en USB, sinon le seul en Wi-Fi adb ;
un émulateur ne l'est jamais. Avec plusieurs téléphones ou aucun, il liste
les téléphones joignables (modèle, numéro de série réduit à ses 4 derniers
caractères, lien) et les profils d'avdmanager, sans défaut, et Entrée seule
ne crée rien. Un numéro Wi-Fi se réduit sur son nom mDNS avant `._adb`, ou
sur son hôte en gardant son `:port` entier. Un profil d'avdmanager tapé,
seul choix quand aucun téléphone n'est joignable, sert tel quel, sans
copie d'écran. Le téléphone n'est que lu (`getprop`, `wm size`,
`wm density`, la valeur forcée avant la physique) : son modèle donne le
profil d'avdmanager (`Pixel 9 Pro` → `pixel_9_pro`) quand avdmanager le
liste, sinon le profil générique de téléphone le plus proche
(`medium_phone`, `small_phone`) est pris et `config.ini` reçoit l'écran du
téléphone (`hw.lcd.width`, `hw.lcd.height`, `hw.lcd.density`). La
référence, son écran, sa densité, son API et le profil s'affichent, puis se
confirment (Oui par défaut). Il choisit ensuite une image système
installée, celle de l'API du téléphone proposée sur Entrée, et demande le
nom (`ERPLibre_API_<n>`, `_play` pour le Play Store), la navigation à
partir de l'API 29 (trois boutons ou gestes), la mémoire vive et la
partition de données, chacun avec un défaut sur Entrée ; `avdmanager create
avd` tourne sans le terminal, puis `config.ini` reçoit la mémoire, la
partition de données et `hw.mainKeys=no`. La navigation se pose par
`cmd overlay` au premier démarrage prêt lancé par le menu.
`[27] Télécharger une image système` montre l'identifiant du paquet, sa
taille d'après le cache de sdkmanager et l'espace libre, demande, puis
laisse `sdkmanager` au terminal, qui demande une licence pas encore
acceptée. `[28] Supprimer un émulateur`
(`avdmanager delete avd`) et `[29] Effacer les données d'un émulateur`
(`emulator -wipe-data`) ne prennent qu'un AVD arrêté, et seulement une fois
son nom retapé ; l'effacement le lance avec son mode de rendu retenu, avec
le même repli sur auto. Seuls les numéros de série `emulator-<port>` reçoivent une
commande. Un téléphone ne reçoit les commandes de lecture qui le décrivent
(`getprop`, `wm size`, `wm density`) que lorsqu'il est la référence d'une
création.

La section Application sur un émulateur vise un émulateur prêt, le seul
pris d'office. `[30] Installer l'application sur un émulateur` installe
l'APK de débogage
(`mobile/erplibre_home_mobile/android/app/build/outputs/apk/debug/app-debug.apk`)
par `adb install -r` seul, qui garde les données de l'application, une
fois qu'il porte les bibliothèques natives de l'ABI de l'émulateur
(`lib/x86_64/`), ce que donne une compilation `ALL_ABIS=1` ; sinon il dit
comment en compiler un et propose la compilation. Une application signée
par une autre clé n'est jamais désinstallée. `[31] Lancer l'application
sur un émulateur` lance `am start -n ca.erplibre.home/.MainActivity`.
`[32] Capture d'écran d'un émulateur` enregistre
`private/mobile/screenshots/<avd>-<horodatage>.png` (dossier 0700, fichier
0600) et affiche son chemin. `[33] WebView d'un émulateur` montre la
version de WebView face au minimum de l'application ; sur une image avec
Play Store, il ouvre sur l'émulateur la page WebView du Play Store, qui
demande une fois de se connecter à un compte Google ; sans Play Store,
l'image ne peut pas mettre sa WebView à jour, et une image
`google_apis_playstore` est l'issue.

La section Instantanés et simulation vise elle aussi un émulateur prêt.
`[34] Instantanés d'un émulateur` liste les instantanés de sa console
(`adb emu avd snapshot list`) et celui chargé dans la session, puis en
enregistre un (`avd snapshot save`) sous un nom de lettres, chiffres, `_`
et `-`, en charge un (`avd snapshot load`) après un oui, et n'en remplace
ou n'en supprime un (`avd snapshot delete`) qu'une fois son nom retapé.
`[35] Simuler réseau et batterie sur un émulateur` montre mode avion,
Wi-Fi, données mobiles, débit, latence, niveau de batterie et chargeur,
puis allume ou coupe le Wi-Fi et les données (`svc wifi`, `svc data`),
active ou désactive le mode avion (`cmd connectivity airplane-mode`), pose
un profil gsm, edge, umts, lte ou full (`network speed`, `network
delay`), un niveau de batterie (`power capacity`), branche ou débranche le
chargeur (`power ac`, `power status`), ou remet tout à la normale ; l'état
est montré de nouveau après chaque action. Débit, latence et batterie
tiennent jusqu'à l'arrêt de l'émulateur ; réseau et mode avion sont des
réglages d'Android, qui restent.

## Envoyer musique et vidéos dans un album

`TODO › Exécution › Mobile › [37] Mobile - Envoyer musique et vidéos dans
un album (adb)` prend le seul appareil prêt, ou le demande par son numéro,
puis ouvre un navigateur de l'ordinateur pour choisir les fichiers ou
dossiers à envoyer, un dossier donnant les fichiers de son premier niveau.
Il part du dossier personnel, ou de celui du dernier choix de la séance,
et atténue les fichiers sans extension de média. Chaque fichier est reconnu à ses 512 premiers octets, avec la
table de `MediaSniff` de l'application (MP3, FLAC, WAV, AMR, Ogg Opus,
Vorbis ou FLAC, la famille MP4, Matroska et WebM, MPEG-TS, AAC) : une page
ou un document renommé `.mp3` est écarté, comme un fichier dont les octets
contredisent l'extension et un fichier de plus de 4 Gio, le plus grand
qu'une carte FAT32 porte. Un nom sans extension de média reçoit celle que
donnent ses octets. Un envoi compte au plus 500 fichiers. Un second
navigateur parcourt ensuite les dossiers du téléphone par adb, à partir de
`/sdcard/Music` : il ne monte pas plus haut que le stockage partagé
`/sdcard` (aussi `/storage/emulated/0`) et les cartes `/storage/XXXX-XXXX`,
listés au-dessus d'eux, et compte les fichiers d'un dossier sans les
lister. `s` choisit le dossier affiché comme album, jamais le haut d'un
volume ; `n` y nomme un nouvel album, dont le nom est refusé, jamais
changé, s'il dépasse 240 octets, commence par un point ou porte
`" * / : < > ? \ |` ; `r` relit le dossier. Chaque dossier se lit une
fois par `ls`, et un dossier illisible, ou un appareil disparu, affiche
une ligne dans la liste. Un nouvel album dont le nom, sans casse, est celui d'un dossier existant rejoint ce
dossier, puisque FAT et le stockage partagé du téléphone comparent les
noms sans casse, et ne se crée qu'après la confirmation de l'envoi.
L'espace libre que lit `df` doit couvrir les fichiers et 512 Mio de plus,
sinon rien ne part.

| Touche | Fichiers de l'ordinateur | Dossiers du téléphone |
|--------|--------------------------|-----------------------|
| ↑ ↓, Page préc./suiv. | déplacer | déplacer |
| Entrée | ouvrir un dossier, marquer un fichier, valider sur la ligne « ✓ » | ouvrir un dossier, choisir sur la ligne « ✓ » |
| Espace | marquer ou démarquer un fichier ou un dossier | |
| ← ou Retour arrière | dossier parent | dossier parent, puis les volumes |
| `s` | valider les entrées marquées | choisir le dossier affiché |
| `n` | | nommer un nouvel album ici |
| `r` | | relire le dossier |
| `t` | taper les chemins plutôt | taper le dossier plutôt |
| `q` ou Échap | annuler | annuler |

`t`, un terminal sans urwid, ou une entrée qui n'est pas un terminal
ramènent les questions : des chemins tapés ou glissés dans le terminal,
puis le dossier des albums (`/sdcard/Music` sur Entrée, ou un autre
dossier sous `/sdcard/` ou `/storage/`) et un album par son numéro, ou `n`
pour un nouveau.

Après une confirmation, chaque fichier part par `adb push`, sa
progression affichée. `adb push` écrase sans rien dire un fichier du même
nom : les noms du dossier se lisent donc d'abord sur le téléphone, et un
nom déjà présent, comparé sans casse, garde les deux fichiers, le nouveau
recevant « (2) », « (3) »… Chaque fichier envoyé est annoncé au scanner de
médias d'Android. Ctrl+C pendant un envoi retire du téléphone ce fichier
partiel et s'arrête, les fichiers déjà envoyés restant ; un envoi en échec
est retiré aussi, et le fichier suivant part. Un nouvel album resté vide
est retiré. L'entrée ne lit pas les dossiers de la bibliothèque de
l'application : Médias › Rebalayer y liste l'album quand son dossier se
trouve dans l'un d'eux, ou avec « Tous les médias du téléphone » activé.
