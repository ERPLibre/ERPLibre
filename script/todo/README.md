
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

