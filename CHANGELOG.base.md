<!---------------------------->
<!-- multilingual suffix: en, fr -->
<!-- no suffix: en -->
<!---------------------------->

<!-- [en] -->
# Changelog
<!-- [fr] -->
# Journal des modifications
<!-- [en] -->

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com). This project adheres
to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

<!-- [fr] -->

Tous les changements notables de ce projet seront documentés dans ce fichier.

Le format est basé sur [Keep a Changelog](https://keepachangelog.com). Ce projet adhère
au [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

<!-- [common] -->

## [Unreleased]

<!-- [en] -->
## Added
<!-- [fr] -->
## Ajouté
<!-- [en] -->

- `DECK_PLUGINS_OFF` in `streamdeck.conf` and TODO › ERPLibre Home › Plugins on/off turn deck plugins off, those of the deck program and those of `$XDG_CONFIG_HOME/erplibre-home/deck-plugins/`
- `DECK_SESSION_REFRESH_SEC` in `streamdeck.conf` (0.5 to 60 seconds, 1 by default) sets how often the session pages refresh; TODO › ERPLibre Home › Session refresh edits it
- A cellular gateway on a USB modem, reachable from **Mobile gateway** in Odoo: it relays the SMS
  Odoo wants to send through the SIM, reports the calls that come in, and keeps the server from ever
  having to reach the appliance — the agent comes for its work, so a dynamic address and a carrier
  NAT change nothing. The exchange is authenticated by an HMAC signature whose key is read from the
  Odoo process's environment, never from the database: this module's code is published under
  AGPL-3, and a key in a record travels in every backup and every copy of the base
- An incoming call rings a browser softphone, and its voice travels between the browser and the SIM
  in both directions — WebRTC on one side, the modem's sound card on the other. The softphone has
  about thirty seconds to answer: past that the carrier's own mailbox takes the call, and the race
  is what the number of rings settles
- An answering machine of its own, which picks up before the carrier's mailbox and so keeps a
  history that no AT command could otherwise retrieve: it plays a greeting, beeps, records, trims
  the closing silence from the file as well as from the stated duration, and uploads the message to
  Odoo, where it is played in the record rather than downloaded
- The carrier's own mailbox is fetched by calling it: a recipe of DTMF keys, timed on the silences,
  navigates the voice menu. It starts on the SIM's message-waiting flag — a fetch occupies the line,
  so it has no reason to start with nothing to take — or on a button in the settings. The message is
  cut out of the call, and so are the seconds where the mailbox announces the caller's number: that
  announcement is the only trace of who called, the carrier transmitting it in no readable form
- The modem's two services run under systemd, with their secrets in an `EnvironmentFile` at 0600 and
  never in the database. The voicemail PIN is an exception on purpose: it lives in a vault only a
  person can open, so it is handed to the running service over a local socket and kept in memory
  alone — lost at every restart, which the menu says, because writing it anywhere would undo the
  vault
- The end-to-end demonstration exists twice over, once per device holding the SIM: the Android
  phone from **TODO › Assistant**, the USB modem from entry 9 of the modem menu. Each has its own
  state, database, port, gateway record and HMAC key, so the two Odoo stand side by side on one
  machine and configuring the second no longer undoes the first. One entry switches from one to the
  other without losing a step, which is what makes the two loops comparable in a sitting
- The phone's gateway settings are written over the cable instead of typed: the demonstration
  stops the application, writes the server URL, the device identifier and the 64-character shared
  key into its preferences, and clears the last recorded error. Everything the server had set —
  polling rhythm, segment quota, journal choices — is kept, and the previous file is copied beside
  the state before anything is replaced. It needs a debuggable package, the only kind Android opens
  to `run-as`. The chain uses it on its own at the step that links the phone, and asks for nothing;
  the sheet to type by hand appears only when the cable cannot carry it, with the reason
- `mobile/compile_and_run.sh --lan-cleartext` builds the demonstration APK, the only one Android
  lets speak plain HTTP to a local address: without it the SMS gateway over Wi-Fi reaches nothing,
  the refusal landing before the application sees the request. The mobile build in **TODO** asks
  for it and answers No by default — it weakens a system protection, so it is asked for at each
  build and never inherited — and a mistyped option is refused rather than producing the ordinary
  APK
- Site presets for the VPN: one `.json` carries a site's gateway, protocol and connection group, and neither a username nor a secret, so it can be handed around. Read from `conf/vpn_presets/`, then from a git-ignored `private/vpn/presets/`, then from any directory listed in `vpn_preset_paths`; on the same identifier the latest wins, so a site fixes a shipped template without touching a tracked file
- Import a Cisco AnyConnect `.xml` profile from the menu, browsing the client's own directories or typing the path, and get a preset from its `HostName`, `HostAddress` and `UserGroup`
- OpenConnect tells apart the two mechanisms that designate a service on one concentrator: the connection group in the URL and the value picked from a dropdown. Confusing them hands over another service's login form, so correct credentials are refused with nothing naming the group
- Reach a gateway that demands an embedded browser for SAML, which stops OpenConnect on « No SSO handler »: the web step is delegated to an `openconnect-sso` helper that the installer offers to set up, and the tunnel is then brought up by the driver itself, so the interface name, the state files and the diagnosis stay with the profile
- Declare a concentrator that compares only the first characters of a password: it is announced before the secret is stored, and nothing is ever truncated
- The VPN installer looks for `vpnc-script` — a file, not a binary on the `PATH` — and names the package to install per distribution family, instead of letting the tunnel fail on an interface that never appears
- A command launched by the VPN runner gets `/dev/null` on standard input, so a captured-output command can no longer be stopped by a SIGTTOU and freeze the machine's package manager
- The VPN profile list marks which profiles carry a live tunnel, so connecting one already up asks first and disconnecting one already down says so instead of looking like a mistake. A profile is judged on its interface, not on the state file a tunnel killed without `down` leaves behind — a state left over used to be reported as mounted on the same screen that declared the process gone
- `Assistant › LLM` — ask a model server over several turns, local or remote. The history lives in memory and dies with the menu, `/save` being the only way to keep a trace; every command carries a leading slash, so a question pasted over several lines stays one turn. A third-party destination has to be retyped before the first send
- Server recognition across eleven ports and twelve families, identity read from the response BODY and never from the port: one port hosts up to three products, and one family re-serves another's whole native API
- Finding a server from six sources — the loopback, this machine's QEMU domains, the hosts of `~/.ssh/config`, an address or a network typed by hand, and the networks read over SSH on another machine. Anything wider than a `/24` is refused before enumeration, and two preferences bound the sweep: `assistant_sweep_workers`, `assistant_sweep_timeout`
- A gpt catalogue in `script/todo/assistant/gpt/`: one Markdown file per tool, whose declared requirements are matched against what the server announces. An unknown never greys a tool out — only a requirement contradicted by a field actually read does, with the figure that refuses it
- A declared READ-ONLY context per tool, files and allowlisted commands, shown and confirmed before the first send, capped in size and duration, and scanned for identifying data. The scan's honest limit is stated: it sees addresses, e-mails and account paths, not names
- `Execute › GPT code › Claude Code` — list the machine's sessions, ask one a question with read-only tools, or resume one in its own terminal. A copy is branched by default, since two writers on one session lose a branch
- `check_comment_hygiene.py` signals a fully qualified machine name in a comment, as a re-read signal and never a finding: a BARE host name is mechanically indistinguishable from an ordinary word, so the absence of a signal proves nothing about names. The copyright header, the RFC 2606 domains and any address carried by a URL are left alone
- Transform data, a menu entry that opens an external file — Excel, Access, CSV, XML or JSON — reports what it holds, then draws an anonymised copy of it. The original is never touched. Numbers are drawn from the measured extent of their own column rather than a fixed 0-1000 range, which turns a tax rate into 743 and a year into 12; they are drawn without replacement, since a hundred distinct keys in a range of a hundred otherwise yield sixty-six outputs and a fixture that no longer reimports. Text takes a French word from a local dictionary of 1366, assigned by a counter rather than a draw, and a portable mapping table gives the same client the same word across a whole batch
- Eleven structural labels are left alone on their NAME — `id`, `create_uid`, `sequence`, `active` and the rest, plus anything ending in `/id` or `/.id` — since a test set has to keep working. Every OTHER column is judged on its measured CONTENT, never on the strength of its name. In an import-ready export, `partner_id` holds the relation's display name and `display_name` is the data itself, so deciding on the label copied the most identifying columns of the file verbatim while announcing them as protected
- The anonymiser rereads the bytes it has just written and refuses the copy when a value it announced as replaced survives in it. A workbook holds data in a dozen places that are not cells: a pivot cache and an external link each carry an entire copy of the source, a chart caches its categories and its axis titles, a custom number format carries a label, a comment carries its author, a cell hyperlink carries a path. The guard depends on no list of those, so a place nobody thought to clean produces a refusal instead of a silence — and what stays by decision, a header row or a column left alone, is named on screen before anything is written
- Transform data anonymises an Odoo database too, the entry asking for the SOURCE rather than the format: an external file, a live database, or a backup zip taken from `image_db/`. A zip is never modified — it is restored into a database, anonymised there, then dumped into a NEW zip by Odoo's own backup, so the dump, the filestore and the manifest are written by the software that will read them back. A live database is modified ITSELF, which is said before the work and not after, and nothing is drawn when the write did not happen: declining otherwise handed back a zip of the untouched database, announced as anonymised. A register records which databases the entry produced, since the server does not
- An anonymised number can keep its digit count, on the file anonymiser and on `anonymize.py` alike (`--keep-digits`): 8839 then draws in 1000..9999, so the copy keeps columns of the same width, which an export read by eye or imported into a bounded field asks for. Each value keeps ITS own width and not its column's — 7 stays at one digit where 12 keeps two — and below the unit the rule does not apply, 0.15 having no digit before the point. The option trades one guarantee for another: the measured extent no longer bounds anything, so a rate or a year can leave its range, and the preview SAYS so rather than letting it be found at reimport. Uniqueness is what yields when a band fills up, a duplicate of the same width beating a value of a different one, and the band never exceeds what the type RECEIVING the draw holds, which is not always the column's: an Odoo `integer` over a column PostgreSQL did not create as an integer — what an upgraded base carries — is poured into `numeric`, which has no ceiling, where `integer` stops at 2 147 483 647 and a draw past it aborts the whole write, that write being one transaction
- The anonymiser asks four questions instead of eleven, seven of the eleven having had an obvious default. Answering them one by one to arrive at the same place makes prompts be passed by reflex, and a prompt passed by reflex consents to nothing; they now live behind « Advanced options? ». The short path DECLARES what it takes, in sentences rather than in yes/no, since those are decisions taken and not questions whose answer was lost. Macros and charts are asked on both paths: they are not visible in the cells
- `markdown-it-py` is declared as a functional dependency: it renders the language model's markdown to HTML, before sanitising, on the assistant page. It reached the environment transitively through `bandit` → `rich`, a lint tool, so removing a lint dependency removed a portal page's rendering engine
- A download cache shared by the QEMU VMs of a host, installed from **Deployment › QEMU cache**. Two VMs of the same distribution stop pulling the same hundreds of megabytes twice: a package file is served from disk, while an index is always taken from upstream, so a withdrawn package can never turn into a « failed retrieving file … 404 ». An index is stored all the same and only comes back out when upstream is unreachable, which is what makes an offline deployment possible. The cache never shrinks by itself: `--status` says what it occupies
- Interception is transparent and covers the whole host bridge, so a VM cannot opt out from the inside. Every VM trusts the cache's authority as long as the service runs. To take ONE machine out, tick « keep this VM out of the download cache » when deploying: its MAC address is fixed before creation and an exception is posted on the host. To take them all out, stop the service — its rules leave with it. A Proxmox host that is itself a VM here is no exception: the machines it carries come out behind its address, so the deployment poses the authority in each of them, by ssh, before installing anything
- The measurement is not limited to Arch: any catalogue system whose package family is known, and either a batch of packages or the real install of ERPLibre and Odoo 18. Measured on Ubuntu 24.04 with that real install, the second VM pulled **zero byte** of package from the network and finished 19 % faster. Verified on the seven systems of the catalogue
- Git is MIRRORED rather than cached: its protocol is a negotiation, the server computing its answer from what the client already holds, so no answer is reusable. A bare mirror per upstream repository is kept on the host and served locally, and a mirror already held serves with no network at all — measured, a repository cloned inside a VM while the cache's upstream was cut. Measured on a full ERPLibre install: the second VM pulled **zero** git request from upstream, where git had been four fifths of the traffic. **Deployment › QEMU cache › Git mirrors** fills them ahead from the manifests, so the first VM does not pay every clone
- An offline deployment also covers the base suite of a cloud image. Its apt REVALIDATES the index it ships instead of downloading it, upstream answers 304, and the cache had no body to keep — so that one suite, and only it, was missing offline while its `-updates` and `-security` neighbours came off the disk. A conditional request for something the cache does not hold now goes upstream without its condition, once, and a client that holds its own copy gets 304 rather than 504 when upstream is mute.
- What an offline deployment covers, exactly: packages, repository indexes and git. NOT what the cache is forbidden to decrypt — a client carrying its own trust store, npm and poetry among them, is tunnelled opaquely, and a tunnel carries nothing once the network is gone. A full ERPLibre install therefore still needs the network, though everything the cache holds is served from disk
- A mirror is COMPLETE where `repo sync` clones at depth one, so it costs tens of gigabytes. Below ten gigabytes free, no new mirror is created and the request goes back upstream. The diagnosis says what the objects and the mirrors each occupy
- **Deployment › QEMU cache › Age and cleanup** groups the cache by age of last use (day, week or month; objects and git repositories apart) and gives back what has not served for a chosen delay, or everything. A served object has its date renewed, so « old » means « no longer used ». Both cleanups say what would go before erasing anything, and entry 5 lists the mirrors heaviest first to remove one
- `long_test/qemu_cache.py` measures whether the cache really serves the second VM, and `--hors-ligne` cuts the upstream of the cache service alone to prove a third VM still builds from the stored index
- Before cutting, the form says whether the cache holds the base suite of each system asked for: F5 warns « cache holds nothing for ubuntu 26.04 » and a second F5 goes ahead anyway. The verdict is given only where a release is named unambiguously in the URL — the apt families — rather than reassuring wrongly elsewhere. The verdict is given component by component — `main`, `universe`, `restricted`, `multiverse`, on the base suite and on its `-updates` and `-security` companions — because a single stored URL used to silence it while a whole component was missing, and apt only said so twenty minutes later, by « Unable to locate package »
- **Deployment › QEMU cache › Copy it to another machine** carries the store to another ERPLibre host in a single stream — `tar`, compressed, over ssh, no intermediate file for tens of gigabytes — and hands the files to the service account on arrival, the same account rarely bearing the same number on two machines. Only the STORE travels: an object is keyed by its URL and never by the machine that fetched it, and a git mirror is a repository. The settings stay behind — bridge, subnet and authority belong to the host, and entry 1 poses them there
- The deployment form carries a **Network** section with « No internet connection »: for the whole deployment, install included, the cache service loses its way out AND the VMs lose theirs — ping, other ports, UDP, IPv6 — so a step that takes any path but the cache fails instead of quietly succeeding online. Names no longer resolve through the internet either: the host answers every name itself with an address the cache intercepts, so only what the cache holds can be reached; dnsmasq must be installed on the host. A VM behind the cache pulls from one fixed apt mirror: cloud-init's mirror search discards every mirror behind a resolver that answers every name, and would fall back on another mirror than the one the previous VMs filled the cache from. The cut refuses rather than drops, so an address the cache does not hold answers 504 at once instead of after a connection timeout; a kernel that cannot load the reject module gets the dropping set instead. Offered only where the cache runs, and the deployment refuses rather than run with the upstream still up, a VM built that way succeeding for the wrong reason. **Proxmox VE** carries the same box, offered where its host is itself a VM of this bridge: its guests come out behind its address, so the local cut covers them and nothing is posted on the remote host. A Proxmox host that does not live here is never offered it — nothing here can cut its way out
- A Proxmox VE deployment can ask for **3D acceleration**. The VM is created with an accelerated screen (`--vga virtio-gl`) rather than the serial console as its display, and the account joins the GPU groups INSIDE the guest: the render node belongs to `root:render`, so without them every GL application falls back to software rendering while the VIRGL negotiation reports success, and nothing says so. The box is offered only where the remote host has a render node AND the three libraries Proxmox loads for that screen — VIRGL, GL and EGL. It names the missing ones and refuses to start the machine, once its disk is written and its configuration posted, so a host carrying GL without EGL would fail at the very last step. Where a piece is missing the form says which, and the package to install on the host: a box that vanishes without a word reads as a regression. A button installs them without leaving the screen — the form hands the terminal back so sudo can ask for a password and apt can be watched — then reads the host again rather than taking apt's word for it, and the box appears in place of the message. The serial port stays posted, so `qm terminal` keeps working
- Offline, the cache replays what an online pass saw, not only 200 bodies: redirects, definitive refusals (404/410) and HEAD answers of volatile URLs are kept without a body, under keys of their own, and served ONLY when upstream is mute. A TUF client probing the next version of its root gets the 404 it expects instead of a 504, so mise installs Python offline with its Sigstore verification intact; GNOME extensions, Claude Code's installer and rtk's version lookup follow their redirects offline
- The offline cut ends when the last installation ends, not when the monitor closes: a root unit, handed the lift at launch, waits for every installation's exit marker and survives the monitor closed early, todo.py killed or the terminal gone — 12 h at most. The monitor is therefore required while offline. A second offline deployment is refused while one runs, and an online deployment started meanwhile is told it would run offline
- F5 also reads the previous offline runs of the same VM and warns « at least N addresses were missing », minus what the store holds now (`erplibre_go_qemu_cache --detient`, read-only, no root). **Deployment › QEMU cache › Fill what offline runs lacked** replays them online, through the cache
- The install log names the commit the VM runs; offline, the recap says, branch by branch, which commit the cache's mirror will give
- `long_test/qemu_cache.py --distro tous` (or a comma list) chains one campaign per catalogue system, destroys each system's VMs before the next, and ends on a table of verdict, durations and upstream bytes. A failure does not stop the series
- The QEMU download cache can clean itself up every day: by age (`EL_PURGE_AGE`, e.g. `90j`) and by size ceiling (`EL_MAX_SIZE`, e.g. `50G`, the least recently served going first, objects and git mirrors alike). Both are off by default and set from **Deployment › QEMU cache › Automatic cleanup**, which previews what would go; `--purge-to-size` runs the ceiling by hand. A reinstall keeps the values chosen
- NixOS 25.11 as a deployable system, alongside the eight others. It is the only one no distribution publishes a cloud image for: the image is rebuilt by a third party, so its release is pinned, its sha256 verified at every download, and its origin printed before anything is created. cloud-init receives no network configuration there — its networkd renderer takes the key of a block as an interface NAME, where netplan honours a `match:` — and the account is created with `/bin/sh`, sshd refusing an account whose shell does not exist
- ERPLibre installed on NixOS, its dependencies DECLARED in `conf/nixos/erplibre.nix` and applied by `nixos-rebuild`, where the four other families install them one command at a time. `services.envfs` answers `/usr/bin/env` and `programs.nix-ld` gives manylinux wheels the dynamic loader they ask for; the headers of what has no wheel are linked into the system profile, and its libraries reach the loader too, a module compiled on the machine carrying no RPATH. The install reaches it from the menu like any other distribution: the bootstrap poses git, make and python3 — absent from that image — in the user profile for the clone, and « make install_os » redeclares them for the system. Checked on a VM: the 362-package lock installs and Odoo answers over HTTP
- A `nix + nixos-anywhere` option on the OTHER distributions, the reverse of picking NixOS: it leaves an ordinary VM able to install NixOS onto any machine reachable over SSH. Nix is called by absolute path, the remote shell's PATH being frozen before the installer drops the binary, and the flake features are repeated on the command line, writing `nix.conf` needing a sudo that may fail
- NixOS deploys on a **Proxmox** host as it does on QEMU/KVM, which took three fixes no code reading could have found. Its image has no BIOS boot sector: a VM created in SeaBIOS reports « running » with a silent console, so the catalogue now marks which images need UEFI — one marker per distribution, since Debian 13 boots in SeaBIOS on that same host. `--ciuser` and `--sshkeys` defer to the image's DEFAULT account, which NixOS declares as another name: the repository's own cloud-config now travels as a snippet for every distribution, carrying an explicit `users:` block. And the cloud-init drive moves to the SCSI bus — an image built for virtio alone has no ATA driver and never sees an IDE drive, so cloud-init hunted network datasources and the VM came up with no account at all. Checked end to end: NixOS answers with `/bin/sh`, Debian 13 with `/bin/bash`, sudo on both
- The third-party image is verified against the sum the repository pins for it on the Proxmox path too, where a bare `wget` used to be enough. One accessor carries that sum for both paths, and the check runs even on a cached image — the case aimed at is a file substituted or truncated between deployments, which a presence test cannot see
- One entry of the download cache can be removed, by URL. A checksum that does not match invalidated nothing: the store kept serving the same bytes, and re-downloading changed nothing since the store is what answers. Neither existing purge reaches it — `--purge` erases everything, and `--purge-older-than` skips what is recent while every service resets that date, so a poisoned object that keeps being served never ages. `--oublie` is symmetric to `--detient`: same input lines, same key functions, same refusals, and a present object that resists is reported as a refusal rather than a forget. Both checksum failures now name it, with the exact URL
- The install log carries what the host decided before launching: the download cache authority placed or refused, the bypass, the mirror. Those lines were said on a console that scrolls away, while the file reopened after a failure held only the symptom — on a guest with no trust store, a refused certificate, hundreds of derivations to build and six hundred lines of errors, without a word on the cause
- One entry of the download cache can be forgotten from the menu, under « Age and cleanup ». The binary could already do it; the menu offered only the two bulk purges, neither of which reaches a single object — « erase what has not served » never reaches one the service rejuvenates each time it serves it, and « erase everything » costs the whole cache for one file. `--detient` runs first and is the preview: same line, same key, nothing modified
- `erplibre_go_qemu_cache --recle` stores a cache's objects again under the current key, without downloading anything, and merges the copies a mirror carried under several paths. Objects written under the former key rule stay on disk but become UNREACHABLE, so the service asks upstream for them again and the space they hold serves no one: on a store of 12 764 objects, 5 419 were in that case — 9.11 GiB — and merging the duplicates returned about 3.37 GiB. The service must be stopped, the body being renamed before its meta, and `--dry-run` only counts what would move. A status-only entry is left alone, its key carrying the host rather than the path
- The `pre-commit` hook runs `check_python_version.py` on staged files: it reports source that does not parse under the Python of `conf/python-erplibre-version`, without blocking the commit, and says when no such interpreter was there to check. Neither black nor flake8 sees that fault — black's target bounds what it writes, never what it accepts
- `Deploy › Local › [4]` opens a SOCKS proxy over SSH — `ssh -D`, port 1080 by default — so the browser reaches, FROM the remote machine, an interface listening only on its loopback or a host of its network. The address comes from `~/.ssh/config` or by hand; an alias is passed to ssh as is, so its `ProxyJump` still applies and a nested VM stays reachable. The Firefox settings print before the tunnel opens, the command only returning on Ctrl+C
- `make format_test` formats `test/` and `long_test/`, which no target covered: 75 files out of 210 followed no standard, and only a file a diff reported was ever touched
- `script/reverse_proxy/main.py` — a development reverse proxy for Odoo 18 without nginx: one address sends pages to the web port and `/websocket` to the bus port, with the `X-Forwarded-*` headers of `proxy_mode` set by the proxy alone (`--trust-forwarded` extends a chain instead, behind another proxy). Only the request head is read, so an upgraded WebSocket stays open and a gzip or chunked response passes byte for byte. It serves HTTPS with `--tls-cert`/`--tls-key`, logs one line per request (route, status, duration; `--quiet` silences it), says at start which Odoo port does not answer, and names that port in a 502. A request head waits 30 s (408) and the connection to Odoo 10 s (504), never an open WebSocket. Listens on `127.0.0.1:8080` by default, `--listen 0.0.0.0` opens it to the network; one request per connection, production keeps nginx
- `script/reverse_proxy/local_cert.py` issues a local authority, imported once in the browser, and a server certificate it signs for localhost, the host name and its addresses, under `~/.erplibre/reverse_proxy_tls/` with keys in 0600; the authority is kept when the certificate is issued again
- `TODO › Execute › Network › Odoo reverse proxy` starts it with the web and bus ports read from `config.conf`, asks for this machine only or the whole network and for HTTP or HTTPS, issues the local certificate on first HTTPS use, and warns when `proxy_mode` is off or `workers` is 0 — without a worker no bus port listens and `/websocket` fails. `Network › Local TLS certificates` issues it again with extra names
- `TODO › Execute › Docker / Podman` says which engine answers, with or without sudo, and names why one refuses — down to an account added to the `docker` group after its session opened, or a kernel upgraded without a reboot. A rootless daemon is found even when `DOCKER_HOST` does not name its socket. The menu installs Docker — through the `docker` group, announced as root-equivalent, or rootless — or Podman with `script/install/install_container.sh`, drives the engine's systemd unit and shows its journal on failure, and runs the six `script/docker/` scripts, which had make targets only
- Build the image of one Odoo version, or of every version in one sweep that goes on past a failed version and ends on what was built and what failed. The sweep asks first: a production image weighs about ten gigabytes
- Clean up everything unused, one compose project with its containers, networks and volumes, or images picked by rank. A selection with a typo removes nothing, and an image a container still holds is settled before anything goes: keep it, remove its containers then the image, or force — offered only when no running container holds it, since forcing frees the name and not the space
- `make test_unit_changed` (`--changed[=REF]`) runs only the test files a change can reach, from `HEAD` by default, untracked files included: the dependencies are read in the code — imports, and the files a test names, such as the shell script it runs. A module that `TODO` loads still reaches more than half the suite, which does import it
- `make test_unit_failed` (`--failed`) reruns only the test files that failed or timed out last time; a file leaves the list once it passes
- The unit test runner offers `--slowest=N`, the N slowest tests across files; `--junit=FILE`, one JUnit case per test; `--repeat=N`, which names the files whose outcome varies from run to run; and `--watch`, which reruns the tests a saved file reaches. SIGTERM stops the running tests as Ctrl+C does

- `TODO › Execute › Mail › Open the mail client (TUI)` — a three-pane terminal client over several accounts: read, write, reply, forward, file, trash, flag, search, page through a folder and act on several messages at once. It answers offline from a local cache, and a message body is fetched by a worker that paints it only if the cursor has not moved, so the screen never waits on the network
- A SQLite cache per account, which an account may seal: subject, addresses, snippet and queued mail are encrypted at rest, while dates and flags stay clear because sorting and counting must not decrypt a row apiece. Message-ID values are kept as salted fingerprints, never readable, since they are what ties a conversation together. Mode `ephemeral` holds the cache in RAM for the life of the process, and one left behind by a killed process is swept at the next start
- A sync pass is incremental — only UIDs above the last one known, never bodies — and re-reads flags every time, so a message read elsewhere shows read here. Accounts sync side by side, as do the folders of one account. A read that exceeds `mail_timeout_sec` (30 s) marks the socket dead for good, so every exchange reopens the link once rather than carrying it; a changed `UIDVALIDITY` purges that folder instead of merging onto rows that now point elsewhere
- On a server that files by label, the pass skips the views that only restate another folder — those the server marks `\Flagged` or `\Important`, whose messages all sit in `\All` as well — so a 30 000-message mailbox is not cached three times over. `\All` itself is always synced, since archiving a message leaves it only there, and the skip needs the `X-GM-EXT-1` announcement: elsewhere `\All` is an ordinary archive holding distinct messages
- OAuth for the providers that closed password login: such an account is added with a refresh token, and the client names which providers accept nothing else instead of letting the connection fail on a message that blames the password. No client identifier is shipped — it would be public from the first clone, and each provider offers a path where the person obtains their own
- Statistics over the cache alone, asking the server nothing: volume per day, week or month, the busiest correspondents, the share still unread, the weight on disk. Nearly all of it is counted in SQL over the columns kept clear, so a sealed account is not a blind one; the correspondents are the exception, unsealed row by row in memory and reporting their progress
- Search the cache of the open folder, of the account or of every account, and put the same question to the server when the cache cannot answer it. A sealed cache carries no full-text index — the sealing is what forbids one — and the search then compares the fields it can still read
- The installers set up gettext (gettext-tools on SUSE) on every supported system, without ever blocking: `msgfmt --check` catches a translation that lost a `%s` before it shows on a page, and `msgmerge` carries translations over to a regenerated `.pot`
- `coverage` is in the Odoo 16, 17 and 18 venvs: `ODOO_MODE_COVERAGE=true` runs Odoo under coverage instead of failing on « command not found »
- `doc/S390x/` guides an install on IBM Z: the order of the steps, each supported system's specifics, and what s390x lacks or needs beyond amd64 — PyPI has almost no s390x wheels, so pip compiles, which brings extra packages, swap, Rust and qpdf/PROJ builds, and leaves out wkhtmltopdf, PyMuPDF and factur-x 4
- The install monitor adds VMs to installs under way: key `e` opens the usual deployment form in the same terminal, then creates the VMs while the table keeps following, appends them to the open session and adds their rows; the title counts in red those still being created. Offline mode and names already monitored are refused
- A help window on `h`, or F1 and `?`, lists every shortcut of the install monitor, which its footer truncates on a narrow terminal
- The versions of a release are frozen in the manifests themselves: `make repo_freeze` writes the commit of every cloned project of the active Odoo version into its file, `manifest/git_manifest_odoo<V>.xml`, `_dev` or `git_manifest_extra_odoo<V>.xml`, in `freeze-revision`, beside the branch that `revision` keeps; the common fragments follow their branch. One file carries both readings, and the choice is an argument stored nowhere: `make repo_configure_all FREEZE=1` installs or reconfigures on the commits, `make repo_configure_all` follows the branches, `make repo_unfreeze` removes the attribute. TODO's installation asks for development, on the branches, or production, on the frozen commits, falling back to development when the chosen version has no freeze. A project that is not cloned, that another merged file also defines, or whose commit no remote branch contains is skipped and listed, since a new installation could not fetch that commit. `.repo/local_manifests/erplibre_manifest.xml`, written again at each reconfiguration, never carries `freeze-revision`
- Two freezes compare with `make repo_freeze_diff` or TODO › Execute › Git repository › Repo › 15: by default the committed freeze against the commit each clone is on, otherwise any two of an ERPLibre revision, `manifest/` on disk and the clones. A compact table gives each changed project's commits gained and lost, files and lines; the diffstat follows, whole when short and limited beyond 60 files, and the lines are grouped by file type, Odoo module or folder. The history opens in tig, and a commit the clone lacks is listed, then fetched in parallel on request. Each commit is placed on the branch the manifest names, with the refs of the clone that contain it and the ERPLibre branches and tags that freeze it; a matrix shows the frozen commits of several ERPLibre branches side by side
- The freeze can also record the upstream commit a fork rests on: `make repo_freeze UPSTREAM=1`, `--upstream`, or a question in TODO answered No by default, writes the merge base of the frozen commit and the upstream branch in `fork-upstream-freeze-revision`, beside the fork attributes. It is the only part of the freeze that uses the network, and only a DECLARED upstream is queried, a URL guessed from a remote's name possibly pointing to another repository. A shallow clone is deepened, by doublings up to 1600 commits, until a base appears that no shallow boundary can hide a better one behind. A fork without a base — upstream undeclared or unreachable, no upstream branch, no or several merge bases — is listed with its reason and its commit frozen all the same. The base holds only for the commit beside it: a freeze that changes that commit without computing a base removes it, and so does `make repo_unfreeze`. git-repo never sees it
- The upgrade dry run counts the upstream commits since the frozen base, and flags an upstream rewritten since; the freeze comparison shows `upstream <old> -> <new> +N -M` for a fork whose base changed, including under a frozen commit that did not, and a base changed alone counts as an uncommitted freeze
- The upgrade is applied on a dated branch `<branch>_maj_<YYYYMMDD>` by a plain rebase, where git drops our commits the upstream already took. Only when the upstream was rewritten since the freeze, the frozen commit being in HEAD's history, are just the commits laid since the frozen base replayed, by `rebase --onto`, so the old upstream is not replayed along with the fork's commits. A fork without commits of its own, behind upstream, fast-forwards. A dirty work tree, or a fork branch whose remote tip HEAD does not contain, is refused before anything is written. A rebase or a fast-forward git refuses midway, its checkout interrupted with the work tree half written, puts the repository back on its starting branch or commit, without the upstream files left untracked nor the dated branch
- TODO › Execute › Git repository › Repo › Publish the updated forks pushes those dated branches onto the fork, each one shown and confirmed, always with `--force-with-lease` on the remote tip recorded at the pass: a remote that moved since then refuses the publication. A rebase finished outside the menu is picked up when entering the queue, the report or the publication. An old tip, or a frozen commit, that no tag or other branch of the fork remote retains, read by `git ls-remote` at publish time, first receives a tag or a branch, under an editable proposed name, pushed BEFORE the forced push. The menu then offers to freeze again, the manifest still holding the old commits
- TODO › Execute › Git repository › Repo › Fork and upstream status then lists the forks that carry both a frozen commit and a frozen upstream base, with `<base>..<frozen>` and the count of our commits between the two, read in the clone without network; `N` opens that range in tig, or `git log --oneline --graph` without tig, and `a` opens each one in turn. A fork not cloned, or whose clone lacks one of the two commits, shows its reason, and nothing is fetched
- The upstream of a declared fork lives in its clone under a remote named after `fork-upstream-remote`, at the URL the manifests give, so the upgrade reads `OCA/18.0` rather than `FETCH_HEAD`: the dry run adds that remote when it is missing, with `--no-tags` and a refspec limited to the declared branch, fetches into its tracking branch, and the rebase, the fast-forward and their reflog name it. TODO › Execute › Git repository › Repo › Add the upstream remotes, entry 4, or `repo_upgrade.py --add-remotes`, adds and fetches it on every fork without diagnosing. The https and ssh spellings of the same repository count as the same URL. A remote of that name at another repository is never touched: the report gives the `git remote set-url` command and the dry run marks the fork not comparable. A shallow clone receives the remote without a fetch, marked `skipFetchAll` so that `git fetch --all` leaves it out, the report giving the manual command at the manifest depth, and the forks without a declared upstream are listed as skipped, with their reason. The freeze does not count the tracking branches of that remote as proof the fork holds a commit
- `script/git/repo_state.py` writes the state of the code as stable JSON (`schema` 1), read only and safe for the account of an Odoo service: `snapshot` gives the ERPLibre and Odoo versions, the mode, and for each repository its HEAD, its distance to what the manifest asks (`conforme`, `en_avance`, `decale`, `absent`, `hors_manifeste`, `sale` with `--dirty`, untracked files not ignored included), its gap to the `freeze-revision` the merge applies, common fragments of `conf/` included (`freeze`: `conforme`, `en_avance`, `en_retard`, `decale`, `introuvable`, `indetermine` for a shallow clone, `erreur`), its upstream and its modules with their `__manifest__.py` version, under a fingerprint that only changes with the state; `between` lists the commits between two revisions, bounded, and with `--paths` the modules whose files differ; `cross-version` compares a repository with the same path under the other `odoo<V>/` trees: module versions, our commits to port matched by `git patch-id` and subject from the newer upstream base, module history and diffstat, bounded on a repository as large as the Odoo core
- When a repository's `.git` cannot be followed — a broken link to `.repo/projects/`, or a target the account cannot read, such as clones made by root and read by the Odoo account in a container — `script/git/repo_state.py` names that cause instead of « not the root of a git repository », git having silently answered for the parent ERPLibre checkout. `snapshot` and `cross-version` then add a `permissions` key: the account, the owner, the number of repositories hit and a `chmod -R go+rX` on `.repo` or the checkout root to run as root, with the container name under Docker. The fingerprint ignores that key, which advises on the environment and is no state of the code
- The `upstream` entry of each fork in a `repo_state.py snapshot` carries its gap with the upstream: `base`, the commit our commits start from — the merge base with the upstream tracking branch, otherwise the frozen upstream base — and `base_source`; `ahead`, our commits above it; `tracking`, the upstream tracking branch of the clone, and `behind`, the upstream commits HEAD lacks. The snapshot stays read only and offline, so `behind` counts what the last fetch of the upstream brought. A value the clone cannot give stays null: no tracking branch, no `behind`; no base, `base_reason` says why
- `script/git/repo_apply.py --apply --confirm <version> --expect <path>...` applies an upgrade pass without the menu, for a caller that already showed the dry run: it diagnoses again and writes nothing when the forks without predicted conflict differ from `--expect`, or when a fork pinned by `--expect <path>=<upstream sha>:<HEAD sha>` moved since the dry run, leaves the predicted conflicts to the menu, aborts the rebase of a fork that conflicts anyway and puts it back on its start commit, records the pass under `tasks/git_repo_upgrade/` and never pushes
- `make install_browser_test` installs the browser Odoo's browser tests (tours, hoot) look for, per distribution: `chromium` from the system on Debian, Linux Mint, Fedora, the RHEL family, openSUSE and Arch, the Google Chrome `.deb` on Ubuntu, whose `chromium-browser` is a snap that hides the debugging port from Odoo, Google Chrome on macOS, and the declaration to write on NixOS. A browser already in the `PATH` is not reinstalled, unless it is a snap Chromium, `--dry-run` shows the commands, and the script also says whether the Odoo venv has `websocket-client`. It stays outside `make install_os`, which production also runs. Without a browser, those tests are skipped and the run stays green
- Each fork's upstream is declared in the manifests — `fork-upstream-remote`, `fork-upstream-name` when the repository name differs, `fork-upstream` for the branch — instead of being guessed from the remote's name, which led to a missing repository or a missing branch. TODO › Execute › Git repository › Repo › Upgrade — dry run predicts each rebase in memory and writes nothing: to rebase, conflicting, or absorbed when the upstream took over a module the fork added. A conflict during the apply leaves that rebase in progress in the conflict queue while the other forks go on, and a read-only screen shows each fork's commits, conflicts and what the upstream brings
- TODO › Execute › Git repository › Repo › Pull the repositories, or `script/git/repo_pull.py`, updates a deployed checkout from its own remotes, by branch or by manifest, through rebase, fast-forward or merge: a dry run first, then a pass pinned to it. Each repository first receives a backup branch, a dirty tree is stashed and reapplied, and a conflict puts that repository back while the pass goes on; deepening a shallow clone, cloning new repositories and `poetry install` each ask first
- The upgrade dry run and apply offer to deepen a fork whose clone is shallow, such as an Odoo core cloned with `clone-depth`, which has no merge base and stays out of the upgrade otherwise. Answered No by default, `git fetch --unshallow` brings the whole branch the fork follows, then its upstream branch, one clone after the other, and the diagnosis runs again; no local branch or work tree moves
- The install monitor relaunches failed installs: `r` the selected VM, `R` every failed one, after a confirmation. The same command runs again, kept per VM in the session, and refuses to start while a `make` still runs in the VM, as after an SSH drop (code 255). The previous log is kept as `<log>.N`. A deleted VM, a name reused by another domain, an offline session or a cut held by another deployment are refused, as are sessions launched before this version
- The install monitor recreates a VM with `n`: after a confirmation it deletes the VM, then creates it again with the same parameters and resumes following it on the same row. Each deployment now keeps every VM's creation parameters in `<vm>.spec.json` (mode 0600, it holds the git identity). For a local VM, deletion fails closed: a domain whose UUID differs from the session's, an unreadable virsh or a refused sudo deletes nothing. The previous launcher is stopped only once the deletion succeeded, and two monitors cannot recreate the same VM at once. From sessions launched after this version
- `n` in the install monitor also recreates a Proxmox VM: it is destroyed on its host under the same VMID and name guard, after checking that its storage, bridge and render node are still there, then created again with the same VMID — so the same address on an internal bridge — and rejoins its row. Each Proxmox deployment now keeps its VMs' creation parameters as the QEMU path does; sessions launched before this version stay refused
- `F5` in the install monitor refreshes at once the libvirt state, the addresses, the table columns and the Odoo probe of every VM, without waiting for their periods (10 s for the state, 30 s to re-probe a VM already green). Repeated presses never hasten the conclusion that a VM was deleted
- The install monitor restores a database from the VM actions (`a`): the database named on the screen (« test » by default) is dropped then reloaded from the chosen image — base, demo, website, CRM or e-commerce — of the version installed in the VM, read from its `.odoo-version`; an image missing for that version stops before anything is touched and lists those that exist, with crons neutralised and no `_cache_` copy unless unticked. The erplibre service is stopped around the operation and started again only if it was running, and the VM's ERPLibre directory is read from that service, so a production install under `/opt` is reached too. Nothing runs without a confirmation that names the database lost
- The QEMU deployment form keeps a history of its changes: `ctrl+z` undoes one step and `ctrl+y` redoes it, from anywhere in the form; `h`, or F2 from a text field, lists every state with its time and what changed, and Enter goes back to any of them. A mass selection such as F6 (all versions), next to F5, is undone in one press, with the per-VM settings, locks and names it found. Going back then changing something loses nothing: the state left is replayed first. Keys pressed during a restore wait for it, so F5 never deploys the plan from before an undo
- The Proxmox deployment form has the same history, on the same keys. Choosing « create a bridge » is never kept: undoing returns to the bridge chosen before, and nothing is created again on the host. A 3D box offered midway, once the GPU is set up on the host, stays as it is through an undo
- Every git command of TODO's git menu is printed before it runs, reads included, as `$ git -C <path> …` with the path relative to the ERPLibre root and URLs stripped of user and token: pull, synchronize, upgrade, apply, publish, deepen, freeze and freeze comparison. The lines go to standard error, so the JSON of `script/git/repo_state.py` stays intact; they show when standard error is a terminal, and `ERPLIBRE_GIT_ECHO=1` or `0` forces them
- The Docker compose files install Python packages the image lacks at each start, before Odoo: `PIP_EXTRA_REQUIREMENTS_ODOO` lists them for Odoo's venv, the one the addons import, and `PIP_EXTRA_REQUIREMENTS_ERPLIBRE` for `.venv.erplibre`, the one of `script/`, one requirement per word with its version when needed. A satisfied requirement downloads nothing, and one pip refuses stops the container before Odoo, naming the variable. The container starts as root, the venvs belonging to root, and `docker/entrypoint_pip_extra.sh` then runs Odoo as `odoo` through setpriv; root keeps only SETUID and SETGID and `no-new-privileges` stops Odoo from regaining any. `docker exec` thus enters as root: `docker compose exec -u odoo ERPLibre bash` keeps the files it writes editable by Odoo
- `make odoo_version_remove V=16.0` removes an Odoo version: its `odoo<V>/` tree, its venv, its git-repo projects under `.repo/projects/odoo<V>/`, and its entries in `.repo/installed_odoo_version.txt` and `.erplibre-state.json`; the local manifest is regenerated, otherwise the next `repo sync` would clone the removed tree again. `V` takes several versions so that a shared store is compacted once, `DRY=1` shows the plan, `make odoo_version_remove_odoo_<N>` names one version and `make odoo_version_remove_all` removes them all, the active one included, before a new clone. git-repo shares one object store per upstream across versions: the stores no remaining project uses are deleted, and each shared one is compacted in place from the union of what every remaining project reaches, each with its own shallow boundary, after the branches of uninstalled series are removed from the remaining projects; with Odoo 12 to 16 removed, the Odoo core store went from 25 to 5 GiB. Unsaved work — a modified tree, commits on no remote, a stash, files outside every repository — is listed and must be confirmed by typing a word; the active version is refused, except by `odoo_version_remove_all`, and the pyenv Python is only reported. TODO › Execute › Development › [6] Uninstall offers the same, several versions at once by numbers separated by spaces; the entries after it move up by one
- `make repo_sync` brings every repository back to the revision of the local manifest, `make repo_pull` runs the pull of TODO › Execute › Git repository › Repo › Pull (dry run, questions, then the pass pinned to it), and `make repo_pull_dry_run` shows what a pull would do, fetching only
- **TODO › Execute › Development › [7] Image Odoo** lists the database images of `image_db/` for an Odoo version, and regenerates them all in parallel or one at a time, where only make targets bound to the active version existed. An image is built with the active Odoo: another installed version is offered a switch first, a version not installed is refused, and a missing GNU parallel is reported before anything starts. The entries after it in that menu move up by one
- `script/update/docker_fix_erplibre_info_docker_erplibre_160.sh`, run from the host, readies a running ERPLibre 1.6.0 (Odoo 18) container for the snapshots of `erplibre_info_git`, whose image lacks `repo_state.py`. It records the root's commit, checks out `master`, turns on the extra option when its repositories are already cloned so the regenerated manifest keeps them, opens to the `odoo` account for reading the `.repo/projects/*.git` directories the image leaves to root in mode 700, without which every repository of a snapshot is in error — directories only, so overlayfs copies no file, and `odoo` gains no write —, installs `erplibre_info_git` and `erplibre_info_developer_menu`, restarts and writes the recorded commit into the first snapshot. A rerun changes nothing. It stops when a module is missing from the container's `addons_path` or is not installed afterwards, where Odoo skips an unknown `-i` name on a warning. The pull is not readied: the 1.6.0 image leaves its git repositories to root, and pulling from Odoo needs an image built with `ERPLIBRE_CODE_OWNER=odoo`, `--dev=all` alone does not suffice; the last message reads both conditions in the container and names the missing one. Its root steps run through `docker exec --privileged`, which gives that command alone the capabilities the current compose files drop from the container
- `script/git/repo_pull.py --mode instantane --targets FILE` brings each clone a snapshot names back to its commit, its branch or its detached HEAD. The dry run classes every clone — behind, moved off its history, commit not found — fetches a missing commit by its SHA from any remote, and lists the clones the snapshot does not name, which are never touched. The apply is pinned like a pull, puts `<branch>_avant_retour_<stamp>` on HEAD, keeps the stash of a dirty tree instead of dropping it and moves the root last; `--apply-stash PATH=SHA` reapplies such a stash without deleting it. No screen calls it yet
- **Return to this snapshot**, on a snapshot's form in `erplibre_info_git_fetch` (Odoo 18): a dry run, then an apply under the pull's double validation and `--dev`, bring every clone back to the snapshot's commit, the ERPLibre root included by default, with a backup branch for each; a module installed in a newer version than the snapshot blocks the apply until a box accepts it. The stashes a return or a pull keeps are listed under Settings › Technical › ERPLibre › Stashes and reapplied after a double validation, never dropped. The Odoo 18 manifest freezes `erplibre_addons` on the commit that brings the `erplibre_info` modules, so a frozen image installs them
- **Settings › General Settings › About** shows an ERPLibre block below Odoo's (`erplibre_info`, Odoo 18): the ERPLibre version, what `make version` prints — the Python of Odoo and of the tooling, Odoo, Poetry, the version key, the extra modules, the mobile context and the installed Odoo versions —, the commit with its branch and `git describe --tags`, the code mode, frozen commits or branches, and TechnoLibre's copyright under the GNU AGPLv3. Opening the page only reads files and runs read-only git commands with a 3 s timeout, writes nothing, and shows unknown for a value it cannot read
- `make docker_volume_clean` deletes the volumes of the docker compose project, every database, the Odoo filestore and its configuration, after listing them and two confirmations: a `y`, then the project name typed again. Any other answer, or a closed input, deletes nothing; a volume still named after the project but gone from `docker-compose.yml` is removed too. TODO › Execute › Docker / Podman › ERPLibre container › Delete the volumes runs the same
- Docker images for arm64 and s390x besides amd64: `script/docker/docker_build.sh --platform=amd64,arm64,s390x` builds each under QEMU emulation when it is foreign, refuses an architecture that is not emulated or that the Python image does not publish, and `--print-platforms` lists the published ones. The host's architecture keeps the tag without suffix that `docker-compose.yml` runs, the others take `-<arch>`, and `--push` pushes each with its suffix then joins them in a multi-architecture manifest under the tag without suffix. `sudo bash script/install/install_container.sh --multiarch` installs buildx and QEMU for the four families of distributions. TODO › Execute › Docker / Podman › Build an image for an Odoo version asks for the architectures and the output, and offers that installation when the emulation is missing. An s390x image has no wkhtmltopdf, none existing with patched Qt and Debian trixie no longer packaging it: Odoo prints its reports as HTML there, and its PostgreSQL client, Debian's 17, cannot dump a PostgreSQL 18 server
- **TODO › 🩺 Healthcheck**, entry [4] of the main menu, under Assistant, runs 17 read-only checks in parallel and prints under each, always in the same order, the commands it ran, then a summary: a git conflict in progress, uncommitted files, commits not pushed (against the remote refs already known, without `git fetch`), Python formatting as `script/maintenance/format_python.sh` applies it — isort and black for Odoo modules, ruff for the tooling —, comment hygiene, `.base.md` documents that mmg would regenerate, addons against the manifest, each repository ahead of or diverged from its local manifest target named with its gap in commits, and against their `freeze-revision` in `manifest/` — a repository that conforms to the branch of a stale local manifest is still reported ahead of, behind, diverged from or missing its frozen commit —, local branches of the addon repositories whose tip is not HEAD, flagged when they carry commits HEAD lacks, git hooks, the Odoo venv, the dependencies of every venv against its lock — an Odoo venv against its own `requirement/poetry.<version>.lock` — or, for the tooling venv, against its requirements, free disk, PostgreSQL, the Odoo port, the installed QEMU cache binary against the version in its code — older is a warning whose Resolution entry rebuilds it through the same install as Deploy › QEMU cache —, the deployed Claude commands and the TODO session logs (count and size, the current session's file and whether the display still reaches it, with an alert when one is readable by other accounts or holds a possible secret, named by file and line, never by value). **One check** opens the list of the 17 checks and runs the chosen one alone. The menu cycles the scope: files uncommitted (the default), changed since master, or all; ERPLibre alone or with every repository of the manifest. The checks modify nothing. Just above the summary, an **⚠️ Attention** section repeats the full block of each failed check, then of each warning — its commands, verdict and details —, so they read without scrolling back up the report. A **Resolution** section after the summary explains what can be fixed and adds its entries to the menu, under the scope; each lists its repositories by number, to pick one, several, a range or all (`a`), `0` to go back, and shows each git command as it runs: **Put back on the freeze** detaches HEAD on the frozen commit of repositories behind it or missing it, fetching the commit from the manifest URL, so a project moved to another fork follows; **Update the freeze to HEAD** writes HEAD as the `freeze-revision` in `manifest/` for repositories ahead of their freeze, only once HEAD is pushed, and names the push to make otherwise. A repository with modified files is never moved, and one that diverged from its freeze is left to a human, with the command to compare. **Update the venvs** installs, in the chosen venvs, their lock or their missing requirements, through the same code as Execute › Python › Lock drift, leaving a package outside the lock in place. In a frozen checkout, a local manifest that still targets an older freeze than `manifest/` is reported stale, its repositories no longer counted ahead or diverged, and **Regenerate the local manifest** runs `make repo_configure_all FREEZE=1` after a confirmation. **Install the git hooks** points `core.hooksPath` at `script/git/hooks` and restores a missing execution bit, asking before replacing another path. **Deploy the Claude commands** copies the chosen missing or stale ones from `conf/` to `~/.claude/commands`, a stale copy keeping its git identity; with Claude Code installed but no `~/.claude/commands`, every command counts as missing. An Odoo venv whose key the catalogue no longer names, built with an older Python, is reported obsolete rather than missing its lock, and **Replace the obsolete Odoo venvs** installs the catalogue's version when its venv is missing — it becomes the active one — then deletes the obsolete venv, each step on a yes. **Remove the packages nothing requires** uninstalls with pip the chosen packages of the tooling venv that no requirement asks for, which an installation never removes
- TODO prints, under its opening line, the ERPLibre version (from `git describe`, else the CHANGELOG) with the Python of the tooling venv, then one line per installed Odoo version with its Python, the active one first, and whether the git hooks are active: they run only once `core.hooksPath` points at `script/git/hooks`, a setting per clone, so a clone without it committed unchecked messages with nothing to say so. A missing, misdirected or non-executable hook is shown with a warning that names the Healthcheck resolution installing them, **🩺 Healthcheck › Install the git hooks**; a `core.hooksPath` naming the same directory by an absolute path, or by one starting with `~`, counts as installed
- TODO keeps a session log: each run writes, under `~/.local/state/erplibre/todo/` (`$XDG_STATE_HOME/erplibre/todo/` when set), common to every checkout of the account, a file that receives what TODO prints — menus, verdicts, reports, colour codes removed, a menu shown again written once, a full-screen display left out —, the loggers' messages, the DEBUG of the repository's own scripts included though the console stays at INFO, a crash traceback and, for every command TODO runs, the command, its output and its exit code, or only the command and its code when it needs the terminal, so a failed command keeps its trace once the terminal is closed. TODO prints its path on entry and on exit, and its header names the checkout. The file is 0600 in a 0700 directory, what is typed at a prompt is not recorded, though a line TODO prints back with an answer is, the 30 newest logs are kept, and `ERPLIBRE_TODO_LOG=0` turns it off; a log that cannot open never stops TODO
- `make robot_libre_requirement_tours` (`script/selenium/run_requirement_tours.py`) plays the tours of the requirements in a browser and records each verdict in Odoo through `record_result`: exit 0 when all pass, 1 on a failure, 2 on a tool error. A tour starts on its own url, as Odoo's `HttpCase.start_tour` does, and a console error fails it, the hook preloaded in every page through WebDriver BiDi when the driver offers it. The account's Onboarding is switched off for the pass and restored at the end; an unreadable one stops the pass, and a failed restore is listed under `alertes` in the report. The account comes from `ERPLIBRE_REQUIREMENT_RUNNER_LOGIN` and `ERPLIBRE_REQUIREMENT_RUNNER_PASSWORD`, never from the command line
- `script/test/record_requirement_python_tests.py` records the Python test results of the requirements in Odoo, where a green pass left them "not run": it prints the `--test-tags` covering their test lines, then reads the log of that `./test.sh` pass and records each line. A line no test of the log matches stays as it was, an aborted, halted, truncated or mixed log is refused, and a retried test is judged on its last attempt
- **TODO › Execute › Docker / Podman** gains an **ERPLibre databases** section. **Disk space** shows the engine's storage, what `system df` can reclaim, and, in each running ERPLibre container, the free room of `/tmp` and of Odoo's data directory. **Restore a .zip backup** picks the file with the file browser, checks the room against the uncompressed size read from the zip's index before copying anything, streams the zip into Odoo's data directory and runs `odoo-bin db load` there as Odoo's account, the extraction beside the filestore: Odoo's web restore buffers the upload twice in the container's `/tmp`, then extracts it there, so a 2 GiB backup that expands to 8 GiB failed with "No space left on device" and left an empty database. An existing database is replaced only once confirmed, the restore can neutralise the copy or keep its UUID, Odoo's master password, which ERPLibre's `odoo-bin db` demands to drop or replace a database, is asked without echo and passed on standard input, the PostgreSQL password reaches it through the environment, never the command line, and an empty database left by a failed restore is offered for deletion. A backup made on an earlier ERPLibre, whose modules then fail to load ("column … does not exist"), is restored with **update every module (-u all)**: the SQL and the filestore without loading the modules, then `-u all`, the neutralisation before it and a new UUID for a copy, as Odoo's restore does. **Delete a database** removes it with its filestore, its name typed again and the master password asked. Every command goes to the session log under a one-line label. Odoo 18 only, which has `odoo-bin db`; an older Odoo is sent to the web manager
- **TODO › Execute › Analyse module** lists the Odoo modules to pass to `-u` after moving repositories, alphabetical, one per line. The repositories are those one of the four freeze comparisons sees changed, plus, when `odoo<V>/addons/addons` holds git repositories, those once confirmed. **Modules that differ from the version branch** compares each HEAD with `<remote>/<V>`, the remote the manifest names, or with the manifest branch for a fork that has no `<V>` branch; **Modules a freeze comparison changed** compares the comparison's old commit with its new one, the modules a pull brought. A module is a folder holding `__manifest__.py` on either side, so an added or removed one counts. Nothing goes on the network: the references are those of the last fetch, and a missing branch or commit is listed instead. `script/git/git_module_diff.py` does the same from the command line. The entry takes [8] in the Execute menu, and the entries after it move down by one
- The Docker container runs **`INIT_CMD`**, a shell command set in the compose, at each start, once PostgreSQL answers and before Odoo, in `/ERPLibre`, as the account that runs Odoo. A command that fails stops the container before Odoo, with its error in `docker compose logs`; the log names the step, never the command, which may carry a secret. The image copies `entrypoint.sh` at its build, so an image built before it ignores `INIT_CMD`: three commented mounts in the 18.0 compose let the checkout's `entrypoint.sh`, with the `odoo_rc_db.py` and `wait-for-psql.py` it calls, replace the image's copies without a rebuild. The image's tools venv also installs `selenium`, `pykeepass` and `python-randomword-fr`, which a Selenium script run in the container imported in vain; the browser is not provided
- **TODO › Execute › [9] Python** gathers the Poetry and Python tools; Upgrade Poetry and pip-audit open the same screens as Code › Update and Security. **Lock drift** first asks which venv to check when there is more than one. For an Odoo venv it asks Poetry (`sync --dry-run`, the venv activated) what installing its lock would change — the active version through the root links, another one through its own `requirement/poetry.<version>.lock` from a temporary project folder, the active version untouched — and lists missing, older and newer packages, those outside the lock apart; for the tooling venv, which has no lock, it lists the requirements of `requirement/erplibre_require-ments.txt` that are missing or out of their bounds, and the packages nothing requires, never removed; on a yes (default no) it runs the install's poetry phase and writes a report of changed versions and remaining drift under `$XDG_CACHE_HOME/erplibre_poetry/`
- **Python versions**, in the same menu, brings the Odoo venvs to `conf/supported_version_erplibre.json` without syncing the git repositories: it creates the venv, switches the active version, installs the lock, then returns to the starting Odoo and records the version in `.erplibre-state.json`. A venv left incomplete by an interrupted run, or a supported venv that is not active, is offered again; without the Odoo sources it names `make install_odoo_<n>`. The old venv is kept
- When the active version is a Python patch the json no longer lists — `odoo18.0_python3.12.10` once only 3.12.16 is supported — Lock drift and pip-audit name it, its supported replacement and the command to switch to it, where they reported a missing file or no environment
- `./dev.sh` starts Odoo for development: HTTP on and the workers of `config.conf`, unlike `./test.sh`, which stops HTTP and forces `--workers 0`, with the time and memory limits lifted (`--limit-time-real 99999`, `--limit-time-cpu 99999`, `--limit-memory-hard=0`, `--limit-memory-soft=0`) so a request paused on a breakpoint is not killed
- When mise is missing and pyenv is about to compile CPython, the installation asks, in front of a terminal, whether to install mise first (default yes, also applied after `EL_QUESTION_DELAI` seconds, 60; a refusal is kept in `.erplibre-mise-refus`, so the question does not come back for the next virtualenv, until `make install_mise`), then whether to write its activation to `~/.bashrc` or `~/.zshrc`, and goes on with mise's precompiled Python; a refusal or a failed install compiles with pyenv as before. Nothing is asked without a terminal — VM deployment, Docker, CI. mise is found in `~/.local/bin` even off the `PATH`, and `make install_mise` uses the same steps
- `script/config/setup_odoo_config_conf_devops.py --channel NAME:CAPACITY`, repeatable, declares one more queue_job channel, such as `root.ms_graph:1` to send one job at a time to an API with strict rate limits. A channel already declared keeps its capacity and options in any form queue_job reads it — short name without `root.`, spaces around the name, one channel per line — and a value that is not `NAME:CAPACITY` is refused before the file is written. Options such as `:sequential` or `:throttle=` are added by hand in `config.conf`, which the script keeps
- **TODO › Execute › Security** gains a *Key generation* section: a *PAdES signature seal* submenu for `sign_oca_pades`, and an *SSH key*. **Status of the generated seals** reads each seal: subject, validity and days left, SHA-256 fingerprint, non repudiation key usage, `.p12` file rights, out of reach of git, and lists the key files git sees in the repositories of the checkout, addons repositories included and upstream test keys aside: a committed key is reported as exposed, with a new seal to generate, a staged one with `git rm --cached`. **Internal or external key?** explains what a seal proves (integrity, identity) and the two ways: an internal seal, official for the organisation and trusted wherever its certificate is imported, or a key from an authority on Adobe's AATL list, kept in certified hardware and never a `.p12`. **Generate an internal PAdES seal** writes `sceau.p12` and `sceau.crt`, in `private/sceau/` by default, with an optional organisation name, shows the two openssl commands it runs, one option per line, with what each option does, prints the fingerprint to distribute, and records the folder for the status. It refuses a folder where git could commit the file, asking the repository that holds the folder; `private/` is versioned, so `.gitignore` now ignores `private/sceau/`. The private key is never written in clear and the password goes through the environment, never the command line. **SSH key** asks the type (ed25519, or RSA 4096 for old servers), the file and the comment, shows the ssh-keygen command with what each option does, lets ssh-keygen ask the passphrase, then prints the public key, its fingerprint and the `ssh-copy-id` to run; it never replaces an existing key, and refuses a file git could commit. The Security menu is now named *Dependency audit and key generation*
- `TODO › Execute › System › Diagnostic` describes the workstation without sudo: host name and identity from `hostnamectl`, vendor and model, virtualization, processor, memory, graphics, each data partition's free space with the repository's marked, load, and the ERPLibre, Odoo and Python versions with the venvs present. A missing source reads « unavailable »; the report can be saved under `private/diagnostic/`
- `TODO › Execute › System › Space to reclaim` lists, by size, regenerable caches (pip, Poetry, npm, go-build, `__pycache__`, coverage files), tool leftovers in `/tmp` idle for 2 days, filestores whose database no longer exists, stale Odoo sessions and venvs of other Odoo versions, to tick in a form with only the caches pre-checked. Only the user's own paths under allowed directories are deleted, never through a link, never one carrying a mount point on or under it, never one a process uses, nor in `private/` or `tasks/`; mounts, processes and the database list are reread just before, so a filestore whose database appeared in the meantime stays. A filestore is orphan only when no PostgreSQL of the ERPLibre checkouts sharing the data_dir knows its database; none is offered when one of them is unreachable or `PGHOST`/`PGPORT` is exported
- `Space to reclaim` also offers yay, selenium, uv, mise and similar caches pre-checked; models, VM images and browsers that download again (Hugging Face, Lima, Playwright, Maven, Gradle) unchecked; the desktop trash; `~/.cache` directories no list knows, over 100 MB, flagged as unknown; and the venvs of the other ERPLibre checkouts next to this one. Anything a process holds open or names in its arguments — a running VM's disk, the venv of a running Odoo — is left out, and `private/` and `tasks/` stay protected in every checkout
- `TODO › Execute › System` reports the heavy directories next to the repository, per checkout then per subdirectory with the age of the last commit; runs the package manager's and the journal's own cleanups (`pacman -Sc`, `apt-get clean`, `dnf clean packages`, `journalctl --vacuum-size=200M`) with sudo after showing size and command; and shows the size of the QEMU download cache and of the container engine before opening their existing cleanups
- `TODO › Execute › System › GPU memory per process` shows each graphics card's memory and what every process holds of it, biggest first, with its account and command line. NVIDIA cards are read with `nvidia-smi -q -x`, which lists graphics as well as compute processes (falling back to `--query-compute-apps`, compute only), and the share no listed process accounts for is shown; other DRM drivers (amdgpu, i915, xe…) are read from `/proc/<pid>/fdinfo`, per memory region. Processes of other accounts, which only root reads, are counted, and the report offers to read them again with sudo, the password typed in the terminal; a driver that publishes no per-process memory, such as virtio_gpu, is named with the processes holding the card
- `TODO › Execute › System › CPU memory per process` opens top, htop, btop or glances, sorted by memory where the tool allows it (`top -o %MEM`, `htop --sort-key PERCENT_MEM`). A missing one is installed after showing the command, by apt, dnf (with EPEL first on AlmaLinux and Rocky), pacman or zypper — the systems `todo.py qemu` deploys; on NixOS it runs in a `nix-shell -p` instead
- `TODO › Execute › System › Swap memory` shows the RAM, every active swap (swapfile, partition, zram) with its size, use and priority, each zram's size, algorithm and compression ratio, how zram comes back at boot (zram-generator, zram-tools or none), the hibernation target, and a recommended swap and zram size. It grows or shrinks a swapfile (swapoff, recreate, mkswap, swapon; `btrfs filesystem mkswapfile` on btrfs), refusing when the memory cannot absorb the swap in use or the disk lacks space; a swap partition cannot be resized, so it offers a swapfile instead, in a dedicated subvolume on btrfs, added to `/etc/fstab` after a backup. It enables, resizes or disables zram through zram-generator (installed if missing) or zram-tools, at priority 100 so zram fills before the disk swap; it first checks that the running kernel can load the zram module, and after a kernel package update asks for a reboot instead of letting systemd wait 90 seconds for `/dev/zram0`. It tells whether RAM can be added: in a KVM/QEMU VM from the host, while the VM runs up to the maximum in its definition, through `TODO › Execute › QEMU/KVM` › **Change RAM of a running VM (balloon)** when the guest has the `virtio_balloon` driver, otherwise only while it is shut off; in a container through the memory limit the host sets; on hardware from `dmidecode` (free slots, larger modules, maximum reached or soldered). It shows `vm.swappiness` and `vm.page-cluster`, the `sysctl.d` file that sets each at boot following systemd's precedence and the files it overrides, and recommends 100 with `vm.page-cluster` 0 alongside zram, 10 for a disk swap under PostgreSQL, 60 otherwise; it applies the value with `sysctl -w` and keeps it at boot by editing the winning file of `/etc` in place after a backup, or by writing an `/etc/sysctl.d` file that sorts after every other setter, never touching `/usr/lib` or `/run`; the state screen and the zram entry warn when zram meets a swappiness below 60. Every command is shown and runs after a yes, sudo asking its password in the terminal; on NixOS the `configuration.nix` snippet is printed instead
- `./todo.sh install --non-interactive` and `make install_non_interactive` install ERPLibre with nobody at the keyboard: the answers of **TODO › Install** come from options or variables — `--target`/`EL_INSTALL_TARGET`, `--env`/`EL_FREEZE` (`FREEZE` under make), `--type`/`EL_WITH_EXTRA`, `--system`/`EL_INSTALL_SYSTEM`, `--mise`/`EL_INSTALL_MISE`, and optionally `--git-name`/`--git-email`. None has a default: a missing answer stops the installation before anything is installed, even the tools virtualenv of a fresh clone, naming the option and the variable. Under `EL_NON_INTERACTIVE=1` the install scripts ask nothing: apt keeps a locally modified configuration file and needrestart only lists the services, git, pip and poetry never ask for credentials, mise never asks to trust a file. sudo must work without a password — a `sudo -v` ticket just before, kept alive to the end, or NOPASSWD — otherwise the installation stops at once. The target `m` is refused, its last step choosing an Android device at the keyboard. Without `--non-interactive`, the answers given are used and the others asked
- **TODO › Install** asks, right after the system-step question, whether the rest of the installation is unattended (Enter) or interactive. Unattended, each later question takes its default — no git identity is written, mise is installed when absent unless `--mise no` or `EL_INSTALL_MISE=0` says otherwise, PyCharm is not offered — and sudo asks for its password at that moment, once, when the system step was chosen and the account needs one. The target `m` does not offer the choice
- **TODO › Execute › Analyse module** gains a *Statistic* section: the evolution of the number of Odoo modules per year, from 1 January 2016 to 1 January of next year, so the version released this year counts, over every repository of the manifests or the OCA ones only, as the `stat_module_evolution_per_year` Makefile targets compute it. It asks before running, since `show_evolution_module.py` clones the upstream of each repository under `.venv.erplibre/stat_repo`; the script now keeps its clones there, where it stopped on a `./.venv` no installation creates any more. Odoo 19.0 and 20.0 join its release table and its default branches, and `--force_git_fetch` fetches in each clone rather than in the directory that holds them. It reads each manifest of the history with `ast.literal_eval`, as Odoo does, instead of executing it, and an old manifest with an invalid escape sequence no longer prints a `SyntaxWarning`. A repository whose clone fails — a full disk, a repository gone — is reported with git's error and left out of the count, named at the end, instead of stopping the whole extraction
- **TODO › Execute › Git repository › Fork a repository for an organisation** forks a GitHub project of the active version's manifests into an organisation, or one's own account, through the API with `EL_GITHUB_TOKEN`. It asks which upstream an already forked project keeps (the original one by default, or the current fork), whether to copy the active branch only (default, created on the frozen commit) or every branch, then whether the manifest takes the fork and in which versions (the active one by default). The project gets the organisation's remote, `<Organisation>_origin_<upstream>`, and its `fork-upstream-*` attributes; its branch and frozen commit stay. A same-named repository already in the organisation is reused when it belongs to the same fork network, refused otherwise
- **TODO › Execute › Analyse module › Disable auto_install in repositories of the manifest** lists the cloned addons repositories of the active version's manifest, the Odoo core aside; the checked ones are handled in parallel, and the changed manifests are committed on the current branch, then pushed, only when asked. `repo_remove_auto_install.py` takes several `--addons_dir` and `--jobs`; it no longer checks out a hard-coded `12.0_dev` branch nor stages the whole repository with `git add .`, and it leaves a commented `auto_install` line untouched
- **TODO › Execute › Analyse module › [5] Chart of the module evolution** opens a TUI that draws, year by year, the number of Odoo modules per version and the number of unique modules across versions, with the exact figures in a table below; `b` shows every data set, one under the other. Entries 3 and 4 now write their data next to the clones, `.venv.erplibre/stat_repo/evolution_modules.json` and `evolution_modules_OCA.json`; entry 5 says there is nothing to show when neither has run. The chart is drawn in braille characters, without any plotting library. Disabling auto_install moves to entry 6
- **TODO › Execute › Git repository** gains five commands on the manifest repositories. *Add a repository to a manifest* declares a GitHub repository in the chosen Odoo version, with its organisation's remote, at `odoo<version>/addons/<organisation>_<repository>`, frozen on the branch head when the manifest is frozen, then offers to fork it; a repository already there, or forked there, and a branch absent from GitHub are refused. *Create a branch in a repository* creates and switches to a branch in a clone, and pushes it with tracking on demand. *Add the upstream remote of a repository* adds and fetches the upstream a fork declares, at the clone's depth when it is shallow; it is also offered right after a fork. *List the pull requests of an organisation* lists the open ones of every repository of the manifest; *Open a pull request from the current branch* opens one, once the branch is pushed, towards the declared upstream or the manifest's repository, title and description proposed from the commits. `script/git/manifest_repo.py` runs the same work without the menu: `add`, `fork`, `branch`, `upstream`, `pulls`, `pr`
- The chart of **TODO › Execute › Analyse module › [5]** has a column to tick the curves to draw, each Odoo version and the unique modules, in every data set at once; the y axis follows the curves left, `a` shows them all again, and a hidden curve stays struck in the legend
- Claude Code opens every session of the repository with a message, in the terminal and in Claude's context, on start, on resume (`--resume`, `--continue`, `/resume`) and on fork (`/fork`, `--fork-session`): the ERPLibre state TODO prints on opening, the branch with its uncommitted files and unpushed commits, the unchecked boxes of `tasks/todo.md` and the reminder of `.claude/session_start_message.txt`. The `SessionStart` hook of `.claude/settings.json` runs `script/claude/session_start.py`, read-only, with the system Python, and never fails a session. That versioned file also turns **ultracode** on by default, so every substantive task goes through a workflow, at a higher token cost. **TODO › Execute › GPT code › Claude configs › Repository settings** shows both, turns each on or off after showing the resulting file, and previews the message
- The **Deploy ERPLibre VM(s)!** form, QEMU/KVM and Proxmox VE alike, gains a **VM account** section: one user and one password for every VM of the deployment, `erplibre` / `erplibre` by default. The password is generated (16 characters, a letter first), copied or typed, and a name the images already use (`root`, `ubuntu`, `gdm`…) or a password starting with `-` is refused. The QEMU command-line prompts ask the same, Enter keeping the defaults. A GNOME desktop gets it as its RDP login. **Keep the password in the VM** leaves it in `/etc/erplibre/vm-password`, read with `sudo cat`. Proxmox VMs, created until now with no password at all, get one too
- **TODO › Install** on a checkout where an Odoo version is installed asks first whether to update or install, Enter choosing the update; `./todo.sh install` never asks. **Update** gathers the Python versions, the lock drift, the repository pull, and a resync with the manifests that keeps the frozen or branch mode of the checkout. Before it, a repository cloned by hand at a path the manifests declare, private manifest included — which makes `repo sync` fail with « unsupported checkout state » — is offered a move to `<path>.avant_repo_<date>`; nothing moves until every answer is in. Afterwards its local branches can be copied into the git-repo clone, each one checked by its commit, a path repo did not recreate gets its clone back, and the old clone is offered for deletion only when no modified file, stash or commit would be lost
- **TODO › Execute › Git repository** gains ten more commands, each also in `script/git/manifest_repo.py`. Its repository commands are grouped in sections of five at most: Repositories, Manifest, Forks, Branches and Pull requests. *Remove a repository from a manifest* (`remove`) takes a project out of the manifest that declares it, its remote too once nothing uses it, after a confirmation naming it, then offers to delete the clean clone. *Synchronise one repository* (`sync`) and *Freeze one repository on a commit* (`refreeze`) work on a single clone, the latter writing the commit and its upstream base into the manifest and warning when no remote holds it. *Create the same branch in several repositories* (`branches`) creates it in the checked clones in parallel and can push it to each project's remote; a refusing clone does not stop the others. *Status of my pull requests* (`mine`) shows the token account's pull requests across the manifest repositories, open ones first with the review that stands and the CI state, then merged and closed. *Clean the merged branches of a repository* (`prune`) lists the branches contained in the manifest branch or the declared upstream, and on request those GitHub reports merged by squash; version, main and current branches are never proposed, and local and each fork remote are deleted only after their own confirmation. *Update forks from their upstream on GitHub* (`fork-sync`) calls merge-upstream on the checked forks, only when the fork's GitHub parent is the declared upstream with the same branch. *Check the GitHub token* (`token`) reports the account, its scopes and its membership of an organisation; the same check runs once per organisation before the first GitHub action, and a certain problem asks for confirmation. Without a token, after a problem, or when an action is refused with a 401 or 403 — the only sign a fine-grained token gives — an assistant presents both kinds of token, classic on a page pre-filled with `repo`, `workflow` and `read:org`, fine-grained with the rights to tick, checks the pasted token and stores it in the ERPLibre KeePass vault under `kdbx_config.github.kdbx_key`; the token is read from `EL_GITHUB_TOKEN`, then the vault, then `env_var.sh`. *List the orphan forks of an organisation* (`orphans`) shows the forks no manifest of any version clones and archives the checked ones after confirmation, deleting nothing
- **TODO › Execute › Analyse module** gains **[6] Export the module statistics to CSV**: beside each data file of entries 3 and 4, a long-format CSV (date, repository, version, modules; `ALL` for totals, `unique` for unique modules), also written by `script/statistic/evolution_csv.py`. A statistics pass now records each repository's modules per version and year, and `d` in the chart of entry 5 shows the last year per repository, biggest first; data from an earlier pass loads unchanged and says the detail is missing. *Disable auto_install* moves to `[7]`
- **TODO › Execute › Git repository › Add a repository to a manifest** asks, with no default, whether the repository goes to the public manifest, `manifest/git_manifest_odoo<version>.xml`, or to the private one, `private/manifest/git_manifest_private_odoo<version>.xml`, created when missing and listed in `private/default_git_manifest.csv` so the merge reads it. The Odoo version is asked only when several are installed, among the installed ones. One `git ls-remote --symref`, with no clone and no GitHub token, reads the host's branches and default branch: the branch offered is the version when the host has it, its default branch otherwise, where a repository on `main` used to be refused for lacking `18.0`. A private repository git cannot read without credentials is added unchecked and unfrozen; an URL outside GitHub is accepted. **Add a repository from an existing directory** declares a git clone already under `odoo<version>/`, picked from the list, typed, or chosen in the file browser that Enter opens, at its own path, on the branch it tracks, frozen on its HEAD only when pushed, read from the clone without network. Since `repo sync` refuses a clone it did not make (`unsupported checkout state`), it offers to rename the clone aside as `.<name>.avant_repo`, kept, and lets repo clone it again, refusing a clone with uncommitted work or an unpushed HEAD. `manifest_repo.py` gains `add --private` and `add-local`
- stream_deck: multi-indicator GNOME extension (registry-based, six panel buttons: controller, pencil, film, ERPLibre, network, device); GSettings schema; KeepassXC + Selenium / xdotool auto-login; SSH discovery; git settings sync; backup/restore; FR/EN i18n.
- ERPLibre Home installs without Odoo, in two levels, through `script/install/install_erplibre_home.sh` on Debian, Ubuntu, Fedora, AlmaLinux, Rocky Linux, openSUSE and Arch Linux with GNOME Shell 45 to 51. The base links the GNOME extension, compiles its schemas and translations with `msgfmt --check` and enables it; `--stream-deck` adds the USB packages, a `uaccess` udev rule and `.venv.streamdeck`. `--uninstall` undoes either level, `--dry-run` prints the plan, and an unsupported system exits 2 with one `UNSUPPORTED:` line. Run from a terminal without `--with-extras` or `--no-extras`, it lists the missing optional tools, prints the package manager command of each for the system and asks (y/N) before installing them; a run without a terminal never asks. `make erplibre_home_install` and `make erplibre_home_streamdeck_install` run the same commands
- `TODO › Execute › ERPLibre Home` installs either level on the local workstation, and shows the installer's `UNSUPPORTED` reason as one line
- `--stream-deck` also writes the `systemd --user` unit `erplibre-home-streamdeck.service`, which runs the deck program chosen with `--deck-program` (the window tiler by default) when a deck is plugged in, and at login with `--autostart`. An install that omits an option keeps the current setting. Games started from TODO, from the gallery or by `make streamdeck_<game>` stop it and start it again when they end, unless `--no-restart-after-game` is set. A lock, taken by the tiler and the controller, and by the hand-over for a game, which keeps it while any of the game's processes runs, makes a second deck program, the service included, exit with code 2, naming the one that holds the deck. The service gives up after five failed starts in a minute, and stops cleanly, the deck reset. The device panel's **Start deck program** starts the unit and, a moment later, says why no deck program runs: the program holding the deck, no visual Stream Deck, the reason the start was skipped, or the exit status of a program that crashed and waits for its restart
- `TODO › Execute › ERPLibre Home` is one submenu in five sections. GNOME extension: its install alone, its reload and preferences, the uninstall of everything. Stream Deck (office tool): its install, which adds the extension when missing and asks for the program, autostart and the restart after a game, each defaulting to the current setting, then prints its command; the uninstall of the Stream Deck level alone; the service. Deck settings: program, autostart, plugins, session refresh. State: a status view and a diagnosis that names the command fixing each problem. Games, last: the games and their on/off setting. Each uninstall asks only for confirmation
- Two QEMU VM tools, `erplibre_home` and `erplibre_home_streamdeck`, run the installer after the GNOME desktop and `./script/install/install_erplibre.sh`, which lays down the `.venv.erplibre` whose `repo` it uses; the "ERPLibre Home (no Odoo)" install profile installs the base alone, with no Odoo service
- `long_test/install_erplibre_home.py`, also in the long-test menu, creates one desktop VM per supported system, installs HEAD from a git bundle, and requires GetExtensionInfo to report the extension ACTIVE; five stages then install, partly and fully uninstall, and reinstall on the same VM, and each system's log names every check and its outcome
- **TODO › Install › s** installs ERPLibre Home from the level already in place: on a workstation without it, it asks for the GNOME extension (yes by default) then for the Stream Deck (no by default), before the deck program question, and refusing the extension installs nothing, the deck needing it; with the extension alone it only offers to add the Stream Deck, which the installer adds over the base; with both it offers a reinstall that updates the extension and the deck
- The QEMU desktop step checks the desktop binary, `gnome-shell` or `cinnamon`, once the packages are in: when it is missing, even after a package group that reported success, the step fails on one line naming it, before the display manager and the remote access. On the RHEL family (AlmaLinux, Rocky Linux, CentOS Stream, RHEL) it enables EPEL and CRB before the desktop, since the Cinnamon group and xrdp come from EPEL; an xrdp installed in `/usr/sbin` is found
- `script/test/run_unit_test.sh` sends each unit test's verdict to the requirement registry of an Odoo instance running `erplibre_devops_requirement`, after the suite and only for the references the registry declares; `script/test/odoo_test_report.py --modules <modules>` does the same for Odoo module tests, on a throwaway database it drops afterwards. The four `ERPLIBRE_REQUIREMENT_URL`, `_DB`, `_LOGIN` and `_KEY` variables turn it on, all four or none; the URL must be HTTPS except to a loopback address, the key is never printed, and a failed send prints one warning without changing the suite's exit code
- **TODO › Execute › Deploy › QEMU/KVM › Reinstall QEMU/libvirt on this host (force, repair)**, or `deploy_qemu.py --setup-host --force-reinstall`, reinstalls every QEMU/libvirt package even when present, the ones that hold the binaries under the metapackages included, then checks the service, the libvirt group and the `default` network again: an install interrupted after `virsh` was placed is no longer taken for complete. apt first finishes an interrupted dpkg, pacman overwrites the files a killed extraction left, dnf updates before reinstalling, and a stale pacman lock or database entry stops with the `rm` command to run. The menu judges success by the exit code
- USB devices reach QEMU/KVM VMs by two paths, Stream Decks (vendor `0fd9`) listed first: `<hostdev>` passthrough for a device plugged into the libvirt host, local (`qemu:///system`) or behind a ProxyJump (`qemu+ssh://<jump>/system`), and SPICE USB redirection for a device plugged into the workstation that opens `virt-viewer`. Persistence is chosen at every attach: live, config, or both; attaching twice changes nothing, and the XML carries `startupPolicy='optional'` so the VM starts with the device unplugged
- `TODO › Execute › Deploy › QEMU/KVM` has a USB section: list the host devices, attach, detach, show a VM's devices, open `virt-viewer` with USB redirection, enable SPICE redirection on a VM (SPICE placed before VNC, `spicevmc` slots, optional `0fd9` filter) or disable it (the slots and the filter go, the SPICE display stays; both apply at the next start and stop a running VM only on consent), auto-reattach on replug, and restart a VM's USB device: a device replugged without auto-reattach gets a new address, so its live `<hostdev>` is detached at the old one and the device attached as plugged now, the saved definition untouched. Each plan is shown before it runs
- `script/qemu/usb_qemu.py` runs the same plans without questions: `list`, `attach`, `detach`, `reattach`, `install-autoreattach`, `remove-autoreattach`, `mapping list|add|remove`, `detach-unplugged`, with `--dry-run`; exit code 3 when consent is required: `--yes` to go on, `--no-restart` to leave the host's deck service stopped when the last deck mapping or auto-reattach is removed
- Auto-reattach on replug: a udev rule and a root `erplibre-usb-reattach@.service` unit reattach a mapped device live to its running VM, from a copy of the CLI and the model catalog under `/usr/local/libexec/erplibre-usb/`; installable on this machine or on a remote libvirt hypervisor over ssh. On unplug, an `erplibre-usb-detach@.service` unit detaches the `<hostdev>` left at the dead address in under a second, never an identical deck still plugged, so the guest keeps no phantom device. The removal takes away only the directories the install created
- `deploy_qemu.py --usb-hostdev VID:PID|BUS.DEV` (repeatable) and `--spice-usbredir` (SPICE display before VNC, graphical x86_64 VMs), offered by the deployment form and prompts as "Attach the plugged Stream Decks" for any desktop VM; the decks go to the first desktop VM only, the host's running deck service is stopped only once the user agrees, a Debian VM that receives a USB device gets the `generic` image (the cloud kernel has no USB), and the `erplibre_home_streamdeck` tool now installs with `--autostart`
- Proxmox VE: `TODO › Execute › Deploy › Proxmox VE › USB devices (Stream Deck)` attaches and detaches node USB devices with `qm set -usbN` (always persistent, follows a replug by VID:PID), and VM creation can pass the node's decks
- When the libvirt host or the workstation runs the ERPLibre Home deck service, attaching or redirecting a deck asks before stopping it, and detaching offers to restart it
- `TODO › Execute › Deploy › Proxmox VE › USB devices (Stream Deck)` offers « Redirect a deck from this workstation (SPICE) »: a deck plugged into the workstation that shows the VM, rather than into the node, reaches it over SPICE. The VM gets a SPICE display and one `usbN: spice` port per deck in one confirmed `qm set`, then `remote-viewer` opens from a private `.vv` file holding a `spiceproxy` ticket fetched over the menu's ssh path. The ticket expires 30 s after it is issued, so the workstation's deck service stops only once it is in hand, and restarts if `remote-viewer` fails
- TODO › ERPLibre Home › Status names a deck held by a QEMU VM, « Stream Deck MK.2 (passed to VM <name>) », and the diagnosis no longer reports the deck service as failing for it. A deck that announces no product name is named from a catalog of eight Elgato models, or shown as `VID:PID` when its PID is not in it
- `long_test/usb_passthrough.py`, also in the long tests menu, checks USB passthrough without a Stream Deck: a kernel gadget stands in for one, and seven stages cover libvirt attach and detach, SPICE, unplug and replug, a Debian 13 guest that sees the deck, the host status and a cleanup that leaves nothing. It needs passwordless `sudo`, `/dev/kvm` and the `dummy_hcd` module, `--sans-invite` runs the first four stages in seconds, and it refuses to start when a real deck is plugged
- `mobile/compile_and_run_livereload.sh` installs the mobile app once with its WebView on a Vite dev server, so an interface change reloads without rebuilding the APK: over USB through `adb reverse` by default, or over the local network with `LIVERELOAD_HOST=auto` or an address. TODO's mobile build now asks whether to skip the repository and whisper bundles (`BUNDLE_SKIP_REPOS`, `BUNDLE_SKIP_WHISPER`), build every ABI (`ALL_ABIS`) or use livereload, and asks `--lan-cleartext` only without livereload
- `TODO › Healthcheck` alerts when the local PostgreSQL server is not its installed binary: a server started before an update of its package keeps the old executable and fails on « undefined symbol » at the first library it loads, such as plpgsql. The alert gives both versions and offers **Restart PostgreSQL**, which runs `sudo systemctl restart postgresql` after a yes. Only a server reached through its Unix socket is compared, and psql never asks for a password
- TODO › Execute › Git repository › Worktrees lists the worktrees of the checkout with their path, branch, modified files and a missing directory, creates one on a branch, an existing one or a new one from master, in a directory beside the checkout, deletes one after a yes — a second question, naming the files that would be lost, for a worktree with changes — then offers `git branch -d`, which keeps an unmerged branch, forgets the entries whose directory was deleted by hand, and finds the worktree that holds a branch git refuses to check out. A worktree holds the tracked files only, without venv, addons nor `config.conf`. `./script/git/git_worktree.py` lists them from the shell
- The database migration checks its PostgreSQL server at its start and at each resume, through the connection of `config.conf`, and stops with the reason only when a hop would fail for sure: a local server older than its installed package, which fails on « undefined symbol » at the first library it loads, such as plpgsql in the hop to 13. The command that restarts it is given; a backup from a newer PostgreSQL, or a server the check cannot query, only warns. A command that fails on a library the server does not load says to restart PostgreSQL before the retry prompt
- A database moved from PostgreSQL 17 to 18 that fails in the mail module on `discuss_channel_member_channel_id_fkey` and carries that constraint is repaired by the neutralization step, which drops the NOT NULL constraint PostgreSQL 18 names `discuss_channel_channel_type_not_null`, then reruns, at most three times in all
- `./script/test/run_unit_test.sh --coverage` (`make test_unit_coverage`) measures ERPLibre's own code (`script/`, `long_test/`, `docker/`) by the unit tests, Python subprocesses included, and appends each run to `~/.cache/erplibre/couverture/erplibre/historique.jsonl`; a partial or interrupted run is marked as such and never compared with a complete one. `coverage` 7.10 or later joins the `.venv.erplibre` requirements
- TODO › Execute › Development › [11] Coverage opens a coverage screen (`script/test/couverture_tui.py`): directories and files sorted and filtered by coverage, the source of a file with its executed, missing and partial lines, the trend against the last complete run, and a measured run or the HTML report from a key. The later Development entries move down by one
- `run_unit_test.sh -k PATTERN` runs only the tests whose name contains the pattern, and `--ordre-aleatoire[=SEED]` shuffles test classes and their tests in a replayable order, the seed printed
- `make test_odoo_scenario S=<name>` runs a single code-generator scenario; `run_odoo_scenarios.sh` takes `--tui`, `--failed`, `--junit`, `--keep_cache`, `--coverage` and `--purge`, the last dropping the scenario databases an interrupted run left behind
- `test/test_suite_hygiene.py` keeps the suite runnable under pytest without depending on it: it refuses a module-level helper named `test*`, `addModuleCleanup`, which pytest never runs, and `logging.basicConfig` at import in a test file
- TODO › Execute › Test › [5] ERPLibre studio runs the code-generator scenarios from a menu: all of them, one chosen from the active Odoo version's list, the failures of the last run, with coverage, or the purge of the databases an interrupted run left behind. Development › Coverage › [3] runs the same command
- `make open_test_coverage JEU=erplibre` (or `JEU=odoo`) produces that coverage set's HTML report, prints its path and opens it: without data it fails and opens nothing, and a missing browser (ssh, CI) does not fail it. Without `JEU` it still opens `htmlcov/`
- `deploy_qemu.py` starts a throwaway domain with the VM's boot settings before any image download or disk write, and stops with the cause — AppArmor, missing firmware, timeout — when libvirt cannot start it; the probe is always removed with its NVRAM. `--no-preflight` skips it, and it does not run without `--boot` (s390x, `--bios`). `Clean up QEMU (orphan files)` offers to remove probes an interrupted deploy left behind
- TODO › qemu uses the virtio memory balloon: the hardware form of a shut-off VM sets RAM and RAM max separately, keeps the headroom when only the RAM changes and adds a balloon when the max exceeds the RAM; **Change RAM of a running VM (balloon)** moves a running VM's RAM up to its max with `virsh setmem`, refusing a target below the memory the guest uses or one the host cannot cover; the deploy form's **RAM max (balloon)** passes `--max-memory` to `deploy_qemu.py`, which boots the VM at its RAM with room to grow (the guest reserves about 1.6% of the max)
- TODO › Execute › Deploy › Proxmox VE uses the virtio balloon: the deploy form and its console prompts gain **RAM min (balloon)**, passed as `--balloon` to `qm create` and checked against each VM's RAM; empty keeps Proxmox's default and 0 removes the balloon device. Proxmox starts such a VM at its minimum and its auto-ballooning grows it toward the RAM, 100 MiB every 10 s, while the node stays under its ballooning target (80% by default); **Change RAM of a running VM (balloon)** in the VM state menu sets a live target through the QEMU monitor (`pvesh create …/monitor`) and follows it, refusing a VM that Proxmox's auto-ballooning manages (it names `qm set --delete balloon`), a target below the memory the guest uses, cache included, or one the node cannot cover

<!-- [fr] -->

- `DECK_PLUGINS_OFF` dans `streamdeck.conf` et TODO › ERPLibre Home › Plugins on/off coupent des plugins du deck, ceux du programme du deck et ceux de `$XDG_CONFIG_HOME/erplibre-home/deck-plugins/`
- `DECK_SESSION_REFRESH_SEC` dans `streamdeck.conf` (0,5 à 60 secondes, 1 par défaut) règle la fréquence de rafraîchissement des pages de session ; TODO › ERPLibre Home › Rafraîchissement le modifie
- Une passerelle cellulaire sur un modem USB, accessible depuis **Passerelle mobile** dans Odoo :
  elle relaie par la carte SIM les SMS qu'Odoo veut envoyer, rapporte les appels qui entrent, et
  évite au serveur d'avoir jamais à joindre l'appareil — c'est l'agent qui vient chercher son
  travail, donc une adresse dynamique et un NAT d'opérateur n'y changent rien. L'échange est
  authentifié par une signature HMAC dont la clé est lue dans l'environnement du processus Odoo,
  jamais en base : le code de ce module est publié sous AGPL-3, et une clé en fiche part dans
  chaque sauvegarde et chaque copie de la base
- Un appel entrant fait sonner un softphone de navigateur, et la voix circule entre le navigateur et
  la SIM dans les deux sens — WebRTC d'un côté, la carte son du modem de l'autre. Le softphone
  dispose d'une trentaine de secondes pour décrocher : au-delà, la boîte vocale de l'opérateur prend
  l'appel, et c'est cette course que règle le nombre de sonneries
- Un répondeur à soi, qui décroche avant la boîte de l'opérateur et garde ainsi un historique
  qu'aucune commande AT ne permettrait de récupérer : il joue une annonce, émet un bip, enregistre,
  coupe le silence de fin du fichier autant que de la durée annoncée, et téléverse le message dans
  Odoo, où il s'écoute dans la fiche au lieu de se télécharger
- La boîte vocale de l'opérateur se relève en l'appelant : une recette de touches DTMF, cadencée sur
  les silences, parcourt le serveur vocal. Elle part sur le drapeau de message de la SIM — un
  relèvement occupe la ligne, il n'a pas de raison de partir sans rien à prendre — ou sur un bouton
  des réglages. Le message est découpé de l'appel, et les secondes où la boîte annonce le numéro de
  l'appelant le sont aussi : cette annonce est la seule trace de qui a appelé, l'opérateur ne le
  transmettant sous aucune forme lisible
- Les deux services du modem tournent sous systemd, secrets dans un `EnvironmentFile` en 0600 et
  jamais en base. Le NIP de la messagerie fait exception à dessein : il vit dans un coffre qu'une
  personne seule peut ouvrir, on le remet donc au service en marche par une socket locale et il n'est
  gardé qu'en mémoire — perdu à chaque redémarrage, ce que le menu annonce, parce que l'écrire
  quelque part annulerait le coffre
- La démonstration de bout en bout existe en deux exemplaires, un par matériel qui porte la carte
  SIM : le téléphone Android depuis **TODO › Assistant**, le modem USB depuis l'entrée 9 du menu du
  modem. Chacune a son état, sa base, son port, sa fiche passerelle et sa clé HMAC, si bien que les
  deux Odoo tiennent côte à côte sur un même poste et que configurer la seconde ne défait plus la
  première. Une entrée passe de l'une à l'autre sans rien perdre, ce qui rend les deux boucles
  comparables d'une seule séance
- Les réglages de la passerelle se posent sur le téléphone par le câble au lieu de se taper : la
  démonstration arrête l'application, écrit l'URL du serveur, l'identifiant d'appareil et la clé
  partagée de 64 caractères dans ses préférences, et efface le dernier refus enregistré. Tout ce que
  le serveur avait posé — rythme d'interrogation, quota de segments, choix de journalisation — est
  conservé, et le fichier précédent est copié à côté de l'état avant tout remplacement. Il y faut un
  paquet débogable, le seul qu'Android ouvre à `run-as`. La chaîne s'en sert d'elle-même à l'étape
  qui relie le téléphone, et ne demande rien ; le pense-bête à recopier ne paraît que lorsque le
  câble ne peut pas le porter, avec le motif
- `mobile/compile_and_run.sh --lan-cleartext` construit l'APK de démonstration, le seul qu'Android
  laisse parler en HTTP clair à une adresse locale : sans lui, la passerelle SMS en Wi-Fi ne joint
  rien, le refus tombant avant que l'application voie la requête. La compilation mobile de **TODO**
  le demande et répond Non par défaut — il affaiblit une protection du système, il se demande donc
  à chaque compilation et ne s'hérite jamais — et une option mal tapée est refusée au lieu de
  produire l'APK ordinaire
- Des préréglages de site pour le VPN : un `.json` porte la passerelle d'un site, son protocole et son groupe de connexion, et ni identifiant ni secret, si bien qu'il peut circuler. Lus depuis `conf/vpn_presets/`, puis depuis un `private/vpn/presets/` ignoré par git, puis depuis tout répertoire listé dans `vpn_preset_paths` ; sur un même identifiant le plus tardif gagne, et un site corrige un gabarit livré sans toucher de fichier suivi
- Importer un profil Cisco AnyConnect `.xml` depuis le menu, en parcourant les répertoires du client ou en tapant le chemin, et en tirer un préréglage de ses balises `HostName`, `HostAddress` et `UserGroup`
- OpenConnect distingue les deux mécanismes qui désignent un service sur un même concentrateur : le groupe de connexion dans l'URL et la valeur choisie dans un menu déroulant. Les confondre donne le formulaire d'un autre service, et des identifiants justes sont refusés sans que rien ne nomme le groupe
- Joindre une passerelle qui exige un navigateur intégré pour le SAML, ce qui arrête OpenConnect sur « No SSO handler » : l'étape web est déléguée à un greffon `openconnect-sso` que l'installateur propose de poser, et le tunnel est ensuite monté par le pilote lui-même, si bien que le nom d'interface, les fichiers d'état et le diagnostic restent au profil
- Déclarer un concentrateur qui ne compare que les premiers caractères d'un mot de passe : il est annoncé avant le dépôt du secret, et rien n'est jamais tronqué
- L'installateur VPN cherche `vpnc-script` — un fichier, et non un binaire du `PATH` — et nomme le paquet à poser par famille de distribution, au lieu de laisser le tunnel échouer sur une interface qui n'apparaît jamais
- Une commande lancée par l'exécuteur VPN reçoit `/dev/null` sur son entrée standard, si bien qu'une commande à sortie capturée ne peut plus être arrêtée par un SIGTTOU et figer le gestionnaire de paquets de la machine
- La liste des profils VPN marque ceux qui portent un tunnel vivant, si bien que connecter un profil déjà monté demande confirmation et que déconnecter un profil déjà tombé le dit au lieu de ressembler à une erreur. Un profil est jugé sur son interface et non sur le fichier d'état qu'un tunnel tué sans `down` laisse derrière lui — un état laissé était annoncé monté sur l'écran même qui déclarait le processus mort
- `Assistant › LLM` — interroger un serveur de modèle sur plusieurs tours, local ou distant. L'historique vit en mémoire et meurt avec le menu, `/save` étant le seul moyen d'en garder une trace ; toute commande porte une barre oblique initiale, donc une question collée sur plusieurs lignes reste un seul tour. Une destination tierce doit être retapée avant le premier envoi
- Reconnaissance du serveur sur onze ports et douze familles, l'identité étant lue dans le CORPS de la réponse et jamais dans le port : un port héberge jusqu'à trois produits, et une famille réémet l'API native d'une autre en entier
- Recherche d'un serveur depuis six sources — la boucle locale, les domaines QEMU de la machine, les hôtes de `~/.ssh/config`, une adresse ou un réseau saisi, et les réseaux lus en SSH sur une autre machine. Plus large qu'un `/24` est refusé avant énumération, et deux préférences bornent le balayage : `assistant_sweep_workers`, `assistant_sweep_timeout`
- Un catalogue d'outils gpt dans `script/todo/assistant/gpt/` : un fichier Markdown par outil, dont les exigences déclarées sont confrontées à ce que le serveur annonce. L'inconnu ne grise jamais un outil — seule une exigence contredite par un champ réellement lu le fait, avec le chiffre qui la refuse
- Un contexte LECTURE SEULE déclaré par outil, fichiers et commandes autorisées, montré et confirmé avant le premier envoi, borné en taille et en durée, et balayé à la recherche de données identifiantes. La limite du balayage est dite : il voit les adresses, les courriels et les chemins de compte, pas les noms
- `Exécution › GPT code › Claude Code` — lister les sessions de la machine, en interroger une avec des outils en lecture seule, ou la reprendre dans son propre terminal. Une copie est branchée par défaut, deux écritures sur une même session perdant une branche
- `check_comment_hygiene.py` signale un nom de machine pleinement qualifié dans un commentaire, en signal à relire et jamais en trouvaille : un nom d'hôte NU ne se distingue mécaniquement pas d'un mot ordinaire, donc l'absence de signal ne prouve rien sur les noms. L'en-tête de copyright, les domaines de la RFC 2606 et toute adresse portée par une URL sont laissés tranquilles
- Transform data, une entrée de menu qui ouvre un fichier externe — Excel, Access, CSV, XML ou JSON —, rapporte ce qu'il porte, puis en tire une copie anonymisée. L'original n'est jamais touché. Les nombres sont tirés dans l'étendue mesurée de leur propre colonne plutôt que dans un intervalle fixe de 0 à 1000, qui rend un taux de TVA à 743 et une année à 12 ; ils sont tirés sans remise, cent clés distinctes dans une étendue de cent ne rendant sinon que soixante-six sorties, et une fixture qui ne se réimporte plus. Le texte prend un mot français dans un dictionnaire local de 1366, attribué par un compteur et non par un tirage, et une table de correspondance portable donne au même client le même mot sur tout un lot
- Onze étiquettes structurelles sont laissées intactes sur leur NOM — `id`, `create_uid`, `sequence`, `active` et les autres, plus tout ce qui finit en `/id` ou `/.id` —, un jeu de test devant continuer de fonctionner. Toute AUTRE colonne est jugée sur son CONTENU mesuré, jamais sur la seule foi de son nom. Dans un export import-compatible, `partner_id` porte le nom affiché de la relation et `display_name` est la donnée elle-même : décider sur l'étiquette recopiait textuellement les colonnes les plus identifiantes du fichier en les annonçant comme protégées
- L'anonymiseur relit les octets qu'il vient d'écrire et refuse la copie dès qu'une valeur annoncée comme remplacée y subsiste. Un classeur porte de la donnée dans une douzaine d'endroits qui ne sont pas des cellules : un cache de tableau croisé et un lien externe en portent chacun une copie entière, un graphique met ses catégories et ses titres d'axes en cache, un format de nombre personnalisé porte un libellé, un commentaire porte son auteur, un hyperlien de cellule porte un chemin. Le filet ne dépend d'aucune liste de ces endroits, si bien qu'un endroit que personne n'a pensé à nettoyer produit un refus et non un silence — et ce qui reste par décision, une ligne d'en-tête ou une colonne laissée intacte, est nommé à l'écran avant que rien ne soit écrit
- Transform data anonymise aussi une base Odoo, l'entrée demandant la SOURCE plutôt que le format : un fichier externe, une base vivante, ou un zip de sauvegarde pris dans `image_db/`. Un zip n'est jamais modifié — il est restauré dans une base, anonymisé là, puis vidé dans un zip NEUF par la sauvegarde d'Odoo lui-même, si bien que le dump, le filestore et le manifeste sont écrits par le logiciel qui les relira. Une base vivante est modifiée ELLE-MÊME, ce qui est dit avant le travail et non après, et rien n'est tiré lorsque l'écriture n'a pas eu lieu : un renoncement rendait sinon un zip de la base intacte, annoncé comme anonymisé. Un registre inscrit les bases que l'entrée a produites, le serveur ne le disant pas
- Un nombre anonymisé peut garder son nombre de chiffres, sur l'anonymiseur de fichiers comme sur `anonymize.py` (`--keep-digits`) : 8839 tire alors dans 1000..9999, si bien que la copie garde des colonnes de la même largeur, ce qu'un export relu à l'œil ou importé dans un champ borné demande. Chaque valeur garde SA largeur et non celle de sa colonne — 7 reste à un chiffre là où 12 en garde deux — et sous l'unité la règle ne s'applique pas, 0,15 n'ayant pas de chiffre avant la virgule. L'option échange une garantie contre une autre : l'étendue mesurée ne borne plus rien, donc un taux ou une année peut sortir de sa plage, et l'aperçu le DIT au lieu de le laisser découvrir à la réimportation. C'est l'unicité qui cède quand une bande se remplit, un doublon de la même largeur valant mieux qu'une valeur d'une autre, et la bande ne dépasse jamais ce que tient le type qui ACCUEILLE le tirage, lequel n'est pas toujours celui de la colonne : un `integer` d'Odoo posé sur une colonne que PostgreSQL n'a pas créée entière — ce qu'une base montée de version porte — se coule en `numeric`, qui n'a pas de plafond, là où `integer` s'arrête à 2 147 483 647 et où un tirage au-delà fait retomber toute l'écriture, celle-ci tenant en une transaction
- L'anonymiseur pose quatre questions au lieu de onze, sept des onze ayant eu un défaut évident. Les répondre une par une pour arriver au même endroit fait passer les invites par réflexe, et une invite qu'on passe par réflexe ne consent à rien : elles vivent désormais derrière « Options avancées ? ». Le chemin court DIT ce qu'il prend, en phrases et non en oui/non, puisque ce sont des décisions prises et non des questions dont on aurait perdu la réponse. Macros et graphiques sont demandés dans les deux chemins : ils ne se voient pas dans les cellules
- `markdown-it-py` est déclaré en dépendance fonctionnelle : il rend en HTML le markdown du modèle de langage, avant assainissement, sur la page de l'assistant. Il arrivait dans l'environnement en transitif par `bandit` → `rich`, un outil de lint, si bien que retirer une dépendance de lint retirait le moteur de rendu d'une page portail
- Un cache de téléchargement partagé par les VM QEMU d'un hôte, installé depuis **Déploiement › Cache QEMU**. Deux VM de la même distribution cessent de tirer deux fois les mêmes centaines de mégaoctets : un fichier de paquet est servi du disque, tandis qu'un index est toujours repris à l'amont, si bien qu'un paquet retiré ne peut jamais devenir un « failed retrieving file … 404 ». L'index est stocké quand même et ne ressort que si l'amont est injoignable, ce qui rend un déploiement hors ligne possible. Le cache ne diminue jamais de lui-même : `--status` dit ce qu'il occupe
- L'interception est transparente et vaut pour tout le pont de l'hôte : une VM ne peut pas s'y soustraire de l'intérieur. Toutes approuvent l'autorité du cache tant que le service tourne. Pour en soustraire UNE, cocher « soustraire cette VM au cache » au déploiement : son adresse MAC est fixée avant la création et une exception est posée sur l'hôte. Pour les soustraire toutes, arrêter le service — ses règles partent avec lui. Un hôte Proxmox qui est lui-même une VM d'ici n'y échappe pas : les machines qu'il porte sortent derrière son adresse, et le déploiement pose donc l'autorité dans chacune, par ssh, avant d'installer quoi que ce soit
- La mesure ne se limite plus à Arch : tout système du catalogue dont la famille de paquets est connue, et au choix un lot de paquets ou l'installation réelle d'ERPLibre et d'Odoo 18. Mesuré sur Ubuntu 24.04 avec cette installation réelle, la seconde VM n'a tiré **aucun octet** de paquet du réseau et a fini 19 % plus vite. Vérifié sur les sept systèmes du catalogue
- Git est mis en MIROIR plutôt que caché : son protocole est une négociation, le serveur calculant sa réponse d'après ce que le client détient déjà, si bien qu'aucune réponse ne se réutilise. Un miroir nu par dépôt amont est tenu sur l'hôte et servi localement, et un miroir déjà détenu sert sans aucun réseau — mesuré, un dépôt cloné dans une VM alors que l'amont du cache était coupé. Mesuré sur une installation complète d'ERPLibre : la seconde VM n'a tiré **aucune** requête git de l'amont, là où git pesait quatre cinquièmes du trafic. **Déploiement › Cache QEMU › Miroirs git** les remplit d'avance depuis les manifestes, pour que la première VM ne paie pas tous les clonages
- Un déploiement hors ligne couvre aussi la suite de base d'une image cloud. Son apt REVALIDE l'index qu'elle livre au lieu de le télécharger, l'amont rend 304, et le cache n'avait donc aucun corps à garder — cette suite-là, et elle seule, manquait hors ligne pendant que ses voisines `-updates` et `-security` sortaient du disque. Une requête conditionnelle sur ce que le cache ne détient pas part désormais sans sa condition, une fois ; et un client qui détient sa propre copie reçoit 304 plutôt que 504 quand l'amont est muet.
- Ce qu'un déploiement hors ligne couvre, exactement : les paquets, les index de dépôts et git. PAS ce que le cache n'a pas le droit de déchiffrer — un client qui porte son propre magasin de confiance, npm et poetry en sont, passe en tunnel opaque, et un tunnel ne porte rien une fois le réseau coupé. Une installation complète d'ERPLibre demande donc toujours le réseau, même si tout ce que le cache détient est servi du disque
- Un miroir est COMPLET là où `repo sync` clone en profondeur un : il coûte donc des dizaines de gigaoctets. Sous dix gigaoctets libres, aucun miroir neuf n'est créé et la requête repart vers l'amont. Le diagnostic dit ce qu'occupent les objets et les miroirs, séparément
- **Déploiement › Cache QEMU › Âge et nettoyage** groupe le cache par âge du dernier usage (jour, semaine ou mois ; objets et dépôts git séparément) et rend ce qui n'a plus servi depuis un délai choisi, ou tout. Un objet servi voit sa date remise à jour : « vieux » veut donc dire « n'a plus servi ». Les deux nettoyages disent ce qui partirait avant d'effacer quoi que ce soit, et l'entrée 5 liste les miroirs du plus lourd au plus léger pour en effacer un
- `long_test/qemu_cache.py` mesure si le cache sert vraiment la seconde VM, et `--hors-ligne` coupe l'amont du seul service du cache pour prouver qu'une troisième se bâtit encore sur l'index stocké
- Avant de couper, le formulaire dit si le cache détient la suite de base de chaque système demandé : F5 prévient « le cache ne détient rien pour ubuntu 26.04 » et un second F5 passe outre. Le verdict n'est rendu que là où une version se nomme sans ambiguïté dans l'URL — les familles apt — plutôt que de rassurer à tort ailleurs. Le verdict est rendu composant par composant — `main`, `universe`, `restricted`, `multiverse`, sur la suite de base et sur ses compagnes `-updates` et `-security` —, car une seule URL en réserve le rendait muet quand un composant entier manquait, et apt ne le disait que vingt minutes plus tard, par « Unable to locate package »
- **Déploiement › Cache QEMU › L'emporter sur une autre machine** porte le magasin vers un autre hôte ERPLibre en un seul flux — `tar`, compressé, par ssh, sans fichier intermédiaire pour des dizaines de gigaoctets — et rend les fichiers au compte du service à l'arrivée, le même compte portant rarement le même numéro sur deux machines. Seul le MAGASIN voyage : un objet est rangé sous son URL et jamais sous la machine qui l'a pris, et un miroir git est un dépôt. Les réglages restent — pont, sous-réseau et autorité appartiennent à l'hôte, et l'entrée 1 les pose là-bas
- Le formulaire de déploiement porte une section **Réseau** avec « Sans connexion internet » : pour tout le déploiement, installation comprise, le service du cache perd sa sortie ET les VM perdent la leur — ping, autres ports, UDP, IPv6 —, si bien qu'un pas qui prendrait un autre chemin que le cache échoue au lieu de réussir en ligne sans rien dire. Les noms ne se résolvent plus par l'internet non plus : l'hôte répond lui-même à tout nom une adresse que le cache intercepte, si bien que seul ce que le cache détient est joignable ; dnsmasq doit être installé sur l'hôte. Une VM derrière le cache tire d'un seul miroir apt, fixe : la recherche de miroir de cloud-init écarte tout miroir derrière un résolveur qui répond à tout nom, et retomberait sur un autre miroir que celui dont les VM précédentes ont rempli le cache. La coupure refuse au lieu de jeter : une adresse que le cache ne détient pas répond 504 sur-le-champ, et non après un délai de connexion ; un noyau qui ne peut pas charger le module du refus reçoit le jeu qui jette. Offerte seulement là où le cache tourne, et le déploiement refuse plutôt que de partir avec l'amont debout, une VM bâtie ainsi réussissant pour la mauvaise raison. **Proxmox VE** porte la même case, offerte là où son hôte est lui-même une VM de ce pont : ses invités sortent derrière son adresse, si bien que la coupure locale les couvre et que rien n'est posé sur l'hôte distant. Un hôte Proxmox qui ne vit pas ici ne la reçoit jamais — rien ici ne sait couper sa sortie
- Un déploiement Proxmox VE peut demander l'**accélération 3D**. La VM est créée avec un écran accéléré (`--vga virtio-gl`) plutôt que la console série comme affichage, et le compte entre dans les groupes du GPU DANS l'invité : le nœud de rendu appartient à « root:render », si bien que sans eux toute application GL retombe en rendu logiciel alors que la négociation VIRGL a réussi, et rien ne le signale. La case n'est offerte que là où l'hôte distant a le nœud de rendu ET les trois bibliothèques que Proxmox charge pour cet écran — VIRGL, GL et EGL. Il nomme celles qui manquent et refuse de démarrer la machine, une fois son disque écrit et sa configuration posée : un hôte portant GL sans EGL échouerait donc à la toute dernière étape. Là où une pièce manque, le formulaire dit laquelle et quel paquet poser sur l'hôte — une case qui disparaît sans un mot se lit comme une régression. Un bouton les pose sans quitter l'écran — le formulaire rend le terminal pour que sudo puisse demander un mot de passe et qu'on voie apt travailler —, puis relit l'hôte au lieu de croire apt sur parole, et la case prend la place du message. Le port série reste posé, donc « qm terminal » fonctionne toujours
- Hors ligne, le cache rejoue ce qu'un passage en ligne a vu, et non plus les seuls corps en 200 : redirections, refus définitifs (404/410) et réponses HEAD des adresses volatiles sont gardés sans corps, sous des clés à eux, et servis SEULEMENT quand l'amont est muet. Un client TUF qui sonde la version suivante de sa racine reçoit le 404 qu'il attend au lieu d'un 504 : mise pose Python hors ligne, vérification Sigstore intacte ; les extensions GNOME, l'installateur de Claude Code et la version de rtk suivent leurs redirections hors ligne
- La coupure hors ligne tombe avec la dernière installation, et non à la fermeture du suivi : une unité root, qui reçoit la levée au lancement, attend le marqueur de fin de chaque installation et survit au suivi fermé tôt, à todo.py tué ou au terminal perdu — 12 h au plus. Le suivi est donc obligatoire hors ligne. Un second déploiement hors ligne est refusé pendant qu'un premier tourne, et un déploiement en ligne lancé entre-temps est prévenu qu'il tournerait hors ligne
- F5 lit aussi les essais hors ligne précédents de la même VM et prévient « au moins N adresses ont manqué », moins ce que le magasin détient désormais (`erplibre_go_qemu_cache --detient`, en lecture seule, sans root). **Déploiement › Cache QEMU › Combler ce qui a manqué hors ligne** les rejoue en ligne, à travers le cache
- Le journal d'installation nomme le commit que la VM exécute ; hors ligne, le récapitulatif dit, branche par branche, quel commit le miroir du cache donnera
- `long_test/qemu_cache.py --distro tous` (ou une liste séparée par des virgules) enchaîne une campagne par système du catalogue, défait les VM de chaque système avant le suivant, et finit sur un tableau des verdicts, durées et octets d'amont. Un échec n'arrête pas la série
- Le cache de téléchargement QEMU peut se nettoyer chaque jour : par âge (`EL_PURGE_AGE`, ex. `90j`) et par plafond de taille (`EL_MAX_SIZE`, ex. `50G`, le moins récemment servi partant d'abord, objets et miroirs git confondus). Les deux sont désactivés par défaut et se règlent depuis **Déploiement › Cache QEMU › Nettoyage automatique**, qui montre ce qui partirait ; `--purge-to-size` applique le plafond à la main. Une réinstallation garde les valeurs choisies
- NixOS 25.11 parmi les systèmes déployables, à côté des huit autres. C'est le seul dont aucune distribution ne publie d'image cloud : l'image est rebâtie par un tiers, donc sa version est épinglée, sa somme sha256 vérifiée à chaque téléchargement, et son origine dite avant que rien ne soit créé. cloud-init n'y reçoit aucune configuration réseau — son moteur networkd prend la clé d'un bloc pour un NOM d'interface, là où netplan honore un `match:` — et le compte y est créé avec `/bin/sh`, sshd refusant un compte dont le shell n'existe pas
- ERPLibre installé sur NixOS, ses dépendances DÉCLARÉES dans `conf/nixos/erplibre.nix` puis appliquées par `nixos-rebuild`, là où les quatre autres familles les installent commande par commande. `services.envfs` répond à `/usr/bin/env` et `programs.nix-ld` donne aux roues manylinux le chargeur dynamique qu'elles réclament ; les en-têtes de ce qui n'a pas de roue sont liés au profil du système, et leurs bibliothèques vont aussi au chargeur, un module compilé sur la machine ne portant pas de RPATH. L'installation l'atteint depuis le menu comme toute autre distribution : l'amorçage pose git, make et python3 — absents de cette image — dans le profil de l'utilisateur pour la durée du clone, et « make install_os » les redéclare pour le système. Vérifié sur une VM : le verrou de 362 paquets s'installe et Odoo répond en HTTP
- Une option `nix + nixos-anywhere` sur les AUTRES distributions, l'inverse de choisir NixOS : elle laisse une VM ordinaire capable d'installer NixOS sur toute machine joignable en SSH. Nix est appelé par son chemin absolu, le PATH du shell distant étant figé avant que l'installateur ne pose le binaire, et les fonctions des flakes sont redonnées sur la ligne de commande, l'écriture de `nix.conf` réclamant un sudo qui peut manquer
- NixOS se déploie sur un hôte **Proxmox** comme sur QEMU/KVM, ce qui a demandé trois correctifs qu'aucune lecture de code n'aurait trouvés. Son image n'a pas de secteur d'amorçage BIOS : une VM créée en SeaBIOS se déclare « running » avec une console muette, donc le catalogue marque désormais les images qui exigent l'UEFI — un marqueur par distribution, Debian 13 démarrant en SeaBIOS sur ce même hôte. `--ciuser` et `--sshkeys` s'en remettent au compte par DÉFAUT de l'image, que NixOS nomme autrement : le cloud-config du dépôt part maintenant comme extrait pour toutes les distributions, avec son bloc `users:` explicite. Et le lecteur cloud-init passe sur le bus SCSI — une image bâtie pour virtio seul n'a pas de pilote ATA et ne voit jamais un lecteur IDE, si bien que cloud-init cherchait des sources réseau et que la VM arrivait sans aucun compte. Vérifié de bout en bout : NixOS rend `/bin/sh`, Debian 13 `/bin/bash`, sudo aux deux
- L'image tierce est vérifiée contre la somme que le dépôt épingle pour elle sur le chemin Proxmox aussi, où un `wget` nu suffisait. Un seul accesseur porte cette somme pour les deux chemins, et le contrôle vaut même pour une image déjà en cache — le cas visé est un fichier substitué ou tronqué entre deux déploiements, qu'un test de présence ne voit pas
- Une entrée du cache de téléchargement peut être retirée, par son URL. Une somme qui ne correspond pas n'invalidait rien : le magasin continuait de servir les mêmes octets, et retélécharger ne changeait rien puisque c'est lui qui répond. Aucune des deux purges ne l'atteint — `--purge` efface tout, et `--purge-older-than` saute ce qui est récent alors que chaque service remet cette date, si bien qu'un objet empoisonné qui sert ne vieillit jamais. `--oublie` est le symétrique de `--detient` : mêmes lignes en entrée, mêmes fonctions de clé, mêmes refus, et un objet présent qui résiste est dit refusé plutôt qu'oublié. Les deux échecs de somme le nomment désormais, avec l'URL exacte
- Le journal d'installation porte ce que l'hôte a décidé avant de lancer : l'autorité du cache de téléchargement posée ou refusée, l'exception, le miroir. Ces lignes se disaient sur une console qui défile, pendant que le fichier qu'on rouvre après un échec ne portait que le symptôme — sur un invité sans magasin de confiance, un certificat refusé, des centaines de dérivations à construire et six cents lignes d'erreurs, sans un mot sur la cause
- Une entrée du cache de téléchargement s'oublie depuis le menu, sous « Âge et nettoyage ». Le binaire savait déjà le faire ; le menu n'offrait que les deux purges en gros, dont aucune ne vise un objet — « effacer ce qui n'a plus servi » n'atteint jamais celui que le service rajeunit chaque fois qu'il le rend, et « tout effacer » coûte le cache entier pour un fichier. `--detient` passe d'abord et fait l'aperçu : même ligne, même clé, sans rien modifier
- `erplibre_go_qemu_cache --recle` range à nouveau les objets d'un cache sous la clé courante, sans rien retélécharger, et fond les copies qu'un miroir portait sous plusieurs chemins. Les objets écrits sous l'ancienne règle de clé restent sur le disque mais deviennent INTROUVABLES, si bien que le service les redemande à l'amont et que la place qu'ils tiennent ne sert plus personne : sur un magasin de 12 764 objets, 5 419 étaient dans ce cas — 9,11 Gio — et la fusion des doublons a rendu environ 3,37 Gio. Le service doit être arrêté, le corps étant renommé avant son méta, et `--dry-run` ne fait que compter ce qui bougerait. Un statut seul n'est pas touché, sa clé portant l'hôte et non le chemin
- Le hook `pre-commit` lance `check_python_version.py` sur les fichiers indexés : il signale le source qui ne parse pas sous le Python de `conf/python-erplibre-version`, sans bloquer le commit, et dit quand aucun interpréteur de cette version n'était là pour vérifier. Ni black ni flake8 ne voient ce défaut — la cible de black borne ce qu'il écrit, jamais ce qu'il accepte
- `Déploiement › Local › [4]` ouvre un proxy SOCKS par SSH — `ssh -D`, port 1080 par défaut — pour que le navigateur atteigne, DEPUIS la machine distante, une interface qui n'écoute que sur sa boucle locale ou un hôte de son réseau. L'adresse vient de `~/.ssh/config` ou de la saisie ; un alias part tel quel à ssh, si bien que son `ProxyJump` s'applique encore et qu'une VM imbriquée reste joignable. Le réglage de Firefox s'affiche avant l'ouverture du tunnel, la commande ne rendant la main qu'au Ctrl+C
- `make format_test` formate `test/` et `long_test/`, qu'aucune cible ne couvrait : 75 fichiers sur 210 ne suivaient aucune norme, et seul un fichier signalé par un diff était touché
- `script/reverse_proxy/main.py` — un mandataire inverse de développement pour Odoo 18, sans nginx : une seule adresse envoie les pages au port web et `/websocket` au port du bus, les en-têtes `X-Forwarded-*` de `proxy_mode` n'étant posés que par le mandataire (`--trust-forwarded` prolonge plutôt une chaîne, derrière un autre mandataire). Seule la tête de la requête est lue : une WebSocket montée reste ouverte et une réponse gzip ou en morceaux passe octet pour octet. Il sert en HTTPS avec `--tls-cert`/`--tls-key`, écrit une ligne par requête (route, statut, durée ; `--quiet` la coupe), dit au démarrage quel port d'Odoo ne répond pas, et nomme ce port dans un 502. La tête d'une requête attend 30 s (408) et la connexion à Odoo 10 s (504), jamais une WebSocket ouverte. Écoute par défaut sur `127.0.0.1:8080`, `--listen 0.0.0.0` l'ouvre au réseau ; une requête par connexion, la production garde nginx
- `script/reverse_proxy/local_cert.py` émet une autorité locale, importée une fois dans le navigateur, et un certificat serveur qu'elle signe pour localhost, le nom d'hôte et ses adresses, sous `~/.erplibre/reverse_proxy_tls/` avec des clés en 0600 ; l'autorité est gardée quand le certificat est réémis
- `TODO › Execute › Network › Mandataire inverse Odoo` le lance avec les ports web et bus lus dans `config.conf`, demande cette machine seule ou tout le réseau et HTTP ou HTTPS, émet le certificat local au premier usage en HTTPS, et prévient quand `proxy_mode` est éteint ou que `workers` vaut 0 — sans worker, aucun port de bus n'écoute et `/websocket` échoue. `Network › Certificats TLS locaux` le réémet avec d'autres noms
- `TODO › Exécution › Docker / Podman` dit quel moteur répond, avec ou sans sudo, et nomme pourquoi l'un refuse — jusqu'à un compte ajouté au groupe `docker` après l'ouverture de sa session, ou un noyau mis à jour sans redémarrage. Un démon sans privilège est trouvé même quand `DOCKER_HOST` ne nomme pas sa socket. Le menu installe Docker — par le groupe `docker`, annoncé comme équivalent à root, ou sans privilège — ou Podman avec `script/install/install_container.sh`, pilote l'unité systemd du moteur et affiche son journal sur échec, et lance les six scripts de `script/docker/`, qui n'avaient que des cibles make
- Bâtir l'image d'une version d'Odoo, ou de toutes d'un seul balayage qui continue après une version en échec et finit sur ce qui est bâti et ce qui a échoué. Le balayage demande d'abord : une image de production pèse une dizaine de gigaoctets
- Nettoyer tout ce qui ne sert pas, un projet compose avec ses conteneurs, réseaux et volumes, ou des images choisies par leur rang. Une sélection fautive n'efface rien, et une image qu'un conteneur tient encore se décide avant tout effacement : la garder, effacer ses conteneurs puis l'image, ou forcer — offert seulement quand aucun conteneur en marche ne la tient, puisque forcer libère le nom et non la place
- `make test_unit_changed` (`--changed[=REF]`) ne lance que les fichiers de tests qu'un changement peut atteindre, depuis `HEAD` par défaut, fichiers non suivis compris : les dépendances se lisent dans le code — imports, et fichiers qu'un test nomme, comme le script shell qu'il lance. Un module que `TODO` charge atteint encore plus de la moitié de la suite, qui l'importe bel et bien
- `make test_unit_failed` (`--failed`) ne relance que les fichiers de tests en échec ou en délai au passage précédent ; un fichier sort de la liste en passant
- Le lanceur de tests unitaires offre `--slowest=N`, les N tests les plus lents ; `--junit=FICHIER`, un cas JUnit par test ; `--repeat=N`, qui nomme les fichiers dont l'issue varie d'un passage à l'autre ; et `--watch`, qui relance les tests qu'un fichier enregistré atteint. SIGTERM arrête les tests en cours comme Ctrl+C

- `TODO › Execute › Courriel › Ouvrir le client courriel (TUI)` — un client en trois volets dans le terminal, sur plusieurs comptes : lire, écrire, répondre, transférer, ranger, jeter, suivre, chercher, parcourir un dossier par pages et agir sur plusieurs messages à la fois. Il répond hors ligne depuis un cache local, et le corps d'un message arrive par un fil de travail qui ne le peint que si le curseur n'a pas bougé : l'écran n'attend jamais le réseau
- Un cache SQLite par compte, qu'un compte peut sceller : sujet, adresses, extrait et messages en attente sont chiffrés au repos, tandis que dates et drapeaux restent en clair — trier et compter ne doivent pas déchiffrer une ligne chacun. Les Message-ID sont gardés en empreintes salées, jamais lisibles, puisque ce sont eux qui relient une conversation. Le mode `ephemeral` tient le cache en mémoire le temps du processus, et celui qu'un processus tué laisse derrière lui est balayé au démarrage suivant
- Une passe de synchronisation est incrémentale — seuls les UID au-dessus du dernier connu, jamais les corps — et relit les drapeaux à chaque fois : un message lu ailleurs apparaît lu ici. Les comptes se synchronisent de front, comme les dossiers d'un même compte. Une lecture qui dépasse `mail_timeout_sec` (30 s) condamne la socket, donc chaque échange rouvre le lien une fois au lieu de le traîner ; un `UIDVALIDITY` changé purge le dossier plutôt que de fusionner sur des lignes qui désignent désormais autre chose
- Sur un serveur qui range par étiquettes, la passe écarte les vues qui ne redisent qu'un autre dossier — celles marquées `\Flagged` ou `\Important`, dont les messages sont tous aussi dans `\All` — pour qu'une boîte de 30 000 messages ne soit pas mise en cache trois fois. `\All` reste toujours synchronisé, archiver un message ne le laissant que là, et l'écart exige l'annonce `X-GM-EXT-1` : ailleurs `\All` désigne une archive ordinaire, aux messages distincts
- OAuth pour les fournisseurs qui ont fermé le mot de passe : un tel compte s'ajoute avec un jeton de rafraîchissement, et le client nomme ceux qui n'acceptent que cela au lieu de laisser la connexion échouer sur un message qui accuse le mot de passe. Aucun identifiant client n'est livré — il serait public dès le premier clone, et chaque fournisseur offre un chemin où la personne obtient le sien
- Des statistiques sur le seul cache, sans rien demander au serveur : volume par jour, semaine ou mois, correspondants les plus présents, part encore non lue, poids sur le disque. Presque tout se compte en SQL sur les colonnes restées en clair, donc un compte scellé n'est pas un compte aveugle ; les correspondants sont l'exception, descellés ligne par ligne en mémoire et annonçant leur progression
- Chercher dans le cache du dossier ouvert, du compte ou de tous les comptes, et poser la même question au serveur quand le cache ne sait pas y répondre. Un cache scellé ne porte pas d'index plein texte — c'est le scellement qui l'interdit — et la recherche compare alors les champs qu'elle peut encore lire
- Les installeurs posent gettext (gettext-tools sur SUSE) sur chaque système supporté, sans jamais bloquer : `msgfmt --check` attrape une traduction qui a perdu un `%s` avant qu'elle n'apparaisse sur une page, et `msgmerge` reporte les traductions sur un `.pot` régénéré
- `coverage` est dans les venvs d'Odoo 16, 17 et 18 : `ODOO_MODE_COVERAGE=true` fait tourner Odoo sous coverage au lieu d'échouer sur « command not found »
- `doc/S390x/` guide une installation sur IBM Z : l'ordre des étapes, les particularités de chaque système supporté, et ce qui manque à s390x ou s'y ajoute par rapport à amd64 — PyPI n'a presque aucun wheel s390x, pip compile donc, ce qui amène des paquets en plus, du swap, Rust et la compilation de qpdf et PROJ, et écarte wkhtmltopdf, PyMuPDF et factur-x 4
- Le suivi d'installation ajoute des VM aux installations en cours : la touche `e` ouvre le formulaire de déploiement habituel dans le même terminal, puis crée les VM pendant que le tableau continue de suivre, les ajoute à la session ouverte et ajoute leurs lignes ; le titre compte en rouge celles encore en création. Le mode hors ligne et les noms déjà suivis sont refusés
- Une fenêtre d'aide sur `h`, ou F1 et `?`, liste tous les raccourcis du suivi d'installation, que son pied de page tronque dans un terminal étroit
- Les versions d'une publication se gèlent dans les manifestes eux-mêmes : `make repo_freeze` écrit le commit de chaque projet cloné de la version d'Odoo active dans son fichier, `manifest/git_manifest_odoo<V>.xml`, `_dev` ou `git_manifest_extra_odoo<V>.xml`, dans `freeze-revision`, à côté de la branche que `revision` garde ; les fragments communs suivent leur branche. Un seul fichier porte les deux lectures, et le choix est un argument conservé nulle part : `make repo_configure_all FREEZE=1` installe ou reconfigure sur les commits, `make repo_configure_all` suit les branches, `make repo_unfreeze` retire l'attribut. L'installation de TODO demande le développement, sur les branches, ou la production, sur les commits gelés, avec repli sur le développement quand la version choisie n'a aucun gel. Un projet non cloné, qu'un autre fichier fusionné définit aussi, ou dont aucune branche distante ne contient le commit est écarté et listé, puisqu'une installation neuve ne pourrait pas aller chercher ce commit. `.repo/local_manifests/erplibre_manifest.xml`, réécrit à chaque reconfiguration, ne porte jamais `freeze-revision`
- Deux gels se comparent par `make repo_freeze_diff` ou TODO › Exécution › Répertoire git › Repo › 15 : par défaut le gel committé contre le commit où se trouve chaque clone, sinon deux états au choix parmi une révision d'ERPLibre, `manifest/` sur le disque et les clones. Un tableau compact donne pour chaque projet changé les commits gagnés et perdus, les fichiers et les lignes ; le diffstat suit, entier quand il est court et borné au-delà de 60 fichiers, et les lignes se regroupent par type de fichier, module Odoo ou dossier. L'historique s'ouvre dans tig, et un commit absent du clone est listé, puis recherché en parallèle sur demande. Chaque commit est placé sur la branche que nomme le manifeste, avec les refs du clone qui le contiennent et les branches et tags d'ERPLibre qui le gèlent ; une matrice montre côte à côte les commits gelés de plusieurs branches d'ERPLibre
- Le gel peut aussi retenir le commit amont sur lequel repose un fork : `make repo_freeze UPSTREAM=1`, `--upstream`, ou une question de TODO à Non par défaut, écrit la base de fusion du commit gelé et de la branche amont dans `fork-upstream-freeze-revision`, à côté des attributs du fork. C'est la seule partie du gel qui passe par le réseau, et seul un amont DÉCLARÉ est interrogé, une URL devinée à partir du nom d'un remote pouvant viser un autre dépôt. Un clone superficiel s'approfondit, par doublements jusqu'à 1600 commits, jusqu'à ce qu'apparaisse une base derrière laquelle aucune frontière du clone ne peut en cacher une meilleure. Un fork sans base — amont non déclaré ou injoignable, pas de branche amont, aucune ou plusieurs bases de fusion — est listé avec son motif, et son commit gelé quand même. La base ne vaut que pour le commit à côté d'elle : un gel qui change ce commit sans calculer de base la retire, et `make repo_unfreeze` aussi. git-repo ne la voit jamais
- La passe à sec de la mise à niveau compte les commits amont depuis la base gelée, et signale un amont réécrit depuis ; la comparaison des gels montre `upstream <ancienne> -> <nouvelle> +N -M` pour un fork dont la base a changé, y compris sous un commit gelé qui n'a pas changé, et une base changée seule compte comme un gel non committé
- La mise à niveau s'applique sur une branche datée `<branche>_maj_<AAAAMMJJ>` par un rebase ordinaire, où git écarte nos commits que l'amont a déjà repris. Seulement quand l'amont a été réécrit depuis le gel, le commit gelé étant dans l'historique de HEAD, seuls les commits posés depuis la base gelée se rejouent, par `rebase --onto`, de sorte que l'ancien amont ne se rejoue pas avec les commits du fork. Un fork sans commit propre, en retard sur l'amont, avance en fast-forward. Un arbre de travail modifié, ou une branche du fork dont HEAD ne contient pas la pointe distante, est refusé avant toute écriture. Un rebase ou un fast-forward que git refuse en cours de route, son checkout interrompu sur un arbre à moitié écrit, remet le dépôt sur sa branche ou son commit de départ, sans les fichiers de l'amont laissés hors suivi ni la branche datée
- TODO › Exécution › Répertoire git › Repo › Publier les forks mis à niveau pousse ces branches datées sur le fork, chacune montrée et confirmée, toujours avec `--force-with-lease` sur la pointe distante relevée à la passe : un distant qui a bougé depuis refuse la publication. Un rebase terminé hors du menu se relit en entrant dans la file, le rapport ou la publication. Une ancienne pointe, ou un commit gelé, qu'aucun tag ni aucune autre branche du remote du fork ne retient, lus par `git ls-remote` au moment de publier, reçoit d'abord un tag ou une branche, au nom proposé et modifiable, poussé AVANT le push forcé. Le menu propose ensuite de geler de nouveau, le manifeste portant encore les anciens commits
- TODO › Exécution › Répertoire git › Repo › État des forks et de leurs amonts liste ensuite les forks qui portent à la fois un commit gelé et une base amont gelée, avec `<base>..<gel>` et le compte de nos commits entre les deux, lu dans le clone sans réseau ; `N` ouvre cette plage dans tig, ou `git log --oneline --graph` sans tig, et `a` les ouvre l'une après l'autre. Un fork non cloné, ou dont le clone n'a pas l'un des deux commits, affiche son motif, et rien n'est récupéré
- L'amont d'un fork déclaré vit dans son clone sous un remote qui porte le nom de `fork-upstream-remote`, à l'URL que donnent les manifestes, si bien que la mise à niveau lit `OCA/18.0` plutôt que `FETCH_HEAD` : la passe à sec pose ce remote quand il manque, avec `--no-tags` et une refspec limitée à la branche déclarée, récupère dans sa branche de suivi, et le rebase, le fast-forward et leur reflog la nomment. TODO › Exécution › Répertoire git › Repo › Ajouter les remotes amont, l'entrée 4, ou `repo_upgrade.py --add-remotes`, le pose et le récupère sur chaque fork sans diagnostic. L'écriture https et l'écriture ssh d'un même dépôt comptent pour la même URL. Un remote de ce nom qui vise un autre dépôt n'est jamais touché : le rapport donne la commande `git remote set-url` et la passe à sec rend le fork non comparable. Un clone superficiel reçoit le remote sans fetch, marqué `skipFetchAll` pour que `git fetch --all` le laisse de côté, le rapport donnant la commande manuelle à la profondeur du manifeste, et les forks sans amont déclaré sont listés comme sautés, avec leur motif. Le gel ne compte pas les branches de suivi de ce remote comme la preuve que le fork porte un commit
- `script/git/repo_state.py` écrit l'état du code en JSON stable (`schema` 1), en lecture seule et sûr pour le compte d'un service Odoo : `snapshot` donne les versions d'ERPLibre et d'Odoo, le mode, et pour chaque dépôt son HEAD, son écart à ce que demande le manifeste (`conforme`, `en_avance`, `decale`, `absent`, `hors_manifeste`, `sale` avec `--dirty`, fichiers non suivis et non ignorés compris), son écart au `freeze-revision` qu'applique la fusion, fragments communs de `conf/` compris (`freeze` : `conforme`, `en_avance`, `en_retard`, `decale`, `introuvable`, `indetermine` pour un clone tronqué, `erreur`), son amont et ses modules avec la version de leur `__manifest__.py`, sous une empreinte qui ne change qu'avec l'état ; `between` liste les commits entre deux révisions, bornés, et avec `--paths` les modules dont un fichier diffère ; `cross-version` compare un dépôt au même chemin sous les autres arbres `odoo<V>/` : versions des modules, nos commits à porter appariés par `git patch-id` et par sujet depuis la base amont la plus récente, historique et diffstat des modules, bornés sur un dépôt aussi grand que le cœur d'Odoo
- Quand le `.git` d'un dépôt ne peut pas être suivi — un lien cassé vers `.repo/projects/`, ou une cible que le compte ne lit pas, comme des clones faits par root et lus par le compte d'Odoo dans un conteneur —, `script/git/repo_state.py` nomme cette cause au lieu de « not the root of a git repository », git ayant répondu en silence pour le checkout ERPLibre parent. `snapshot` et `cross-version` ajoutent alors une clé `permissions` : le compte, le propriétaire, le nombre de dépôts touchés et un `chmod -R go+rX` sur `.repo` ou la racine du checkout à lancer en root, avec le nom du conteneur sous Docker. L'empreinte ignore cette clé, un conseil sur l'environnement et non un état du code
- L'entrée `upstream` de chaque fork d'un `repo_state.py snapshot` porte son écart avec l'amont : `base`, le commit d'où partent nos commits — la base commune avec la branche de suivi amont, sinon la base amont gelée — et `base_source` ; `ahead`, nos commits au-dessus ; `tracking`, la branche de suivi amont du clone, et `behind`, les commits amont que HEAD n'a pas. L'instantané reste en lecture seule et sans réseau : `behind` compte ce qu'a rapporté le dernier fetch de l'amont. Une valeur que le clone ne permet pas de calculer reste nulle : sans branche de suivi, pas de `behind` ; sans base, `base_reason` dit pourquoi
- `script/git/repo_apply.py --apply --confirm <version> --expect <chemin>...` applique une passe de mise à niveau sans le menu, pour un appelant qui a déjà montré l'essai à sec : il refait le diagnostic et n'écrit rien quand les forks sans conflit prédit diffèrent de `--expect`, ou quand un fork épinglé par `--expect <chemin>=<sha amont>:<sha HEAD>` a bougé depuis l'essai à sec, laisse au menu les conflits prédits, abandonne le rebase d'un fork qui bute malgré tout et le remet sur son commit de départ, inscrit la passe sous `tasks/git_repo_upgrade/` et ne pousse jamais
- `make install_browser_test` installe le navigateur que cherchent les tests navigateur d'Odoo (tours, hoot), selon la distribution : `chromium` du système sur Debian, Linux Mint, Fedora, la famille RHEL, openSUSE et Arch, le `.deb` de Google Chrome sur Ubuntu, dont le `chromium-browser` est un snap qui cache à Odoo le port de débogage, Google Chrome sur macOS, et la déclaration à écrire sur NixOS. Un navigateur déjà dans le `PATH` n'est pas réinstallé, sauf un Chromium snap, `--dry-run` affiche les commandes, et le script dit aussi si le venv d'Odoo a `websocket-client`. Il reste hors de `make install_os`, que la production lance aussi. Sans navigateur, ces tests sautent et la passe reste verte
- L'amont de chaque fork est déclaré dans les manifestes — `fork-upstream-remote`, `fork-upstream-name` quand le nom du dépôt diffère, `fork-upstream` pour la branche — au lieu d'être deviné d'après le nom du remote, ce qui menait à un dépôt ou à une branche inexistants. TODO › Exécution › Répertoire git › Repo › Mise à niveau — à sec prédit chaque rebase en mémoire et n'écrit rien : à rebaser, en conflit, ou absorbé quand l'amont a repris un module que le fork ajoutait. Un conflit pendant l'application laisse ce rebase en cours dans la file des conflits pendant que les autres forks avancent, et un écran en lecture seule montre pour chaque fork ses commits, ses conflits et ce qu'apporte l'amont
- TODO › Exécution › Répertoire git › Repo › Tirer les dépôts, ou `script/git/repo_pull.py`, met à jour un checkout déployé depuis ses propres remotes, par branche ou par manifeste, en rebase, en avance rapide ou en fusion : un essai à sec d'abord, puis une passe épinglée sur lui. Chaque dépôt reçoit d'abord une branche de sauvegarde, un arbre modifié est mis de côté puis réappliqué, et un conflit remet ce dépôt en place pendant que la passe continue ; approfondir un clone superficiel, cloner de nouveaux dépôts et `poetry install` se demandent chacun d'abord
- La passe à sec et l'application de la mise à niveau proposent d'approfondir un fork dont le clone est superficiel, comme un cœur Odoo cloné avec `clone-depth`, qui n'a pas de base de fusion et reste sinon hors de la mise à niveau. À Non par défaut, `git fetch --unshallow` rapatrie toute la branche que suit le fork, puis sa branche amont, un clone après l'autre, et le diagnostic se refait ; ni branche locale ni arbre de travail ne bougent
- Le suivi d'installation relance les installations en échec : `r` la VM sélectionnée, `R` toutes celles en échec, après confirmation. La même commande repart, conservée VM par VM dans la session, et refuse de démarrer tant qu'un `make` tourne encore dans la VM, comme après une coupure SSH (code 255). L'ancien journal est gardé en `<journal>.N`. Une VM effacée, un nom repris par un autre domaine, une session hors ligne ou une coupure tenue par un autre déploiement sont refusés, comme les sessions lancées avant cette version
- Le suivi d'installation recrée une VM avec `n` : après confirmation, il efface la VM, la recrée avec les mêmes paramètres et reprend son suivi sur la même ligne. Chaque déploiement garde désormais les paramètres de création de chaque VM dans `<vm>.spec.json` (mode 0600, il porte l'identité git). Pour une VM locale, l'effacement échoue fermé : un domaine dont l'UUID n'est pas celui de la session, un virsh illisible ou un sudo refusé n'effacent rien. L'ancien lanceur n'est arrêté qu'une fois l'effacement réussi, et deux suivis ne peuvent pas recréer la même VM à la fois. Sessions lancées après cette version
- `n` dans le suivi d'installation recrée aussi une VM Proxmox : elle est détruite sur son hôte sous la même garde de VMID et de nom, après avoir vérifié que son stockage, son pont et son nœud de rendu existent encore, puis recréée avec le même VMID — donc la même adresse sur un pont interne — et rejoint sa ligne. Chaque déploiement Proxmox garde désormais les paramètres de création de ses VM comme la voie QEMU ; les sessions lancées avant cette version restent refusées
- `F5` dans le suivi d'installation relit tout de suite l'état libvirt, les adresses, les colonnes du tableau et la sonde Odoo de chaque VM, sans attendre leurs périodes (10 s pour l'état, 30 s pour resonder une VM déjà verte). Des appuis répétés ne hâtent jamais la conclusion qu'une VM a été effacée
- Le suivi d'installation restaure une base depuis les actions VM (`a`) : la base nommée à l'écran (« test » par défaut) est supprimée puis rechargée depuis l'image choisie — base, démo, site web, CRM ou commerce — de la version installée dans la VM, lue dans son `.odoo-version` ; une image absente pour cette version arrête tout avant d'y toucher et nomme celles qui existent, crons neutralisés et sans copie `_cache_` sauf si on décoche. Le service erplibre est arrêté autour de l'opération et relancé seulement s'il tournait, et le dossier ERPLibre de la VM est lu dans ce service, ce qui atteint aussi une installation de production sous `/opt`. Rien ne part sans une confirmation qui nomme la base perdue
- Le formulaire de déploiement QEMU garde l'historique de ses modifications : `ctrl+z` défait un pas et `ctrl+y` le refait, de partout dans le formulaire ; `h`, ou F2 depuis un champ texte, liste chaque état avec son heure et ce qui a changé, et Entrée revient à l'un d'eux. Une sélection de masse comme F6 (toutes les versions), voisine de F5, se défait d'un appui, avec les réglages par VM, les verrous et les noms qu'elle avait trouvés. Revenir en arrière puis modifier ne perd rien : l'état quitté est d'abord rejoué. Les touches pressées pendant une restauration l'attendent, et F5 ne déploie donc jamais le plan d'avant une annulation
- Le formulaire de déploiement Proxmox a le même historique, sur les mêmes touches. Le choix « créer un pont » n'est jamais gardé : annuler revient au pont choisi avant, et rien n'est recréé sur l'hôte. Une case 3D offerte en cours de route, une fois le GPU posé sur l'hôte, reste telle quelle à travers une annulation
- Chaque commande git du menu git de TODO s'affiche avant de partir, lectures comprises, en `$ git -C <chemin> …` avec le chemin relatif à la racine ERPLibre et les URL sans utilisateur ni jeton : tirer, synchroniser, mettre à niveau, appliquer, publier, approfondir, geler et comparer les gels. Les lignes vont sur la sortie d'erreur, si bien que le JSON de `script/git/repo_state.py` reste intact ; elles s'affichent quand la sortie d'erreur est un terminal, et `ERPLIBRE_GIT_ECHO=1` ou `0` le force
- Les fichiers compose de Docker installent à chaque démarrage, avant Odoo, les paquets Python que l'image n'a pas : `PIP_EXTRA_REQUIREMENTS_ODOO` les liste pour le venv d'Odoo, celui qu'importent les addons, et `PIP_EXTRA_REQUIREMENTS_ERPLIBRE` pour `.venv.erplibre`, celui de `script/`, une exigence par mot avec sa version au besoin. Une exigence satisfaite ne télécharge rien, et une exigence que pip refuse arrête le conteneur avant Odoo, en nommant la variable. Le conteneur démarre en root, les venvs appartenant à root, puis `docker/entrypoint_pip_extra.sh` lance Odoo sous `odoo` par setpriv ; root ne garde que SETUID et SETGID et `no-new-privileges` empêche Odoo d'en regagner. `docker exec` entre donc en root : `docker compose exec -u odoo ERPLibre bash` garde les fichiers qu'il écrit modifiables par Odoo
- `make odoo_version_remove V=16.0` retire une version d'Odoo : son arbre `odoo<V>/`, son venv, ses projets git-repo sous `.repo/projects/odoo<V>/`, et ses entrées de `.repo/installed_odoo_version.txt` et de `.erplibre-state.json` ; le manifeste local est régénéré, sans quoi le prochain `repo sync` reclonerait l'arbre retiré. `V` prend plusieurs versions pour qu'un stockage partagé ne soit compacté qu'une fois, `DRY=1` affiche le plan, `make odoo_version_remove_odoo_<N>` nomme une version et `make odoo_version_remove_all` les retire toutes, l'active comprise, avant un nouveau clonage. git-repo partage un stockage d'objets par amont entre versions : les stockages qu'aucun projet restant n'utilise sont effacés, et chaque stockage partagé est compacté en place sur l'union de ce qu'atteint chaque projet restant, avec sa propre frontière superficielle, après le retrait des branches des séries non installées dans les projets restants ; sans Odoo 12 à 16, le stockage du cœur d'Odoo est passé de 25 à 5 Gio. Le travail non sauvegardé — arbre modifié, commits absents de tout remote, stash, fichiers hors de tout dépôt — est listé et doit être confirmé en tapant un mot ; la version active est refusée, sauf par `odoo_version_remove_all`, et le Python de pyenv n'est que signalé. TODO › Execute › Développement › [6] Uninstall offre la même chose, plusieurs versions d'un coup par des numéros séparés par des espaces ; les entrées suivantes décalent d'un rang
- `make repo_sync` ramène chaque dépôt à la révision du manifeste local, `make repo_pull` lance le tirage de TODO › Exécution › Répertoire git › Repo › Tirer (essai à sec, questions, puis la passe épinglée sur lui), et `make repo_pull_dry_run` montre ce que ferait un tirage, sans autre chose que des fetch
- **TODO › Exécution › Développement › [7] Image Odoo** liste les images de base de `image_db/` d'une version d'Odoo et les regénère toutes en parallèle ou une à la fois, là où n'existaient que des cibles make liées à la version active. Une image se bâtit avec l'Odoo actif : une autre version installée se voit proposer le passage d'abord, une version non installée est refusée, et l'absence de GNU parallel est signalée avant tout départ. Les entrées suivantes de ce menu décalent d'un rang
- `script/update/docker_fix_erplibre_info_docker_erplibre_160.sh`, lancé depuis l'hôte, prépare un conteneur ERPLibre 1.6.0 (Odoo 18) en marche pour les instantanés d'`erplibre_info_git`, dont l'image n'a pas `repo_state.py`. Il mémorise le commit de la racine, extrait `master`, active l'option extra quand ses dépôts sont déjà clonés pour que le manifeste régénéré les garde, ouvre en lecture au compte `odoo` les dossiers `.repo/projects/*.git` que l'image laisse à root en mode 700, sans quoi chaque dépôt d'un instantané est en erreur — les dossiers seulement, si bien qu'overlayfs ne recopie aucun fichier, et `odoo` n'y gagne aucune écriture —, installe `erplibre_info_git` et `erplibre_info_developer_menu`, redémarre et inscrit le commit mémorisé dans le premier instantané. Relancé, il ne change rien. Il s'arrête quand un module manque à l'`addons_path` du conteneur ou n'est pas installé après coup, là où Odoo saute un nom de `-i` inconnu sur un simple avertissement. Le tirage n'est pas préparé : l'image 1.6.0 laisse ses dépôts git à root, et tirer depuis Odoo demande une image construite avec `ERPLIBRE_CODE_OWNER=odoo`, `--dev=all` seul n'y suffit pas ; le dernier message lit les deux conditions dans le conteneur et nomme celle qui manque. Ses étapes root passent par `docker exec --privileged`, qui rend à cette seule commande les capacités que les fichiers compose actuels retirent au conteneur
- `script/git/repo_pull.py --mode instantane --targets FICHIER` ramène chaque clone que nomme un instantané sur son commit, sa branche ou sa HEAD détachée. L'essai à sec classe chaque clone — en recul, hors de son historique, commit introuvable —, récupère un commit absent par son SHA depuis n'importe quel remote, et liste les clones que l'instantané ne nomme pas, jamais touchés. L'application, épinglée comme un tirage, pose `<branche>_avant_retour_<horodatage>` sur HEAD, garde le stash d'un arbre modifié au lieu de le supprimer et déplace la racine en dernier ; `--apply-stash CHEMIN=SHA` réapplique ce stash sans le supprimer. Aucun écran ne l'appelle encore
- **Revenir à cet instantané**, sur la fiche d'un instantané dans `erplibre_info_git_fetch` (Odoo 18) : un essai à sec, puis une application sous la double validation et le `--dev` du tirage, ramènent chaque clone au commit de l'instantané, la racine ERPLibre comprise par défaut, avec une branche de sauvegarde pour chacun ; un module installé dans une version plus récente que l'instantané bloque l'application tant qu'une case ne l'accepte pas. Les stashs qu'un retour ou un tirage garde sont listés sous Paramètres › Technique › ERPLibre › Stashs et réappliqués après une double validation, jamais supprimés. Le manifeste d'Odoo 18 gèle `erplibre_addons` sur le commit qui apporte les modules `erplibre_info`, si bien qu'une image gelée les installe
- **Paramètres › Paramètres généraux › À propos** montre un bloc ERPLibre sous celui d'Odoo (`erplibre_info`, Odoo 18) : la version d'ERPLibre, ce qu'affiche `make version` — le Python d'Odoo et celui de l'outillage, Odoo, Poetry, la clé de version, les modules extra, le contexte mobile et les versions d'Odoo installées —, le commit avec sa branche et `git describe --tags`, le mode du code, commits gelés ou branches, et le copyright de TechnoLibre sous la GNU AGPLv3. Ouvrir la page ne fait que lire des fichiers et lancer des commandes git en lecture seule, 3 s au plus, n'écrit rien, et affiche inconnu pour une valeur illisible
- `make docker_volume_clean` efface les volumes du projet docker compose, toutes les bases, le filestore d'Odoo et sa configuration, après les avoir listés et deux confirmations : un `y`, puis le nom du projet retapé. Toute autre réponse, ou une entrée fermée, n'efface rien ; un volume qui porte encore le nom du projet sans figurer dans `docker-compose.yml` est retiré lui aussi. TODO › Exécution › Docker / Podman › Conteneur ERPLibre › Effacer les volumes lance la même commande
- Images Docker pour arm64 et s390x en plus d'amd64 : `script/docker/docker_build.sh --platform=amd64,arm64,s390x` construit chacune sous émulation QEMU quand elle est étrangère, refuse une architecture non émulée ou que l'image Python ne publie pas, et `--print-platforms` liste celles qu'elle publie. L'architecture de l'hôte garde l'étiquette sans suffixe que lance `docker-compose.yml`, les autres prennent `-<arch>`, et `--push` pousse chacune avec son suffixe puis les réunit dans un manifeste multi-architecture sous l'étiquette sans suffixe. `sudo bash script/install/install_container.sh --multiarch` installe buildx et QEMU pour les quatre familles de distributions. TODO › Exécution › Docker / Podman › Construire l'image d'une version d'Odoo demande les architectures et la sortie, et propose cette installation quand l'émulation manque. Une image s390x n'a pas wkhtmltopdf, aucun n'existant au Qt patché et Debian trixie ne l'empaquetant plus : Odoo y imprime ses rapports en HTML, et son client PostgreSQL, le 17 de Debian, ne sait pas sauvegarder un serveur PostgreSQL 18
- **TODO › 🩺 Bilan de santé**, entrée [4] du menu principal, sous Assistant, lance 17 vérifications en lecture seule en parallèle et affiche sous chacune, toujours dans le même ordre, les commandes lancées, puis un sommaire : un conflit git en cours, les fichiers non commités, les commits non poussés (contre les références distantes déjà connues, sans `git fetch`), le formatage Python tel que l'applique `script/maintenance/format_python.sh` — isort et black pour les modules Odoo, ruff pour l'outillage —, l'hygiène des commentaires, les documents `.base.md` que mmg régénérerait, les addons face au manifeste, chaque dépôt en avance sur la cible du manifeste local ou décalé nommé avec son écart en commits, et face à leur `freeze-revision` de `manifest/` — un dépôt conforme à la branche d'un manifeste local périmé est quand même signalé en avance sur son commit gelé, en retard, décalé ou sans lui —, les branches locales des dépôts d'addons dont la pointe n'est pas HEAD, signalées quand elles portent des commits absents de HEAD, les hooks git, le venv d'Odoo, les dépendances de chaque venv face à son lock — un venv d'Odoo face à son propre `requirement/poetry.<version>.lock` — ou, pour le venv de l'outillage, face à ses exigences, le disque libre, PostgreSQL, le port d'Odoo, le binaire du cache QEMU installé face à la version de son code — plus ancien, c'est une alerte dont l'entrée de Résolution le rebâtit par la même installation que Déployer › Cache QEMU —, les commandes Claude déployées et les journaux de session du TODO (nombre et poids, le fichier de la session en cours et si l'affichage y arrive encore, avec une alerte quand l'un est lisible par d'autres comptes ou porte un secret possible, désigné par fichier et ligne, jamais par sa valeur). **Une seule vérification** ouvre la liste des 17 vérifications et lance seule celle qu'on choisit. Le menu fait tourner la portée : fichiers non commités (par défaut), modifiés depuis master, ou tous ; ERPLibre seul ou avec chaque dépôt du manifeste. Les vérifications ne modifient rien. Juste au-dessus du sommaire, une section **⚠️ Attention** répète le bloc complet de chaque vérification en échec, puis de chaque avertissement — ses commandes, son verdict et son détail —, pour les lire sans remonter le rapport. Une section **Résolution**, après le sommaire, explique ce qui peut se corriger et ajoute ses entrées au menu, sous la portée ; chacune numérote ses dépôts, pour en choisir un, plusieurs, une plage ou tous (`a`), `0` pour revenir, et affiche chaque commande git au moment où elle tourne : **Remettre au gel** détache HEAD sur le commit gelé des dépôts en retard sur lui ou qui ne l'ont pas, en rapatriant le commit depuis l'URL du manifeste, si bien qu'un projet passé à un autre fork suit ; **Mettre à jour le gel avec HEAD** écrit HEAD comme `freeze-revision` dans `manifest/` pour les dépôts en avance sur leur gel, seulement une fois HEAD poussé, et nomme sinon le push à faire. Un dépôt aux fichiers modifiés n'est jamais déplacé, et celui qui a divergé de son gel est laissé à un humain, avec la commande pour comparer. **Mettre à jour les venvs** installe, dans les venvs choisis, leur lock ou leurs exigences manquantes, par le même code qu'Exécution › Python › Écarts du lock, en laissant en place un paquet hors du lock. En checkout gelé, un manifeste local qui vise encore un gel plus ancien que `manifest/` est signalé périmé, ses dépôts ne sont plus comptés en avance ou décalés, et **Régénérer le manifeste local** lance `make repo_configure_all FREEZE=1` après confirmation. **Installer les hooks git** pointe `core.hooksPath` sur `script/git/hooks` et rétablit un bit d'exécution manquant, en demandant avant de remplacer un autre chemin. **Déployer les commandes Claude** copie celles choisies, manquantes ou périmées, de `conf/` vers `~/.claude/commands`, une copie périmée gardant son identité git ; avec Claude Code installé mais sans `~/.claude/commands`, chaque commande compte comme manquante. Un venv d'Odoo dont le catalogue ne nomme plus la clé, bâti avec un Python plus ancien, est signalé obsolète plutôt que sans lock, et **Remplacer les venvs d'Odoo obsolètes** installe la version du catalogue quand son venv manque — elle devient l'active —, puis supprime le venv obsolète, chaque étape sur un oui. **Retirer les paquets que rien ne demande** désinstalle par pip les paquets choisis du venv de l'outillage qu'aucune exigence ne demande, et qu'une installation ne retire jamais
- TODO affiche, sous sa ligne d'ouverture, la version d'ERPLibre (par `git describe`, sinon le CHANGELOG) avec le Python du venv d'outillage, puis une ligne par version d'Odoo installée avec son Python, l'active d'abord, et si les hooks git sont actifs : ils ne tournent que lorsque `core.hooksPath` pointe sur `script/git/hooks`, un réglage propre à chaque clone, si bien qu'un clone sans ce réglage commitait des messages non vérifiés sans que rien le dise. Un hook manquant, pointé ailleurs ou non exécutable est signalé par un avertissement qui nomme la résolution du Bilan de santé qui les installe, **🩺 Bilan de santé › Installer les hooks git** ; un `core.hooksPath` qui nomme le même dossier par un chemin absolu, ou commençant par `~`, compte comme installé
- Le TODO tient un journal de session : chaque lancement écrit, sous `~/.local/state/erplibre/todo/` (`$XDG_STATE_HOME/erplibre/todo/` s'il est défini), commun à tous les checkouts du compte, un fichier qui reçoit ce qu'affiche le TODO — menus, verdicts, rapports, sans codes de couleur, un menu réaffiché écrit une fois, un affichage plein terminal laissé de côté —, les messages des loggers, y compris le DEBUG des scripts du dépôt alors que la console reste à INFO, le traceback d'un plantage et, pour chaque commande que lance le TODO, la commande, sa sortie et son code de retour, ou seulement la commande et son code quand elle a besoin du terminal : une commande en échec garde sa trace une fois le terminal fermé. Le TODO en affiche le chemin à l'entrée et à la sortie, et son en-tête nomme le checkout. Le fichier est en 0600 dans un dossier en 0700, ce qu'on tape aux invites n'y est pas écrit, mais une ligne que le TODO réaffiche avec une réponse l'est, les 30 journaux les plus récents restent, et `ERPLIBRE_TODO_LOG=0` le coupe ; un journal qui ne s'ouvre pas n'empêche jamais le TODO de démarrer
- `make robot_libre_requirement_tours` (`script/selenium/run_requirement_tours.py`) joue dans un navigateur les tours des requis et consigne chaque verdict dans Odoo par `record_result` : sortie 0 si tout passe, 1 sur un échec, 2 sur une erreur d'outil. Un tour démarre sur sa propre url, comme le `HttpCase.start_tour` d'Odoo, et une erreur de console le fait échouer, le crochet préchargé dans chaque page par WebDriver BiDi quand le pilote l'offre. L'Onboarding du compte est coupé pendant la passe et rétabli à la fin ; un état illisible arrête la passe, et un rétablissement raté figure sous `alertes` dans le rapport. Le compte vient de `ERPLIBRE_REQUIREMENT_RUNNER_LOGIN` et `ERPLIBRE_REQUIREMENT_RUNNER_PASSWORD`, jamais de la ligne de commande
- `script/test/record_requirement_python_tests.py` consigne dans Odoo les résultats des tests Python des requis, qu'une passe verte laissait « non exécutés » : il affiche les `--test-tags` qui couvrent leurs lignes de test, puis lit le journal de cette passe de `./test.sh` et consigne chaque ligne. Une ligne qu'aucun test du journal ne couvre reste telle quelle, un journal interrompu, arrêté, tronqué ou mêlé est refusé, et un test relancé est jugé sur sa dernière tentative
- **TODO › Exécution › Docker / Podman** gagne une section **Bases ERPLibre**. **Espace disque** montre le stockage du moteur, ce que `system df` peut récupérer et, dans chaque conteneur ERPLibre en marche, la place libre de `/tmp` et du répertoire de données d'Odoo. **Restaurer une sauvegarde .zip** choisit le fichier avec le navigateur de fichiers, vérifie la place d'après la taille décompressée lue dans l'index du zip avant de rien copier, pousse le zip dans le répertoire de données d'Odoo et y lance `odoo-bin db load` sous le compte d'Odoo, l'extraction à côté du filestore : la restauration web d'Odoo met l'upload deux fois en tampon dans `/tmp` du conteneur, puis l'y extrait, si bien qu'une sauvegarde de 2 Gio qui se décompresse en 8 Gio échouait sur « No space left on device » et laissait une base vide. Une base existante n'est remplacée qu'après confirmation, la restauration peut neutraliser la copie ou garder son UUID, le mot de passe maître d'Odoo, que l'`odoo-bin db` d'ERPLibre exige pour supprimer ou remplacer une base, est demandé sans écho et passé par l'entrée standard, le mot de passe PostgreSQL lui arrive par l'environnement, jamais par la ligne de commande, et une base vide laissée par un échec est proposée à la suppression. Une sauvegarde faite sur une version précédente d'ERPLibre, dont les modules échouent alors au chargement (« column … does not exist »), se restaure avec **mettre à jour tous les modules (-u all)** : le SQL et le filestore sans charger les modules, puis `-u all`, la neutralisation avant et un nouvel UUID pour une copie, comme le fait la restauration d'Odoo. **Supprimer une base** l'efface avec son filestore, son nom retapé et le mot de passe maître demandé. Chaque commande va au journal de session sous un libellé d'une ligne. Odoo 18 seulement, qui a `odoo-bin db` ; un Odoo plus ancien est renvoyé au gestionnaire web
- **TODO › Exécution › Analyse module** liste les modules Odoo à passer à `-u` après avoir bougé des dépôts, en ordre alphabétique, un par ligne. Les dépôts sont ceux qu'une des quatre comparaisons de gels voit changés, plus, quand `odoo<V>/addons/addons` contient des dépôts git, ceux-ci après confirmation. **Modules différents de la branche de la version** compare chaque HEAD à `<distant>/<V>`, le distant que nomme le manifeste, ou à la branche du manifeste pour un fork qui n'a pas de branche `<V>` ; **Modules changés par une comparaison de gels** compare l'ancien commit de la comparaison au nouveau, les modules qu'un pull a apportés. Un module est un dossier qui porte `__manifest__.py` d'un côté ou de l'autre, si bien qu'un module ajouté ou retiré compte. Rien ne va sur le réseau : les références sont celles du dernier fetch, et une branche ou un commit absent est listé à la place. `script/git/git_module_diff.py` fait de même en ligne de commande. L'entrée prend le [8] du menu Exécution, et les suivantes descendent d'un rang
- Le conteneur Docker lance **`INIT_CMD`**, une commande shell définie dans le compose, à chaque démarrage, une fois que PostgreSQL répond et avant Odoo, dans `/ERPLibre`, sous le compte qui fait tourner Odoo. Une commande qui échoue arrête le conteneur avant Odoo, avec son erreur dans `docker compose logs` ; le journal nomme l'étape, jamais la commande, qui peut porter un secret. L'image copie `entrypoint.sh` à sa construction : une image construite avant ignore `INIT_CMD`, et trois montages commentés du compose 18.0 permettent à l'`entrypoint.sh` du checkout, avec les `odoo_rc_db.py` et `wait-for-psql.py` qu'il appelle, de remplacer les copies de l'image sans reconstruction. Le venv des outils de l'image installe aussi `selenium`, `pykeepass` et `python-randomword-fr`, qu'un script Selenium lancé dans le conteneur importait en vain ; le navigateur n'est pas fourni
- **TODO › Exécution › [9] Python** regroupe les outils Poetry et Python ; Upgrade Poetry et pip-audit ouvrent les mêmes écrans que Code › Update et Security. **Écarts du lock** demande d'abord quel venv vérifier quand il y en a plusieurs. Pour un venv d'Odoo, il demande à Poetry (`sync --dry-run`, le venv activé) ce qu'installer son lock changerait — la version active par les liens de la racine, une autre par son propre `requirement/poetry.<version>.lock` depuis un dossier de projet temporaire, la version active intacte — et liste les paquets absents, plus anciens et plus récents, ceux hors du lock à part ; pour le venv de l'outillage, qui n'a pas de lock, il liste les exigences de `requirement/erplibre_require-ments.txt` manquantes ou hors de leurs bornes, et les paquets que rien ne demande, jamais retirés ; sur un oui (défaut non), il lance la phase poetry de l'installation et écrit un rapport des versions changées et des écarts restants sous `$XDG_CACHE_HOME/erplibre_poetry/`
- **Versions Python**, dans le même menu, amène les venvs d'Odoo à `conf/supported_version_erplibre.json` sans synchroniser les dépôts git : il crée le venv, change la version active, installe le lock, puis revient à l'Odoo de départ et inscrit la version dans `.erplibre-state.json`. Un venv laissé incomplet par une exécution interrompue, ou un venv supporté inactif, est reproposé ; sans les sources d'Odoo, il nomme `make install_odoo_<n>`. L'ancien venv est gardé
- Quand la version active est un patch de Python que le json ne liste plus — `odoo18.0_python3.12.10` quand seul 3.12.16 est supporté —, Écarts du lock et pip-audit la nomment, avec sa remplaçante supportée et la commande pour y passer, là où ils signalaient un fichier manquant ou aucun environnement
- `./dev.sh` démarre Odoo pour le développement : HTTP actif et workers de `config.conf`, contrairement à `./test.sh`, qui coupe HTTP et force `--workers 0`, avec les limites de temps et de mémoire levées (`--limit-time-real 99999`, `--limit-time-cpu 99999`, `--limit-memory-hard=0`, `--limit-memory-soft=0`), pour qu'une requête suspendue sur un point d'arrêt ne soit pas tuée
- Quand mise manque et que pyenv s'apprête à compiler CPython, l'installation demande, devant un terminal, s'il faut d'abord installer mise (défaut oui, appliqué aussi après `EL_QUESTION_DELAI` secondes, 60 ; un refus est retenu dans `.erplibre-mise-refus`, si bien que la question ne revient pas au venv suivant, jusqu'à `make install_mise`), puis s'il faut écrire son activation dans `~/.bashrc` ou `~/.zshrc`, et continue avec le Python précompilé de mise ; un refus ou une pose ratée compile avec pyenv comme avant. Rien n'est demandé sans terminal — déploiement de VM, Docker, CI. mise est retrouvé dans `~/.local/bin` même hors du `PATH`, et `make install_mise` suit les mêmes étapes
- `script/config/setup_odoo_config_conf_devops.py --channel NOM:CAPACITÉ`, répétable, déclare un canal queue_job de plus, par exemple `root.ms_graph:1` pour faire passer un job à la fois vers une API aux limites de débit strictes. Un canal déjà déclaré garde sa capacité et ses options, sous quelque forme que queue_job le lise — nom court sans `root.`, espaces autour du nom, un canal par ligne — et une valeur qui n'est pas `NOM:CAPACITÉ` est refusée avant l'écriture du fichier. Les options comme `:sequential` ou `:throttle=` s'ajoutent à la main dans `config.conf`, que le script conserve
- **TODO › Exécution › Sécurité** gagne une section *Génération de clé* : un sous-menu *Sceau pour signature PAdES* pour `sign_oca_pades`, et une *Clé SSH*. **État des sceaux générés** lit chaque sceau : sujet, validité et jours restants, empreinte SHA-256, usage de clé non-répudiation, droits du `.p12`, hors de portée de git, et liste les fichiers de clé que git voit dans les dépôts du checkout, dépôts d'addons compris et clés d'essai de l'amont à part : une clé commitée est déclarée exposée, avec un nouveau sceau à générer, une clé indexée renvoie à `git rm --cached`. **Clé interne ou externe ?** explique ce que prouve un sceau (intégrité, identité) et les deux voies : un sceau interne, officiel pour l'organisation et approuvé partout où son certificat est importé, ou une clé d'une autorité de la liste AATL d'Adobe, gardée dans du matériel certifié et jamais en `.p12`. **Générer un sceau interne** écrit `sceau.p12` et `sceau.crt`, dans `private/sceau/` par défaut, avec un nom d'organisation facultatif, affiche les deux commandes openssl qu'il lance, une option par ligne, avec ce que fait chaque option, affiche l'empreinte à distribuer et inscrit le dossier pour l'état. Il refuse un dossier où git pourrait commiter le fichier, en interrogeant le dépôt qui contient le dossier ; `private/` est versionné, donc `.gitignore` ignore désormais `private/sceau/`. La clé privée n'est jamais écrite en clair et le mot de passe passe par l'environnement, jamais par la ligne de commande. **Clé SSH** demande le type (ed25519, ou RSA 4096 pour les anciens serveurs), le fichier et le commentaire, affiche la commande ssh-keygen avec ce que fait chaque option, laisse ssh-keygen demander la phrase de passe, puis affiche la clé publique, son empreinte et le `ssh-copy-id` à lancer ; elle ne remplace jamais une clé existante et refuse un fichier que git pourrait commiter. Le menu Sécurité s'intitule désormais *Audit des dépendances et génération de clés*
- `TODO › Exécution › Système › Diagnostic` décrit le poste sans sudo : nom d'hôte et identité par `hostnamectl`, fabricant et modèle, virtualisation, processeur, mémoire, carte graphique, espace libre de chaque partition avec celle du dépôt marquée, charge, et les versions d'ERPLibre, d'Odoo et de Python avec les venvs présents. Une source absente se lit « indisponible » ; le rapport s'enregistre sous `private/diagnostic/`
- `TODO › Exécution › Système › Espace à récupérer` liste par taille les caches régénérables (pip, Poetry, npm, go-build, `__pycache__`, fichiers de couverture), les restes d'outils dans `/tmp` inactifs depuis 2 jours, les filestores dont la base n'existe plus, les sessions Odoo périmées et les venvs d'autres versions d'Odoo, à cocher dans un formulaire où seuls les caches le sont d'avance. Seuls les chemins de l'utilisateur sous des répertoires permis s'effacent, jamais par un lien, jamais un chemin qui porte un point de montage sur lui ou dessous, jamais un chemin qu'un processus emploie, ni dans `private/` ou `tasks/` ; montages, processus et liste des bases sont relus juste avant, et un filestore dont la base est apparue entre-temps reste. Un filestore n'est orphelin que si aucun PostgreSQL des checkouts ERPLibre qui partagent le data_dir ne connaît sa base ; aucun n'est proposé quand l'un d'eux est injoignable ou que `PGHOST`/`PGPORT` est exporté
- `Espace à récupérer` propose aussi les caches de yay, selenium, uv, mise et semblables, cochés ; décochés, les modèles, images de VM et navigateurs qui se retéléchargent (Hugging Face, Lima, Playwright, Maven, Gradle) ; la corbeille du bureau ; les répertoires de `~/.cache` qu'aucune liste ne connaît, au-delà de 100 Mo, marqués inconnus ; et les venvs des autres checkouts ERPLibre voisins. Ce qu'un processus tient ouvert ou nomme dans ses arguments — le disque d'une VM en marche, le venv d'un Odoo lancé — est écarté, et `private/` et `tasks/` restent protégés dans chaque checkout
- `TODO › Exécution › Système` rapporte les répertoires lourds à côté du dépôt, par checkout puis par sous-répertoire avec l'âge du dernier commit ; lance les nettoyages propres au gestionnaire de paquets et au journal (`pacman -Sc`, `apt-get clean`, `dnf clean packages`, `journalctl --vacuum-size=200M`) avec sudo après en avoir montré la taille et la commande ; et montre la taille du cache de téléchargement QEMU et du moteur de conteneurs avant d'ouvrir leurs nettoyages existants
- `TODO › Exécution › Système › Mémoire GPU par processus` montre la mémoire de chaque carte graphique et ce qu'en tient chaque processus, le plus gros d'abord, avec son compte et sa ligne de commande. Une carte NVIDIA se lit par `nvidia-smi -q -x`, qui liste les processus graphiques autant que de calcul (repli sur `--query-compute-apps`, calcul seulement), et la part qu'aucun processus listé n'explique est affichée ; les autres pilotes DRM (amdgpu, i915, xe…) se lisent dans `/proc/<pid>/fdinfo`, par région de mémoire. Les processus d'autres comptes, que seul root lit, sont comptés, et le rapport propose de les relire avec sudo, le mot de passe se tapant dans le terminal ; un pilote qui ne publie pas de mémoire par processus, virtio_gpu par exemple, est nommé avec les processus qui tiennent la carte
- `TODO › Exécution › Système › Mémoire CPU par processus` ouvre top, htop, btop ou glances, triés par mémoire quand l'outil le permet (`top -o %MEM`, `htop --sort-key PERCENT_MEM`). Celui qui manque s'installe après qu'on a vu la commande, par apt, dnf (EPEL d'abord sur AlmaLinux et Rocky), pacman ou zypper — les systèmes que déploie `todo.py qemu` ; sur NixOS, il se lance plutôt dans un `nix-shell -p`
- `TODO › Exécution › Système › Mémoire Swap` montre la RAM, chaque swap actif (fichier, partition, zram) avec sa taille, son usage et sa priorité, la taille, l'algorithme et le ratio de compression de chaque zram, comment la zram revient au démarrage (zram-generator, zram-tools ou rien), la cible de l'hibernation, et une taille recommandée de swap et de zram. Il agrandit ou réduit un fichier d'échange (swapoff, recréation, mkswap, swapon ; `btrfs filesystem mkswapfile` sur btrfs), et refuse quand la mémoire ne peut absorber le swap utilisé ou que le disque manque de place ; une partition de swap ne se redimensionne pas, il propose donc un fichier d'échange à la place, dans un sous-volume dédié sur btrfs, inscrit dans `/etc/fstab` après une copie de sauvegarde. Il active, redimensionne ou désactive la zram par zram-generator (installé s'il manque) ou zram-tools, en priorité 100 pour que la zram se remplisse avant le swap sur disque ; il vérifie d'abord que le noyau en marche peut charger le module zram, et après une mise à jour du paquet du noyau demande un redémarrage plutôt que de laisser systemd attendre `/dev/zram0` pendant 90 secondes. Il dit si l'on peut ajouter de la RAM : dans une VM KVM/QEMU, depuis l'hôte, pendant que la VM tourne jusqu'au maximum de sa définition, par `TODO › Exécution › QEMU/KVM` › **Changer la RAM d'une VM allumée (ballon)** si l'invité a le pilote `virtio_balloon`, sinon seulement quand elle est éteinte ; dans un conteneur, par la limite de mémoire que fixe l'hôte ; sur du matériel, d'après `dmidecode` (emplacements libres, modules plus gros, maximum atteint ou mémoire soudée). Il montre `vm.swappiness` et `vm.page-cluster`, le fichier de `sysctl.d` qui fixe chacun au démarrage selon la priorité de systemd et les fichiers qu'il écrase, et recommande 100 avec `vm.page-cluster` 0 quand il y a une zram, 10 pour un swap sur disque avec PostgreSQL, 60 sinon ; il applique la valeur par `sysctl -w` et la garde au démarrage en modifiant sur place, après une copie de sauvegarde, le fichier de `/etc` qui l'emporte, ou en écrivant dans `/etc/sysctl.d` un fichier classé après chacun de ceux qui la fixent, sans jamais toucher `/usr/lib` ni `/run` ; l'écran d'état et l'entrée zram préviennent quand une zram rencontre une swappiness sous 60. Chaque commande est montrée et se lance après un oui, sudo demandant son mot de passe dans le terminal ; sur NixOS, l'extrait de `configuration.nix` est affiché à la place
- `./todo.sh install --non-interactive` et `make install_non_interactive` installent ERPLibre sans personne au clavier : les réponses de **TODO › Installation** viennent d'options ou de variables — `--target`/`EL_INSTALL_TARGET`, `--env`/`EL_FREEZE` (`FREEZE` sous make), `--type`/`EL_WITH_EXTRA`, `--system`/`EL_INSTALL_SYSTEM`, `--mise`/`EL_INSTALL_MISE`, et au choix `--git-name`/`--git-email`. Aucune n'a de défaut : une réponse manquante arrête l'installation avant que rien ne soit posé, pas même le venv d'outillage d'un clone neuf, en nommant l'option et la variable. Sous `EL_NON_INTERACTIVE=1`, les scripts d'installation ne demandent rien : apt garde un fichier de configuration modifié localement et needrestart se contente de lister les services, git, pip et poetry ne demandent jamais d'identifiants, mise ne demande jamais d'approuver un fichier. sudo doit fonctionner sans mot de passe — un ticket `sudo -v` juste avant, gardé vivant jusqu'à la fin, ou NOPASSWD —, sinon l'installation s'arrête aussitôt. La cible `m` est refusée, sa dernière étape faisant choisir un appareil Android au clavier. Sans `--non-interactive`, les réponses données servent et les autres sont demandées
- **TODO › Installation** demande, juste après la question de l'étape système, si la suite de l'installation est sans interaction (Entrée) ou interactive. Sans interaction, chaque question suivante prend son défaut — aucune identité git n'est écrite, mise est posé s'il manque sauf `--mise no` ou `EL_INSTALL_MISE=0`, PyCharm n'est pas proposé — et sudo demande son mot de passe à ce moment, une seule fois, si l'étape système a été choisie et que le compte en a besoin. La cible `m` n'offre pas ce choix
- **TODO › Exécution › Analyse module** gagne une section *Statistique* : l'évolution du nombre de modules Odoo par année, du 1er janvier 2016 au 1er janvier de l'an prochain, si bien que la version sortie dans l'année compte, sur tous les dépôts des manifestes ou sur ceux d'OCA seulement, comme le calculent les cibles Makefile `stat_module_evolution_per_year`. Elle demande avant de partir, car `show_evolution_module.py` clone l'amont de chaque dépôt sous `.venv.erplibre/stat_repo` ; le script y range désormais ses clones, là où il s'arrêtait sur un `./.venv` qu'aucune installation ne crée plus. Odoo 19.0 et 20.0 entrent dans sa table des sorties et ses branches par défaut, et `--force_git_fetch` rapatrie dans chaque clone plutôt que dans le dossier qui les contient. Il lit chaque manifeste de l'historique par `ast.literal_eval`, comme Odoo, au lieu de l'exécuter, et un vieux manifeste à la séquence d'échappement invalide n'affiche plus de `SyntaxWarning`. Un dépôt dont le clone échoue — disque plein, dépôt disparu — est signalé avec l'erreur de git et laissé hors du comptage, nommé à la fin, au lieu d'arrêter toute l'extraction
- **TODO › Exécution › Répertoire git › Forker un dépôt pour une organisation** forke un projet GitHub des manifestes de la version active dans une organisation, ou son propre compte, par l'API avec `EL_GITHUB_TOKEN`. Il demande quel amont garde un projet déjà forké (celui d'origine par défaut, ou le fork actuel), s'il faut copier la branche active seulement (défaut, créée sur le commit gelé) ou toutes les branches, puis si le manifeste prend le fork et dans quelles versions (l'active par défaut). Le projet reçoit le remote de l'organisation, `<Organisation>_origin_<amont>`, et ses attributs `fork-upstream-*` ; sa branche et son commit gelé restent. Un dépôt du même nom déjà dans l'organisation est repris s'il appartient au même réseau de forks, refusé sinon
- **TODO › Exécution › Analyse module › Désactiver auto_install dans des dépôts du manifeste** liste les dépôts d'addons clonés du manifeste de la version active, cœur d'Odoo à part ; ceux qu'on coche sont traités en parallèle, et les manifestes modifiés ne sont committés sur la branche courante, puis poussés, que sur demande. `repo_remove_auto_install.py` prend plusieurs `--addons_dir` et `--jobs` ; il ne bascule plus sur une branche `12.0_dev` écrite en dur, n'indexe plus tout le dépôt par `git add .`, et laisse intacte une ligne `auto_install` commentée
- **TODO › Exécution › Analyse module › [5] Graphique de l'évolution des modules** ouvre une TUI qui trace, année par année, le nombre de modules Odoo par version et le nombre de modules uniques toutes versions confondues, avec les chiffres exacts dans un tableau dessous ; `b` montre tous les jeux de données, l'un sous l'autre. Les entrées 3 et 4 écrivent désormais leurs données à côté des clones, `.venv.erplibre/stat_repo/evolution_modules.json` et `evolution_modules_OCA.json` ; l'entrée 5 dit qu'il n'y a rien à montrer quand aucune n'a tourné. Le graphique se dessine en caractères braille, sans bibliothèque de tracé. La désactivation d'auto_install passe à l'entrée 6
- **TODO › Exécution › Répertoire git** gagne cinq commandes sur les dépôts des manifestes. *Ajouter un dépôt à un manifeste* déclare un dépôt GitHub dans la version d'Odoo choisie, avec le remote de son organisation, à `odoo<version>/addons/<organisation>_<dépôt>`, gelé sur la tête de la branche quand le manifeste est gelé, puis propose de le forker ; un dépôt déjà présent, ou déjà forké, et une branche absente de GitHub sont refusés. *Créer une branche dans un dépôt* crée une branche dans un clone, s'y place, et la pousse en la faisant suivre sur demande. *Ajouter le remote amont d'un dépôt* pose et récupère l'amont que déclare un fork, à la profondeur du clone s'il est superficiel ; il est aussi proposé juste après un fork. *Lister les pull requests d'une organisation* liste celles ouvertes de chaque dépôt du manifeste ; *Ouvrir une pull request depuis la branche courante* en ouvre une, une fois la branche poussée, vers l'amont déclaré ou le dépôt du manifeste, titre et description proposés d'après les commits. `script/git/manifest_repo.py` fait le même travail sans le menu : `add`, `fork`, `branch`, `upstream`, `pulls`, `pr`
- Le graphique de **TODO › Exécution › Analyse module › [5]** a une colonne pour cocher les courbes à tracer, chaque version d'Odoo et les modules uniques, dans tous les jeux à la fois ; l'axe des y suit les courbes restantes, `a` les remet toutes, et une courbe cachée reste barrée dans la légende
- Claude Code ouvre chaque session du dépôt sur un message, dans le terminal et dans le contexte de Claude, au démarrage, à la reprise (`--resume`, `--continue`, `/resume`) et à la fourche (`/fork`, `--fork-session`) : l'état d'ERPLibre qu'affiche le TODO à son ouverture, la branche avec ses fichiers non commités et ses commits non poussés, les cases non cochées de `tasks/todo.md` et le rappel de `.claude/session_start_message.txt`. Le hook `SessionStart` de `.claude/settings.json` lance `script/claude/session_start.py`, en lecture seule, avec le Python du système, et ne fait jamais échouer une session. Ce fichier versionné active aussi **ultracode** par défaut : chaque tâche substantielle passe par un workflow, au prix de plus de jetons. **TODO › Exécution › GPT code › Claude configs › Réglages du dépôt** montre les deux, active ou désactive chacun après avoir montré le fichier qui en résulte, et donne un aperçu du message
- Le formulaire **Déployer une ou plusieurs VM ERPLibre !**, pour QEMU/KVM comme pour Proxmox VE, gagne une section **Compte de la VM** : un utilisateur et un mot de passe pour toutes les VM du déploiement, `erplibre` / `erplibre` par défaut. Le mot de passe se génère (16 caractères, une lettre en tête), se copie ou se saisit, et un nom que les images utilisent déjà (`root`, `ubuntu`, `gdm`…) ou un mot de passe commençant par `-` est refusé. Les invites QEMU en ligne de commande posent les mêmes questions, Entrée gardant les défauts. Un bureau GNOME le reçoit comme identifiant RDP. **Garder le mot de passe dans la VM** le laisse dans `/etc/erplibre/vm-password`, à lire avec `sudo cat`. Les VM Proxmox, créées jusqu'ici sans aucun mot de passe, en reçoivent un aussi
- **TODO › Installation**, sur un checkout où une version d'Odoo est installée, demande d'abord s'il faut mettre à jour ou installer, Entrée choisissant la mise à jour ; `./todo.sh install` ne le demande jamais. **Mise à jour** réunit les versions Python, les écarts au verrou, le pull des dépôts, et une resynchronisation avec les manifestes qui garde le mode gelé ou branches du checkout. Avant elle, un dépôt cloné à la main à un chemin que déclarent les manifestes, manifeste privé compris — qui fait échouer `repo sync` sur « unsupported checkout state » — peut être déplacé vers `<chemin>.avant_repo_<date>` ; rien ne bouge avant que toutes les réponses soient prises. Ensuite, ses branches locales peuvent être recopiées dans le clone de git-repo, chacune vérifiée par son commit, un chemin que repo n'a pas recréé reçoit son clone en retour, et la suppression de l'ancien n'est offerte que si aucun fichier modifié, stash ou commit ne se perdrait
- **TODO › Exécution › Répertoire git** gagne dix commandes de plus, chacune aussi dans `script/git/manifest_repo.py`. Ses commandes sur les dépôts sont groupées en sections de cinq au plus : Dépôts, Manifeste, Forks, Branches et Pull requests. *Retirer un dépôt d'un manifeste* (`remove`) sort un projet du manifeste qui le déclare, et son remote quand plus rien ne l'emploie, après une confirmation qui le nomme, puis propose de supprimer le clone propre. *Synchroniser un seul dépôt* (`sync`) et *Geler un seul dépôt sur un commit* (`refreeze`) travaillent sur un seul clone, le second écrivant le commit et sa base amont dans le manifeste et avertissant quand aucun remote ne le porte. *Créer la même branche dans plusieurs dépôts* (`branches`) la crée dans les clones cochés, en parallèle, et peut la pousser vers le remote de chaque projet ; un clone qui refuse n'arrête pas les autres. *État de mes pull requests* (`mine`) montre les pull requests du compte du jeton sur les dépôts des manifestes, ouvertes d'abord avec la revue qui tient et l'état de la CI, puis fusionnées et fermées. *Nettoyer les branches fusionnées d'un dépôt* (`prune`) liste les branches contenues dans la branche du manifeste ou l'amont déclaré, et sur demande celles que GitHub annonce fusionnées par squash ; les branches de version, principales et courante ne sont jamais proposées, et le local comme chaque remote de fork ne sont supprimés qu'après leur propre confirmation. *Mettre les forks à jour depuis leur amont sur GitHub* (`fork-sync`) appelle merge-upstream sur les forks cochés, seulement quand le parent GitHub du fork est l'amont déclaré, sur la même branche. *Vérifier le jeton GitHub* (`token`) donne le compte, ses portées et son adhésion à une organisation ; la même vérification passe une fois par organisation avant la première action GitHub, et un problème certain demande confirmation. Sans jeton, après un problème, ou quand une action est refusée par un 401 ou un 403 — seul signe que donne un jeton à granularité fine —, un assistant présente les deux sortes de jeton, classique sur une page préremplie avec `repo`, `workflow` et `read:org`, à granularité fine avec les droits à cocher, vérifie le jeton collé et le range dans le coffre KeePass d'ERPLibre sous `kdbx_config.github.kdbx_key` ; le jeton se lit dans `EL_GITHUB_TOKEN`, puis le coffre, puis `env_var.sh`. *Lister les forks orphelins d'une organisation* (`orphans`) montre les forks qu'aucun manifeste, toutes versions, ne clone, et archive ceux qu'on coche après confirmation, sans rien supprimer
- **TODO › Exécution › Analyse module** gagne **[6] Exporter les statistiques de modules en CSV** : à côté de chaque fichier de données des entrées 3 et 4, un CSV au format long (date, dépôt, version, modules ; `ALL` pour les totaux, `unique` pour les modules uniques), qu'écrit aussi `script/statistic/evolution_csv.py`. Une passe de statistique enregistre désormais les modules de chaque dépôt par version et par année, et `d` dans le graphique de l'entrée 5 montre la dernière année par dépôt, le plus gros d'abord ; les données d'une passe antérieure se lisent telles quelles et disent que le détail manque. *Désactiver auto_install* passe en `[7]`
- **TODO › Exécution › Répertoire git › Ajouter un dépôt à un manifeste** demande, sans défaut, si le dépôt va au manifeste public, `manifest/git_manifest_odoo<version>.xml`, ou au privé, `private/manifest/git_manifest_private_odoo<version>.xml`, créé s'il manque et inscrit dans `private/default_git_manifest.csv` pour que la fusion le lise. La version d'Odoo n'est demandée que lorsque plusieurs sont installées, parmi les installées. Un seul `git ls-remote --symref`, sans clone ni jeton GitHub, lit les branches et la branche par défaut de l'hôte : la branche proposée est la version quand l'hôte l'a, sinon sa branche par défaut, là où un dépôt sur `main` était refusé faute de `18.0`. Un dépôt privé que git ne sait pas lire sans identifiants s'ajoute sans vérification ni gel ; une URL hors de GitHub est acceptée. **Ajouter un dépôt depuis un répertoire existant** déclare un clone git déjà présent sous `odoo<version>/`, pris dans la liste, tapé, ou choisi dans le navigateur de fichiers qu'ouvre Entrée, à son propre chemin, sur la branche qu'il suit, gelé sur son HEAD seulement s'il est poussé, lu dans le clone sans réseau. Comme `repo sync` refuse un clone qu'il n'a pas fait (`unsupported checkout state`), il propose de renommer le clone de côté en `.<nom>.avant_repo`, gardé, et laisse repo le recloner, en refusant un clone au travail non commité ou au HEAD non poussé. `manifest_repo.py` gagne `add --private` et `add-local`
- stream_deck : extension GNOME multi-indicateurs (registry, six boutons : controller, pencil, film, ERPLibre, network, device) ; schéma GSettings ; auto-login KeepassXC + Selenium / xdotool ; découverte SSH ; sync Git des préférences ; sauvegarde/restauration ; i18n FR/EN.
- ERPLibre Home s'installe sans Odoo, en deux niveaux, par `script/install/install_erplibre_home.sh` sur Debian, Ubuntu, Fedora, AlmaLinux, Rocky Linux, openSUSE et Arch Linux avec GNOME Shell 45 à 51. La base lie l'extension GNOME, compile ses schémas et ses traductions par `msgfmt --check` et l'active ; `--stream-deck` ajoute les paquets USB, une règle udev `uaccess` et `.venv.streamdeck`. `--uninstall` défait l'un ou l'autre niveau, `--dry-run` affiche le plan, et un système non supporté sort en 2 avec une ligne `UNSUPPORTED:`. Lancé d'un terminal sans `--with-extras` ni `--no-extras`, il liste les outils facultatifs manquants, affiche la commande du gestionnaire de paquets de chacun pour le système et demande (o/N) avant de les installer ; une exécution sans terminal ne demande jamais. `make erplibre_home_install` et `make erplibre_home_streamdeck_install` lancent les mêmes commandes
- `TODO › Exécution › ERPLibre Home` installe l'un ou l'autre niveau sur le poste local, et montre la raison `UNSUPPORTED` de l'installateur en une ligne
- `--stream-deck` écrit aussi l'unité `systemd --user` `erplibre-home-streamdeck.service`, qui lance le programme du deck choisi par `--deck-program` (le window tiler par défaut) quand un deck est branché, et à l'ouverture de session avec `--autostart`. Une installation qui omet une option garde le réglage courant. Les jeux lancés depuis TODO, la galerie ou `make streamdeck_<jeu>` l'arrêtent et la relancent à leur fin, sauf avec `--no-restart-after-game`. Un verrou, pris par le tiler et le contrôleur, et par la passation pour un jeu, qui le garde tant qu'un de ses processus tourne, fait sortir un second programme du deck, le service compris, avec le code 2, en nommant celui qui tient le deck. Le service abandonne après cinq démarrages ratés en une minute, et s'arrête proprement, le deck remis à zéro. **Démarrer le programme du deck**, dans le panneau des appareils, lance l'unité et, un instant plus tard, dit pourquoi aucun programme du deck ne tourne : le programme qui tient le deck, aucun Stream Deck à écran, la raison du démarrage sauté, ou le code de sortie d'un programme qui a planté et attend sa relance
- `TODO › Exécution › ERPLibre Home` est un sous-menu en cinq sections. Extension GNOME : son installation seule, son rechargement et ses préférences, la désinstallation de tout. Stream Deck (outil bureautique) : son installation, qui ajoute l'extension au besoin et demande le programme, le démarrage automatique et la relance après un jeu, chacun proposé avec le réglage courant, puis affiche sa commande ; la désinstallation du seul niveau Stream Deck ; le service. Réglages du deck : programme, démarrage automatique, plugins, rafraîchissement des sessions. État : un état et un diagnostic qui nomme la commande corrigeant chaque problème. Jeux, en dernier : les jeux et leur réglage on/off. Chaque désinstallation ne demande qu'une confirmation
- Deux outils de VM QEMU, `erplibre_home` et `erplibre_home_streamdeck`, lancent l'installateur après le bureau GNOME et `./script/install/install_erplibre.sh`, qui pose le `.venv.erplibre` dont il prend `repo` ; le profil d'installation « ERPLibre Home (sans Odoo) » installe la base seule, sans service Odoo
- `long_test/install_erplibre_home.py`, aussi dans le menu des tests longs, crée une VM de bureau par système supporté, y installe HEAD depuis un bundle git, et exige que GetExtensionInfo dise l'extension ACTIVE ; cinq étapes installent ensuite, désinstallent en partie puis en entier, et réinstallent sur la même VM, et le journal de chaque système nomme chaque contrôle et son issue
- **TODO › Installation › s** installe ERPLibre Home à partir du niveau déjà en place : sur un poste qui ne l'a pas, il demande l'extension GNOME (oui par défaut) puis le Stream Deck (non par défaut), avant la question du programme du deck, et refuser l'extension n'installe rien, le deck en ayant besoin ; avec l'extension seule, il ne propose que d'ajouter le Stream Deck, que l'installateur pose sur la base ; avec les deux, une réinstallation qui met l'extension et le deck à jour
- L'étape du bureau QEMU vérifie le binaire du bureau, `gnome-shell` ou `cinnamon`, une fois les paquets posés : absent, même après un groupe de paquets qui a dit avoir réussi, l'étape échoue sur une ligne qui le nomme, avant le gestionnaire d'affichage et l'accès distant. Sur la famille RHEL (AlmaLinux, Rocky Linux, CentOS Stream, RHEL), elle active EPEL et CRB avant le bureau, le groupe Cinnamon et xrdp venant d'EPEL ; un xrdp posé dans `/usr/sbin` est trouvé
- `script/test/run_unit_test.sh` envoie le verdict de chaque test unitaire au registre des requis d'une instance Odoo qui porte `erplibre_devops_requirement`, après la suite et seulement pour les références que le registre déclare ; `script/test/odoo_test_report.py --modules <modules>` fait de même pour les tests des modules Odoo, sur une base jetable qu'il supprime ensuite. Les quatre variables `ERPLIBRE_REQUIREMENT_URL`, `_DB`, `_LOGIN` et `_KEY` l'activent, les quatre ou aucune ; l'URL doit être en HTTPS sauf vers une adresse de bouclage, la clé n'est jamais affichée, et un envoi raté affiche un avertissement sans changer le code de sortie de la suite
- **TODO › Exécution › Déploiement › QEMU/KVM › Réinstaller QEMU/libvirt sur cet hôte (forcer, réparer)**, ou `deploy_qemu.py --setup-host --force-reinstall`, réinstalle tous les paquets QEMU/libvirt même présents, y compris ceux qui portent les binaires sous les métapaquets, puis revérifie le service, le groupe libvirt et le réseau `default` : une installation interrompue après la pose de `virsh` n'est plus prise pour complète. apt termine d'abord un dpkg interrompu, pacman écrase les fichiers laissés par une extraction tuée, dnf se met à jour avant de réinstaller, et un verrou ou une entrée de base pacman orphelins arrêtent tout avec la commande `rm` à lancer. Le menu juge la réussite au code de sortie
- Les périphériques USB atteignent les VM QEMU/KVM par deux voies, Stream Deck (vendeur `0fd9`) en tête : le passage `<hostdev>` pour un périphérique branché sur l'hôte libvirt, local (`qemu:///system`) ou derrière un ProxyJump (`qemu+ssh://<saut>/system`), et la redirection USB SPICE pour un périphérique branché sur le poste qui ouvre `virt-viewer`. La persistance se choisit à chaque attachement : live, config, ou les deux ; attacher deux fois ne change rien, et le XML porte `startupPolicy='optional'`, de sorte que la VM démarre périphérique débranché
- `TODO › Exécution › Déploiement › QEMU/KVM` a une section USB : lister les périphériques de l'hôte, attacher, détacher, voir ceux d'une VM, ouvrir `virt-viewer` avec la redirection USB, activer la redirection SPICE sur une VM (SPICE placé avant le VNC, emplacements `spicevmc`, filtre `0fd9` facultatif) ou la désactiver (les emplacements et le filtre partent, l'affichage SPICE reste ; les deux s'appliquent au prochain démarrage et n'arrêtent une VM en marche qu'avec accord), le rattachement auto au rebranchement, et redémarrer l'USB d'une VM : un périphérique rebranché sans rattachement auto change d'adresse, son `<hostdev>` live est donc détaché à l'ancienne et le périphérique attaché tel que branché, la définition enregistrée intacte. Chaque plan est montré avant de s'exécuter
- `script/qemu/usb_qemu.py` exécute les mêmes plans sans question : `list`, `attach`, `detach`, `reattach`, `install-autoreattach`, `remove-autoreattach`, `mapping list|add|remove`, `detach-unplugged`, avec `--dry-run` ; code de sortie 3 quand un accord est requis : `--yes` pour continuer, `--no-restart` pour laisser arrêté le service deck de l'hôte au retrait de la dernière correspondance d'un deck ou du rattachement auto
- Rattachement auto au rebranchement : une règle udev et une unité root `erplibre-usb-reattach@.service` rattachent en live un périphérique associé à sa VM en marche, depuis une copie du CLI et du catalogue des modèles sous `/usr/local/libexec/erplibre-usb/` ; installable sur ce poste ou sur un hyperviseur libvirt distant par ssh. Au débranchement, une unité `erplibre-usb-detach@.service` détache en moins d'une seconde le `<hostdev>` resté à l'adresse morte, jamais un deck identique encore branché : l'invité ne garde aucun périphérique fantôme. Le retrait n'enlève que les dossiers que l'installation a créés
- `deploy_qemu.py --usb-hostdev VID:PID|BUS.DEV` (répétable) et `--spice-usbredir` (affichage SPICE avant le VNC, VM graphiques x86_64), offerts par le formulaire et les invites de déploiement sous « Attacher les Stream Deck branchés » pour toute VM de bureau ; les decks vont à la première VM de bureau seulement, le service deck actif de l'hôte ne s'arrête qu'avec l'accord de l'utilisateur, une VM Debian qui reçoit un périphérique USB prend l'image `generic` (le noyau cloud n'a pas d'USB), et l'outil `erplibre_home_streamdeck` s'installe désormais avec `--autostart`
- Proxmox VE : `TODO › Exécution › Déploiement › Proxmox VE › Périphériques USB (Stream Deck)` attache et détache les périphériques USB du nœud par `qm set -usbN` (toujours persistant, suit un rebranchement par VID:PID), et la création de VM peut passer les decks du nœud
- Quand l'hôte libvirt ou le poste fait tourner le service deck d'ERPLibre Home, attacher ou rediriger un deck demande avant de l'arrêter, et détacher propose de le relancer
- `TODO › Exécution › Déploiement › Proxmox VE › Périphériques USB (Stream Deck)` propose « Rediriger un deck de ce poste (SPICE) » : un deck branché sur le poste qui affiche la VM, plutôt que sur le nœud, l'atteint par SPICE. La VM reçoit un affichage SPICE et un port `usbN: spice` par deck en un seul `qm set` confirmé, puis `remote-viewer` s'ouvre depuis un fichier `.vv` privé qui porte un billet `spiceproxy` obtenu par le chemin ssh du menu. Le billet expire 30 s après son émission : le service deck du poste ne s'arrête qu'une fois le billet en main, et redémarre si `remote-viewer` échoue
- TODO › ERPLibre Home › État nomme un deck tenu par une VM QEMU, « Stream Deck MK.2 (passé à la VM <nom>) », et le diagnostic ne signale plus le service deck en panne pour autant. Un deck qui n'annonce aucun nom de produit prend celui d'un catalogue de huit modèles Elgato, ou s'affiche en `VID:PID` si son PID n'y est pas
- `long_test/usb_passthrough.py`, aussi dans le menu des tests longs, vérifie le passage USB sans Stream Deck : un gadget du noyau en tient lieu, et sept étapes couvrent l'attachement et le détachement libvirt, SPICE, le débranchement et le rebranchement, un invité Debian 13 qui voit le deck, l'état de l'hôte et un nettoyage qui ne laisse rien. Il demande `sudo` sans mot de passe, `/dev/kvm` et le module `dummy_hcd`, `--sans-invite` lance les quatre premières étapes en quelques secondes, et il refuse de démarrer si un vrai deck est branché
- `mobile/compile_and_run_livereload.sh` installe l'application mobile une fois avec sa WebView sur un serveur Vite, si bien qu'un changement d'interface se recharge sans rebâtir l'APK : par USB avec `adb reverse` par défaut, ou par le réseau local avec `LIVERELOAD_HOST=auto` ou une adresse. Le build mobile de TODO demande maintenant s'il faut sauter les paquets des dépôts et de whisper (`BUNDLE_SKIP_REPOS`, `BUNDLE_SKIP_WHISPER`), bâtir chaque ABI (`ALL_ABIS`) ou utiliser livereload, et ne demande `--lan-cleartext` que sans livereload
- `TODO › Bilan de santé` alerte quand le serveur PostgreSQL local n'est pas son binaire installé : un serveur démarré avant une mise à jour de son paquet garde l'ancien exécutable et échoue sur « undefined symbol » à la première bibliothèque qu'il charge, comme plpgsql. L'alerte donne les deux versions et propose **Redémarrer PostgreSQL**, qui lance `sudo systemctl restart postgresql` après un oui. Seul un serveur joint par son socket Unix est comparé, et psql ne demande jamais de mot de passe
- TODO › Exécuter › Dépôt git › Worktrees liste les worktrees du checkout avec leur chemin, leur branche, leurs fichiers modifiés et un répertoire disparu, en crée un sur une branche, existante ou nouvelle partie de master, dans un répertoire voisin du checkout, en supprime un après un oui — une seconde question, qui nomme les fichiers perdus, pour un worktree modifié — puis propose `git branch -d`, qui garde une branche non fusionnée, oublie les entrées dont le répertoire a été effacé à la main, et retrouve le worktree qui tient une branche que git refuse d'extraire. Un worktree ne porte que les fichiers suivis, sans venv, ni addons, ni `config.conf`. `./script/git/git_worktree.py` les liste depuis le shell
- La migration de base vérifie son serveur PostgreSQL à son début et à chaque reprise, par la connexion de `config.conf`, et ne s'arrête en disant pourquoi que lorsqu'un saut échouerait à coup sûr : un serveur local plus ancien que son paquet installé, qui échoue sur « undefined symbol » à la première bibliothèque qu'il charge, comme plpgsql dans le saut vers 13. La commande qui le redémarre est donnée ; une sauvegarde d'un PostgreSQL plus récent, ou un serveur que la vérification ne sait pas interroger, ne fait qu'avertir. Une commande qui échoue sur une bibliothèque que le serveur ne charge pas dit de redémarrer PostgreSQL avant l'invite de nouvel essai
- Une base passée de PostgreSQL 17 à 18 qui échoue dans le module mail sur `discuss_channel_member_channel_id_fkey` et porte cette contrainte est réparée par l'étape de neutralisation, qui retire la contrainte NOT NULL que PostgreSQL 18 nomme `discuss_channel_channel_type_not_null`, puis se relance, trois fois au plus en tout
- `./script/test/run_unit_test.sh --coverage` (`make test_unit_coverage`) mesure le code d'ERPLibre lui-même (`script/`, `long_test/`, `docker/`) par les tests unitaires, sous-processus Python compris, et ajoute chaque passage à `~/.cache/erplibre/couverture/erplibre/historique.jsonl` ; un passage partiel ou interrompu est marqué comme tel et jamais comparé à un passage complet. `coverage` 7.10 ou plus entre dans les requis de `.venv.erplibre`
- TODO › Exécution › Développement › [11] Couverture ouvre un écran de couverture (`script/test/couverture_tui.py`) : dossiers et fichiers triés et filtrés par couverture, source d'un fichier avec ses lignes exécutées, manquantes et partielles, tendance face au dernier passage complet, et un passage mesuré ou le rapport HTML d'une touche. Les entrées suivantes de Développement descendent d'un rang
- `run_unit_test.sh -k MOTIF` ne lance que les tests dont le nom contient le motif, et `--ordre-aleatoire[=GRAINE]` mélange les classes de tests et leurs tests dans un ordre rejouable, la graine imprimée
- `make test_odoo_scenario S=<nom>` lance un seul scénario du générateur de code ; `run_odoo_scenarios.sh` prend `--tui`, `--failed`, `--junit`, `--keep_cache`, `--coverage` et `--purge`, qui supprime les bases de scénarios laissées par un passage interrompu
- `test/test_suite_hygiene.py` garde la suite lançable sous pytest sans en dépendre : il refuse une fonction d'aide de module nommée `test*`, `addModuleCleanup`, que pytest n'exécute jamais, et `logging.basicConfig` à l'import dans un fichier de test
- TODO › Exécution › Test › [5] ERPLibre studio lance les scénarios du générateur de code depuis un menu : tous, un seul choisi dans la liste de la version Odoo active, les échecs du dernier passage, avec couverture, ou la purge des bases laissées par un passage interrompu. Développement › Couverture › [3] lance la même commande
- `make open_test_coverage JEU=erplibre` (ou `JEU=odoo`) produit le rapport HTML de ce jeu de couverture, affiche son chemin et l'ouvre : sans données, la cible échoue sans rien ouvrir, et sans navigateur (ssh, CI) elle n'échoue pas. Sans `JEU`, elle ouvre toujours `htmlcov/`
- `deploy_qemu.py` démarre un domaine jetable avec les réglages d'amorçage de la VM avant tout téléchargement d'image ou écriture de disque, et s'arrête sur la cause — AppArmor, firmware absent, délai dépassé — quand libvirt ne peut pas le démarrer ; la sonde est toujours retirée avec sa NVRAM. `--no-preflight` la saute, et elle ne tourne pas sans `--boot` (s390x, `--bios`). `Nettoyer QEMU (fichiers orphelins)` propose de retirer les sondes qu'un déploiement interrompu a laissées
- TODO › qemu se sert du ballon mémoire virtio : le formulaire matériel d'une VM éteinte règle séparément la RAM et la RAM max, garde la marge quand seule la RAM change et pose un ballon quand le max dépasse la RAM ; **Changer la RAM d'une VM allumée (ballon)** déplace la RAM d'une VM qui tourne jusqu'à son max par `virsh setmem`, et refuse une cible sous la mémoire occupée par l'invité ou que l'hôte ne peut couvrir ; la **RAM max (ballon)** du formulaire de déploiement passe `--max-memory` à `deploy_qemu.py`, qui démarre la VM à sa RAM avec de quoi grandir (l'invité réserve environ 1,6 % du max)
- TODO › Exécution › Déployer › Proxmox VE se sert du ballon virtio : le formulaire de déploiement et ses invites en console gagnent **RAM min (ballon)**, passée en `--balloon` à `qm create` et vérifiée contre la RAM de chaque VM ; vide garde le défaut de Proxmox, 0 retire le périphérique ballon. Proxmox démarre une telle VM à son minimum, et son auto-ballooning la fait grandir vers la RAM, 100 Mio toutes les 10 s, tant que le nœud reste sous sa cible de ballooning (80 % par défaut) ; **Changer la RAM d'une VM allumée (ballon)** du menu d'état des VM pose une cible à chaud par le moniteur QEMU (`pvesh create …/monitor`) et la suit, et refuse une VM que gère l'auto-ballooning de Proxmox (en nommant `qm set --delete balloon`), une cible sous la mémoire occupée par l'invité, cache compris, ou que le nœud ne peut couvrir

<!-- [en] -->
## Changed
<!-- [fr] -->
## Modifié
<!-- [en] -->

- The F1 help of the QEMU and Proxmox deployment forms opens on every keyboard shortcut of the form, read from its own bindings, including those the footer hides or truncates: `h`/F2 history, `ctrl+z`, `ctrl+y`
- The VM actions screen of the install monitor, its confirmations, its notices and the messages its commands print inside the VM follow the chosen language instead of always speaking French
- The refusals of the install monitor's deletion commands — Proxmox identity guard, storage, bridge, local UUID — follow the chosen language, and a VM name carrying `"` or `$( )` no longer breaks or runs anything in the refusal. Before a Proxmox VM is deleted, for recreation or from the VM actions, the terminal shows the host, what is checked and what is destroyed, and names the session log that keeps the exact command; the deletion from the VM actions now reaches that log too
- The QEMU and Proxmox deployment forms list their catalog in alphabetical order of system, then by version compared as numbers — ubuntu 26.04 after 24.04, almalinux 10 after 9 —, then by architecture. The command-line list keeps its order, since its numbers are the ones typed back
- The Stream Deck deck program, the `erplibre_streamdeck` package with its plugins, the classic controller, the deck lock and the speech-to-text translator, lives in its own repository, [erplibre_streamdeck](https://github.com/TechnoLibre/erplibre_streamdeck), with its history, its tests and its changelog, a Google Repo project at `script/stream_deck/deck/` (group `streamdeck`), which `install_erplibre_home.sh --stream-deck` adds to the local manifest and syncs like the extension, then installs its `requirements.txt` in `.venv.streamdeck`; a later base install keeps it in the local manifest. `make streamdeck_erplibre`, `DECK_PROGRAM=tiler` and `make streamdeck_tiler` name this program; `script/stream_deck/deck_contract` holds the version of its contract ERPLibre expects
- `Assistant › [1]` no longer sends every question to a single remote API on a fixed model: it asks whichever server is configured, and falls back to the remote one only when no local server answers
- The comment hygiene check reads Go comments, not only `#` ones: `//` outside a string, the raw string between backticks, and `/* … */` blocks
- Debian and Ubuntu `by-hash` index files are served from disk, their name being the digest of their content; `…/releases/latest/download/…` is no longer pinned to the first version seen
- An upstream that refuses or drops connections is remembered for 20 s: a request with a stored answer is served at once instead of waiting its connect timeout, which made up most of an offline install's time; a request with nothing stored still tries upstream. A git mirror skips its refresh while its forge is unreachable
- Mirror prefetch runs under the cache's service account, never as root
- The long-test menu asks before creating real machines, and asks again, in words of its own, before `--detruire` removes machines with their disks. The command is shown first, which is what makes the question answerable; a dry run or a performance report creates nothing and asks nothing
- Every entry of the Proxmox VE menu carries an icon, the same picture meaning the same action as in the other menus of the tool
- The QEMU cache binary speaks English or French: service journal, `--status`, `--age`, option help and the error served to a VM. The language comes from `--lang`, then `EL_LANG`, then French; the installer writes `EL_LANG` to the service settings and the TODO menu passes its own. Rules, verdict codes and JSON keys are never translated
- A repository index the cache already holds is revalidated with its ETag rather than downloaded again: upstream still judges every request, and a « 304 » serves the stored body from disk. On a full ERPLibre install the pip indexes, npm metadata and repo bundle had been about 110 MB per VM, taken whole each time. An index stored without its host — shared by every mirror of a rotating list — and an answer carrying no ETag are taken whole as before; the access log names the new outcome `revalidated`
- A registry page served under `Vary: Accept` keeps one copy per representation. npm asks for the same `/npm` page abridged, then complete, then abridged again; kept under one key they replaced each other and the 31 MB were fetched on every install. Each representation is now revalidated and, offline, served on its own; `--detient` still reads the page under its URL alone
- A VM deployed with the cache upstream cut — QEMU form, Proxmox VE, or `deploy_qemu.py --offline` — has npm's security audit turned off (`NPM_CONFIG_AUDIT=false`): it queries a remote service no cache can replay, and failed on every offline install. An online VM keeps its audit
- Verifying a downloaded image no longer needs `--verify`: it runs by default for every distribution that publishes a sum, and `--no-verify` is what skips it — to be kept for offline runs, where a substituted image would otherwise pass unremarked
- `--bios` is refused on an image with no BIOS boot sector, and says why. Forced there, it gave a VM reported « running » with a silent console — the very failure that flag exists to avoid elsewhere
- The tooling virtual environment `.venv.erplibre` runs Python 3.15.2, independently of the Odoo one (3.12.16 for Odoo 18.0). `install_erplibre.sh` builds it through `install_venv.sh` and `EL_PYTHON_PROVIDER` instead of the system `python3`
- `.venv.erplibre` on an incompatible Python is DELETED and rebuilt; whatever was installed in it by hand goes with it. Odoo's venv is kept when it merely differs in version, and rebuilt only when it is unusable: rebuilding it redoes a whole Poetry install. A directory without `pyvenv.cfg` is never deleted
- `make` and `make todo` run `./todo.sh`, a launcher whose name says a menu opens and not an installation; it hands every argument to `install.sh`, which picks an interpreter able to READ the code before running it: `.venv.erplibre` on the right version, else a recent enough system `python3`, else the install, which runs only on a yes typed in a terminal (`o`, `oui`, `y`, `yes`) since it can delete `.venv.erplibre`. A system older than `conf/python-erplibre-version` would otherwise stop on a syntax error raised before any guard could name the command to type. TODO then relaunches itself in `.venv.erplibre`, or offers to run `install_erplibre.sh` in a terminal
- The production Docker image builds `.venv.erplibre` on Odoo's Python from its own requirements, `requirement/erplibre_require-ments-docker.txt` — the six packages its two Python entry points import — and stops, naming the culprit, when those entry points do not import. The host's list, written for 3.14, would bar every Odoo 12 to 15 image
- Debian 11 is dropped from the deployment catalogue: its LTS ended, and its security suite is neither served nor archived — the index it still publishes names packages whose pool no longer holds the file, so apt stops before installing git. Debian 13 takes its place, its cloud image always being the latest point release
- Every container image is built on bookworm, whatever the Odoo version. The base is `python:<version>-slim-<suite>`: the interpreter comes from the official image, never from Debian, and the bookworm variants exist down to 3.7.17. The wkhtmltopdf build follows the suite — bullseye's requires libssl1.1, absent from bookworm
- The PATCH bounds only Odoo's venv, whose pyproject requires `>=3.12.10,<3.13`. For the tooling one, the major.minor is enough: requiring the patch turned away a distribution's Python one step behind — NixOS 25.11 ships 3.14.2 where conf asks 3.14.7 — and made pyenv COMPILE CPython for a difference nothing needs
- `make format` picks the formatter from each file's context: an Odoo module keeps isort and black on `py37`, the series still supported going down that far, while this repository's own tooling goes through ruff, configured once in `.ruff.toml`. ruff follows CPython's versions, where black 24.8.0 stops at `py313`, and its import sorting replaces isort; it is also what the OCA standard uses since it left black
- The repositories that Google Repo checks out under `script/` are excluded from that formatting, a named path included: reformatting them would write in someone else's history. `target-version` stays at `py310` there, because the git hooks carry `#!/usr/bin/env python3` and a distribution still ships 3.10 — from 3.14 on, ruff would write `except A, B:` without parentheses
- The list of Claude Code commands in `TODO › Execute › GPT code › Claude configs` compares each ERPLibre template in `conf/` with its copy in `~/.claude/commands/`: a command not installed is shown, an outdated copy is marked with its count of added and removed lines, and a command that comes from elsewhere is labelled as such. On a yes it prints the diff, then redeploys the outdated copies, keeping the git name and e-mail `/commit` carried
- A commit message opens on an English subject and an English body; `--- FR ---` then opens the French section, which starts with the subject translated under the same tag. The `commit-msg` hook refuses a `--- EN ---` marker and a French section without that title, and checks the title like a subject. `/commit` and `/git_prepare_merge` follow the same order
- TODO menus: the language is set only from Configuration, the duplicate entry in Execute is gone, and Fork moves from the main menu to Configuration. The main menu now numbers Healthcheck 4, under Assistant, then Telemetry 5 and Configuration 6. The language chooser shows a flag per language
- Odoo 18 dependencies refreshed. `openai` is pinned to 2.x, whose 3.x requires an `idna` that Odoo 18 forbids; `fsspec` is pinned beside `s3fs`, which demands it at its own exact version, so the two move together; `meteostat` returns to 1.x, every 2.x capping `pytz` below 2024. PyMuPDF stays excluded on s390x, now declared in the requirements so a regeneration keeps it. Major bumps of `ujson` 6, `plotly` 7, `python-slugify` 9 and `sqlalchemy` 2.1 are not yet tested
- Dependabot ignores the major versions of `meteostat`
- Odoo 18 moves to pandas 3.0.6, cryptography 50 with pyopenssl 26.4, Pillow 12.3 and botocore/boto3 1.43.75 with aiobotocore 3.9.1, the highest botocore its narrow range accepts. The seven modules that import pandas run their pandas calls unchanged; `freq='d'` in a Cybro attendance dashboard now warns and will break with pandas 4
- Dependabot groups `aiobotocore`, `botocore` and `boto3` into one pull request, since each aiobotocore accepts only a narrow botocore range; security fixes still arrive on their own
- `TODO › Transform data` reads Excel with openpyxl 3.1.5 and xlsxwriter 3.2.9; the leak test that guards openpyxl's exact pin passes on them
- factur-x requires 6.8 outside s390x, the version already locked, so a regeneration can no longer fall back to an untested 4.x or 5.x
- The interface chooser of the QEMU deployment and of the Odoo migration, and its preferences in `TODO › Configuration`, mark the TUI form with 📋 and the line by line questions with 💬
- `make test_unit` runs the test files in parallel, one per core (`UNIT_JOBS`), the longest first from the previous run's durations: the suite goes from about 8 minutes to about 35 s on 16 cores. Each file runs without a controlling terminal and with `/dev/null` as input, `sudo`, `pkexec`, `doas`, `virsh`, `ssh` and `adb` are replaced by commands that refuse, and a file is stopped after `UNIT_TIMEOUT` seconds (300): a test that escapes its stubs fails instead of asking for a password, querying the machine's VMs or reaching the phone plugged into it
- `./script/test/run_unit_test.sh --tui` shows every test file pending, running or finished with its duration, and the end of the selected file's log; its elapsed time stops when the run ends. Without it, a file still running after `UNIT_SIGNAL` seconds (60) is announced, and Ctrl+C stops the running files and names them. A file whose last known duration exceeds `UNIT_TRANCHE` seconds (30, 0 to disable) runs as several processes, each with a slice of its tests (`file [1/3]`), so the suite no longer waits on its longest file
- `TODO › Test` has a single unit-test entry, which runs the whole suite through that runner and its table: the separate mail and analyse entries are gone, and the long tests move from [6] to [4]
- The SOCKS proxy of `TODO › Deploy` offers the first free local port from 1080, and a busy port chosen by hand moves to the next free one, announced; the browser help names the port actually opened
- TODO loads `openai`, `urwid` and `pykeepass` only when the assistant, the file browser or the vault uses them: importing TODO takes about a sixth of the time, at every launch
- The unit suite takes less time: the deploy progress tests wait on conditions instead of fixed sleeps, the Textual tests run without asyncio's debug mode, and the KeePass tests replace Argon2 with a fast derivation, one test keeping the real one
- Repository sync shows its progress by default: projects done, projects in flight, time elapsed. Quiet, it let a large repository download for tens of minutes without a character on screen, which read as a hang. `EL_VERBOSE=1` still adds the detailed logs
- `odoo/documentation-user` is cloned at depth 1 for Odoo 12 to 18: the whole history of Odoo's documentation, images included, no longer dominates a repository sync
- The Odoo 18 lock is refreshed (27 packages up, factur-x 7 and plaid-python 45 among them); `python-dotenv` leaves the Odoo venv, since only an example file under `doc/examples` asked for it
- The unit test runner gives each test file its own `TMPDIR`, removes what it leaves there and names it in the summary: forgotten temporaries no longer pile up in `/tmp` until a tmpfs runs out of inodes
- s390x VMs deploy from Ubuntu, Debian (through debian-installer), Fedora 44 and 45, AlmaLinux, Rocky and openSUSE, and get 4 GiB of RAM when no size is given: nearly every package compiles there, and one compiler process takes up to 2.5 GiB. Other architectures keep the catalogue's minimum
- The s390x-only install code lives in `script/install/S390x/`; the apt, dnf and zypper scripts and `install_erplibre.sh` keep a one-line guard, and behave as before
- A missing build header stops the install in seconds and prints the command to run, instead of pyenv compiling CPython for minutes and failing on « zlib not available ». On s390x the check names the packages as apt, dnf or zypper calls them, and the qpdf and PROJ builds say when the library is absent and how long they take
- `make install_os` and `make install` name an architecture other than amd64, arm64 and s390x and ask whether to go on, before any work; Enter alone stops. `EL_ALLOW_UNSUPPORTED_ARCH=1 make install_os` answers yes without asking, which an install without a terminal needs. The s390x build check now runs on s390x only
- The Odoo 18 core is OCB plus two patches: ERPLibre's `odoo-bin` commands come from `erplibre_odoo_cli_base`, a module never installed that only carries a `cli/` package. `./odoo_bin.sh db` takes subcommands — `create`, `list`, `list-incompatible`, `version`, `load`, `dump`, `duplicate`, `rename`, `drop` — instead of flags: `db --drop --database X` becomes `db drop --if-exists X`, `--restore_image` becomes `db load X --image NAME`. `--uninstall` becomes `module uninstall`, `--install-theme` becomes `theme apply`. `db drop`, and `-f` on an existing database, check the master password read from `MASTER_PWD`. A core that still carries the old commands, Odoo 12 to 15 among them, gets the new syntax translated
- The manifests of Odoo 12 to 17 declare the upstream of every fork, the Odoo core following OCA/OCB as on 18; `formio`, whose upstream is no longer published, is its own upstream on 12 to 18. The Odoo 12 to 15 cores are cloned 20 commits deep, 16 to 18 keep 10
- TODO's installation asks what to install first, and only then « First system installation? »: for an Odoo version, after the environment and install-type menus, so backing out with `0` installs nothing and choosing another technology no longer brings the Odoo system stack. Once PyCharm is opened to index the project, the installation waits until it is closed — checked with `pgrep`, `c` continues anyway —, since a PyCharm left open restarts its analysis for every file the install adds
- A local certificate can be signed by an authority kept in another directory (`ca_dir`), so several services share one authority and one browser import; the certificates already issued there are left as they are
- Odoo 18 runs on Python 3.12.16 instead of 3.12.10, six security releases later: the version key, its requirement files, the make targets, the Docker base image and the venv become `odoo18.0_python3.12.16`, and its pyproject asks `>=3.12.16,<3.13`; the lock keeps every package. The tooling venv `.venv.erplibre` asks for Python 3.15.2, where only major.minor binds an existing interpreter: a venv still on 3.14 makes TODO refuse to start and name `install_erplibre.sh`, which rebuilds it. Odoo 18 uses Poetry 2.5.1 instead of 2.1.3, which no longer caps `virtualenv` below the 21 the lock installs, so `pip check` comes out clean, and the installation replaces the Poetry of an existing venv whenever its version differs from `.poetry-version`. The Odoo 18 lock also covers the extra repositories, 367 to 445 packages, no version going down
- `image_db` is frozen on a revision instead of following `main`: a clone takes the published Odoo 18 base image (`odoo18.0_base.zip`), not whatever `main` holds at that moment
- `erplibre_info` is split into three Odoo 18 modules. `erplibre_info` keeps the settings, the script runner, the common run machinery and the server restart. `erplibre_info_git` holds the code snapshots and the cross-version comparison, and only reads git. `erplibre_info_git_fetch` holds everything that writes git — fetch and rebase, pull dry run and apply, backups — and installs only on an Odoo server started with `--dev`; each of its actions is refused too when the server runs without `--dev`, on top of the `erplibre_info_allow_server_actions` option, the Settings group and developer mode. Existing data is not migrated: snapshots and runs start again from scratch.
- The code of the Docker image, `/ERPLibre` and its git repositories, belongs to the account named by `ERPLIBRE_CODE_OWNER` at build time, `odoo` by default, so `erplibre_info_git_fetch` can pull from Odoo; `root` builds an image Odoo cannot rewrite. Every step that writes there runs under that account, with no `chown -R` copying the tree into one more layer, and the extra pip packages of the entrypoint install as the venv's owner. `script/git/repo_pull.py` checks before fetching that each clone's git directory is writable, and otherwise refuses it naming the path, the account running and the owner — inside a container, it adds the build argument to use — where a fetch failed on `.git/objects` and `.git/FETCH_HEAD`
- The Docker images of Odoo 16 to 18 are based on Debian trixie instead of bookworm; Odoo 12 to 15 stay on bookworm, the last Debian with a Python 3.7 or 3.8 image. The Python of an image still comes from the official image, not from Debian. The wkhtmltopdf with patched Qt of bookworm installs on trixie for amd64 and arm64, each `.deb` checked against its SHA-1 before it is installed, and prints headers and footers in a PDF. The base and the production Dockerfile each receive only their own build arguments, which removes the warning about arguments nobody consumes, and the defaults of `docker/Dockerfile.prod.pkg` follow Odoo 18 and ERPLibre 1.8.0 instead of Odoo 16 and 1.6.0
- The production Docker image clones each repository on the commit of its `freeze-revision` instead of the head of its branch, so two builds of the same ERPLibre commit hold the same code, and a project without a freeze stops the build before anything is synchronised, named. The freezes of the common manifest fragments listed in `conf/git_manifest*.csv` now apply too, where only those of the active Odoo version did: `image_db` and the shared tools are frozen there, and the freeze of another installed version or of a private manifest stays ignored. `script/docker/docker_build.sh --branches` builds a development image on the branches, which TODO › Execute › Docker / Podman › Build an image for an Odoo version offers after the frozen commits, its default. The image holds the extra modules, CybroOdoo and the rest of the version's extra manifest, as TODO's production install with extra modules does; `--without_extra`, or the standard install of that menu, leaves them out; `git_merge_repo_manifest.py --strict`, set by `EL_FREEZE_STRICT=1`, refuses a project without a freeze, and a failed merge now stops `update_manifest_local_dev.sh` before `repo sync`
- The Odoo 18 manifests freeze 110 repositories on the head of their branch, `queue_job` 18.0.2.0 to 18.0.4.1 among them: a database installed on the previous freeze needs `-u` for its installed modules whose version changed, otherwise Odoo runs code that expects columns the database lacks, such as `queue_job_channel.capacity`.
- `docker-compose.yml`, which `make docker_run_daemon` starts, runs the published ERPLibre 1.8.0 Odoo 18 image, `technolibre/erplibre:1.8.0_odoo_18.0_d3e5b5ad`, instead of a 1.6.0 image. Its volumes are kept: a database created by the 1.6.0 image needs `-u` for its installed modules, as for the freeze above. `docker/docker-compose_odoo_18.0.yml` and its selenium variant still run the 1.6.0 image
- **TODO › Execute › Git repository** opens on the repository update, then groups its entries in sections of five at most: Repositories, Manifest, Forks, Branches, Pull requests, Settings, Tools and Server. An entry of `script/todo/todo.json` lands in the section its `"menu_group"` names, `"repositories"`, `"configuration"` or `"tools"`, and in Tools when it has none — as **Add an automation with Claude in todo.py** writes them. Every entry reaches its own action whatever its rank, where a numbered dispatch could launch a neighbour once the configuration added entries
- The Odoo 18 manifest takes `OCA_ai` from the ERPLibre fork, branch `18.0_dev`, frozen on its published head, with OCA's `18.0` as fork upstream: `ai_connection` answers a tool call that failed, and `ai_connection_openai` passes the temperature to the client. A checkout synchronised before needs `repo sync` for that project
- Selenium pins PyGObject 3.58.1, which imports on Python 3.14 and accepts `Gst.init(None)`, where 3.44.1 and 3.48 failed. The Debian installer installs `libgirepository-2.0-dev` on its own and goes on without it, as on Debian 12 (GLib 2.74), where video recording is then unavailable. `script/selenium/install.md` installs `requirements.txt` into `.venv.erplibre`, leaves geckodriver to Selenium Manager and adds ffmpeg; `gst`, an unrelated PyPI package, is dropped
- Every TODO menu shows its exit entry in powder blue — **[0] 🔙 Back**, the **0: 🔙 Back** of the install and environment prompts, **0: Quit** of the version chooser —, so it is found without reading the list: true colour when `COLORTERM` announces it, else the nearest of 256 colours. No colour is written to a pipe, a file, or with `NO_COLOR` set or `TERM=dumb`, and the session log keeps the plain text
- `./run.sh` with several databases offers **[0] All** first, in light orange: Odoo starts without `-d`, every database stays served and `/web/database/manager` lists them. Cancelling moves to **[q]**, in powder blue like **[0] 🔙 Back**, and the TODO main menu shows **[0] 🚪 Quit** the same way. The menu and the warnings around it follow `EL_LANG`, French or English, as the TODO does
- **TODO › Execute › Database › Restore from backup** asks every question before running anything: whether to keep a `_cache_` copy, not neutralized, for the next restore of the image (default no, `--ignore_cache` as before), whether to neutralize, then whether to update all addons before neutralizing — between Odoo's neutralization at load and `update_prod_to_dev.sh`, as the upgrade flow does — and after. Each yes/no question shows its default, every text follows the TODO language, and the chain stops at the first failing command, where a failed restore still ran the following steps
- **TODO › Execute** entries from Database on move down by one to make room for Python: Database becomes `[10]` and Docker / Podman `[20]`
- **TODO › Execute › Database › Erase databases** erases one or more databases chosen by their numbers, separated by spaces, where it offered all of them or a single one. One confirmation names every database (default no), each is dropped in turn and a summary says which remain; an entry holding a single invalid number is refused whole, so a typo never erases the valid part of what was typed
- `./run.sh`, the production launcher, no longer forces `--limit-time-real 99999`, `--limit-time-cpu 99999` and `--limit-memory-hard=0`: the time and memory limits of `config.conf` now apply, so a runaway request is killed and a worker's memory bounded. A setup that relied on unlimited requests sets them in `config.conf`, or uses `./dev.sh`. `./test.sh` also lifts `limit_memory_soft`, so a heavy test run keeps its worker
- The Odoo 18 lock is refreshed: 63 packages move within the pyproject bounds, four across a major version — ebcdic 2, iso3166 3, python-utils 4, rpds-py 2026.9 — and oauthlib reaches 4.0.1, which fixes CVE-2026-49272 (see Security). markdown-it-py, which `erplibre_assistant_core` imports, is declared in the pyproject instead of arriving through rich; deprecated leaves the lock. An existing venv follows with `poetry install --no-root`
- `script/install/install_dev_extra_ubuntu.sh`, the MariaDB and rootless Docker extras for tests,
  targets the Ubuntu versions ERPLibre supports — 24.04, 25.10 and 26.04 — and exits 1 elsewhere. It
  used to accept only 18.04 and 20.04, and a missing `fi` made bash reject the whole file. It now
  installs `uidmap`, without which the rootless Docker setup refuses to run. The production guide
  documents a single Ubuntu server section for those versions
- In **TODO › Install**, Enter picks production in the environment menu — development when the Odoo version has no frozen commit, as before — and the standard install in the install-type menu; each menu marks its default and shows it in its prompt. The system-step question defaults to yes when something it installs is missing — git, make, a C compiler, psql, node, npm, or the account's PostgreSQL role — and names it, to no when all of it is there. Enter now accepts to enter a missing git identity
- **TODO › Execute** gains **[10] Git repository**, which gathers the git tools: the repository update, the code status and stash moved from Code, the git hooks, `merge.conflictStyle`, the remote and patch tools, the local git server and the git daemon kill, still also in Process. The former **[13] Git** becomes **[14] Shell**, with Starship, Claude Code and opencode; the entries from Database on move down by one, Database to `[11]` and System to `[22]`, and the Update menu no longer carries the repository update
- The QEMU Fedora catalogue is 44 and 45, 44 by default, on x86_64, aarch64 and s390x: 41 and 42 have moved to the archive tree of Fedora's server, which the download does not read, so the default version (42) could no longer be fetched, and 43 leaves with them. A libvirt whose osinfo-db predates a release falls back to `fedora-unknown`
- **TODO › 🩺 Healthcheck** offers, as soon as its menu opens, the resolutions of the checks that
  only read a git setting or local files — git hooks, Claude commands — without a pass first, so
  the git hooks the opening banner reports missing install in one choice. Moving the freeze to HEAD
  and putting repositories back on their freeze now handle 8 repositories at a time, below the 10
  pending connections where a default OpenSSH server starts dropping some: 16 `ls-remote` take
  0.4 s instead of 2.5 s, with the output still in repository order
- **TODO › Execute › Git repository**: the update menu names its switches **Switch to development**
  (each repository follows its branch) and **Switch to production** (each repository on its
  `freeze-revision`), which change environment without a new installation; **Stash all code** says
  it runs `git stash` in every manifest repository, the ERPLibre checkout excluded
- TODO's loops that each wait on a remote run several at a time, output still in the order of the
  list: Proxmox start, shutdown and stop of VMs and the gathering of their SSH addresses (4), the
  QEMU SSH walk, where a host that is off cost 10 s each (8), the QEMU cache fill (4), the opening
  of the IMAP accounts in the mail TUI, where a silent server cost 30 s each (4), the fingerprinting
  of LLM responders (8) and the registry platforms read before an all-versions container build (8).
  The SSH caps stay below the 10 pending connections where a default OpenSSH server drops some; a
  `ctrl+C` leaves queued addresses and connections unsent. **Space to reclaim** measures the
  neighbour checkouts' venvs in up to 8 processes, never more than CPUs: 18 venvs in 0.46 s instead
  of 2.9 s
- The healthcheck's **Addons against the manifest** and **Repo branches** end each line with `· HEAD <branch>`, the branch the repository has checked out, in powder blue: a repository ahead of its freeze, or a branch 129 commits behind HEAD, now says what the gap is measured against. A detached HEAD adds nothing, and outside a terminal or under `NO_COLOR` the text stays plain
- `make repo_freeze` also freezes the repositories declared only in the private manifest of the
  active Odoo version, `private/manifest/git_manifest_private_odoo<V>.xml`: each project's
  `freeze-revision` goes to the file that declares it, never into `manifest/`, a frozen checkout
  honours it, and `make repo_unfreeze` removes it. Before, such a repository followed its branch even
  in a frozen checkout. The private manifests of other Odoo versions stay ignored
- The healthcheck says when a gap is to the freeze: a repository whose local target is its frozen
  commit is counted `en_avance_du_gel` or `decale_du_gel`, with that commit on its line. A line ends
  with `· <n> unpushed commits` in orange when the branch carries commits no known remote ref has,
  counted without fetch. **Update the freeze to HEAD** also offers a first freeze to a cloned
  repository with none, once any repository of the checkout is frozen, and writes it only for a
  pushed HEAD
- The Odoo 18 manifest freezes `erplibre_addons` on the head of its `18.0` branch, 5 commits further: it brings the DevOps requirement tracker and guide modules, and the bilingual README generator of the modules. A checkout synchronised before needs `repo sync` for that project
- **TODO › 🩺 Healthcheck** names its resolution for a stale local manifest **📌 Switch to production: each repository on its frozen commit**, as in Git repository › Repo, which runs the same `make repo_configure_all FREEZE=1`, and says that every repository of the checkout goes to its frozen commit, not only the stale ones
- Claude Code's shared permissions are in `.claude/settings.json` — `npm test`, `npm run build` and `rtk grep` — and `.claude/settings.local.json`, which holds one person's choices, is no longer versioned and is ignored. Updating removes the copy git tracked from disk: copy yours aside before the update and put it back after
- The Stream Deck games and their gallery live in their own repository, [streamdeck_game](https://github.com/TechnoLibre/streamdeck_game), a Google Repo project at `script/stream_deck/games/` (group `streamdeck`), which ERPLibre does not track. `manifest/git_manifest_streamdeck_game.xml`, listed in `conf/git_manifest_streamdeck.csv`, points Google Repo at its `main` branch when `script/stream_deck/games` exists or with `git_merge_repo_manifest.py --with_streamdeck`, as for the mobile; a frozen install (`FREEZE=1`) takes its `freeze-revision`. `install_erplibre_home.sh --stream-deck` adds it to the local manifest and syncs it like the deck program, then installs the games' `requirements.txt` in `.venv.streamdeck`; a `games/` that is no checkout is set aside whole to `games.avant-repo-<date>/`, its `save/` with it. Game saves live in `$XDG_DATA_HOME/erplibre-home/streamdeck/save/`, outside the games' directory. Without the games, the TODO games menu, the gallery, `make streamdeck_<game>` and the hand-over (exit 5) refuse with one line naming `make erplibre_home_streamdeck_install`; the deck program and the service are unaffected. `make streamdeck_<game>` is one pattern rule that runs the clone's `game_<game>.py` through the hand-over, and `make streamdeck_games` lists the games from their files: ERPLibre names no game, so a game added to that repository needs no ERPLibre change
- The ERPLibre Home GNOME extension lives in its own repository, [erplibre-home-gnome-extension](https://github.com/TechnoLibre/erplibre-home-gnome-extension), with its history and its tests, a Google Repo project at the same place, `script/gnome-extension/erplibre_home/`, which ERPLibre no longer tracks. `manifest/git_manifest_erplibre_home_gnome_extension.xml`, listed in `conf/git_manifest_erplibre_home.csv` (group `erplibre_home`), points Google Repo at its `main` branch when that directory exists or with `git_merge_repo_manifest.py --with_erplibre_home`; `install_erplibre_home.sh`, `--extension-only` included, adds it to `.repo/local_manifests/erplibre_manifest.xml`, removing nothing there, and runs `repo sync` on its path alone at each run, with the `repo` of `.venv.erplibre`, so the base now needs git, `./script/install/install_erplibre.sh` first, and GitHub; a directory there that is not a repo checkout is moved aside whole to `erplibre_home.avant-repo-<date>/` and put back when the sync fails. Its `CONTRACT.md` states what each side relies on; `script/gnome-extension/erplibre_home_contract` records the version ERPLibre expects, and a different MAJOR fails the unit tests. Without the extension, the make targets that run one of its files refuse with one line naming `make erplibre_home_install_extension`, which syncs it without requiring GNOME Shell, and `make test_full_fast` skips its suites. Checking out an ERPLibre branch or commit that still tracks the extension writes its versions over the checkout's files, uncommitted changes lost, and checking a newer commit out again deletes them: work on such a branch in its own `git worktree add`, and restore with `git -C script/gnome-extension/erplibre_home checkout -- .`; the new `post-checkout` hook of `script/git/hooks` says so when it happens
- The Stream Deck game gallery listens on 127.0.0.1 only, refuses a foreign Host and a request from another site, and serves no file but its page; its routes that act need the header `X-Stream-Deck-Gallery: 1`, which the GNOME extension now sends to launch a game; the header arrived with games contract 2.0, and `script/stream_deck/games_contract` records the contract version ERPLibre is built against
- The TODO games menu describes each game from the game itself: `description_fr` in French and `description` otherwise, read from its `GAME_META` without running it, the first line of its docstring when it has none. ERPLibre's translations no longer carry one `game_<id>` key per game, so a game added to its repository brings its own descriptions, with no ERPLibre change
- The `GAMES=on|off` setting in the deck settings file turns the game library on or off; missing or `on` enables it. With the games off, the TODO games menu, the gallery, `make streamdeck_<game>` and the hand-over refuse to start a game; the deck program, the controller and the service are unaffected
- The extension's ERPLibre submenu is hidden while it lists no tool; the deck program is started from the device indicator
- A frozen install (`make install_dev FREEZE=1`, `--freeze`) also pins the GNOME extension and the deck program on the `freeze-revision` of their manifests, which the merge used to strip; a plain `repo sync` and the ERPLibre Home installer still take `main`, and the healthcheck compares both clones with their freeze
- The database analyses (`lib_analyse`) and `db_restore` read the PostgreSQL connection from the same file Odoo reads, `ODOO_RC` first, then `config.conf`, then `/etc/odoo/odoo.conf`: the analyses no longer ignore `ODOO_RC`, and their `psql` queries are read-only, with the connection bounded to 10 seconds
- The unit tests and the code-generator scenarios (`make test_full_fast`, `test_full_fast_debug`, `test_full_fast_coverage`) run on one engine, `script/test/lanceur.py`: each item in its own process group, a timeout that stops the whole group after a SIGTERM grace, one campaign at a time on the PostgreSQL server, and a teardown that always runs, even on a second Ctrl+C. The scenarios keep their step-by-step verdicts, and `config_testcase.odoo<V>.json` is validated on load, an unknown key refused with its entry named. Their log goes to `.venv.<erplibre-version>/make_test.log`, where `make test` reads it
- The coverage of the Odoo modules (`make test_full_fast_coverage`) goes through `conf/coverage.odoo.cfg` and the coverage of the Odoo venv, and shows in the coverage screen as its own set
- TODO's SSH host question (SOCKS proxy, SSHFS) takes `~/.ssh/config` on Enter and is skipped when the file declares no host. A host typed by hand can be saved to `~/.ssh/config` under a suggested alias, shown before it is written, with host key checking kept. An invalid user or host is refused, since an empty or two-word `HostName` makes ssh reject the whole file, and a name ssh already resolves is never reused
- The QEMU diagnostics report (`Diagnostics (report to share)`) opens on why a deploy failed: the end of the last three `*-create.log` with secrets masked, libvirt journal errors, AppArmor refusals, and the firmware libvirt is likely to pick, with a warning when a memory firmware sorts before the flash one. `qemu.conf` is read directly or through `sudo -n`, never asking for a password. Once written, the report can be shown in the terminal, without leaving the TODO CLI

<!-- [fr] -->

- L'aide F1 des formulaires de déploiement QEMU et Proxmox s'ouvre sur tous les raccourcis du formulaire, lus dans ses propres liaisons, y compris ceux que le pied de page cache ou tronque : `h`/F2 historique, `ctrl+z`, `ctrl+y`
- L'écran des actions VM du suivi d'installation, ses confirmations, ses avis et les messages que ses commandes affichent dans la VM suivent la langue choisie au lieu de parler toujours français
- Les refus des commandes d'effacement du suivi d'installation — garde d'identité Proxmox, stockage, pont, UUID local — suivent la langue choisie, accents compris, et un nom de VM portant `"` ou `$( )` ne casse plus ni n'exécute plus rien dans le refus. Avant d'effacer une VM Proxmox, pour la recréer ou depuis les actions VM, le terminal montre l'hôte, ce qui est vérifié et ce qui est détruit, et nomme le journal de session qui garde la commande exacte ; la suppression depuis les actions VM atteint désormais ce journal elle aussi
- Les formulaires de déploiement QEMU et Proxmox listent leur catalogue par ordre alphabétique de système, puis par version comparée comme un nombre — ubuntu 26.04 après 24.04, almalinux 10 après 9 —, puis par architecture. La liste en ligne de commande garde son ordre, ses numéros étant ceux qu'on retape
- Le programme du deck Stream Deck, le paquet `erplibre_streamdeck` et ses plugins, le contrôleur classique, le verrou du deck et le traducteur parole-texte, vit dans son propre dépôt, [erplibre_streamdeck](https://github.com/TechnoLibre/erplibre_streamdeck), avec son historique, ses tests et son journal des modifications, projet Google Repo dans `script/stream_deck/deck/` (groupe `streamdeck`), qu'`install_erplibre_home.sh --stream-deck` ajoute au manifeste local et synchronise comme l'extension, puis installe son `requirements.txt` dans `.venv.streamdeck` ; une installation de la base lancée ensuite le garde dans le manifeste local. `make streamdeck_erplibre`, `DECK_PROGRAM=tiler` et `make streamdeck_tiler` désignent ce programme ; `script/stream_deck/deck_contract` porte la version de son contrat qu'ERPLibre attend
- `Assistant › [1]` n'envoie plus chaque question à une seule API distante sur un modèle figé : elle interroge le serveur configuré, et ne retombe sur le distant que lorsqu'aucun serveur local ne répond
- Le contrôle d'hygiène des commentaires lit le Go, et non les seuls `#` : `//` hors d'une chaîne, la chaîne brute entre accents graves, et les blocs `/* … */`
- Les index `by-hash` de Debian et d'Ubuntu sont servis du disque, leur nom étant l'empreinte de leur contenu ; `…/releases/latest/download/…` n'est plus figé sur la première version vue
- Un amont qui refuse ou ignore les connexions est retenu 20 s : une requête qui a une réponse gardée est servie aussitôt au lieu d'attendre son délai d'établissement, qui faisait l'essentiel du temps d'une installation hors ligne ; une requête sans rien en réserve tente toujours l'amont. Un miroir git saute son rafraîchissement tant que sa forge est injoignable
- Le pré-remplissage des miroirs tourne sous le compte du service du cache, jamais en root
- Le menu des tests longs demande avant de créer de vraies machines, et redemande, avec des mots à lui, avant que `--detruire` efface des machines avec leurs disques. La commande est montrée d'abord, c'est elle qui rend la question répondable ; un plan à blanc ou un rapport de performance ne crée rien et ne demande rien
- Chaque entrée du menu Proxmox VE porte une icône, la même image voulant dire la même action que dans les autres menus de l'outil
- Le binaire du cache QEMU parle anglais ou français : journal du service, `--status`, `--age`, aide des options et erreur servie à une VM. La langue vient de `--lang`, puis d'`EL_LANG`, puis du français ; l'installateur écrit `EL_LANG` dans les réglages du service et le menu TODO passe la sienne. Règles, codes de verdict et clés JSON ne se traduisent jamais
- Un index de dépôt que le cache détient déjà est revalidé par son ETag au lieu d'être retéléchargé : l'amont juge toujours chaque requête, et un « 304 » sert le corps gardé depuis le disque. Sur une installation complète d'ERPLibre, les index pip, les métadonnées npm et le bundle de repo pesaient environ 110 Mo par VM, repris en entier à chaque fois. Un index rangé sans son hôte — partagé par tous les miroirs d'une liste qui tourne — et une réponse sans ETag sont repris en entier comme avant ; le journal d'accès nomme la nouvelle issue `revalidated`
- Une page de registre servie sous `Vary: Accept` garde une copie par représentation. npm demande la même page `/npm` abrégée, puis complète, puis de nouveau abrégée ; rangées sous une seule clé, elles se remplaçaient et les 31 Mo repartaient à chaque installation. Chaque représentation est désormais revalidée et, hors ligne, servie à part ; `--detient` lit toujours la page sous sa seule URL
- Une VM déployée l'amont du cache coupé — formulaire QEMU, Proxmox VE, ou `deploy_qemu.py --offline` — a l'audit de sécurité de npm désactivé (`NPM_CONFIG_AUDIT=false`) : il interroge un service qu'aucun cache ne rejoue, et échouait à chaque installation hors ligne. Une VM en ligne garde son audit
- Vérifier une image téléchargée ne demande plus `--verify` : c'est le défaut pour toute distribution qui publie une somme, et `--no-verify` est ce qui la saute — à réserver aux essais hors ligne, où une image substituée passerait autrement sans un mot
- `--bios` est refusé sur une image sans secteur d'amorçage BIOS, et dit pourquoi. Forcé là, il donnait une VM « running » à console muette — la panne même que ce drapeau évite ailleurs
- L'environnement virtuel d'outillage `.venv.erplibre` tourne en Python 3.15.2, indépendamment de celui d'Odoo (3.12.16 pour Odoo 18.0). `install_erplibre.sh` le bâtit par `install_venv.sh` et `EL_PYTHON_PROVIDER` plutôt qu'avec le `python3` du système
- `.venv.erplibre` sur un Python incompatible est SUPPRIMÉ puis rebâti ; ce qu'on y avait posé à la main part avec lui. Le venv d'Odoo est conservé quand seule sa version diffère, et rebâti seulement s'il est hors service : le rebâtir refait une installation Poetry entière. Un répertoire sans `pyvenv.cfg` n'est jamais effacé
- `make` et `make todo` lancent `./todo.sh`, dont le nom annonce un menu et non une installation ; il passe chaque argument à `install.sh`, qui choisit un interpréteur capable de LIRE le code avant de le lancer : `.venv.erplibre` s'il porte la bonne version, sinon le `python3` du système s'il est assez récent, sinon l'installation, qui ne part que sur un oui tapé au terminal (`o`, `oui`, `y`, `yes`) puisqu'elle peut supprimer `.venv.erplibre`. Un système plus ancien que `conf/python-erplibre-version` s'arrêterait autrement sur une erreur de syntaxe levée avant qu'aucun garde puisse nommer la commande à taper. TODO se relance ensuite dans `.venv.erplibre`, ou propose de lancer `install_erplibre.sh` en terminal
- L'image Docker de production bâtit `.venv.erplibre` sur le Python d'Odoo à partir de ses propres requis, `requirement/erplibre_require-ments-docker.txt` — les six paquets qu'importent ses deux points d'entrée Python — et s'arrête en nommant le coupable quand ces points d'entrée ne s'importent pas. La liste de l'hôte, écrite pour 3.14, barrerait toute image d'Odoo 12 à 15
- Debian 11 quitte le catalogue de déploiement : son LTS est terminé, et sa suite de sécurité n'est ni servie ni archivée — l'index qu'elle publie encore nomme des paquets dont le pool ne porte plus le fichier, et apt s'arrête avant d'installer git. Debian 13 la remplace, son image cloud étant toujours le dernier point de version
- Toutes les images de conteneur reposent sur bookworm, quelle que soit la version d'Odoo. La base est `python:<version>-slim-<version Debian>` : l'interpréteur vient de l'image officielle, jamais de Debian, et les variantes bookworm existent jusqu'à 3.7.17. Le build de wkhtmltopdf suit la version — celui de bullseye réclame libssl1.1, absente de bookworm
- Le PATCH ne borne que le venv d'Odoo, dont le pyproject exige `>=3.12.10,<3.13`. Pour celui de l'outillage, la majeure.mineure suffit : exiger le patch écartait le Python d'une distribution d'un cran en retard — NixOS 25.11 livre 3.14.2 quand conf demande 3.14.7 — et faisait COMPILER CPython à pyenv pour une différence que rien ne réclame
- `make format` choisit le formateur d'après le contexte de chaque fichier : un module Odoo garde isort et black en `py37`, la série la plus ancienne encore supportée, quand l'outillage de ce dépôt passe par ruff, réglé une fois dans `.ruff.toml`. ruff suit les versions de CPython, là où black 24.8.0 s'arrête à `py313`, et son tri d'imports remplace isort ; c'est aussi ce qu'emploie la norme OCA depuis qu'elle a quitté black
- Les dépôts que Google Repo rapatrie sous `script/` sont écartés de ce formatage, chemin nommé compris : les reformater écrirait dans l'historique d'autrui. `target-version` y reste à `py310`, parce que les hooks git portent `#!/usr/bin/env python3` et qu'une distribution livre encore 3.10 — à partir de 3.14, ruff écrirait `except A, B:` sans parenthèses
- La liste des commandes Claude Code de `TODO › Execute › GPT code › Claude configs` compare chaque gabarit d'ERPLibre de `conf/` à sa copie de `~/.claude/commands/` : une commande non installée est affichée, une copie périmée est marquée de son compte de lignes ajoutées et retirées, et une commande venue d'ailleurs est signalée comme telle. Sur un oui, elle affiche le diff, puis redéploie les copies périmées en gardant le nom et le courriel git que portait `/commit`
- Un message de commit s'ouvre sur un sujet et un corps en anglais ; `--- FR ---` ouvre ensuite la section française, qui commence par le sujet traduit sous le même tag. Le hook `commit-msg` refuse un marqueur `--- EN ---` et une section française sans ce titre, et juge ce titre comme un sujet. `/commit` et `/git_prepare_merge` suivent le même ordre
- Menus de TODO : la langue se règle seulement depuis Configuration, l'entrée en double dans Execute disparaît, et Fork quitte le menu principal pour Configuration. Le menu principal numérote désormais Bilan de santé 4, sous Assistant, puis Télémétrie 5 et Configuration 6. Le choix de la langue montre un drapeau par langue
- Dépendances d'Odoo 18 rafraîchies. `openai` est épinglé en 2.x, dont la 3.x exige un `idna` qu'Odoo 18 interdit ; `fsspec` est épinglé à côté de `s3fs`, qui l'exige à sa propre version exacte, si bien que les deux se montent ensemble ; `meteostat` revient en 1.x, toute 2.x plafonnant `pytz` sous 2024. PyMuPDF reste écarté sur s390x, désormais déclaré dans les requirements pour qu'une régénération le garde. Les montées majeures de `ujson` 6, `plotly` 7, `python-slugify` 9 et `sqlalchemy` 2.1 ne sont pas encore testées
- Dependabot ignore les versions majeures de `meteostat`
- Odoo 18 passe à pandas 3.0.6, cryptography 50 avec pyopenssl 26.4, Pillow 12.3 et botocore/boto3 1.43.75 avec aiobotocore 3.9.1, le plus haut botocore que sa plage étroite accepte. Les sept modules qui importent pandas exécutent leurs appels pandas sans changement ; `freq='d'` dans un tableau de bord de présence Cybro avertit désormais et cassera avec pandas 4
- Dependabot réunit `aiobotocore`, `botocore` et `boto3` dans une seule demande de fusion, chaque aiobotocore n'acceptant qu'une plage étroite de botocore ; les correctifs de sécurité arrivent toujours seuls
- `TODO › Transform data` lit Excel avec openpyxl 3.1.5 et xlsxwriter 3.2.9 ; le test de fuite qui garde l'épingle exacte d'openpyxl passe sur eux
- factur-x exige 6.8 hors s390x, la version déjà verrouillée : une régénération ne peut plus retomber sur une 4.x ou 5.x non testée
- Le choix d'interface du déploiement QEMU et de la migration Odoo, et ses préférences dans `TODO › Configuration`, marquent le formulaire TUI d'un 📋 et les questions ligne par ligne d'un 💬
- `make test_unit` lance les fichiers de tests en parallèle, un par cœur (`UNIT_JOBS`), les plus longs d'abord d'après les durées du passage précédent : la suite passe d'environ 8 minutes à environ 35 s sur 16 cœurs. Chaque fichier tourne sans terminal de contrôle et avec `/dev/null` en entrée, `sudo`, `pkexec`, `doas`, `virsh`, `ssh` et `adb` sont remplacés par des commandes qui refusent, et un fichier est arrêté après `UNIT_TIMEOUT` secondes (300) : un test qui échappe à ses doublures échoue au lieu de demander un mot de passe, d'interroger les VM du poste ou d'atteindre le téléphone qui y est branché
- `./script/test/run_unit_test.sh --tui` montre chaque fichier de tests en attente, en cours ou fini avec sa durée, et la fin du journal du fichier choisi ; son temps écoulé s'arrête à la fin de la passe. Sans lui, un fichier encore en cours après `UNIT_SIGNAL` secondes (60) est annoncé, et Ctrl+C arrête les fichiers en cours et les nomme. Un fichier dont la dernière durée connue dépasse `UNIT_TRANCHE` secondes (30, 0 pour désactiver) tourne en plusieurs processus, chacun avec une tranche de ses tests (`fichier [1/3]`), si bien que la suite n'attend plus son fichier le plus long
- `TODO › Test` n'a plus qu'une entrée de tests unitaires, qui lance toute la suite par ce lanceur et son tableau : les entrées séparées courriel et analyse disparaissent, et les tests longs passent de [6] à [4]
- Le proxy SOCKS de `TODO › Deploy` propose le premier port local libre dès 1080, et un port occupé choisi à la main passe au suivant libre, annoncé ; le mode d'emploi du navigateur nomme le port réellement ouvert
- TODO ne charge `openai`, `urwid` et `pykeepass` que lorsque l'assistant, le navigateur de fichiers ou le coffre s'en servent : l'import de TODO prend environ six fois moins de temps, à chaque lancement
- La suite unitaire prend moins de temps : les tests de progression du déploiement attendent une condition plutôt qu'une durée fixe, les tests Textual tournent sans le mode debug d'asyncio, et les tests KeePass remplacent Argon2 par une dérivation rapide, un test gardant la vraie
- La synchronisation des dépôts affiche sa progression par défaut : dépôts terminés, dépôts en cours, temps écoulé. Silencieuse, elle laissait un gros dépôt se télécharger pendant des dizaines de minutes sans un caractère à l'écran, ce qui passait pour un blocage. `EL_VERBOSE=1` ajoute toujours les logs détaillés
- `odoo/documentation-user` est cloné à la profondeur 1 pour Odoo 12 à 18 : tout l'historique de la documentation d'Odoo, images comprises, ne domine plus la synchronisation
- Le lock d'Odoo 18 est rafraîchi (27 paquets, dont factur-x 7 et plaid-python 45) ; `python-dotenv` quitte le venv d'Odoo, seul un fichier d'exemple sous `doc/examples` le demandant
- Le lanceur des tests unitaires donne à chaque fichier son propre `TMPDIR`, retire ce qu'il y laisse et le nomme au bilan : les temporaires oubliés ne s'accumulent plus dans `/tmp` jusqu'à épuiser les inodes d'un tmpfs
- Les VM s390x se déploient depuis Ubuntu, Debian (par debian-installer), Fedora 44 et 45, AlmaLinux, Rocky et openSUSE, et reçoivent 4 Gio de RAM quand aucune taille n'est donnée : presque tout paquet y compile, et un seul processus du compilateur prend jusqu'à 2,5 Gio. Les autres architectures gardent le minimum du catalogue
- Le code d'installation propre à s390x vit dans `script/install/S390x/` ; les scripts apt, dnf et zypper et `install_erplibre.sh` gardent une garde d'une ligne, et se comportent comme avant
- Un en-tête de compilation manquant arrête l'installation en quelques secondes et imprime la commande à lancer, au lieu que pyenv compile CPython pendant des minutes et échoue sur « zlib not available ». Sur s390x, la vérification nomme les paquets comme apt, dnf ou zypper les appellent, et les compilations de qpdf et PROJ disent quand la bibliothèque est absente et combien de temps elles prennent
- `make install_os` et `make install` nomment une architecture autre qu'amd64, arm64 et s390x et demandent s'il faut continuer, avant tout travail ; Entrée seule arrête. `EL_ALLOW_UNSUPPORTED_ARCH=1 make install_os` répond oui sans question, ce qu'exige une installation sans terminal. Le contrôle de compilation s390x ne tourne plus que sur s390x
- Le cœur d'Odoo 18 est OCB plus deux correctifs : les commandes `odoo-bin` d'ERPLibre viennent d'`erplibre_odoo_cli_base`, un module jamais installé qui ne porte qu'un paquet `cli/`. `./odoo_bin.sh db` prend des sous-commandes — `create`, `list`, `list-incompatible`, `version`, `load`, `dump`, `duplicate`, `rename`, `drop` — au lieu de drapeaux : `db --drop --database X` devient `db drop --if-exists X`, `--restore_image` devient `db load X --image NOM`. `--uninstall` devient `module uninstall`, `--install-theme` devient `theme apply`. `db drop`, et `-f` sur une base existante, vérifient le mot de passe maître lu dans `MASTER_PWD`. Un cœur qui porte encore les anciennes commandes, dont Odoo 12 à 15, voit la nouvelle syntaxe traduite
- Les manifestes d'Odoo 12 à 17 déclarent l'amont de chaque fork, le cœur d'Odoo suivant OCA/OCB comme en 18 ; `formio`, dont l'amont n'est plus publié, est son propre amont de 12 à 18. Les cœurs d'Odoo 12 à 15 sont clonés sur 20 commits, 16 à 18 gardent 10
- L'installation de TODO demande d'abord quoi installer, puis seulement « First system installation? » : pour une version d'Odoo, après les menus d'environnement et de type d'installation, si bien que revenir par `0` n'installe rien et que choisir une autre technologie n'amène plus la pile système d'Odoo. Une fois PyCharm ouvert pour indexer le projet, l'installation attend qu'il soit fermé — vérifié par `pgrep`, `c` passe outre —, car un PyCharm resté ouvert reprend son analyse à chaque fichier ajouté
- Un certificat local peut être signé par une autorité gardée dans un autre dossier (`ca_dir`) : plusieurs services partagent une autorité et un seul import dans le navigateur ; les certificats déjà émis là restent tels quels
- Odoo 18 tourne sur Python 3.12.16 au lieu de 3.12.10, six versions de sécurité plus tard : la clé de version, ses fichiers de dépendances, les cibles make, l'image Docker de base et le venv deviennent `odoo18.0_python3.12.16`, et son pyproject exige `>=3.12.16,<3.13` ; le verrou garde chaque paquet. Le venv d'outillage `.venv.erplibre` demande Python 3.15.2, où seule la majeure.mineure borne un interpréteur déjà présent : un venv resté en 3.14 fait refuser le démarrage à TODO, qui nomme `install_erplibre.sh`, lequel le rebâtit. Odoo 18 utilise Poetry 2.5.1 au lieu de 2.1.3, qui ne plafonne plus `virtualenv` sous la 21 qu'installe le verrou, si bien que `pip check` sort propre, et l'installation remplace le Poetry d'un venv existant dès que sa version diffère de `.poetry-version`. Le verrou d'Odoo 18 couvre aussi les dépôts extra, de 367 à 445 paquets, sans qu'aucune version ne baisse
- `image_db` est figé sur une révision au lieu de suivre `main` : un clone prend l'image de base d'Odoo 18 publiée (`odoo18.0_base.zip`), et non ce que `main` porte à ce moment
- `erplibre_info` est découpé en trois modules Odoo 18. `erplibre_info` garde les paramètres, le lanceur de scripts, la mécanique commune des runs et le redémarrage du serveur. `erplibre_info_git` porte les instantanés du code et la comparaison entre versions, et ne fait que lire git. `erplibre_info_git_fetch` porte tout ce qui écrit dans git — fetch et rebase, essai à sec et application du tirage, sauvegardes — et ne s'installe que sur un serveur Odoo lancé avec `--dev` ; chacune de ses actions est aussi refusée quand le serveur tourne sans `--dev`, en plus de l'option `erplibre_info_allow_server_actions`, du groupe Paramètres et du mode développeur. Les données existantes ne sont pas migrées : instantanés et runs repartent de zéro.
- Le code de l'image Docker, `/ERPLibre` et ses dépôts git, appartient au compte que nomme `ERPLIBRE_CODE_OWNER` à la construction, `odoo` par défaut, pour qu'`erplibre_info_git_fetch` puisse tirer depuis Odoo ; `root` construit une image qu'Odoo ne peut pas réécrire. Chaque étape qui y écrit tourne sous ce compte, sans `chown -R` qui recopierait l'arbre dans une couche de plus, et les paquets pip extra de l'entrée s'installent sous le propriétaire du venv. `script/git/repo_pull.py` vérifie avant le fetch que le dossier git de chaque clone est inscriptible, et le refuse sinon en nommant le chemin, le compte qui tourne et le propriétaire — dans un conteneur, il ajoute l'argument de construction à employer —, là où un fetch échouait sur `.git/objects` et `.git/FETCH_HEAD`
- Les images Docker d'Odoo 16 à 18 reposent sur Debian trixie au lieu de bookworm ; Odoo 12 à 15 restent sur bookworm, la dernière Debian qui ait une image Python 3.7 ou 3.8. Le Python d'une image vient toujours de l'image officielle, et non de Debian. Le wkhtmltopdf au Qt patché de bookworm s'installe sur trixie pour amd64 et arm64, chaque `.deb` vérifié contre son SHA-1 avant d'être installé, et imprime en-tête et pied de page dans un PDF. Le Dockerfile de base et celui de production ne reçoivent chacun que leurs propres arguments de construction, ce qui retire l'avertissement sur des arguments que personne ne lit, et les défauts de `docker/Dockerfile.prod.pkg` suivent Odoo 18 et ERPLibre 1.8.0 au lieu d'Odoo 16 et de la 1.6.0
- L'image Docker de production clone chaque dépôt sur le commit de son `freeze-revision` au lieu de la tête de sa branche : deux constructions du même commit d'ERPLibre portent le même code, et un projet sans gel arrête la construction avant toute synchronisation, en étant nommé. Les gels des fragments communs du manifeste que liste `conf/git_manifest*.csv` s'appliquent désormais aussi, là où seuls ceux de la version d'Odoo active le faisaient : `image_db` et les outils partagés y sont gelés, et le gel d'une autre version installée ou d'un manifeste privé reste ignoré. `script/docker/docker_build.sh --branches` construit une image de développement sur les branches, que TODO › Exécution › Docker / Podman › Construire l'image d'une version d'Odoo propose après les commits gelés, son défaut. L'image porte les modules extra, CybroOdoo et le reste du manifeste extra de la version, comme l'installation de production du TODO avec modules extra ; `--without_extra`, ou l'installation standard de ce menu, les laisse de côté ; `git_merge_repo_manifest.py --strict`, posé par `EL_FREEZE_STRICT=1`, refuse un projet sans gel, et une fusion en échec arrête désormais `update_manifest_local_dev.sh` avant `repo sync`
- Les manifestes d'Odoo 18 gèlent 110 dépôts sur la tête de leur branche, dont `queue_job`, de 18.0.2.0 à 18.0.4.1 : une base installée sur le gel précédent demande `-u` pour ses modules installés dont la version a changé, sans quoi Odoo fait tourner un code qui attend des colonnes que la base n'a pas, comme `queue_job_channel.capacity`.
- `docker-compose.yml`, que lance `make docker_run_daemon`, démarre l'image publiée d'ERPLibre 1.8.0 pour Odoo 18, `technolibre/erplibre:1.8.0_odoo_18.0_d3e5b5ad`, au lieu d'une image 1.6.0. Ses volumes sont gardés : une base créée par l'image 1.6.0 demande `-u` pour ses modules installés, comme pour le gel ci-dessus. `docker/docker-compose_odoo_18.0.yml` et sa variante selenium lancent encore l'image 1.6.0
- **TODO › Exécution › Répertoire git** s'ouvre sur la mise à jour des dépôts, puis range ses entrées en sections de cinq au plus : Dépôts, Manifeste, Forks, Branches, Pull requests, Configuration, Outils et Serveur. Une entrée de `script/todo/todo.json` va dans la section que nomme son `"menu_group"`, `"repositories"`, `"configuration"` ou `"tools"`, et sous Outils quand elle n'en a pas — comme les écrit **Ajouter une automatisation avec Claude dans todo.py**. Chaque entrée atteint sa propre action quel que soit son rang, là où une répartition numérotée pouvait lancer sa voisine dès que la configuration ajoutait des entrées
- Le manifeste d'Odoo 18 prend `OCA_ai` du fork ERPLibre, branche `18.0_dev`, gelé sur sa tête publiée, avec le `18.0` d'OCA comme amont du fork : `ai_connection` répond à un appel d'outil en échec, et `ai_connection_openai` passe la température au client. Un checkout synchronisé avant demande `repo sync` pour ce projet
- Selenium épingle PyGObject 3.58.1, qui s'importe sous Python 3.14 et accepte `Gst.init(None)`, là où 3.44.1 et 3.48 échouaient. L'installateur Debian installe `libgirepository-2.0-dev` à part et continue sans lui, comme sur Debian 12 (GLib 2.74), où l'enregistrement vidéo n'est alors pas disponible. `script/selenium/install.md` installe `requirements.txt` dans `.venv.erplibre`, laisse geckodriver à Selenium Manager et ajoute ffmpeg ; `gst`, un paquet PyPI sans rapport, est retiré
- Chaque menu du TODO montre son entrée de sortie en bleu poudre — **[0] 🔙 Retour**, le **0: 🔙 Retour** des choix d'installation et d'environnement, **0: Quitter** du choix de version —, pour la trouver sans lire la liste : en couleur vraie quand `COLORTERM` l'annonce, sinon dans la plus proche des 256 couleurs. Aucune couleur n'est écrite vers un tube, un fichier, avec `NO_COLOR` défini ou sous `TERM=dumb`, et le journal de session garde le texte nu
- `./run.sh` avec plusieurs bases propose d'abord **[0] Tous**, en orange clair : Odoo démarre sans `-d`, toutes les bases restent servies et `/web/database/manager` les liste. L'annulation passe sur **[q]**, en bleu poudre comme **[0] 🔙 Retour**, et le menu principal du TODO montre **[0] 🚪 Quitter** de la même façon. Le menu et les avertissements qui l'entourent suivent `EL_LANG`, en français ou en anglais, comme le TODO
- **TODO › Exécution › Base › Restaurer à partir d'une sauvegarde** pose toutes ses questions avant de rien lancer : garder ou non une copie `_cache_`, non neutralisée, pour la prochaine restauration de l'image (défaut non, `--ignore_cache` comme avant), neutraliser ou non, puis mettre à jour tous les modules avant la neutralisation — entre la neutralisation d'Odoo au chargement et `update_prod_to_dev.sh`, comme le fait le flux de mise à niveau — et après. Chaque question oui/non affiche son défaut, tout le texte suit la langue du TODO, et la chaîne s'arrête à la première commande en échec, là où une restauration ratée lançait quand même les étapes suivantes
- Les entrées de **TODO › Exécution** à partir de Base descendent d'un rang pour faire place à Python : Base devient `[10]` et Docker / Podman `[20]`
- **TODO › Exécution › Base › Effacer des bases de données** efface une ou plusieurs bases choisies par leurs numéros, séparés par des espaces, là où il offrait toutes les bases ou une seule. Une seule confirmation nomme chaque base (défaut non), chacune est effacée à son tour et un bilan dit celles qui restent ; une saisie qui porte un seul numéro invalide est refusée en entier, si bien qu'une faute de frappe n'efface jamais la partie valide de ce qui a été tapé
- `./run.sh`, le lanceur de production, n'impose plus `--limit-time-real 99999`, `--limit-time-cpu 99999` ni `--limit-memory-hard=0` : les limites de temps et de mémoire de `config.conf` s'appliquent désormais, si bien qu'une requête emballée est tuée et la mémoire d'un worker bornée. Une installation qui comptait sur des requêtes sans limite les pose dans `config.conf`, ou passe par `./dev.sh`. `./test.sh` lève aussi `limit_memory_soft`, pour qu'une suite de tests gourmande garde son worker
- Le lock d'Odoo 18 est rafraîchi : 63 paquets bougent dans les bornes du pyproject, dont quatre changent de version majeure — ebcdic 2, iso3166 3, python-utils 4, rpds-py 2026.9 — et oauthlib passe à 4.0.1, qui corrige CVE-2026-49272 (voir Sécurité). markdown-it-py, qu'importe `erplibre_assistant_core`, est déclaré dans le pyproject au lieu d'arriver par rich ; deprecated quitte le lock. Un venv existant suit par `poetry install --no-root`
- `script/install/install_dev_extra_ubuntu.sh`, les extras MariaDB et Docker rootless pour les
  tests, vise les versions d'Ubuntu qu'ERPLibre supporte — 24.04, 25.10 et 26.04 — et rend 1
  ailleurs. Il n'acceptait que 18.04 et 20.04, et un `fi` manquant faisait refuser le fichier entier
  par bash. Il installe désormais `uidmap`, sans lequel la mise en place de Docker rootless refuse
  de tourner. Le guide de production documente une seule section serveur Ubuntu pour ces versions
- Dans **TODO › Installation**, Entrée choisit la production au menu de l'environnement — le développement quand la version d'Odoo n'a aucun commit gelé, comme avant — et l'installation standard au menu du type ; chaque menu marque son défaut et l'affiche dans son invite. La question de l'étape système vaut oui par défaut quand quelque chose qu'elle pose manque — git, make, un compilateur C, psql, node, npm, ou le rôle PostgreSQL du compte — et le nomme, non quand tout est là. Entrée accepte désormais de saisir une identité git absente
- **TODO › Exécution** gagne **[10] Répertoire git**, qui rassemble les outils git : la mise à jour des dépôts, l'état et le stash du code venus de Code, les hooks git, `merge.conflictStyle`, l'ajout de remote et le patch, le serveur git local et l'arrêt du git daemon, encore aussi dans Process. L'ancien **[13] Git** devient **[14] Shell**, avec Starship, Claude Code et opencode ; les entrées à partir de Base descendent d'un rang, Base en `[11]` et Système en `[22]`, et le menu Mise à jour ne porte plus la mise à jour des dépôts
- Le catalogue Fedora de QEMU est 44 et 45, 44 par défaut, sur x86_64, aarch64 et s390x : 41 et 42 sont passées à l'arborescence d'archive du serveur Fedora, que le téléchargement ne lit pas, si bien que la version par défaut (42) ne se téléchargeait plus, et 43 part avec elles. Un libvirt dont l'osinfo-db précède une version se rabat sur `fedora-unknown`
- **TODO › 🩺 Bilan de santé** offre, dès l'ouverture de son menu, les résolutions des
  vérifications qui ne lisent qu'un réglage git ou des fichiers locaux — hooks git, commandes
  Claude — sans passe préalable : les hooks git que le bilan d'ouverture dit manquants s'installent
  d'un choix. Passer le gel sur HEAD et remettre des dépôts au gel traitent désormais 8 dépôts à la
  fois, sous les 10 connexions en attente où un serveur OpenSSH par défaut commence à en couper :
  16 `ls-remote` prennent 0,4 s au lieu de 2,5 s, l'affichage restant dans l'ordre des dépôts
- **TODO › Exécution › Répertoire git** : le menu de mise à jour nomme ses bascules **Passer en
  développement** (chaque dépôt suit sa branche) et **Passer en production** (chaque dépôt sur son
  `freeze-revision`), qui changent d'environnement sans nouvelle installation ; **Remiser tout le
  code** dit lancer `git stash` dans chaque dépôt du manifeste, hors du checkout ERPLibre
- Les boucles de TODO qui attendent chacune un distant tournent à plusieurs, l'affichage restant
  dans l'ordre de la liste : démarrer, éteindre et couper des VM Proxmox et rassembler leurs adresses
  SSH (4), le parcours SSH de QEMU, où un hôte éteint coûtait 10 s chacun (8), le remplissage du
  cache QEMU (4), l'ouverture des comptes IMAP du TUI mail, où un serveur muet coûtait 30 s chacun
  (4), l'identification des LLM qui répondent (8) et la lecture des plateformes au registre avant la
  construction d'un conteneur pour toutes les versions (8). Les plafonds SSH restent sous les 10
  connexions en attente où un serveur OpenSSH par défaut commence à en couper ; un `ctrl+C` ne laisse
  partir ni les adresses ni les connexions en attente. **Espace à récupérer** mesure les venvs des
  checkouts voisins dans jusqu'à 8 processus, jamais plus que de processeurs : 18 venvs en 0,46 s au
  lieu de 2,9 s
- **Addons face au manifeste** et **Branches des dépôts**, dans le diagnostic, terminent chaque ligne par `· HEAD <branche>`, la branche extraite du dépôt, en bleu poudre : un dépôt en avance sur son gel, ou une branche à 129 commits derrière HEAD, dit désormais à quoi l'écart se mesure. Un HEAD détaché n'ajoute rien, et hors d'un terminal ou sous `NO_COLOR` le texte reste nu
- `make repo_freeze` gèle aussi les dépôts déclarés seulement dans le manifeste privé de la version
  d'Odoo active, `private/manifest/git_manifest_private_odoo<V>.xml` : le `freeze-revision` de
  chaque projet va dans le fichier qui le déclare, jamais dans `manifest/`, un checkout gelé
  l'applique, et `make repo_unfreeze` le retire. Avant, un tel dépôt suivait sa branche même en
  checkout gelé. Les manifestes privés des autres versions d'Odoo restent ignorés
- Le diagnostic dit quand un écart est un écart au gel : un dépôt dont la cible locale est son
  commit gelé compte `en_avance_du_gel` ou `decale_du_gel`, avec ce commit sur sa ligne. Une ligne
  se termine par `· <n> commits non poussés` en orange quand la branche porte des commits qu'aucune
  ref distante connue n'a, comptés sans fetch. **Mettre à jour le gel avec HEAD** propose aussi un
  premier gel à un dépôt cloné qui n'en a pas, dès qu'un dépôt du checkout est gelé, et ne l'écrit
  que pour un HEAD poussé
- Le manifeste d'Odoo 18 gèle `erplibre_addons` sur la tête de sa branche `18.0`, 5 commits plus loin : il apporte les modules de suivi d'exigences et de guide DevOps, et le générateur de README bilingue des modules. Un checkout synchronisé avant demande `repo sync` pour ce projet
- **TODO › 🩺 Bilan de santé** nomme sa résolution d'un manifeste local périmé **📌 Passer en production : chaque dépôt sur son commit gelé**, comme Répertoire git › Repo, qui lance la même `make repo_configure_all FREEZE=1`, et dit que chaque dépôt du checkout va sur son commit gelé, pas seulement les périmés
- Les permissions partagées de Claude Code sont dans `.claude/settings.json` — `npm test`, `npm run build` et `rtk grep` — et `.claude/settings.local.json`, qui porte les choix d'une personne, n'est plus versionné et est ignoré. La mise à jour retire du disque la copie que git suivait : mettez la vôtre de côté avant la mise à jour et remettez-la après
- Les jeux Stream Deck et leur galerie vivent dans leur propre dépôt, [streamdeck_game](https://github.com/TechnoLibre/streamdeck_game), projet Google Repo dans `script/stream_deck/games/` (groupe `streamdeck`), qu'ERPLibre ne suit pas. `manifest/git_manifest_streamdeck_game.xml`, listé dans `conf/git_manifest_streamdeck.csv`, dirige Google Repo sur sa branche `main` quand `script/stream_deck/games` existe ou avec `git_merge_repo_manifest.py --with_streamdeck`, comme pour le mobile ; une installation gelée (`FREEZE=1`) prend son `freeze-revision`. `install_erplibre_home.sh --stream-deck` l'ajoute au manifeste local et le synchronise comme le programme du deck, puis installe le `requirements.txt` des jeux dans `.venv.streamdeck` ; un `games/` qui n'est pas un checkout est mis de côté entier dans `games.avant-repo-<date>/`, son `save/` avec lui. Les sauvegardes des jeux vivent dans `$XDG_DATA_HOME/erplibre-home/streamdeck/save/`, hors du répertoire des jeux. Sans les jeux, le menu des jeux de TODO, la galerie, `make streamdeck_<jeu>` et la passation (code 5) refusent en une ligne qui nomme `make erplibre_home_streamdeck_install` ; le programme du deck et le service n'en dépendent pas. `make streamdeck_<jeu>` est une seule règle à motif qui lance le `game_<jeu>.py` du clone par la passation, et `make streamdeck_games` liste les jeux d'après leurs fichiers : ERPLibre ne nomme aucun jeu, si bien qu'un jeu ajouté à ce dépôt ne demande aucun changement à ERPLibre
- L'extension GNOME ERPLibre Home vit dans son propre dépôt, [erplibre-home-gnome-extension](https://github.com/TechnoLibre/erplibre-home-gnome-extension), avec son historique et ses tests, projet Google Repo au même endroit, `script/gnome-extension/erplibre_home/`, qu'ERPLibre ne suit plus. `manifest/git_manifest_erplibre_home_gnome_extension.xml`, listé dans `conf/git_manifest_erplibre_home.csv` (groupe `erplibre_home`), dirige Google Repo sur sa branche `main` quand ce répertoire existe ou avec `git_merge_repo_manifest.py --with_erplibre_home` ; `install_erplibre_home.sh`, `--extension-only` compris, l'ajoute à `.repo/local_manifests/erplibre_manifest.xml`, sans rien y retirer, et lance `repo sync` sur son seul chemin à chaque exécution, avec le `repo` de `.venv.erplibre` : la base demande donc désormais git, `./script/install/install_erplibre.sh` d'abord, et GitHub ; un répertoire qui n'est pas un checkout repo est mis de côté entier dans `erplibre_home.avant-repo-<date>/` et remis en place quand le sync échoue. Son `CONTRACT.md` dit ce que chaque côté attend de l'autre ; `script/gnome-extension/erplibre_home_contract` porte la version qu'ERPLibre attend, et une version MAJEURE différente fait échouer les tests unitaires. Sans l'extension, les cibles make qui lancent un de ses fichiers refusent en une ligne qui nomme `make erplibre_home_install_extension`, qui la synchronise sans demander GNOME Shell, et `make test_full_fast` saute ses suites. Extraire une branche ou un commit d'ERPLibre qui suit encore l'extension écrit ses versions par-dessus les fichiers du checkout, les modifications non commitées perdues, et extraire de nouveau un commit plus récent les supprime : travailler sur une telle branche dans son propre `git worktree add`, et restaurer par `git -C script/gnome-extension/erplibre_home checkout -- .` ; le nouveau hook `post-checkout` de `script/git/hooks` le dit quand cela arrive
- La galerie des jeux Stream Deck n'écoute que sur 127.0.0.1, refuse un Host étranger et une requête d'un autre site, et ne sert que sa page ; ses routes qui agissent exigent l'en-tête `X-Stream-Deck-Gallery: 1`, que l'extension GNOME envoie désormais pour lancer un jeu ; l'en-tête est arrivé avec le contrat des jeux 2.0, et `script/stream_deck/games_contract` porte la version du contrat pour laquelle ERPLibre est bâti
- Le menu des jeux de TODO décrit chaque jeu d'après le jeu lui-même : `description_fr` en français et `description` sinon, lus dans son `GAME_META` sans le lancer, la première ligne de sa docstring à défaut. Les traductions d'ERPLibre ne portent plus une clé `game_<id>` par jeu : un jeu ajouté à son dépôt apporte ses propres descriptions, sans changement à ERPLibre
- Le réglage `GAMES=on|off` du fichier de réglages du deck active ou désactive la bibliothèque de jeux ; absent ou `on`, elle est active. Désactivée, le menu des jeux de TODO, la galerie, `make streamdeck_<jeu>` et le passage de relais refusent de lancer un jeu ; le programme du deck, le contrôleur et le service restent intacts
- Le sous-menu ERPLibre de l'extension est masqué tant qu'il ne liste aucun outil ; le programme du deck se lance depuis l'indicateur du périphérique
- Une installation gelée (`make install_dev FREEZE=1`, `--freeze`) fige aussi l'extension GNOME et le programme du deck sur le `freeze-revision` de leurs manifestes, que la fusion retirait ; un `repo sync` sans gel et l'installateur d'ERPLibre Home prennent toujours `main`, et le bilan de santé compare les deux clones à leur gel
- Les analyses de base (`lib_analyse`) et `db_restore` lisent la connexion PostgreSQL dans le même fichier qu'Odoo, `ODOO_RC` d'abord, puis `config.conf`, puis `/etc/odoo/odoo.conf` : les analyses n'ignorent plus `ODOO_RC`, et leurs requêtes `psql` sont en lecture seule, la connexion bornée à 10 secondes
- Les tests unitaires et les scénarios du générateur de code (`make test_full_fast`, `test_full_fast_debug`, `test_full_fast_coverage`) tournent sur un seul moteur, `script/test/lanceur.py` : chaque élément dans son groupe de processus, un délai qui arrête tout le groupe après une grâce SIGTERM, une campagne à la fois sur le serveur PostgreSQL, et un démontage qui tourne toujours, même sur un second Ctrl+C. Les scénarios gardent leurs verdicts étape par étape, et `config_testcase.odoo<V>.json` est validé au chargement, une clé inconnue refusée en nommant son entrée. Leur journal va dans `.venv.<erplibre-version>/make_test.log`, où `make test` le lit
- La couverture des modules Odoo (`make test_full_fast_coverage`) passe par `conf/coverage.odoo.cfg` et le coverage du venv Odoo, et apparaît dans l'écran de couverture comme un jeu à part
- La question de l'hôte SSH de TODO (proxy SOCKS, SSHFS) prend `~/.ssh/config` sur Entrée et n'est pas posée quand le fichier ne déclare aucun hôte. Un hôte tapé à la main peut être ajouté à `~/.ssh/config` sous un alias suggéré, montré avant d'être écrit, avec la vérification de la clé d'hôte gardée. Un utilisateur ou un hôte invalide est refusé, car un `HostName` vide ou de deux mots fait rejeter tout le fichier par ssh, et un nom que ssh résout déjà n'est jamais repris
- Le rapport de diagnostic QEMU (`Diagnostic (rapport à transmettre)`) s'ouvre sur la cause d'un déploiement échoué : la fin des trois derniers `*-create.log`, secrets masqués, les erreurs de libvirt dans le journal, les refus d'AppArmor, et le firmware que libvirt choisira probablement, avec un avertissement quand un firmware en mémoire passe avant celui en flash. `qemu.conf` est lu directement ou par `sudo -n`, sans jamais demander de mot de passe. Une fois écrit, le rapport peut s'afficher dans le terminal, sans quitter le CLI TODO

<!-- [en] -->
## Fixed
<!-- [fr] -->
## Corrigé
<!-- [en] -->

- `script/selenium/web_login.py` started without a terminal — the auto-login of the ERPLibre Home GNOME extension — no longer blocks on its final `input()` nor exits on an `EOFError` traceback that closed the browser: it keeps the browser open until its last window is closed, then exits 0; `--headless` does not wait. With a terminal it still waits for Enter, and Ctrl+C or an end of input exit cleanly
- The install launcher warns « libvirt unreachable » only when libvirt really refuses: a VM not yet started no longer triggers it, and a session opened before joining the libvirt group reaches libvirt through `sg libvirt`, or `newgrp` where sg is missing (Arch), so the VM's moving address is followed again
- An interrupted database restore (`ctrl+C`, dropped connection) still starts the erplibre service again if it was running, and the VM actions run with a terminal (`ssh -t`): sudo can ask its password, and a changed Odoo master password is no longer echoed
- The macOS installer creates the PostgreSQL role from the current account, as Homebrew's PostgreSQL runs under it, with the keg-only `postgresql@15` binaries put on the `PATH`, instead of a `su - postgres` that always failed silently, and stops with the command to type when it cannot
- The QEMU deployment form no longer crashes on `NoMatches '#label'` when a recompute lands right after the rows are mounted: a dropdown still being built is skipped and refreshed on the next pass
- The QEMU deployment form no longer crashes on `NoMatches` when it closes while its row fields are still reporting their mount: a field already removed from the screen is ignored
- F7 (main versions) ticks them again on the Proxmox deployment form: it ticked entries by their rank, while that list identifies them by distribution, version and architecture, so no VM was planned
- The VM actions of a Proxmox VM reached through a jump host connect again: ssh received two `-J` options, which it refuses before connecting, and now gets one chain, `jump,host`
- The install monitor's update action (`a`) reaches a production install: the git and Python parts went to `~/git/erplibre`, absent from a VM installed under `/opt/erplibre`, and stopped there. The directory is now read from the erplibre service
- The download cache no longer serves one Fedora release the package it kept for another: a package the new release did not rebuild keeps its name — `.fc41` in the 42 tree — but is re-signed with the new release's key, and the last six path segments dropped the release number, so dnf rejected the cached copy on its checksum from every mirror. RPM keys keep seven segments, from the release number on, which still merges the mirrors' prefixes. A store filled before this change is brought over by `--recle`, service stopped; the binary reports 0.2.18
- `script/git/git_change_remote_https_to_git.py` also changes the remote of the projects declared in the manifest lists of `conf/` and missing from the local manifest — cloned by an installer or added after the last `repo sync` — which kept their https remote; a directory without `.git` is left out
- A dry run of `script/git/repo_pull.py` no longer adds a commit to HEAD's visible history: deepening the target by one commit also moved HEAD's shallow frontier when HEAD shares that history, and HEAD's former frontiers are now put back
- `--junit` of the unit test runner reports a test whose subtest fails, as a failure or an error; such a test got no verdict and was left out
- `make format`, `ruff check` and `format_python.sh` reach ERPLibre's tooling named after Odoo again, `script/odoo/` among it: the `odoo*` exclusion matched any path component, and only the top-level `odoo<version>` checkouts are now excluded
- A QEMU desktop VM no longer holds GDM back for tens of seconds at login: `pam_motd` showed `/etc/motd` as a PAM message in proportion to its length. The login guide goes to `/etc/erplibre-login-guide`, printed by `/etc/profile.d/erplibre-login-guide.sh` in interactive login shells of an SSH session only; a server VM and NixOS keep `/etc/motd`
- An AlmaLinux or Rocky Linux QEMU VM keeps its network after the reboot that follows the desktop: NetworkManager ignored the seed's `network-config` match, so only its automatic DHCP gave an address, which the « Server with GUI » group turns off. Their seeds carry no `network-config`, as NixOS's
- Reading the dnsmasq leases no longer opens a root password prompt: the files are read directly, which suffices on a standard install where they are 0644, and only then is `sudo -n` tried, which fails instead of asking. Displaying a VM list called that path once per VM, and waiting on a VM called it every three seconds for ten minutes
- `--max_process` runs again on Python 3.10 and later: `loop=` left `asyncio.wait` in 3.10 and `asyncio.get_event_loop()` raises outside a running loop since 3.14, so the pool was not even constructible while the help still advertised the flag
- A prompt no longer writes its colon twice — the most-seen menu of the software asked « Command:: », and seven remote-deployment prompts showed a colon followed by another
- Eleven submenus now leave their segment in the breadcrumb, and navigation telemetry stops filing them as commands under their raw method name
- The three readers of `~/.ssh/config` agree on what a machine name is: an alias declared with a lowercase `host` is seen, a tab separates as legally as a space, and a negated `!name` pattern is no longer taken for a machine to connect to
- Three translation keys declared twice are gone, and a check refuses the next one: a repeated key silently overwrites the previous, which had already cost a menu label
- `anonymize.py` abstains from a unique numeric column and NAMES it in the report. A draw guarantees nothing on a unique column, and a number has no way out where text has one — appending the id carries uniqueness for text, but would change a number's magnitude. Two rows drawing the same number failed the UPDATE and, the whole run being one transaction, took the entire anonymisation with them. Without the report naming it, an identifying column stays in the clear with nothing saying so
- Restoring a backup no longer raises `AttributeError` before running the command: `_monitoring_restore` read `self._execute` where `TODO` sets `self.execute`, and both entries leading there — the local backup and the remote one — were broken. A check refuses the next one: every `self.X` that `TODO` READS must be set by TODO or by one of its bases. Searching the name across `script/todo/` did not see the fault, another object of the package setting `_execute`; it has to be searched in the classes TODO INHERITS from
- The Selenium scripts run on a Python built without `tkinter` — any server with no graphical toolkit package. That module is only needed by the vault's file picker, so it is now optional: with no `tkinter` and no configured KDBX path, opening the vault logs an error and returns, instead of breaking the import of every browser-automation script
- Dark mode works again in a private window on a current Firefox. The « Run in Private Windows » permission is granted when the addon is installed, through the `allowPrivateBrowsing` field, rather than clicked through the `about:addons` interface: Firefox refuses navigation to `about:addons` from the content context, and the chrome context demands `-remote-allow-system-access`, which geckodriver rejects through capabilities, so both routes to that checkbox are closed. A geckodriver that ignores the field installs without the permission instead of killing the session
- The « - Default » label appears again at the version and environment menus: both reads asked for a capitalised key the version file never writes, and a missing key returns nothing without a word
- The cache's « nothing in store » message is inert as a shell script, every line being a comment. Fed to an installer built on `curl … | bash`, it used to become a cascade of « command not found » that hid the real cause. Such a download now also asks curl to fail on an HTTP error rather than execute the error page
- The wait for a VM to be ready now covers the guest-agent install too. That one is launched as a DETACHED unit so cloud-init returns in seconds, and it runs an `apt-get update`: `cloud-init status --wait` said « done » while the package lock was still held, the next step burnt through its retries, and the install then ran on an index never refreshed — « Unable to locate package », a message that blames the repository rather than the lock. An update that never succeeds now says so on the spot
- A desktop install no longer waits minutes on the apt lock: the apt-daily SERVICE is stopped and not only its timer, a timer being disabled without interrupting the apt-get it already started; and the retry comes back every two seconds rather than every ten, `DPkg::Lock::Timeout` not covering the list lock at all
- Fedora VMs boot again: the firmware loads and starts their loader, then freezes without writing a byte — no console, no DHCP lease, a machine "running" that does nothing. Fedora is booted in legacy BIOS, where the same image starts its kernel; `--bios` still wins when asked
- A VM receives a hostname it can accept — an underscore, which a libvirt domain name tolerates, made it keep its image's generic name — and a timezone its own distribution knows, a legacy alias having left it in UTC
- starship installs in a VM: its installer runs as root, bounded by a root timeout, so it never reaches the `sudo -v` that sudo-rs refuses; its shell hook no longer prints « command not found », nor fails a sourced rc, when starship is absent
- Each optional tool says whether it was installed, and a GNOME extension whose download failed is no longer reported as unavailable for this GNOME
- mise, pyenv and GNOME extensions are downloaded, then run: without pipefail, `curl | sh` could neither report a failed download nor reach its fallback
- The guest-agent unit no longer ends in failure after a successful install
- The cache answers 508 to a request that targets the cache itself, instead of calling itself until it runs out of descriptors
- The cache diagnosis no longer reports a stopped service as running
- The wait for `apt-get update` is bounded by a deadline rather than by a number of attempts. An attempt fails in under a second on a held lock, but takes minutes when the cache answers 504 on every index it does not hold: sixty attempts were then worth hours of silence where five minutes were promised, and the install went on to fail on unmet dependencies
- A Proxmox guest is pinned to the same apt mirror as the rest of the fleet, written over ssh before anything downloads. The store keys its indexes by HOST, so a VM left on the default repositories of its image found none of what the cache had been filled with — offline, every one of those indexes was missing
- The cache installer accepts a bridge and a subnet given by hand. It probed libvirt first and died on « network default not found », so the workaround its own header advertised — `EL_BRIDGE` and `EL_SUBNET` — could never be reached. A machine whose libvirt network is not started, or which carries its bridge otherwise, can now lay the cache down by naming it; and when the probe does run and fails, it names both ways out
- **Deployment › QEMU cache › Install or reinstall** no longer announces « installed and started » when the installer failed. It caught exceptions only: a non-zero exit — a missing libvirt network, a build that gave way — printed the success line right under the error itself, along with the path of an authority that does not exist
- A Proxmox guest receives its guide, its timezone, its apt mirror and the cache authority again. All four go by ssh and used to start as soon as an address was known, while cloud-init was still creating accounts and keys: they failed together, and the VM was born in UTC, guideless, without the authority and on its image's repositories. The deployment now waits for the machine to answer ssh — five minutes at most — and says so when it never does, rather than failing four times in a row
- The cache no longer serves a repository index newer than the signature that announces it. Offline, each object came out with its own date: an index refreshed on Saturday under a Friday `InRelease` made apt fail on « File has unexpected size » or « Hash Sum mismatch », and the install stopped on unmet dependencies — a message that blames the repository, never the cache. The comparison is made on the upstream `Last-Modified`, never on the storage date, which is renewed on every hit
- The refusal to copy the cache to another machine names the gesture that lifts it, and that gesture is not entry 1 — entry 1 installs the cache HERE, so following it reinstalled the host that already had one while the target stayed empty. Three situations were reported as a single « no cache installed »: an ssh link that never ran the probe, a target carrying no cache, and a target whose cache lacks its service account. Each has its own message now, and the missing-cache one lists the steps to run ON the target, the two ways past an installer that reads the « default » libvirt network included — start libvirt, or name the bridge, a stopped libvirt making it die on a network that exists. The steps also name the branch to put the target on, read from this host: the installer is a file of the repository, so a machine left on another branch answers « no such file », which looks nothing like a missing cache. A fourth case is checked before a single byte leaves: sudo asking for a password on the target, which no terminal can answer since the store itself occupies ssh's standard input — the message gives the ticket to obtain there first. The arrival is asked for the privilege ONCE, `tar` and `chown` under a single invocation. Where sudo there wants a password, the entry offers two ways out instead of failing: the one-off sudoers line that allows it, or a two-step mode — the store is sent into the target's own account, which needs no privilege at all, and a printed command extracts it from a terminal there, where a password can be typed. That mode needs twice the store on the target, checked before a byte leaves, a cache holding only already-compressed packages and git archives. The guide carries the same section
- The Proxmox VE deployment form checks the cache before cutting the network, as the libvirt one already did: what the store lacks, no cut VM will read, and the failure used to land an hour later, at the desktop step — a message that blames the repository, never the cache. F5 again means going ahead anyway. Both forms now share a single verdict instead of two copies of it, which would have drifted apart at the first adjustment
- The cache keeps its repository indexes when a mirror list rotates. An index published under the hash of its content — `by-hash/SHA256/…` — was stored under a key carrying the host, so the same bytes served by a second mirror were fetched again; offline they were simply missing, and the install failed on files the store already held, with a message that blames the repository. Such an object is now keyed by its path alone, its name BEING the checksum of its content
- The cache diagnosis no longer reports « no redirection rule is posted » when it simply could not read them. On a host whose sudo asks for a password, `sudo -n nft` returns nothing, and that silence was read as an absence of rules — sending the operator to reinstall a cache that was redirecting correctly. The reading now carries a third state, « cannot tell », marked with a dot rather than a cross, exactly as the upstream-cut reading already did
- A lifted cut gives the upstreams their chance back at once. The service remembers, for a short while, which upstreams just failed to connect, so that an offline install does not pay the connection delay hundreds of times; nothing told it the cut was over, and the first requests after the lift fell back on the store while the network was already back. The lift now touches a witness file inside the store, which that memory consults — there is no channel at all to the running service
- Before cutting, the form also warns about what no index can reveal: a package the deployment lays down OUTSIDE the watched thread — the guest agent, installed by a detached unit whose failure surfaces nowhere — and the git repositories declared by the manifests that have no mirror yet. A held suite index was enough to call the cache complete while not one byte of that package had ever crossed it; and a git negotiation is never stored, so a repository without a mirror simply cannot be cloned once the network is gone
- The mirror warning counts only the repositories of the Odoo version being deployed. It used to add up every manifest in the repository — the deprecated one included — and announced 170 missing mirrors where a real Odoo 18 deployment meets four: an alarm that fires for nothing is one that stops being read. Filling the mirrors still takes every version ahead, which is its purpose
- A host banned from decryption on a burst of transport errors gets another chance. Three failed handshakes in a row put it in an opaque tunnel, and a tunnel never consults the store: a distribution mirror condemned by a few corrupted records sent all its traffic back upstream, including the hundreds of objects already held for it, until the service was restarted. A TLS alert still bans for good — the client looked at our certificate and refused it — but a repeated cut is only a suspicion, and it reopens after ten minutes
- **Deployment › QEMU cache › Git mirrors** fills the base of the active Odoo version, or its extra modules, on their own — beside the full fill of every manifest, which takes hours. Each list shows how many repositories it declares and how many still lack a mirror. What a deployment clones is now read with the manifest merge's own rule and lists, so the extra modules, installed only on request, and the mobile project no longer count: the offline warning announced four missing mirrors that a default Odoo 18 install never clones
- pip's PEP 658 metadata — the `.whl.metadata` file fetched before each wheel — is served from disk. The name ends in `.metadata`, which no rule knew, so each file was taken again on every install: 178 of them on a full ERPLibre install. Copies stored before this change are not reached again; the next online install refills them
- The timezone a deployed VM inherits from its host is translated to its canonical name. Ubuntu 24.04 cloud images no longer carry the legacy aliases — `Canada/*`, `US/*`, `Asia/Calcutta` — moved to a `tzdata-legacy` package they do not install: cloud-init refused the zone, the VM stayed on UTC, and the only sign was cloud-init reporting an error, the offset showing up in timestamps long afterwards. The alias table is the host's own `tzdata.zi`, not a copy kept in the code
- `make` looks for bash instead of assuming `/bin/bash`. That path does not exist on NixOS, where the shell lives in the store, and make stopped before running any recipe — including the one that installs what creates that path. Elsewhere the resolved shell is the same one as before
- The locale and the keyboard a deployed VM is given now apply on Debian, where both silently failed. A locale is generated from `/etc/locale.gen` and nowhere else, so `update-locale` refused one that was not there and the VM stayed on C.UTF-8; the keyboard module ends on a `console-setup` the genericcloud image does not carry, so `/etc/default/keyboard` — the file localed and X read — is written directly instead. Every Debian deployment used to print `cloud-init: status: error`, and a word that always shows warns of nothing
- A Proxmox VE VM deployed from the QEMU menu no longer ends its first boot on `cloud-init: status: error`: it starts from the same Debian genericcloud image, without `console-setup`, so its keyboard is written to `/etc/default/keyboard` as on Debian
- A guest with no per-file trust anchor is taken out of the download cache instead of being intercepted without one. Interception is transparent and covers the whole bridge, so a VM given no authority still fails every HTTPS download on « self-signed certificate in certificate chain » — and on a declarative system placing the authority comes too late, the first rebuild being the first download. On a Proxmox host it is the HOST that is exempted: a nested guest leaves masqueraded behind it and the bridge never sees its own address. Measured from inside the guest: code 000 and SSL verification 19, then 200 and 0. Without it the package manager fell back to building 564 derivations, whose sources failed for the same reason
- NixOS learns the download cache's authority WITHOUT a rebuild, so it is no longer taken out of the cache — which used to close offline deployment to it, the store being the only source there and an exempted VM having none. It has no per-file trust anchor and /etc is generated read-only, while a declaration would come too late, the first rebuild being the first download. The authority is therefore POINTED AT, consumer by consumer, through the environment — and the environment is lost at three boundaries the four imperative families never meet. nix-daemon is socket-activated and sees no session: a drop-in under /run/systemd/system, a tmpfs writable where /etc is not, reaches it. sudo wipes it, and root's nix talks straight to the local store rather than the daemon, downloading on its own: `Defaults env_keep` carries the variables across, visudo being reached through the system profile since cloud-init's PATH there holds no sudo. And the ssh session opens one second before cloud-init writes the bundle, so the exports live inside the wait for it rather than at the head of the command. The bundle concatenates the system authorities with the cache's, giving the cache's alone would stop trusting everything else. Checked on a fresh VM with upstream CUT: nix-shell realises from the store; and with the cache intercepting, a complete install ends with no certificate refusal
- Odoo answers from outside a NixOS VM. It listened on 0.0.0.0:8069 and replied locally, but NixOS enables a firewall by default where none of the four other cloud images does: the host received nothing — not a refusal, silence until the timeout — and the monitor declared Odoo absent on a machine where it was running. Measured from the host: 000 after 12 s, then 303 in 9 ms
- ERPLibre runs as a service on NixOS. The install ended by writing a unit into `/etc/systemd/system`, generated from the store and mounted read-only: it returned 1 at its last step, after the clone, the venv and an Odoo start had all succeeded. The unit is now declared by the module; its interpreter comes from the store, `/bin` being an envfs FUSE mount that systemd does not see when it resolves the executable; and its PATH carries bash, whose absence stopped `run.sh` before Odoo
- What a declarative system must declare, and the four others receive free from their cloud image: xmlsec1, without which Odoo refuses to install auth_saml, a module of the addons path; parallel and shfmt, called by bare name; growpart, absent from the whole system while the disk grow is written « … || true » and returned 0 without growing anything; and the guest agent, which came from the image rather than the repository, its unit PATH lacking findmnt so that guest-exec died with 127 on its first line
- The connection guide is displayed on NixOS. Deployment writes `/etc/motd` everywhere and relies on pam_motd to show it — true of the four cloud images, false here, where sshd reports « printmotd no » and the PAM stack holds no pam_motd: the guide was written, complete, and nobody read it. It also gains a NixOS block naming the trap it exists for — `/etc/nixos/erplibre.nix` is rewritten by `make install_os`, and declarations added there vanish without a word
- « make db_drop_all » no longer announces databases as dropped that were not. It built a parallel command, discarded its exit status and printed the list; the case is reachable as soon as parallel is missing from the PATH, and the operator moves on believing their databases are gone
- A download cache mirror refused for lack of space names its threshold and its measurement. It echoed a field every ordinary caller leaves at zero — « less than 0 B free on disk » announces no threshold and does not say what was measured
- A downloaded image is checked against the sum its publisher ships, for every distribution that publishes one and WITHOUT asking. The check existed behind a flag and for Ubuntu only, so the other images arrived with nothing looking at them. Six now enter, read off the repositories rather than guessed: Debian publishes sha512 where everything else is sha256, the RHEL families name the file « CHECKSUM », Rocky writes the BSD form, and Arch and openSUSE ship a sum per image. An unreachable sums file no longer stops a deployment — that is an availability failure — while a mismatch still stops everything and removes the image
- The locale a deployed VM is given applies on NixOS. cloud-init applies it through locale-gen and update-locale, absent there, and the VM kept the distribution's default — « fr_CA.UTF-8 » asked for, « en_US.UTF-8 » obtained. Both it and the timezone are declared by the module now, and neither is imposed on a NixOS one already had
- The connection guide fits an 80-column terminal even on a VM carrying its tools and a desktop, where it rendered 103 columns wide: the frame overflowed, the terminal wrapped wherever it liked, and the two-column alignment — the only thing making the guide readable at a glance — was lost. A gloss now wraps under its column, and moves below its command when that command leaves no room. The layout carries the rule, not the length of the texts, which would have held only until the next tool
- A VM deployed offline gets its cache variables before its installation starts. « cloud-init status --wait » returns as soon as cloud-init declares itself in error — an accessory module suffices — while its final stage is still writing the authority, `/etc/environment` and the sudoers file; a session opened in that second lived without them, and an install run by sudo then rejected the cache certificate. The deployment now waits for the cloud-final unit, and only its « activating » state, that unit being a oneshot that stays active once finished
- Repository metadata an RPM distribution names after the hash of its content is served from disk like a package, and a range request on a file the cache does not hold fetches the whole file in the background, once per key. Such an index of tens of megabytes was taken whole on every install — about 110 MB per VM on a RHEL family system — and dnf, which fetches its zchunk metadata by ranges, got a « 504 » with upstream cut, no range being stored
- A VM deployed offline no longer waits for a time synchronisation that cannot come. An image that enables `systemd-time-wait-sync` holds `time-sync.target` until the first NTP answer, and cloud-init's final stage is ordered after it: with no reachable time server, that stage never ran, nor the ssh host keys it generates, and the VM reached its login prompt without ever answering ssh
- The download cache no longer re-fetches a package it already holds because a mirror files it under another path. A mirror prefixes the path as it pleases — « /rocky/10.2/… », « /mirror/rocky-linux/10.2/… », « /pub/archive/fedora/… » — and the whole path gave two keys for the same bytes: over a log of 7099 delivered names, 1124 lived under several paths and 3.18 GiB went back upstream for nothing. Only the last six segments count now, empty ones falling with them. Six is the smallest collision-free bound: a Debian path carries exactly six, so five would serve Ubuntu's package for Debian's, which bears the same name for other bytes. Pacman packages stop at four, their paths being shorter than the common bound, which drops the mirror's prefix and keeps the repository name. A store filled before this change is brought over by `--recle`
- A kept image that has gone stale is fetched once more instead of ending the deployment. A distribution's « latest » directory moves with each point release and the published sum stops describing the image on disk, with no byte corrupted: the check deleted it and exited, losing a whole campaign — three VMs — to a staleness one download repairs. A second mismatch is on freshly downloaded bytes, stops everything and deletes the image; called with no mirror list, and for unreachable sums, nothing changes
- `long_test/qemu_cache.py` no longer fails a campaign where the cache served everything. A URL counts as « already seen » only if the first VM obtained its bytes: one package lives under two paths depending on the mirror, and the first VM can get a « 504 » on one — upstream judged mute — then be served from disk by the other, so nothing was stored under the first path and the second VM's honest download was counted a fault. A missing status counts as delivered, older logs not always writing it, and the new-files line names both of its causes instead of blaming Arch whatever the system measured
- An interrupted image download resumes on the same mirror, three attempts, by a `Range` asking for the rest, instead of throwing away what it received: a VM image weighs half a gigabyte, and a truncated `.part` used to send the reader back to a hand-typed `curl -C -`. A server ignoring the Range returns the whole file, and the transfer restarts from zero rather than doubling the bytes already there
- The cache's certificate variables name a bundle only when the file exists. A recent Fedora lacks `/etc/pki/tls/certs/ca-bundle.crt`, and pointing pip at a missing path made it refuse EVERY download, including what has nothing to do with the cache. None found writes no variable, and pip keeps its own certificate set
- `make version` names both Pythons, Odoo's and the tooling's. A bare label suggested the repository had one, and the figure shown was not that of the venv the reader works in
- `make` no longer launches a `.venv.erplibre` built on another machine, such as a checkout mounted over the network, which died on « No module named 'encodings' ». `install.sh` reads the interpreter's version by running code: `python -V` answers before the standard library loads, so it vouched for an interpreter that could not start. Such a venv is now reported as built elsewhere, with the command that rebuilds it
- Dependabot no longer opens pull requests against the frozen requirements of Odoo 12 to 17: its security updates scan `requirement/` as its own directory, which the exclusions did not cover
- `poetry_update.py` stops on a missing `pyproject.toml` with the command that creates it, `make switch_odoo_XX` for the active version, and offers to run it then restart when launched from a terminal
- `poetry_update.py` runs Poetry in the Odoo venv even from a shell under `.venv.erplibre`, whose Python made it fail on « InvalidCurrentPythonVersionError »
- `poetry_update.py` skips requirements and manifests under a `doc`, `docs`, `example` or `examples` directory: an example file declaring a loose `>=` no longer moves a dependency for the whole environment
- `docker_build.sh --odoo_<N>` builds the version it is asked for. `--odoo_15` produced an Odoo 18 image under the 15's name: the catalogue was read with a bare `python`, absent from Debian without `python-is-python3`, and the image base pinned `ODOO_EXEC_BIN` to `odoo18.0`. An unknown version now stops the build
- Building a commit not yet on the public repository stops at once and names the `git push` to type, instead of failing after the whole clone on « reference is not a tree ». An unreachable repository does not block the build
- The production image compiles pykcs11 with the `PyInt_FromLong` alias that `install_locally.sh` already gives the host: SWIG 4.3 dropped it, and the Odoo 14, 15 and 17 images stopped at `poetry install`. A test fails if the two definitions diverge
- The Dockerfiles write `ENV key=value`: buildkit no longer warns about the legacy form at every build
- Unit tests no longer reach the host that runs them: a real `sudo virsh` that asked for a password where libvirt needs root, `ssh` and `~/.ssh/config` read by the Proxmox form tests, the UUID of a real domain written into a long-test report, an `input()` that blocked whenever the suite ran from a terminal, and the Proxmox install script played against the host's own Debian tools, name and address. Three compose-screen tests also stop running ten times each
- A unit test that replaces `PATH` with the system directories must stub `sudo` in the function that builds it, and a guard test refuses the one that does not: without it, the script under test reached the real `sudo`, asking for a password or running as root on a `NOPASSWD` host
- The unit suite passes in a fresh clone, without `.odoo-version`: the migration tests fix the version, and the two that check the file is read say they are skipped
- `make doc_markdown` stops at the edge of this repository. It also regenerated the documentation of `mobile/`, a separate repository with its own generation, and so wiped a section written directly into one of its generated files
- The unit suite passes on a host without adb, without the Google Repo addons or the state of an SMS demonstration, on a host that is itself a libvirt guest and on one without cloud-init: the SMS and modem tests build a throwaway checkout and feed canned `ip` answers instead of reading the machine, and no longer write a softphone account into `private/`. The USB pairing tests no longer send real `pm grant` and `am broadcast` commands to a plugged-in phone, the mail account test clicks the OAuth button once its scroll has stopped, not mid-animation, and the modem console test no longer loses a quick click on ⟳ to the button's press effect — both failed or passed with the host's load
- A failing file's tail, as the unit test runner displays it, ends on unittest's verdict: the test's own prints, flushed at exit, used to bury the error under them
- Restoring an image from `image_db/` measures the room it needs, uncompressed and quota included, and extracts into the user cache when `/tmp` falls short, instead of stopping on « Disk quota exceeded »
- A restore that leaves an empty database — psql returns zero even when every statement failed — is refused, and an empty cache or source is refused before the target is dropped, instead of being copied silently by the clone
- Creating a CRM lead with an e-mail, from the website form for instance, no longer raises ModuleNotFoundError on Odoo 18: `dnsq`, which flanker imports to check the MX, is installed
- The Odoo 18 venv no longer prints an AttributeError from extendable-pydantic at every Python start: pydantic stays below 2.14, which removes the internal function it reads
- `poetry_update.py` evaluates the `python_version` markers of manifest dependencies and reads ranges such as `>=1.7.1,<2.9.0`: a manifest's pin no longer overrides the ERPLibre one, and a range no longer stops the script. `oauthlib<4` and `pylint<4.1` keep the Odoo 18 resolution solvable
- Odoo 18 installs on s390x with every supported system: orjson's Rust 1.95 or later comes from rustup when the distribution's is older, on apt, dnf and zypper alike, with no false error beside the distribution's Rust
- pynacl and pykcs11 build again where they compile: the SWIG alias moves from a `-D` whose parentheses broke autotools Makefiles to a header forced by `-include`
- Swap works on a btrfs root, as on Fedora and openSUSE, in a dedicated NOCOW subvolume; an active swap is left alone, and when memory already suffices the step says so instead of blaming the disk
- `poetry install` no longer fails at random on a deleted `_virtualenv.py`: the packages Poetry brings into the venv are first aligned on `poetry.lock`, the dependencies of their new versions included, and a venv left incomplete is repaired
- An install whose `poetry install` failed resumes on rerun: the background repo sync is stopped as a whole and keeps its log, and `--install_dev` requires `odoo-bin` and a recorded successful install. A first install is no longer reported as resumed
- QEMU: Debian VMs installed through debian-installer trust the download cache's authority, so their clone no longer fails on TLS; Fedora s390x VMs no longer show a failed systemd-firstboot at every login; a deployment takes or generates the SSH key before creating any VM, instead of probing for 20 minutes then failing on « Permission denied »; the emulation note shows only under emulation; the cache log names an unreachable upstream instead of reading as a cache outage
- The install monitor ends the install of a VM that stopped answering within about three minutes: its SSH sessions send keepalives instead of waiting on a dead connection for the system's TCP timeout, over two hours
- The Odoo 18 venv receives `websocket-client`, without which every browser test raises SkipTest: the 18.0 pyproject declared it under a `[poetry.group.dev.dependencies]` table, missing its `tool.` prefix, that Poetry ignores without a word. It is now a main dependency, pinned to 1.8.0 in the ERPLibre requirements so that `poetry_update.py` keeps it
- A new install no longer fails in `repo init`: the `update_manifest_*` scripts give it a branch, the checked-out one or a branch containing a detached HEAD, never a commit, which `repo init` cannot resolve on an empty workspace; the production script also passes its manifest
- The Docker dev mode syncs the mounted checkout through `update_manifest_local_dev.sh`, puts `odoo-bin` on the `PATH`, and starts Odoo on a configuration carrying the checkout's `addons_path`; it ran `repo init` on a manifest that no longer exists and started on the image configuration anyway
- The local git server serves the frozen commit: a clone detached on its freeze no longer has its same-named local branch checked out when that branch sits on another commit, and the commit is pushed under the branch name instead
- A QEMU install is reported a success only once Odoo serves: the remote command connects to PostgreSQL as `db_user`, then waits up to 600 s for `/web/login`, and fails with the log tail on a refused connection, repeated 5xx or a service that stopped or loops
- Odoo 12 compiles its SCSS bundles again: `libsass` 0.17.0 replaces 0.12.3, which has no Python 3.7 wheel and, built by a recent GCC, missed a symbol at import
- TODO reads the Odoo port from `xmlrpc_port` as well as `http_port`: kill by port no longer crashes on a `config.conf` written by `generate_config.sh`, and the HTTP warm-up knocks on the configured port
- QEMU: VMs deployed together download their shared base image once; the others wait and reuse it, instead of each pulling it in full into the same `.part` and failing on « No such file or directory » when the first one renames it. A stale cached image is likewise fetched again once, not once per VM. A transient network error (timeout, dropped connection, HTTP 5xx or 429) is retried on the same mirror after 5 s then 10 s, resuming the partial file
- The Linux installers create the PostgreSQL role through `sudo runuser -u postgres` and stop when it fails, instead of hiding the error: `su - postgres` is refused on Arch, whose postgres account is locked, and the install then reported success while Odoo answered « Internal Server Error » on every page for lack of a role. `sudo -u postgres` would ask for postgres's password under openSUSE's default `targetpw`
- Every package install from TODO refreshes the indexes first — `apt-get update`, `zypper refresh`, nothing for dnf — and installs nothing when the refresh fails, instead of failing on the empty indexes of a fresh system. On Arch the refresh is `pacman -Syu`, a full system upgrade: it is announced and runs only on a typed yes
- Choosing production in TODO's installation now checks out the frozen commits on a version already installed: the install found nothing to do and skipped the repo sync, leaving the repositories on their branches. A local manifest whose mode differs from the one asked requires the sync, both ways
- The Linux installers promote an existing PostgreSQL role that is not a superuser, instead of taking it as ready and letting Odoo fail later on creating its database; a refused promotion stops the install with the command to type
- The install monitor's database restore checks the VM is still the deployed one (UUID, row not deleted) before the confirmation and again before running, and re-reads a local VM's address from libvirt: on a session reopened later it could reach another machine that took the address. Relaunching detects the whole first install still running, not only `make`; a refused recreation no longer stops the launchers first; a second monitor no longer adopts a stale entry
- QEMU: a stale base image is replaced in place once the new one is complete and checked, instead of being deleted first under a VM converting it; a lock file owned by another user still locks, read only; a TLS failure or an invalid URL is no longer retried as if transient
- In the QEMU and Proxmox deployment forms, F4 and the row buttons pressed during an undo or redo change the VM they were pressed on, found by its key, not whichever VM holds that row in the restored plan
- `script/poetry/poetry_update.py` puts the pyproject back and exits with 1 when `poetry add` is refused, where it exited 0 and left the pyproject emptied of its dependencies, the lock no longer matching it
- Installing an Odoo version already marked installed reinstalls when its venv is missing or holds a Poetry other than the declared one: the installation answered « Nothing to do » after a change of Python or of Poetry, kept the old venv and left `.poetry-version` behind
- The Docker image's tooling venv installs `click`: `script/git/repo_state.py` imports it, so every snapshot of `erplibre_info_git` failed inside the container. The build now imports `repo_state` and `repo_pull` once the repositories are synced, wherever the `erplibre_info` modules are cloned, and stops when a requirement is missing
- **TODO › Execute › Update › Upgrade Poetry** keeps `./poetry.lock` a link to the lock of `requirement/`: it erased both locks, so Poetry wrote a real file at the root and the two diverged until the next version switch. It then offers to install the new lock in the Odoo venv, or prints `EL_PHASE=poetry ./script/install/install_locally.sh` to run later, and offers nothing when the update failed
- `script/docker/docker_build.sh` stops when `docker_update_version.py` fails, where its check read the status of a variable assignment and never fired
- The filestore check after a database restore no longer reports half an Odoo 18 backup as never landed: the backup carries, under `filestore/checklist/`, one empty marker per attachment for Odoo's filestore garbage collector, which the check counted as expected files. A complete restore of the Odoo 18 base image now reports all its files in place; a nested or truly missing filestore is still reported
- The Docker image warms its database registry up before the first visitor: the entrypoint starts `script/odoo/warmup_http.py` beside Odoo, as `run.sh` does, and the probe now sends one request per prefork worker, since each worker loads its own registry — `run.sh` gets that too. A first visit no longer pays tens of seconds on a migrated database. `ERPLIBRE_DISABLE_WARMUP_HTTP=True`, `--no-http` and `--stop-after-init` skip the probe
- `docker stop` shuts Odoo down gracefully in about a second: Odoo is now the container's PID 1 and handles SIGTERM itself, where the shell in PID 1 ignored it and the container was killed after the 10 s timeout, with code 137. The container exits with Odoo's status, where a successful `--stop-after-init` or `UPDATE_ALL_DB` run ended in 1
- `script/database/download_remote.sh`, behind **TODO › Execute › Database › Download database to create backup (.zip)**, keeps only a complete zip at the chosen path. Odoo answers a refused backup — unknown database, wrong master password — with HTTP 200 and an HTML page, and a transfer cut by a worker limit or a proxy ends without error, Odoo sending no Content-Length: both landed under the final name, announced as complete. The download now goes to a temporary file, renamed only once the zip's central directory and its `manifest.json` are there; otherwise it exits with 1 and the server's reason or the size received, and a file already at the path stays untouched. A missing or read-only directory is refused before the request, and curl's code 23 points at free space
- The nginx templates of `script/nginx/`, Odoo 12 to 18, give `/web/database/backup` its own location, which spools the whole backup to nginx's temporary directory, up to 20480m. Past the default `proxy_max_temp_file_size` of 1024m, nginx stopped reading Odoo while the client lagged; a pause of over 2 s made the Odoo worker give up on its socket timeout, and a backup over 1 GiB arrived as a zip cut short, with no error. That directory (`/var/lib/nginx/proxy` on Debian and Ubuntu) needs as much free disk as the largest backup, and the Odoo 18 SSL location keeps the HSTS header and the secure session cookie of the others. An nginx configuration already deployed needs the same block added
- `script/database/db_restore.py` extracts a large image where there is room: an image named with its `.zip` suffix was looked up as `.zip.zip`, so the fallback off a quota-bound tmpfs never ran and the image filled `/tmp`. The need counts page rounding, the extraction moves to disk unless the fallback has even less room, and an out-of-space error raised by the extraction prints the exact command to rerun with `TMPDIR`. A failed restore drops only the database it created, so an empty `_cache_` database is no longer cloned by the next run, and Ctrl-C stops Odoo
- `script/database/db_restore.py` runs safely side by side: `--clean_cache` and the drop of the target database take the name's lock and reread the list under it, where a second restore to the same database failed on "already exists"; `x` and `x.zip` share one cache, a path is restored without any, and its checks see it. Its psql calls are bounded, 10 s to connect and 60 s per statement, in read-only transactions, where a server that never answered blocked the restore without end
- The config generation of `--from_backup_name` stops when the backup lists no known repository, the config left as it was, where it kept only the client addons and every community module turned "not installable"; the list now holds repository paths only. In TODO, `generate_config.sh` runs only when that filter succeeds
- `script/selenium/web_login.py` waits up to 60 s for the login to succeed or be refused, where it checked after one second and retried another account on a button still loading. Chrome opens at 1366x768 when headless or on a grid node, where Odoo folded its status bar at 780x580, honours `--headless`, finds its driver without webdriver_manager, and no longer receives Firefox's extensions
- In **Restore from backup**, **[1] By file name** asks for the name of a backup in `image_db/`, with or without `.zip`, and asks again for a missing one, where it passed `1` as the image; leaving the file browser without a choice restores nothing. Answering `non` to the neutralization refuses it, where only `n` did. In the `./run.sh` database menu, a choice with a leading zero such as `08` is read in base 10, where bash read it as octal and the menu stopped on an error
- **[0] All** in the `./run.sh` database menu no longer sends the warmup probe: with no database chosen, each of its requests, one per worker, landed on the database selector and filled the log with errors, with nothing to wake
- `script/database/db_restore.py` names a permission denial on the image archive, where it reported the archive missing and Odoo answered "Not a zipped dump file": a directory the restoring account cannot traverse hides the file from `os.path.exists`, and Odoo swallows the read error. The message names the blocking directory or file, its owner, group and mode, and the command that fixes it — `sudo chown`, or `chmod` when the account already owns it —, before the master password when the archive must serve and before Odoo reads it otherwise. A missing archive is reported as before, and a `_cache_` clone still needs no zip
- `script/config/setup_odoo_config_conf_devops.py`, run by **TODO › Execute** to configure queue_job and by `make robot_libre_pre`, keeps the queue_job channels already declared in `config.conf`, where it always replaced them with `root:<CPU count>`: it looked for the `channels` option in the wrong place
- `repo init` no longer stops an installation on a question. The colour question is answered in
  advance as `y` would (`color.ui = auto`, written to the git config repo reads, an existing choice
  kept). Without a git identity (`user.name`, `user.email`), **TODO › Install** offers to enter and
  confirm one after the system-step question, when the rest of the installation is interactive; declined, `repo init` runs without a terminal on its
  input and asks nothing. `--config-name` passed to the manifest scripts still asks
- Odoo 18 websites read the cookie bar consent again under Werkzeug 3.1.9, which drops the bare JSON cookie the website writes: after **Accept all**, third-party iframes such as videos no longer stay blank, and a cookie value that is not JSON counts as no consent instead of failing the page with an HTTP 500
- Odoo 18 sends the login, password and email change notices in the language of each notified user, not in that of whoever made the change, and an email change notifies only the user whose address changed
- With `login_user_detail` installed on Odoo 18, XML-RPC calls answer again: the credential check read an HTTP request XML-RPC never binds, and failed every call with `object is not bound`
- The wkhtmltopdf `.deb` is installed by `apt-get install ./<file>.deb` rather than gdebi, which leaves the dependency list: under sudo-rs, the default sudo of Ubuntu 26.04, gdebi run with its input on a terminal and its output in a pipe — the system step launched by TODO — stopped on a terminal signal and never resumed, with or without the non-interactive mode
- **TODO › Install** is translated — the q, w and m entries, the version labels, the system and PyCharm questions — and its yes/no prompts show `(y/N)`, Enter meaning no, where they showed `(Y/N)`
- `./todo.sh` and `make` no longer stop on a GitPython traceback when git is missing: `install.sh` offers to install it with the system's package manager — apt, dnf, pacman, zypper or Homebrew, Enter meaning yes — then goes on; without a terminal it prints the command, and in non-interactive mode it installs git without asking. On NixOS, or with no known package manager, it says how to add git
- `doc/MIGRATION.md` runs the Odoo 12 to 13 and 13 to 14 upgrades from `odoo13.0/OCA_OpenUpgrade` and `odoo14.0/OCA_OpenUpgrade` with the Odoo 13.0 venv, as `todo_upgrade.py` does: its commands pointed at `script/OCA_OpenUpgrade`, which the manifests no longer clone, and ran `odoo-bin` with the tooling venv, which holds none of Odoo's dependencies
- Debian 13 VMs deploy again, servers included: Debian no longer publishes its `genericcloud` image for 13, and that download — Proxmox VE 9's with it — answered 404. Debian 13 takes the `generic` image; Debian 12 takes it for a desktop and keeps `genericcloud` for a server, a kernel without a display driver that leaves GDM no screen. The cached image name carries the variant, so a server image is never reused for a desktop
- A GNOME desktop (`--desktop`, or the desktop column of the deployment forms) installs and opens a session on Debian, Fedora and Arch, as on Ubuntu, from the VM's QEMU console. GNOME 49 and later is Wayland-only and no longer runs under xrdp or TigerVNC: a GNOME VM gets GNOME Remote Desktop on RDP 3389, with the account's login and password, and xrdp only where GNOME predates its system mode (Debian 12); Cinnamon keeps xrdp and TigerVNC. RDP is announced only once its state is read back, `grdctl --system` answering 0 whatever happens; otherwise the deployment says so and the console stays the way in. Fedora installs its Workstation environment without firewalld, which closed 3389 at the next boot, and stops when no environment installs; Arch upgrades fully before installing, or stops; the mobile tools are no longer offered on Debian, which has no matching JDK
- A desktop VM gets at least 4096 MB of RAM, in the command line, the deployment form and the Proxmox VE form, and the plan shows it: the catalogue minimum, 1 GiB on Debian and Arch, 2 GiB on Fedora, does not hold GDM, a software-rendered GNOME Shell and the ERPLibre build. A desktop is offered only on a distribution that installs one: a NixOS VM stays a server instead of failing
- The connection guide restarts the desktop with `sudo systemctl restart display-manager`, right for GDM and LightDM alike, where `enable --now gdm` did nothing on Debian and was wrong for Cinnamon. It says how to reach the desktop — RDP 3389 through an SSH tunnel, VNC 5901 for Cinnamon on Arch — and names `gnome-extensions-app` on Fedora, which has no Extension Manager. The tunnel menu no longer labels VNC 5901 as Arch's port: Arch GNOME answers on RDP 3389
- Updating the venv of an Odoo version that is not the active one, from **TODO › 🩺 Healthcheck** or
  the Python menu, no longer stops TODO on `FileNotFoundError` for `.venv.<version>/bin/poetry`:
  Poetry and the venv are given by absolute path to the temporary project it runs from, and a Poetry
  that cannot start is reported with the system error
- `addons_path` in the generated `config.conf` holds each path once: a manifest that declares `odoo<version>/addons/addons`, which the header of `generate_config.sh` always writes, no longer lists it twice in every regenerated configuration, and a repository or an extra path given twice is written once. With `ignore_odoo_path`, which empties the header, the declared path is kept
- `script/test/requirement_report.py` records the verdicts of the deck program's tests, run from `script/stream_deck/deck/tests/` by `run_unit_test.sh`, under the deck repository's name, `erplibre_streamdeck:tests/…`, the reference the requirement registry cites: they no longer stay without a verdict
- QEMU VMs boot UEFI from a flash firmware (`loader.type=pflash`): with the `ovmf` packages that ship an AMD SEV or Intel TDX descriptor sorting before the ordinary one, libvirt picked that in-memory firmware, virt-aa-helper rejected its path, the AppArmor profile failed to load, and `virt-install` failed leaving a disk without a domain, reported as an orphan by the next deploy
- `deploy_qemu.py` runs `apt-get` and `dpkg` with `/dev/null` as input and `apt-get` without a pty: `apt-get` restoring the terminal while not in the foreground, as after a maintainer script's `systemctl`, no longer stays stopped forever by SIGTTOU. A locally modified configuration file is kept, the package's version written next to it as `.dpkg-dist`
- A cached QEMU cloud image whose published SHA-256 changed is replaced only once the new download matches: the old image stays readable by a running conversion and stays in place when the download is refused, a mismatch on freshly downloaded bytes stops at once instead of retrying, and a cache directory or `.part` the user cannot write goes through `sudo` instead of failing as a network error
- The TODO healthcheck offers a first freeze to a repository without `freeze-revision` only in a frozen checkout: in branch mode, where every repository follows its branch, the always-frozen fragments shared by every version no longer get nearly every other repository listed, and accepting no longer writes freezes into the manifests of the active version. The other freeze resolutions, such as putting back a repository behind its freeze, stay offered in branch mode
- Ctrl+C during the SSH walk of the QEMU access menu kills the running probes and the ssh of their ProxyJump at once, instead of waiting up to their 90 s timeout
- An interrupted code-generator scenario run no longer leaves Odoo processes, test databases or modified generator files behind, and an exception inside the runner is no longer reported as a success
- The code-generator scenarios check the generated modules one git pathspec each: a comma-separated list matched nothing, so the check always passed. `hello_world.sh` fails when its module is missing
- The `script/database` tools no longer configure logging at import, which silenced the INFO messages of any program or test that imported them
- The unit suite passes in full where `/usr/sbin` is merged into `/usr/bin`: `test_qemu_cache_install` hides only `nft` from its PATH instead of the whole directory, `sed` and `bash` with it. Under the launcher, the `ssh` stub answers `ssh -V`, which git-repo runs on every `repo sync`, and still refuses any connection, so `test_install_erplibre_home` no longer fails there only
- A QEMU deploy that stops before its domain exists — error, Ctrl+C, SIGTERM, SIGHUP — removes the disk and seed it created and keeps any file that existed before, so the next deploy of that name no longer meets an orphan disk. An existing domain is refused before its disk is overwritten, even with `--force`, and the deploy form says an orphan disk's deletion is offered at launch
- `deploy_qemu.py` reports a command the kernel stopped (state T: SIGTTIN, SIGTTOU, SIGTSTP) after 30 seconds, naming the process and how to resume it, instead of waiting without end; it never sends a signal itself
- TODO's Git repository upgrade reports — dry run, upstream remotes, deepening of shallow clones — follow the language chosen in TODO: their titles were translated once, when TODO started and before it asks for the language, and kept that one. The upgrade screen's header names the verdict by its translated title instead of its internal id (`a_rebaser`, `en_conflit`), which showed in both languages

<!-- [fr] -->

- `script/selenium/web_login.py` lancé sans terminal — l'auto-connexion de l'extension GNOME ERPLibre Home — ne bloque plus sur son `input()` final ni ne sort sur une trace d'appel `EOFError` en fermant le navigateur : il garde le navigateur ouvert jusqu'à la fermeture de sa dernière fenêtre, puis sort à 0 ; `--headless` n'attend pas. Avec un terminal, il attend toujours Entrée, et Ctrl+C comme une fin d'entrée sortent proprement
- Le lanceur d'installation n'avertit « libvirt injoignable » que si libvirt refuse vraiment : une VM pas encore démarrée ne le déclenche plus, et une session ouverte avant l'ajout au groupe libvirt joint libvirt par `sg libvirt`, ou `newgrp` là où sg manque (Arch), si bien que l'adresse mouvante de la VM est de nouveau suivie
- Une restauration de base interrompue (`ctrl+C`, connexion coupée) relance quand même le service erplibre s'il tournait, et les actions VM tournent avec un terminal (`ssh -t`) : sudo peut demander son mot de passe, et un mot de passe maître d'Odoo changé ne s'affiche plus en clair
- L'installeur macOS crée le rôle PostgreSQL depuis le compte courant, sous lequel tourne le PostgreSQL de Homebrew, les commandes de `postgresql@15`, non liées par Homebrew, ajoutées au `PATH`, au lieu d'un `su - postgres` qui échouait toujours en silence, et s'arrête avec la commande à taper quand il n'y parvient pas
- Le formulaire de déploiement QEMU ne plante plus sur `NoMatches '#label'` quand un recalcul tombe juste après le montage des rangées : une liste encore en construction est sautée et rafraîchie au passage suivant
- Le formulaire de déploiement QEMU ne plante plus sur `NoMatches` quand il se ferme pendant que les champs de ses rangées signalent encore leur montage : un champ déjà retiré de l'écran est ignoré
- F7 (versions principales) les coche de nouveau dans le formulaire de déploiement Proxmox : il cochait les entrées par leur rang, alors que cette liste les identifie par système, version et architecture, et aucune VM n'était retenue
- Les actions VM d'une VM Proxmox jointe par un hôte de rebond se connectent de nouveau : ssh recevait deux options `-J`, qu'il refuse avant de se connecter, et reçoit désormais une seule chaîne, `rebond,hôte`
- L'action de mise à jour du suivi d'installation (`a`) atteint une installation de production : les parties git et Python allaient dans `~/git/erplibre`, absent d'une VM installée sous `/opt/erplibre`, et s'y arrêtaient. Le dossier est désormais lu dans le service erplibre
- Le cache de téléchargement ne sert plus à une version de Fedora le paquet gardé pour une autre : un paquet que la nouvelle version n'a pas reconstruit garde son nom — `.fc41` dans l'arbre de la 42 — mais il est re-signé avec la clé de la nouvelle version, et les six derniers segments du chemin effaçaient le numéro de version, si bien que dnf rejetait la copie gardée sur sa somme auprès de chaque miroir. Les clés RPM gardent sept segments, à partir du numéro de version, ce qui réunit toujours les préfixes des miroirs. Un magasin rempli avant ce changement se rattrape par `--recle`, service arrêté ; le binaire annonce 0.2.18
- `script/git/git_change_remote_https_to_git.py` change aussi le remote des projets déclarés dans les listes de manifestes de `conf/` et absents du manifeste local — clonés par un installateur ou ajoutés après le dernier `repo sync` — qui gardaient leur remote https ; un répertoire sans `.git` est laissé de côté
- Un essai à blanc de `script/git/repo_pull.py` n'ajoute plus de commit à l'historique visible de HEAD : approfondir la cible d'un commit déplaçait aussi la frontière superficielle de HEAD quand HEAD partage cet historique, et les anciennes frontières de HEAD sont désormais remises
- `--junit` du lanceur des tests unitaires rapporte un test dont un sous-test échoue, en échec ou en erreur ; un tel test n'avait aucun verdict et disparaissait
- `make format`, `ruff check` et `format_python.sh` atteignent de nouveau l'outillage d'ERPLibre nommé d'après Odoo, `script/odoo/` compris : l'exclusion `odoo*` visait n'importe quel composant de chemin, et seuls les checkouts `odoo<version>` de premier niveau sont désormais exclus
- Une VM QEMU de bureau ne retient plus GDM des dizaines de secondes à la connexion : `pam_motd` affichait `/etc/motd` en message PAM, en proportion de sa longueur. Le guide de connexion va dans `/etc/erplibre-login-guide`, qu'affiche `/etc/profile.d/erplibre-login-guide.sh` aux seuls shells de connexion interactifs d'une session SSH ; une VM serveur et NixOS gardent `/etc/motd`
- Une VM QEMU AlmaLinux ou Rocky Linux garde son réseau au redémarrage qui suit le bureau : NetworkManager ignorait le match du `network-config` de la graine, si bien que seul son DHCP automatique donnait une adresse, que le groupe « Server with GUI » coupe. Leurs graines n'ont plus de `network-config`, comme celles de NixOS
- La lecture des baux dnsmasq n'ouvre plus d'invite de mot de passe root : les fichiers sont lus en direct, ce qui suffit sur une installation standard où ils sont en 0644, et `sudo -n` n'est tenté qu'ensuite, qui échoue au lieu de demander. L'affichage d'une liste de VM appelait ce chemin une fois par VM, et l'attente d'une VM toutes les trois secondes pendant dix minutes
- `--max_process` repart sur Python 3.10 et plus : `loop=` a quitté `asyncio.wait` en 3.10 et `asyncio.get_event_loop()` lève hors d'une loop en marche depuis 3.14, si bien que le pool n'était même plus instanciable alors que l'aide annonçait toujours l'option
- Une invite n'écrit plus son deux-points deux fois — le menu le plus vu du logiciel demandait « Commande :: », et sept invites de déploiement à distance affichaient un deux-points suivi d'un autre
- Onze sous-menus laissent désormais leur segment dans le fil d'Ariane, et la télémétrie de navigation cesse de les classer comme des commandes sous leur nom de méthode brut
- Les trois lecteurs de `~/.ssh/config` s'accordent sur ce qu'est un nom de machine : un alias déclaré par un `host` en minuscules est vu, une tabulation sépare aussi légalement qu'un espace, et un motif nié `!nom` n'est plus pris pour une machine à joindre
- Trois clés de traduction déclarées deux fois ont disparu, et un contrôle refuse la suivante : une clé répétée écrase la précédente en silence, ce qui avait déjà coûté une étiquette de menu
- `anonymize.py` s'abstient sur une colonne numérique unique et la NOMME dans le rapport. Un tirage ne garantit rien sur une colonne unique, et un nombre n'a pas l'issue qu'a le texte — coller l'id porte l'unicité pour du texte, mais changerait la grandeur d'un nombre. Deux lignes tirant le même nombre faisaient échouer l'UPDATE et, transaction unique oblige, emportaient TOUTE l'anonymisation. Sans que le rapport la nomme, une colonne identifiante reste en clair sans que rien ne le dise
- Restaurer une sauvegarde ne lève plus `AttributeError` avant de lancer la commande : `_monitoring_restore` lisait `self._execute` là où `TODO` pose `self.execute`, et les deux entrées qui y mènent — la sauvegarde locale et la distante — étaient cassées. Un contrôle refuse le suivant : tout `self.X` que `TODO` LIT doit être posé par TODO ou par une de ses bases. Chercher le nom dans tout `script/todo/` ne voyait pas la faute, un autre objet du paquet posant bien `_execute` ; il faut le chercher dans les classes dont TODO HÉRITE
- Les scripts Selenium tournent sur un Python bâti sans `tkinter` — tout serveur dépourvu de paquet d'interface graphique. Ce module ne sert qu'au sélecteur de fichier du coffre, il est donc désormais optionnel : sans `tkinter` et sans chemin KDBX configuré, l'ouverture du coffre journalise une erreur et rend la main, au lieu de casser l'import de tous les scripts de pilotage de navigateur
- Le mode sombre repart en fenêtre privée sur un Firefox récent. La permission « Exécuter dans les fenêtres privées » est accordée à l'installation de l'extension, par le champ `allowPrivateBrowsing`, au lieu d'être cochée dans l'interface `about:addons` : Firefox refuse la navigation vers `about:addons` depuis le contexte contenu, et le contexte chrome exige `-remote-allow-system-access`, que geckodriver refuse via les capabilities, si bien que les deux voies vers cette case sont fermées. Un geckodriver qui ignore le champ installe sans la permission au lieu d'interrompre la session
- L'étiquette « - Default » reparaît aux menus des versions et des environnements : les deux lectures demandaient une clé à majuscule que le fichier des versions n'écrit pas, et une clé absente ne rend rien sans rien dire
- Le message « rien en réserve » du cache est inerte pour un interpréteur de commandes, chaque ligne étant un commentaire. Livré à un installateur bâti sur `curl … | bash`, il devenait une cascade de « command not found » qui masquait la cause. Un tel téléchargement demande en outre à curl d'échouer sur une erreur HTTP plutôt que d'exécuter la page d'erreur
- L'attente qu'une VM soit prête couvre aussi la pose de l'agent invité. Celle-ci part en unité DÉTACHÉE pour que cloud-init rende la main en quelques secondes, et elle fait un `apt-get update` : « cloud-init status --wait » disait « done » alors que le verrou des paquets était encore tenu, l'étape suivante épuisait ses reprises, puis installait sur un index jamais rafraîchi — « Impossible de trouver le paquet », un message qui accuse le dépôt et non le verrou. Un update qui n'aboutit pas le dit désormais sur le champ
- Une installation de bureau n'attend plus des minutes sur le verrou apt : le SERVICE apt-daily est arrêté et non son seul minuteur, un minuteur désactivé n'interrompant pas l'apt-get qu'il a déjà lancé ; et la reprise repasse toutes les deux secondes au lieu de dix, « DPkg::Lock::Timeout » ne couvrant pas ce verrou-là
- Les VM Fedora démarrent de nouveau : le micrologiciel charge et démarre leur chargeur, puis se fige sans écrire un octet — pas de console, pas de bail DHCP, une machine « en cours d'exécution » qui ne fait rien. Fedora est amorcée en BIOS hérité, où la même image démarre son noyau ; `--bios` garde le dernier mot
- Une VM reçoit un nom d'hôte qu'elle accepte — un souligné, que le nom de domaine libvirt tolère, lui faisait garder le nom générique de son image — et un fuseau que sa distribution connaît, un alias hérité la laissant en UTC
- starship s'installe dans une VM : son installateur tourne en root, borné par un délai root, et n'atteint jamais le `sudo -v` que sudo-rs refuse ; son crochet de shell n'écrit plus « command not found », ni ne fait échouer un rc sourcé, quand starship est absent
- Chaque outil optionnel dit s'il a été posé, et une extension GNOME dont le téléchargement a échoué n'est plus déclarée indisponible pour ce GNOME
- mise, pyenv et les extensions GNOME sont téléchargés, puis exécutés : sans pipefail, `curl | sh` ne pouvait ni signaler un téléchargement raté ni atteindre son repli
- L'unité de l'agent invité ne finit plus en échec après une pose réussie
- Le cache répond 508 à une requête qui le vise lui-même, au lieu de s'appeler jusqu'à épuiser ses descripteurs
- Le diagnostic du cache ne donne plus un service arrêté pour actif
- L'attente d'`apt-get update` est bornée par une échéance et non par un nombre d'essais. Un essai échoue en moins d'une seconde sur un verrou tenu, mais dure des minutes quand le cache rend 504 sur chaque index qu'il ne détient pas : soixante essais valaient alors des heures de silence là où cinq minutes étaient promises, et l'installation échouait ensuite sur des dépendances introuvables
- Un invité Proxmox est fixé sur le même miroir apt que le reste du parc, écrit par ssh avant tout téléchargement. Le magasin range ses index par HÔTE : une VM restée sur les dépôts par défaut de son image ne retrouvait rien de ce dont le cache avait été rempli — hors ligne, chacun de ces index manquait
- L'installateur du cache accepte un pont et un sous-réseau donnés à la main. Il sondait libvirt d'abord et mourait sur « réseau default introuvable » : le contournement annoncé dans son propre en-tête — `EL_BRIDGE` et `EL_SUBNET` — était donc hors d'atteinte. Une machine dont le réseau libvirt n'est pas démarré, ou qui porte son pont autrement, peut désormais poser le cache en le nommant ; et quand la sonde tourne et échoue, elle nomme les deux issues
- **Déploiement › Cache QEMU › Installer ou réinstaller** n'annonce plus « installé et démarré » quand l'installateur a échoué. Il n'attrapait que les exceptions : un code de sortie non nul — réseau libvirt absent, compilation qui cède — imprimait la ligne de réussite juste sous l'erreur elle-même, avec le chemin d'une autorité qui n'existe pas
- Un invité Proxmox reçoit de nouveau son guide, son fuseau, son miroir apt et l'autorité du cache. Ces quatre gestes passent par ssh et partaient dès qu'une adresse était connue, pendant que cloud-init posait encore les comptes et les clés : ils échouaient ensemble, et la VM naissait en UTC, sans guide, sans autorité et sur les dépôts de son image. Le déploiement attend désormais que la machine réponde en ssh — cinq minutes au plus — et le dit quand elle ne répond jamais, au lieu d'échouer quatre fois de suite
- Le cache ne sert plus un index de dépôt plus récent que la signature qui l'annonce. Hors ligne, chaque objet sortait avec sa propre date : un index rafraîchi samedi sous un `InRelease` de vendredi faisait échouer apt sur « File has unexpected size » ou « Hash Sum mismatch », et l'installation s'arrêtait sur des dépendances introuvables — un message qui accuse le dépôt, jamais le cache. La comparaison porte sur le `Last-Modified` de l'amont, jamais sur la date de stockage, renouvelée à chaque service
- Le refus d'emporter le cache sur une autre machine nomme le geste qui le lève, et ce geste n'est pas l'entrée 1 — elle pose le cache ICI, si bien que la suivre faisait réinstaller l'hôte qui en avait déjà un pendant que l'arrivée restait sans rien. Trois situations étaient rendues par un seul « pas de cache » : un lien ssh qui n'a jamais exécuté la sonde, une arrivée sans cache, une arrivée dont le cache n'a pas son compte de service. Chacune a désormais son message, et celle du cache absent énumère les gestes à faire SUR l'arrivée, avec les deux issues d'un installateur qui lit le réseau libvirt « default » — lever libvirt, ou nommer le pont, un libvirt arrêté le faisant mourir sur un réseau qui existe. Les gestes nomment aussi la branche à donner à l'arrivée, lue sur cet hôte : l'installateur est un fichier du dépôt, si bien qu'une machine restée sur une autre branche répond « fichier introuvable », ce qui ne ressemble en rien à un cache absent. Un quatrième cas est éprouvé avant qu'un seul octet ne parte : un sudo qui réclame un mot de passe à l'arrivée, auquel aucun terminal ne peut répondre puisque le magasin occupe lui-même l'entrée standard de ssh — le message donne le ticket à y obtenir d'abord. Le privilège n'est demandé qu'UNE fois à l'arrivée, « tar » et « chown » sous une seule invocation. Quand le sudo de là-bas réclame un mot de passe, l'entrée offre deux issues au lieu d'échouer : la ligne sudoers à poser une fois, ou un mode en deux temps — le magasin part dans le compte de l'arrivée, qui n'exige aucun privilège, et une commande affichée l'extrait depuis un terminal de là-bas, où un mot de passe se tape. Ce mode réclame deux fois le magasin à l'arrivée, vérifié avant qu'un octet ne parte, un cache ne contenant que des paquets et des archives git déjà comprimés. Le guide porte la même section
- Le formulaire de déploiement Proxmox VE éprouve le cache avant de couper le réseau, comme celui de libvirt le faisait déjà : ce que le magasin n'a pas, aucune VM coupée ne le lira, et l'échec tombait une heure plus tard, à la pose du bureau — un message qui accuse le dépôt, jamais le cache. F5 à nouveau vaut passage outre. Les deux formulaires partagent désormais un seul verdict au lieu de deux copies, qui auraient divergé au premier ajustement
- Le cache garde ses index de dépôt quand une liste de miroirs tourne. Un index publié sous l'empreinte de son contenu — « by-hash/SHA256/… » — était rangé sous une clé portant l'hôte : les mêmes octets servis par un second miroir étaient repris à l'amont, et hors ligne ils manquaient tout simplement — l'installation échouait sur des fichiers que le magasin détenait, avec un message qui accuse le dépôt. Un tel objet est désormais rangé sous son seul chemin, son nom ÉTANT la somme de son contenu
- Le diagnostic du cache n'annonce plus « aucune règle de détournement n'est posée » quand il n'a simplement pas pu les lire. Sur un hôte dont le sudo réclame un mot de passe, « sudo -n nft » ne rend rien, et ce silence était lu comme une absence de règle — ce qui envoyait réinstaller un cache qui détournait correctement. La lecture porte désormais un troisième état, « impossible de savoir », marqué d'un point et non d'une croix, comme le faisait déjà la lecture de la coupure d'amont
- Une coupure levée rend aussitôt leur chance aux amonts. Le service retient un court moment ceux dont la connexion vient d'échouer, pour qu'une installation hors ligne ne paie pas le délai d'établissement des centaines de fois ; rien ne lui disait que la coupure était finie, et les premières requêtes d'après la levée se rabattaient sur le magasin alors que le réseau était déjà revenu. La levée touche désormais un témoin dans le magasin, que cette mémoire consulte — il n'existe aucun canal vers le service en marche
- Avant de couper, le formulaire avertit aussi de ce qu'aucun index ne peut révéler : un paquet que le déploiement pose HORS du fil observé — l'agent invité, posé par une unité détachée dont l'échec ne remonte nulle part — et les dépôts git déclarés par les manifestes qui n'ont pas encore de miroir. Un index de suite en réserve suffisait à faire passer le cache pour complet alors qu'aucun octet de ce paquet ne l'avait jamais traversé ; et une négociation git ne se garde jamais, si bien qu'un dépôt sans miroir ne peut tout simplement pas être cloné une fois le réseau coupé
- L'avertissement sur les miroirs ne compte que les dépôts de la version d'Odoo déployée. Il additionnait tous les manifestes du dépôt — le déprécié compris — et annonçait 170 miroirs manquants là où un vrai déploiement Odoo 18 en rencontre quatre : une alarme qui sonne pour rien est une alarme qu'on cesse de lire. Le remplissage des miroirs, lui, prend toujours de l'avance pour toutes les versions, ce qui est son rôle
- Un hôte banni du déchiffrement sur une rafale d'erreurs de transport retrouve sa chance. Trois poignées de main manquées d'affilée le passaient en tunnel opaque, et un tunnel ne consulte jamais le magasin : un miroir de distribution condamné par quelques enregistrements corrompus renvoyait tout son trafic à l'amont — y compris les centaines d'objets déjà détenus pour lui — jusqu'au redémarrage du service. Une alerte TLS bannit toujours définitivement, le client ayant regardé notre certificat et l'ayant refusé ; mais une coupure répétée n'est qu'un soupçon, et elle se rouvre au bout de dix minutes
- **Déploiement › Cache QEMU › Miroirs git** remplit à part la base de la version d'Odoo active, ou ses modules extra — à côté du remplissage de tous les manifestes, qui prend des heures. Chaque liste dit combien de dépôts elle déclare et combien n'ont pas encore de miroir. Ce qu'un déploiement clone se lit désormais avec la règle et les listes de la fusion des manifestes elle-même : les modules extra, installés seulement sur demande, et le projet mobile ne comptent plus, là où l'avertissement hors ligne annonçait quatre miroirs manquants qu'une installation Odoo 18 par défaut ne clone jamais
- Les métadonnées PEP 658 de pip — le fichier `.whl.metadata` récupéré avant chaque roue — sont servies du disque. Le nom finit par `.metadata`, qu'aucune règle ne connaissait : chaque fichier repartait à chaque installation, 178 sur une installation complète d'ERPLibre. Les copies gardées avant ce changement ne sont plus atteintes ; la prochaine installation en ligne les remplit
- Le fuseau horaire qu'une VM déployée hérite de son hôte est traduit en son nom canonique. Les images cloud d'Ubuntu 24.04 ne portent plus les alias historiques — `Canada/*`, `US/*`, `Asia/Calcutta` — déplacés dans un paquet `tzdata-legacy` qu'elles n'installent pas : cloud-init refusait le fuseau, la VM restait en UTC, et le seul signe était un cloud-init en erreur, le décalage n'apparaissant qu'aux horodatages longtemps après. La table des alias est le `tzdata.zi` de l'hôte, et non une copie figée dans le code
- `make` cherche bash au lieu de présumer `/bin/bash`. Ce chemin n'existe pas sur NixOS, où le shell vit dans le store, et make s'arrêtait avant d'exécuter la moindre recette — y compris celle qui installe de quoi créer ce chemin. Ailleurs, le shell résolu est celui d'avant
- Le locale et le clavier qu'une VM déployée reçoit s'appliquent désormais sur Debian, où les deux échouaient en silence. Un locale se génère à partir de `/etc/locale.gen` et de nulle part ailleurs : `update-locale` refusait celui qui n'y était pas et la VM restait en C.UTF-8 ; le module clavier finit par un `console-setup` que l'image genericcloud ne porte pas, alors `/etc/default/keyboard` — le fichier que localed et X relisent — est écrit directement. Chaque déploiement Debian imprimait `cloud-init: status: error`, et un mot qui s'affiche toujours n'avertit plus de rien
- Une VM Proxmox VE déployée par le menu QEMU ne finit plus son premier démarrage sur `cloud-init: status: error` : elle part de la même image genericcloud de Debian, sans `console-setup`, et son clavier est donc écrit dans `/etc/default/keyboard` comme sous Debian
- Un invité sans ancre de confiance par fichier est soustrait au cache de téléchargement plutôt qu'intercepté sans elle. Le détournement est transparent et vaut pour tout le pont : une VM à qui l'on ne donne pas l'autorité échoue quand même sur « self-signed certificate in certificate chain » — et sur un système déclaratif, poser l'autorité arrive trop tard, la première reconstruction étant le premier téléchargement. Sur un hôte Proxmox, c'est l'HÔTE qui est excepté : un invité imbriqué sort masqué derrière lui et le pont ne voit jamais sa propre adresse. Mesuré depuis l'invité : code 000 et vérification SSL 19, puis 200 et 0. Sans cela le gestionnaire de paquets se rabattait sur 564 dérivations à construire, dont les sources échouaient pour la même raison
- NixOS apprend l'autorité du cache de téléchargement SANS reconstruire, et n'en est donc plus soustrait — ce qui lui fermait le déploiement hors ligne, le magasin étant alors la seule source et une VM exceptée n'ayant plus rien. Il n'a pas d'ancre de confiance par fichier et /etc est généré en lecture seule, quand une déclaration arriverait trop tard, la première reconstruction étant le premier téléchargement. L'autorité y est donc POINTÉE, consommateur par consommateur, par l'environnement — et l'environnement se perd à trois frontières que les quatre familles impératives ne rencontrent jamais. nix-daemon est activé par socket et ne voit aucune session : un fragment sous /run/systemd/system, un tmpfs inscriptible là où /etc ne l'est pas, l'atteint. sudo l'efface, et le nix de root parle droit au magasin local plutôt qu'au démon, téléchargeant lui-même : « Defaults env_keep » fait traverser les variables, visudo étant atteint par le profil du système, le PATH qu'y donne cloud-init ne portant aucun sudo. Et la session ssh s'ouvre une seconde avant que cloud-init n'écrive le faisceau, si bien que les exports vivent DANS l'attente de celui-ci plutôt qu'en tête de commande. Le faisceau concatène les autorités du système et celle du cache, donner la seconde seule ferait cesser d'approuver tout le reste. Vérifié amont COUPÉ sur une VM neuve : nix-shell réalise depuis le magasin ; et cache interceptant, une installation complète se termine sans un refus de certificat
- Odoo répond depuis l'extérieur d'une VM NixOS. Il écoutait sur 0.0.0.0:8069 et répondait en local, mais NixOS active un pare-feu par défaut là où aucune des quatre autres images cloud n'en active : l'hôte ne recevait rien — pas un refus, un silence jusqu'au délai — et le suivi déclarait Odoo absent sur une machine où il tournait. Mesuré depuis l'hôte : 000 après 12 s, puis 303 en 9 ms
- ERPLibre tourne comme service sur NixOS. L'installation finissait par écrire une unité dans `/etc/systemd/system`, généré depuis le store et monté en lecture seule : elle rendait 1 à sa dernière étape, après que le clone, le venv et un démarrage d'Odoo avaient tous réussi. L'unité est désormais déclarée par le module ; son interpréteur vient du store, `/bin` étant un montage FUSE d'envfs que systemd ne voit pas quand il résout l'exécutable ; et son PATH porte bash, dont l'absence arrêtait `run.sh` avant Odoo
- Ce qu'un système déclaratif doit déclarer, et que les quatre autres reçoivent gratuitement de leur image cloud : xmlsec1, sans lequel Odoo refuse d'installer auth_saml, module du chemin des addons ; parallel et shfmt, appelés par leur nom nu ; growpart, absent de tout le système alors que l'agrandissement du disque s'écrit « … || true » et rendait 0 sans rien agrandir ; et l'agent invité, qui venait de l'image et non du dépôt, le PATH de son unité manquant findmnt si bien que guest-exec mourait en 127 dès sa première ligne
- Le guide de connexion s'affiche sur NixOS. Le déploiement écrit `/etc/motd` partout et compte sur pam_motd pour le montrer — vrai des quatre images cloud, faux ici, où sshd rend « printmotd no » et où la pile PAM ne contient aucun pam_motd : le guide était écrit, complet, et personne ne le lisait. Il gagne aussi un bloc propre à NixOS, qui nomme le piège pour lequel il existe — `/etc/nixos/erplibre.nix` est réécrit par `make install_os`, et les déclarations qu'on y ajoute disparaissent sans un mot
- « make db_drop_all » n'annonce plus détruites des bases qui ne le sont pas. Il composait une commande parallel, jetait son code de retour et imprimait la liste ; le cas s'atteint dès que parallel manque du PATH, et l'opérateur passe à la suite en croyant ses bases parties
- Un miroir du cache de téléchargement refusé faute de place nomme son seuil et sa mesure. Il reprenait un champ que tout appelant ordinaire laisse à zéro — « moins de 0 o libres sur le disque » n'annonce aucun seuil et ne dit pas ce qui a été mesuré
- Une image téléchargée est vérifiée contre la somme que son éditeur publie, pour toute distribution qui en publie une et SANS le demander. La vérification existait sous un drapeau et pour Ubuntu seulement, si bien que les autres images arrivaient sans que rien ne les regarde. Six y entrent, relevées sur les dépôts plutôt que devinées : Debian publie du sha512 quand tout le reste est en sha256, les familles RHEL nomment le fichier « CHECKSUM », Rocky l'écrit en forme BSD, et Arch comme openSUSE posent une somme par image. Un fichier de sommes injoignable n'arrête plus un déploiement — c'est une panne de disponibilité — quand un écart arrête toujours tout et supprime l'image
- La locale qu'une VM déployée reçoit s'applique sur NixOS. cloud-init l'applique par locale-gen et update-locale, absents là-bas, et la VM gardait le défaut de la distribution — « fr_CA.UTF-8 » demandé, « en_US.UTF-8 » obtenu. Elle et le fuseau sont désormais déclarés par le module, et ni l'un ni l'autre n'est imposé à une NixOS qu'on avait déjà
- Le guide de connexion tient dans un terminal de 80 colonnes même sur une VM qui porte ses outils et un bureau, là où il en rendait 103 : le cadre débordait, le terminal repliait où il voulait, et l'alignement en deux colonnes — seule chose qui rend le guide lisible d'un coup d'œil — se perdait. La glose se replie désormais sous sa colonne, et passe sous sa commande quand celle-ci ne laisse plus de quoi écrire. C'est la mise en page qui porte la règle, non la longueur des textes, qui n'aurait tenu que jusqu'au prochain outil
- Une VM déployée hors ligne reçoit les variables du cache avant que son installation ne commence. « cloud-init status --wait » rend la main dès que cloud-init se déclare en erreur — un module accessoire y suffit — alors que son étape finale écrit encore l'autorité, `/etc/environment` et le fichier sudoers ; une session ouverte dans cette seconde-là vivait sans elles, et une installation lancée par sudo rejetait alors le certificat du cache. Le déploiement attend désormais l'unité cloud-final, et son seul état « activating », ce service étant un oneshot qui reste actif une fois fini
- Une métadonnée de dépôt qu'une distribution RPM nomme d'après l'empreinte de son contenu est servie du disque comme un paquet, et une demande de plage sur un fichier que le cache ne détient pas fait prendre le fichier entier en arrière-plan, une fois par clé. Un tel index de dizaines de mégaoctets était repris en entier à chaque installation — environ 110 Mo par VM sur un système de la famille RHEL — et dnf, qui prend ses métadonnées zchunk par plages, recevait un « 504 » l'amont coupé, aucune plage ne se gardant
- Une VM déployée hors ligne n'attend plus une synchronisation de l'heure qui ne peut pas venir. Une image qui active `systemd-time-wait-sync` retient `time-sync.target` jusqu'à la première réponse NTP, et l'étape finale de cloud-init est ordonnée après elle : sans serveur de temps joignable, cette étape ne démarrait jamais, ni les clés d'hôte ssh qu'elle génère, et la VM atteignait son invite de connexion sans jamais répondre en ssh
- Le cache de téléchargement ne reprend plus à l'amont un paquet qu'il détient déjà parce qu'un miroir le range sous un autre chemin. Un miroir préfixe le chemin à sa guise — « /rocky/10.2/… », « /mirror/rocky-linux/10.2/… », « /pub/archive/fedora/… » — et le chemin entier donnait deux clés pour les mêmes octets : sur un journal de 7099 noms livrés, 1124 vivaient sous plusieurs chemins et 3,18 Gio repartaient à l'amont pour rien. Seuls les six derniers segments comptent désormais, les segments vides tombant avec eux. Six est la plus petite borne sans collision : un chemin Debian en porte exactement six, si bien que cinq servirait le paquet d'Ubuntu pour celui de Debian, qui porte le même nom pour d'autres octets. Les paquets pacman s'arrêtent à quatre, leurs chemins étant plus courts que la borne commune, ce qui retire le préfixe du miroir et garde le nom du dépôt. Un magasin rempli avant ce changement se rattrape par `--recle`
- Une image gardée devenue périmée est reprise une fois au lieu d'arrêter le déploiement. Le répertoire « latest » d'une distribution avance à chaque version mineure et la somme publiée cesse de décrire l'image du disque, sans qu'un octet soit corrompu : la vérification la supprimait puis sortait, perdant une campagne entière — trois VM — pour une péremption qu'un seul téléchargement répare. Un second écart porte sur des octets fraîchement téléchargés, arrête tout et supprime l'image ; appelée sans liste de miroirs, et pour des sommes injoignables, rien ne change
- `long_test/qemu_cache.py` ne fait plus échouer une campagne où le cache a tout servi. Une URL n'est « déjà vue » que si la première VM en a obtenu les octets : un même paquet vit sous deux chemins selon le miroir, et la première VM peut recevoir « 504 » sur l'un — amont jugé muet — puis être servie du disque par l'autre, si bien que rien n'était rangé sous le premier chemin et que le téléchargement honnête de la seconde y était compté en faute. Un statut absent vaut livré, les journaux d'avant ne l'écrivant pas toujours, et la ligne des fichiers neufs nomme ses deux causes au lieu d'imputer à Arch quelle que soit la distribution mesurée
- Un téléchargement d'image coupé se reprend sur le même miroir, trois essais, par un `Range` qui demande la suite, au lieu de jeter ce qu'il a reçu : une image de VM pèse un demi-gigaoctet, et un `.part` tronqué renvoyait le lecteur à un `curl -C -` tapé à la main. Un serveur qui ignore le Range rend le fichier entier, et le transfert repart alors de zéro plutôt que de doubler les octets déjà là
- Les variables de certificat du cache ne désignent un faisceau que s'il existe. Une Fedora récente n'a pas `/etc/pki/tls/certs/ca-bundle.crt`, et viser un chemin absent faisait refuser à pip TOUT téléchargement, y compris ce qui n'a rien à voir avec le cache. Aucun trouvé n'écrit aucune variable, et pip garde son propre jeu de certificats
- `make version` nomme les deux Python, celui d'Odoo et celui de l'outillage. Un libellé nu laissait croire que le dépôt n'en a qu'un, et le chiffre affiché n'était pas celui du venv dans lequel on travaille
- `make` ne lance plus un `.venv.erplibre` bâti sur une autre machine, comme un checkout monté par le réseau, qui mourait sur « No module named 'encodings' ». `install.sh` lit la version de l'interpréteur en exécutant du code : `python -V` répond avant le chargement de la bibliothèque standard, et se portait donc garant d'un interpréteur incapable de démarrer. Un tel venv est désormais signalé comme bâti ailleurs, avec la commande qui le rebâtit
- Dependabot n'ouvre plus de demandes de fusion sur les requirements figés d'Odoo 12 à 17 : ses mises à jour de sécurité lisent `requirement/` comme un répertoire à part, que les exclusions ne couvraient pas
- `poetry_update.py` s'arrête sur un `pyproject.toml` absent en nommant la commande qui le crée, `make switch_odoo_XX` pour la version active, et propose de la lancer puis de se relancer quand il tourne dans un terminal
- `poetry_update.py` fait tourner Poetry dans le venv Odoo même depuis un shell sous `.venv.erplibre`, dont le Python le faisait échouer sur « InvalidCurrentPythonVersionError »
- `poetry_update.py` écarte les requirements et manifestes sous un répertoire `doc`, `docs`, `example` ou `examples` : un fichier d'exemple déclarant un `>=` lâche ne déplace plus une dépendance pour tout l'environnement
- `docker_build.sh --odoo_<N>` bâtit la version demandée. `--odoo_15` produisait une image d'Odoo 18 sous le nom de la 15 : le catalogue se lisait avec `python` nu, absent de Debian sans `python-is-python3`, et la base de l'image figeait `ODOO_EXEC_BIN` sur `odoo18.0`. Une version inconnue arrête désormais la construction
- Bâtir un commit absent du dépôt public s'arrête d'emblée et nomme le `git push` à taper, au lieu d'échouer au bout du clone sur « reference is not a tree ». Un dépôt injoignable ne bloque pas la construction
- L'image de production compile pykcs11 avec l'alias `PyInt_FromLong` que `install_locally.sh` donne déjà à l'hôte : SWIG 4.3 l'a retiré, et les images d'Odoo 14, 15 et 17 s'arrêtaient à `poetry install`. Un test échoue si les deux définitions divergent
- Les Dockerfile écrivent `ENV clé=valeur` : buildkit ne signale plus le format hérité à chaque construction
- Les tests unitaires n'atteignent plus l'hôte qui les lance : un vrai `sudo virsh` qui demandait un mot de passe là où libvirt exige root, `ssh` et `~/.ssh/config` lus par les tests du formulaire Proxmox, l'UUID d'un vrai domaine écrit dans un rapport de test long, un `input()` qui bloquait dès que la suite partait d'un terminal, et le script d'installation Proxmox joué contre les outils Debian, le nom et l'adresse de l'hôte. Trois tests de l'écran de composition cessent aussi de tourner dix fois chacun
- Un test unitaire qui remplace le `PATH` par les répertoires système doit doubler `sudo` dans la fonction qui le bâtit, et un test de garde refuse celui qui ne le fait pas : sans quoi le script testé atteignait le vrai `sudo`, qui demandait un mot de passe ou s'exécutait en root sur un hôte en `NOPASSWD`
- La suite unitaire passe dans un clone neuf, sans `.odoo-version` : les tests de migration fixent la version, et les deux qui vérifient la lecture du fichier se disent ignorés
- `make doc_markdown` s'arrête au bord de ce dépôt. Il régénérait aussi la documentation de `mobile/`, un dépôt distinct doté de sa propre génération, et effaçait ainsi une section écrite directement dans l'un de ses fichiers générés
- La suite unitaire passe sur un poste sans adb, sans les addons de Google Repo ni l'état d'une démonstration SMS, sur un poste qui est lui-même invité de libvirt et sur un poste sans cloud-init : les tests SMS et modem bâtissent un checkout jetable et fournissent des réponses `ip` fixées au lieu de lire la machine, et n'écrivent plus de compte de softphone dans `private/`. Les tests d'appairage USB n'envoient plus de vraies commandes `pm grant` et `am broadcast` à un téléphone branché, le test du compte courriel clique sur le bouton OAuth une fois son défilement arrêté, et non en pleine animation, et le test de la console du modem ne perd plus un clic rapide sur ⟳ dans l'effet d'appui du bouton — tous deux échouaient ou passaient selon la charge du poste
- La fin du journal d'un fichier en échec, telle que l'affiche le lanceur de tests unitaires, finit sur le verdict d'unittest : les impressions du test, vidées à la sortie, enterraient l'erreur sous elles
- Restaurer une image d'`image_db/` mesure la place qu'elle demande, décompressée et quota compris, et extrait dans le cache utilisateur quand `/tmp` n'y suffit pas, au lieu de s'arrêter sur « Disk quota exceeded »
- Une restauration qui laisse une base vide — psql rend zéro même quand toutes les instructions ont échoué — est refusée, et un cache ou une source vides le sont avant la suppression de la cible, au lieu d'être recopiés sans un mot par le clone
- Créer un prospect CRM avec un courriel, depuis le formulaire du site par exemple, ne lève plus ModuleNotFoundError sur Odoo 18 : `dnsq`, que flanker importe pour vérifier le MX, est installé
- Le venv d'Odoo 18 n'imprime plus une AttributeError d'extendable-pydantic à chaque démarrage de Python : pydantic reste sous 2.14, qui retire la fonction interne qu'il lit
- `poetry_update.py` évalue les marqueurs `python_version` des dépendances de manifest et lit les plages comme `>=1.7.1,<2.9.0` : l'épingle d'un manifest n'écrase plus celle d'ERPLibre, et une plage n'arrête plus le script. `oauthlib<4` et `pylint<4.1` gardent la résolution d'Odoo 18 possible
- Odoo 18 s'installe sur s390x avec chaque système supporté : le Rust 1.95 ou plus récent qu'exige orjson vient de rustup quand celui de la distribution est plus ancien, avec apt, dnf et zypper pareillement, sans fausse erreur à côté du Rust de la distribution
- pynacl et pykcs11 compilent de nouveau là où ils compilent : l'alias SWIG passe d'un `-D` dont les parenthèses cassaient les Makefile d'autotools à un en-tête forcé par `-include`
- Le swap fonctionne sur une racine btrfs, comme sur Fedora et openSUSE, dans un sous-volume NOCOW dédié ; un swap actif est laissé tel quel, et quand la mémoire suffit déjà, l'étape le dit au lieu d'accuser le disque
- `poetry install` n'échoue plus au hasard sur un `_virtualenv.py` supprimé : les paquets que Poetry amène dans le venv sont d'abord alignés sur `poetry.lock`, dépendances de leurs nouvelles versions comprises, et un venv resté incomplet est réparé
- Une installation dont `poetry install` a échoué reprend à la relance : la synchronisation repo en arrière-plan s'arrête en entier et garde son journal, et `--install_dev` exige `odoo-bin` et une installation réussie enregistrée. Une première installation n'est plus annoncée comme reprise
- QEMU : les VM Debian installées par debian-installer font confiance à l'autorité du cache de téléchargement, et leur clone n'échoue plus sur TLS ; les VM Fedora s390x n'affichent plus un systemd-firstboot en échec à chaque connexion ; un déploiement prend ou génère la clé SSH avant de créer la moindre VM, au lieu de sonder 20 minutes puis d'échouer sur « Permission denied » ; la note d'émulation ne paraît que sous émulation ; le journal du cache nomme un amont injoignable au lieu de se lire comme une panne du cache
- Le suivi d'installation termine en trois minutes environ l'installation d'une VM qui ne répond plus : ses sessions SSH envoient des keepalive au lieu d'attendre sur une connexion morte le délai TCP du système, plus de deux heures
- Le venv d'Odoo 18 reçoit `websocket-client`, sans lequel chaque test navigateur lève SkipTest : le pyproject 18.0 le déclarait sous une table `[poetry.group.dev.dependencies]`, privée de son préfixe `tool.`, que Poetry ignore sans un mot. C'est désormais une dépendance principale, épinglée à 1.8.0 dans le requirements d'ERPLibre pour que `poetry_update.py` la garde
- Une installation neuve n'échoue plus dans `repo init` : les scripts `update_manifest_*` lui donnent une branche, celle qui est extraite ou une branche contenant un HEAD détaché, jamais un commit, que `repo init` ne sait pas résoudre sur un espace de travail vide ; le script de production passe aussi son manifeste
- Le mode dev de Docker synchronise le checkout monté par `update_manifest_local_dev.sh`, met `odoo-bin` dans le `PATH`, et démarre Odoo sur une configuration qui porte l'`addons_path` du checkout ; il lançait `repo init` sur un manifeste qui n'existe plus et démarrait de toute façon sur la configuration de l'image
- Le serveur git local sert le commit gelé : un clone détaché sur son gel ne voit plus extraire sa branche locale homonyme quand celle-ci est sur un autre commit, et le commit est poussé sous le nom de la branche à la place
- Une installation QEMU n'est annoncée réussie qu'une fois Odoo en service : la commande distante se connecte à PostgreSQL sous `db_user`, puis attend jusqu'à 600 s `/web/login`, et échoue avec la fin du journal sur une connexion refusée, des 5xx répétés ou un service arrêté ou qui boucle
- Odoo 12 compile de nouveau ses bundles SCSS : `libsass` 0.17.0 remplace 0.12.3, qui n'a pas de wheel pour Python 3.7 et, compilé par un GCC récent, perdait un symbole à l'import
- TODO lit le port d'Odoo dans `xmlrpc_port` comme dans `http_port` : tuer par port ne plante plus sur un `config.conf` écrit par `generate_config.sh`, et la mise en route HTTP frappe au port configuré
- QEMU : des VM déployées ensemble téléchargent une seule fois leur image de base commune ; les autres attendent et la réutilisent, au lieu de la tirer chacune en entier dans le même `.part` et d'échouer sur « No such file or directory » quand la première le renomme. Une image en cache périmée n'est de même reprise qu'une fois, et non une fois par VM. Une erreur réseau passagère (délai dépassé, connexion coupée, HTTP 5xx ou 429) est réessayée sur le même miroir après 5 s puis 10 s, en reprenant le fichier partiel
- Les installeurs Linux créent le rôle PostgreSQL par `sudo runuser -u postgres` et s'arrêtent quand cela échoue, au lieu de masquer l'erreur : `su - postgres` est refusé sous Arch, dont le compte postgres est verrouillé, et l'installation se déclarait alors réussie quand Odoo répondait « Internal Server Error » à chaque page, faute de rôle. `sudo -u postgres` demanderait le mot de passe de postgres sous le `targetpw` par défaut d'openSUSE
- Chaque installation de paquet depuis TODO rafraîchit d'abord les index — `apt-get update`, `zypper refresh`, rien pour dnf — et n'installe rien si le rafraîchissement échoue, au lieu d'échouer sur les index vides d'un système neuf. Sous Arch, c'est `pacman -Syu`, une mise à jour complète du système : annoncée, elle ne part que sur un oui tapé
- Choisir la production dans l'installation de TODO extrait désormais les commits gelés d'une version déjà installée : l'installation ne trouvait rien à faire et sautait le repo sync, laissant les dépôts sur leurs branches. Un manifeste local dont le mode diffère de celui demandé exige le sync, dans les deux sens
- Les installeurs Linux promeuvent un rôle PostgreSQL existant qui n'est pas superutilisateur, au lieu de le tenir pour prêt et de laisser Odoo échouer plus tard à créer sa base ; une promotion refusée arrête l'installation avec la commande à taper
- La restauration de base du suivi d'installation vérifie que la VM est toujours celle déployée (UUID, rangée non effacée) avant la confirmation et avant de lancer, et relit dans libvirt l'adresse d'une VM locale : sur une session rouverte plus tard, elle pouvait atteindre une autre machine qui avait repris l'adresse. La relance détecte toute la première installation encore en cours, pas seulement `make` ; une recréation refusée n'arrête plus les lanceurs ; un second suivi n'adopte plus une entrée périmée
- QEMU : une image de base périmée est remplacée sur place une fois la nouvelle complète et vérifiée, au lieu d'être effacée d'abord sous une VM qui la convertit ; un verrou d'un autre utilisateur verrouille quand même, en lecture seule ; un échec TLS ou une URL invalide n'est plus retenté comme passager
- Dans les formulaires de déploiement QEMU et Proxmox, F4 et les boutons de rangée pressés pendant une annulation ou une reprise modifient la VM sur laquelle ils ont été pressés, retrouvée par sa clé, et non celle qui occupe cette rangée dans le plan restauré
- `script/poetry/poetry_update.py` remet le pyproject et sort en 1 quand `poetry add` est refusé, là où il sortait en 0 en laissant le pyproject vidé de ses dépendances, le verrou ne lui correspondant plus
- Installer une version d'Odoo déjà marquée installée réinstalle quand son venv manque ou porte un autre Poetry que celui déclaré : l'installation répondait « Nothing to do » après un changement de Python ou de Poetry, gardait l'ancien venv et laissait `.poetry-version` en arrière
- Le venv d'outillage de l'image Docker installe `click` : `script/git/repo_state.py` l'importe, si bien que chaque instantané d'`erplibre_info_git` échouait dans le conteneur. La construction importe désormais `repo_state` et `repo_pull` une fois les dépôts synchronisés, là où les modules `erplibre_info` sont clonés, et s'arrête quand un requis manque
- **TODO › Exécution › Mise à jour › Mise à jour Poetry** garde `./poetry.lock` en lien vers le verrou de `requirement/` : elle effaçait les deux verrous, Poetry écrivait alors un vrai fichier à la racine, et les deux divergeaient jusqu'au prochain changement de version. Elle propose ensuite d'installer le nouveau verrou dans le venv d'Odoo, ou affiche `EL_PHASE=poetry ./script/install/install_locally.sh` à lancer plus tard, et ne propose rien quand la mise à jour a échoué
- `script/docker/docker_build.sh` s'arrête quand `docker_update_version.py` échoue, là où sa vérification lisait le code d'une affectation de variable et ne se déclenchait jamais
- Le contrôle du filestore après la restauration d'une base n'annonce plus la moitié d'une sauvegarde d'Odoo 18 comme jamais arrivée : la sauvegarde porte, sous `filestore/checklist/`, un marqueur vide par pièce jointe pour le ramasse-miettes du filestore d'Odoo, que le contrôle comptait comme fichiers attendus. Une restauration complète de l'image de base d'Odoo 18 annonce désormais tous ses fichiers en place ; un filestore imbriqué ou réellement manquant est toujours signalé
- L'image Docker charge le registre de la base avant le premier visiteur : l'entrypoint lance `script/odoo/warmup_http.py` à côté d'Odoo, comme `run.sh`, et la sonde envoie désormais une requête par worker prefork, chaque worker chargeant son propre registre — `run.sh` en profite aussi. Une première visite ne paie plus des dizaines de secondes sur une base migrée. `ERPLIBRE_DISABLE_WARMUP_HTTP=True`, `--no-http` et `--stop-after-init` sautent la sonde
- `docker stop` arrête Odoo proprement en une seconde environ : Odoo est désormais le PID 1 du conteneur et traite lui-même le SIGTERM, que le shell en PID 1 ignorait, si bien que le conteneur était tué après le délai de 10 s, avec le code 137. Le conteneur sort avec le code d'Odoo, là où un `--stop-after-init` ou un `UPDATE_ALL_DB` réussi finissait en 1
- `script/database/download_remote.sh`, derrière **TODO › Exécution › Base › Télécharger une base de données pour créer une sauvegarde (.zip)**, ne garde qu'un zip complet au chemin choisi. Odoo répond à une sauvegarde refusée — base inconnue, mauvais mot de passe maître — par un HTTP 200 et une page HTML, et un transfert coupé par une limite de worker ou un proxy se termine sans erreur, Odoo n'envoyant pas de Content-Length : les deux arrivaient sous le nom final, annoncés complets. Le téléchargement va désormais dans un fichier temporaire, renommé seulement quand le répertoire central du zip et son `manifest.json` y sont ; sinon le script sort en 1 avec la raison du serveur ou la taille reçue, et un fichier déjà présent au chemin reste intact. Un répertoire absent ou en lecture seule est refusé avant la requête, et le code 23 de curl renvoie à l'espace libre
- Les templates nginx de `script/nginx/`, d'Odoo 12 à 18, donnent à `/web/database/backup` son propre bloc `location`, qui garde la sauvegarde entière dans le répertoire temporaire de nginx, jusqu'à 20480m. Au-delà du `proxy_max_temp_file_size` par défaut, 1024m, nginx cessait de lire Odoo pendant que le client prenait du retard ; une pause de plus de 2 s faisait abandonner le worker d'Odoo sur le délai de sa socket, et une sauvegarde de plus de 1 Gio arrivait en zip coupé, sans erreur. Ce répertoire (`/var/lib/nginx/proxy` sur Debian et Ubuntu) doit avoir autant d'espace libre que la plus grosse sauvegarde, et le bloc du template SSL d'Odoo 18 garde l'en-tête HSTS et le cookie de session sécurisé des autres. Une configuration nginx déjà déployée doit recevoir le même bloc
- `script/database/db_restore.py` extrait une grosse image là où il y a de la place : une image nommée avec son suffixe `.zip` était cherchée en `.zip.zip`, si bien que le repli hors d'un tmpfs à quota ne jouait jamais et que l'image remplissait `/tmp`. Le besoin compte l'arrondi aux pages, l'extraction passe sur disque sauf si le repli a encore moins de place, et un manque d'espace levé par l'extraction affiche la commande exacte à relancer avec `TMPDIR`. Une restauration ratée ne supprime que la base qu'elle a créée : une base `_cache_` vide n'est plus clonée par la passe suivante, et Ctrl-C arrête Odoo
- `script/database/db_restore.py` tourne sans risque en parallèle : `--clean_cache` et la suppression de la base cible prennent le verrou du nom et relisent la liste sous ce verrou, là où une deuxième restauration vers la même base échouait sur « already exists » ; `x` et `x.zip` partagent un seul cache, un chemin est restauré sans cache, et ses contrôles le voient. Ses appels à psql sont bornés, 10 s pour se connecter et 60 s par requête, en transactions en lecture seule, là où un serveur muet bloquait la restauration sans fin
- La génération de config de `--from_backup_name` s'arrête quand la sauvegarde ne liste aucun dépôt connu, la config laissée telle quelle, là où elle ne gardait que les addons du client et où chaque module communautaire devenait « non installable » ; la liste ne porte plus que des chemins de dépôts. Dans le TODO, `generate_config.sh` ne tourne que si ce filtre réussit
- `script/selenium/web_login.py` attend jusqu'à 60 s que la connexion réussisse ou soit refusée, là où il vérifiait après une seconde et retentait un autre compte sur un bouton encore en chargement. Chrome s'ouvre en 1366x768 en headless ou sur un nœud de grille, où Odoo repliait sa barre d'état en 780x580, respecte `--headless`, trouve son pilote sans webdriver_manager et ne reçoit plus les extensions de Firefox
- Dans **Restaurer à partir d'une sauvegarde**, **[1] Par nom de fichier** demande le nom d'une sauvegarde de `image_db/`, avec ou sans `.zip`, et redemande un nom absent, là où il passait `1` comme image ; quitter le navigateur de fichiers sans choisir ne restaure rien. Répondre `non` à la neutralisation la refuse, là où seul `n` le faisait. Dans le menu des bases de `./run.sh`, un choix à zéro de tête comme `08` se lit en base 10, là où bash le lisait en octal et le menu s'arrêtait sur une erreur
- **[0] Tous** du menu des bases de `./run.sh` n'envoie plus la sonde de réveil : sans base choisie, chacune de ses requêtes, une par worker, tombait sur le sélecteur de bases et remplissait le journal d'erreurs, sans rien à réveiller
- `script/database/db_restore.py` nomme un refus de permission sur l'archive à restaurer, là où il la disait absente et où Odoo répondait « Not a zipped dump file » : un dossier que le compte qui restaure ne peut pas traverser cache le fichier à `os.path.exists`, et Odoo avale l'erreur de lecture. Le message nomme le dossier ou le fichier bloquant, son propriétaire, son groupe et son mode, et la commande qui corrige — `sudo chown`, ou `chmod` quand le compte en est déjà propriétaire —, avant le mot de passe maître quand l'archive doit servir, avant qu'Odoo la lise sinon. Une archive absente est signalée comme avant, et le clone d'un `_cache_` se passe toujours du zip
- `script/config/setup_odoo_config_conf_devops.py`, lancé par **TODO › Exécution** pour configurer queue_job et par `make robot_libre_pre`, garde les canaux queue_job déjà déclarés dans `config.conf`, là où il les remplaçait toujours par `root:<nombre de CPU>` : il cherchait l'option `channels` au mauvais endroit
- `repo init` n'arrête plus une installation sur une question. Celle de la couleur reçoit d'avance
  la réponse d'un `y` (`color.ui = auto`, écrit dans la config git que lit repo, un choix existant
  gardé). Sans identité git (`user.name`, `user.email`), **TODO › Installation** propose de la
  saisir et de la confirmer après la question de l'étape système, quand la suite de l'installation est interactive ; refusée, `repo init` tourne sans
  terminal sur son entrée et ne demande rien. `--config-name` passé aux scripts de manifeste
  demande encore
- Les sites web d'Odoo 18 relisent le consentement du bandeau de cookies sous Werkzeug 3.1.9, qui écarte le cookie en JSON brut qu'écrit le site : après **Tout accepter**, les iframes tierces comme les vidéos ne restent plus vides, et une valeur de cookie qui n'est pas du JSON vaut refus au lieu de faire échouer la page en HTTP 500
- Odoo 18 envoie les avis de changement d'identifiant, de mot de passe et de courriel dans la langue de chaque usager notifié, et non dans celle de qui fait le changement, et un changement de courriel ne notifie plus que l'usager dont l'adresse change
- Avec `login_user_detail` installé sur Odoo 18, les appels XML-RPC répondent de nouveau : le contrôle d'accès lisait une requête HTTP que XML-RPC ne lie jamais, et faisait échouer chaque appel sur `object is not bound`
- Le `.deb` de wkhtmltopdf s'installe par `apt-get install ./<fichier>.deb` plutôt que par gdebi, qui quitte la liste des dépendances : sous sudo-rs, le sudo par défaut d'Ubuntu 26.04, gdebi lancé avec l'entrée sur un terminal et la sortie dans un tube — l'étape système lancée par TODO — s'arrêtait sur un signal du terminal et ne reprenait jamais, en mode non interactif ou non
- **TODO › Installation** est traduit — les entrées q, w et m, les étiquettes de version, les questions système et PyCharm — et ses questions oui/non affichent `(o/N)`, Entrée valant non, là où elles affichaient `(Y/N)`
- `./todo.sh` et `make` ne s'arrêtent plus sur un traceback de GitPython quand git manque : `install.sh` propose de l'installer par le gestionnaire de paquets du système — apt, dnf, pacman, zypper ou Homebrew, Entrée valant oui —, puis continue ; sans terminal, il affiche la commande, et en mode non interactif il installe git sans demander. Sur NixOS, ou sans gestionnaire connu, il dit comment ajouter git
- `doc/MIGRATION.fr.md` lance les migrations d'Odoo 12 vers 13 et 13 vers 14 depuis `odoo13.0/OCA_OpenUpgrade` et `odoo14.0/OCA_OpenUpgrade` avec le venv d'Odoo 13.0, comme `todo_upgrade.py` : ses commandes visaient `script/OCA_OpenUpgrade`, que les manifestes ne clonent plus, et lançaient `odoo-bin` avec le venv d'outillage, qui n'a aucune dépendance d'Odoo
- Les VM Debian 13 se déploient de nouveau, serveurs compris : Debian ne publie plus d'image `genericcloud` pour la 13, et ce téléchargement — celui de Proxmox VE 9 avec lui — répondait 404. Debian 13 prend l'image `generic` ; Debian 12 la prend pour un bureau et garde `genericcloud` pour un serveur, un noyau sans pilote d'affichage qui laisse GDM sans écran. Le nom de l'image en cache porte la variante, si bien qu'une image de serveur n'est jamais reprise pour un bureau
- Un bureau GNOME (`--desktop`, ou la colonne bureau des formulaires de déploiement) s'installe et ouvre une session sur Debian, Fedora et Arch, comme sur Ubuntu, depuis la console QEMU de la VM. GNOME 49 et suivants n'ont plus que Wayland et ne tournent plus sous xrdp ni TigerVNC : une VM GNOME reçoit GNOME Remote Desktop sur RDP 3389, avec l'identifiant et le mot de passe du compte, et xrdp seulement là où GNOME précède son mode système (Debian 12) ; Cinnamon garde xrdp et TigerVNC. RDP n'est annoncé qu'une fois son état relu, `grdctl --system` répondant 0 quoi qu'il arrive ; sinon le déploiement le dit et la console reste la voie d'accès. Fedora installe son environnement Workstation sans firewalld, qui fermait 3389 au démarrage suivant, et s'arrête quand aucun environnement ne s'installe ; Arch se met entièrement à jour avant d'installer, ou s'arrête ; les outils mobiles ne sont plus proposés sur Debian, qui n'a pas le JDK voulu
- Une VM de bureau reçoit au moins 4096 Mo de RAM, en ligne de commande, au formulaire de déploiement et à celui de Proxmox VE, et le plan l'affiche : le minimum du catalogue, 1 Gio sur Debian et Arch, 2 Gio sur Fedora, ne tient pas GDM, un GNOME Shell rendu en logiciel et la construction d'ERPLibre. Un bureau n'est proposé que sur une distribution qui en installe un : une VM NixOS reste un serveur au lieu d'échouer
- Le guide de connexion redémarre le bureau par `sudo systemctl restart display-manager`, juste pour GDM comme pour LightDM, là où `enable --now gdm` ne faisait rien sur Debian et se trompait pour Cinnamon. Il dit comment joindre le bureau — RDP 3389 par un tunnel SSH, VNC 5901 pour Cinnamon sur Arch — et nomme `gnome-extensions-app` sur Fedora, qui n'a pas Extension Manager. Le menu des tunnels n'étiquette plus VNC 5901 comme le port d'Arch : Arch GNOME répond sur RDP 3389
- Mettre à jour le venv d'une version d'Odoo qui n'est pas l'active, depuis **TODO › 🩺 Bilan de
  santé** ou le menu Python, n'arrête plus TODO sur `FileNotFoundError` pour
  `.venv.<version>/bin/poetry` : Poetry et le venv sont donnés par chemin absolu au projet temporaire
  d'où il tourne, et un Poetry qui ne démarre pas est signalé avec l'erreur du système
- `addons_path` du `config.conf` généré porte chaque chemin une seule fois : un manifeste qui déclare `odoo<version>/addons/addons`, que l'en-tête de `generate_config.sh` écrit toujours, ne le fait plus lister deux fois dans chaque configuration régénérée, et un dépôt ou un chemin extra donné deux fois s'écrit une fois. Avec `ignore_odoo_path`, qui vide l'en-tête, le chemin déclaré est gardé
- `script/test/requirement_report.py` inscrit les verdicts des tests du programme du deck, lancés depuis `script/stream_deck/deck/tests/` par `run_unit_test.sh`, sous le nom du dépôt du deck, `erplibre_streamdeck:tests/…`, la référence que cite le registre des exigences : ils ne restent plus sans verdict
- Les VM QEMU démarrent en UEFI sur un firmware en flash (`loader.type=pflash`) : avec les paquets `ovmf` qui livrent un descripteur AMD SEV ou Intel TDX trié avant l'ordinaire, libvirt prenait ce firmware chargé en mémoire, virt-aa-helper refusait son chemin, le profil AppArmor ne se chargeait pas, et `virt-install` échouait en laissant un disque sans domaine, signalé orphelin au déploiement suivant
- `deploy_qemu.py` lance `apt-get` et `dpkg` avec `/dev/null` pour entrée et `apt-get` sans pty : un `apt-get` qui restaure le terminal sans être au premier plan, comme après le `systemctl` d'un script de mainteneur, ne reste plus suspendu sans fin par SIGTTOU. Un fichier de configuration modifié localement est gardé, la version du paquet posée à côté en `.dpkg-dist`
- Une image cloud QEMU en cache dont la somme SHA-256 publiée a changé n'est remplacée qu'une fois le nouveau téléchargement conforme : l'ancienne reste lisible par une conversion en cours et reste en place si le téléchargement est refusé, un écart sur des octets fraîchement téléchargés arrête tout au lieu de reprendre, et un dossier de cache ou un `.part` que l'utilisateur ne peut écrire passe par `sudo` au lieu d'échouer comme une panne réseau
- Le bilan de santé de TODO ne propose un premier gel à un dépôt sans `freeze-revision` que dans un checkout gelé : en mode branches, où chaque dépôt suit sa branche, les fragments communs à toutes les versions, toujours gelés, ne font plus lister presque tous les autres dépôts, et accepter n'écrit plus de gels dans les manifestes de la version active. Les autres résolutions du gel, comme remettre sur son gel un dépôt en retard, restent proposées en mode branches
- Ctrl+C pendant l'exploration SSH du menu d'accès QEMU tue aussitôt les sondes en cours et le ssh de leur ProxyJump, au lieu d'attendre jusqu'à leur délai de 90 s
- Un passage interrompu des scénarios du générateur de code ne laisse plus de processus Odoo, de bases de test ni de fichiers du générateur modifiés, et une exception dans le lanceur ne passe plus pour un succès
- Les scénarios du générateur de code contrôlent les modules générés un pathspec git chacun : une liste séparée par des virgules ne correspondait à rien, et le contrôle passait toujours. `hello_world.sh` échoue si son module manque
- Les outils de `script/database` ne configurent plus la journalisation à l'import, ce qui faisait taire les messages INFO de tout programme ou test qui les importait
- La suite unitaire passe en entier quand `/usr/sbin` est fusionné dans `/usr/bin` : `test_qemu_cache_install` ne cache plus que `nft` de son PATH au lieu du répertoire entier, `sed` et `bash` avec. Sous le lanceur, la doublure `ssh` répond à `ssh -V`, que git-repo lance à chaque `repo sync`, et refuse toujours toute connexion : `test_install_erplibre_home` n'échoue plus là seulement
- Un déploiement QEMU qui s'arrête avant que son domaine existe — erreur, Ctrl+C, SIGTERM, SIGHUP — retire le disque et le seed qu'il a créés et garde tout fichier qui existait déjà : le déploiement suivant de ce nom ne bute plus sur un disque orphelin. Un domaine existant est refusé avant que son disque soit écrasé, même avec `--force`, et le formulaire de déploiement annonce que l'effacement d'un disque orphelin est proposé au lancement
- `deploy_qemu.py` signale après 30 secondes une commande que le noyau a arrêtée (état T : SIGTTIN, SIGTTOU, SIGTSTP), en nommant le processus et la façon de la reprendre, au lieu d'attendre sans fin ; il n'envoie jamais de signal lui-même
- Les rapports de mise à niveau des dépôts Git de TODO — à sec, remotes amont, approfondissement des clones superficiels — suivent la langue choisie dans TODO : leurs titres étaient traduits une seule fois, au démarrage de TODO et avant qu'il demande la langue, et gardaient celle-là. L'en-tête de l'écran de parcours nomme le verdict par son titre traduit au lieu de son identifiant interne (`a_rebaser`, `en_conflit`), qui s'affichait dans les deux langues

<!-- [en] -->
## Removed
<!-- [fr] -->
## Retiré
<!-- [en] -->

- The `sshconf` dependency, declared and installed everywhere and imported nowhere
- The Docker base image no longer installs vim, which depends to the exact version on vim-common, shared by every architecture: a security fix published before the binary of one architecture stopped the whole build there. gdebi-core goes too, apt installing the wkhtmltopdf `.deb` itself
- `source_repo_addons.csv` and the scripts that only read it: `fork_project.py`, `fork_project_ERPLibre.py`, `pull_request_ERPLibre.py`, `git_update_repo.py` and `git_repo_manifest.py`, with `script/git/github_api.py`. The list had drifted from the manifests — 39 of the 129 Odoo 18.0 projects were missing — which now name each repository and, for a fork, its upstream. `repo_remove_auto_install.py` requires `--addons_dir`, and runs again where it stopped on a missing class; `show_evolution_module.py` clones the repositories of the Odoo manifests, the upstream of a fork rather than the fork
- `script/fork_github_repo/`, a copy of an external fork tool whose only caller was the fork script removed with `source_repo_addons.csv`; **TODO › Execute › Git repository › Fork a repository for an organisation** forks through the API with `requests` instead. The ERPLibre venv no longer installs what nothing imports any more: `agithub` and `giturlparse` (also out of the Docker list), `python-magic`, `unidecode`, `wheel`, and `openupgradelib` and `odoo-module-migrator`, which the Odoo venvs and the migrator's own venv provide. `isort` stays: `make format` and the healthcheck run it on Odoo modules
- `script/test/run_parallel_test.py`, replaced by `run_odoo_scenarios.sh`, and `aioshutil` from the `.venv.erplibre` requirements; the Odoo 12 to 15 lock files keep it until they are regenerated

<!-- [fr] -->

- La dépendance `sshconf`, déclarée et installée partout et importée nulle part
- L'image Docker de base n'installe plus vim, qui dépend à la version près de vim-common, commun à toutes les architectures : un correctif de sécurité publié avant le binaire d'une architecture y arrêtait toute la construction. gdebi-core part aussi, apt installant lui-même le `.deb` de wkhtmltopdf
- `source_repo_addons.csv` et les scripts qui ne faisaient que le lire : `fork_project.py`, `fork_project_ERPLibre.py`, `pull_request_ERPLibre.py`, `git_update_repo.py` et `git_repo_manifest.py`, avec `script/git/github_api.py`. La liste avait dérivé des manifestes — 39 des 129 projets d'Odoo 18.0 y manquaient —, qui nomment désormais chaque dépôt et, pour un fork, son amont. `repo_remove_auto_install.py` exige `--addons_dir` et fonctionne de nouveau, là où il s'arrêtait sur une classe absente ; `show_evolution_module.py` clone les dépôts des manifestes d'Odoo, l'amont d'un fork plutôt que le fork
- `script/fork_github_repo/`, copie d'un outil de fork externe dont le seul appelant était le script de fork retiré avec `source_repo_addons.csv` ; **TODO › Exécution › Répertoire git › Forker un dépôt pour une organisation** forke désormais par l'API avec `requests`. Le venv d'ERPLibre n'installe plus ce que plus rien n'importe : `agithub` et `giturlparse` (aussi retirés de la liste Docker), `python-magic`, `unidecode`, `wheel`, ainsi qu'`openupgradelib` et `odoo-module-migrator`, que fournissent les venvs d'Odoo et le venv propre au migrateur. `isort` reste : `make format` et le healthcheck le lancent sur les modules Odoo
- `script/test/run_parallel_test.py`, remplacé par `run_odoo_scenarios.sh`, et `aioshutil` des requis de `.venv.erplibre` ; les verrous d'Odoo 12 à 15 le gardent jusqu'à leur régénération

<!-- [en] -->
## Security
<!-- [fr] -->
## Sécurité
<!-- [en] -->

- An API key and a bearer token are redacted too before a command is displayed, logged or reprinted: `OPENAI_API_KEY=` went out in the clear, and a header token escaped by construction, carrying neither an option name nor a variable name
- Following a redirect, the cache no longer forwards the client's credentials (Authorization, Cookie, Proxy-Authorization) to another host
- Odoo 18 installs `idna` 3.20 instead of the 3.6 its own requirements pin, which is affected by CVE-2024-3651
- Odoo 18 installs `requests` 2.34.2 instead of the 2.31.0 its own requirements pin, which is affected by CVE-2024-35195, CVE-2024-47081 and CVE-2026-25645
- The git mirror of the QEMU cache clones only over `http` and `https`: a client could name an `ssh://` or `git://` repository in its request and make the cache connect, with its service account keys, to a host of its choosing. Repositories fetched over HTTPS are mirrored as before; the binary reports 0.2.17
- The ntfy installer no longer leaves an open alert channel: access is denied by default (`auth-default-access: deny-all`), where ntfy's own default lets anyone who learns a topic name read it and publish to it, and an existing configuration without that directive is refused rather than silently kept. The admin account is created before the service starts, its database under `/var/lib` where the `ntfy` account can write, and the closing banner states only what was verified. `NTFY_PUBLIC=1` restores a deliberately public server
- Odoo 18 pins the first release that fixes the known CVEs of the versions its own requirements pin, each CVE noted beside its pin: `urllib3` 2.8.0, `werkzeug` 3.1.9, `jinja2` 3.1.6, `lxml` 6.1.3 with `lxml-html-clean` 0.4.6, `python-ldap` 3.4.8, `certifi` 2026.10.23, `pypdf` 6.21.4 and `pillow` 13.0.0. PyPDF2 2.x, which Odoo 18 imports before `pypdf`, keeps CVE-2023-36464, which no PyPDF2 release fixes; `python-jose` and `ecdsa` have CVEs without a fixed release either
- Poetry ignores, when it resolves, any release published less than 7 days ago (`solver.min-release-age` in `poetry.toml`): a malicious version of a legitimate package is usually withdrawn within one to three days. `poetry install` follows the lock and is never held back. `make poetry_update` exempts the packages pinned with `==` in `requirement/requirements.<version>.txt`; `POETRY_SOLVER_MIN_RELEASE_AGE_EXCLUDE=name make poetry_update` lets another one through, as `doc/POETRY.md` explains
- The SIP gateway (`script/erplibre_sip_go`) builds with `golang.org/x/crypto` 0.58.0 instead of 0.48.0, which carried 30 advisories; 0.58.0 leaves only the one on `x/crypto/openpgp`, a package without a fix that the gateway does not import
- The Odoo 18 lock pins its transitive dependencies to the first release that fixes their known CVEs, 27 packages with advisories down to 9: `aiohttp` 3.14.4, `anyio` 4.14.2, `authlib` 1.9.1, `cbor2` 5.9.0, `filelock` 4.2.1, `h2` 4.4.1, `hpack` 4.2.0, `joserfc` 1.7.6, `markdownify` 0.14.1, `msgpack` 1.2.3, `multidict` 6.9.1, `pyasn1` 0.6.5, `soupsieve` 2.9.0, `starlette` 1.3.1, `tornado` 6.6, `virtualenv` 21.14.13, `webob` 1.8.11 and `zeep` 4.3.3. `bokeh` stays at 3.6.3 for the JS of `web_widget_bokeh_chart`; the advisory targets the bokeh server, which Odoo never starts
- The tooling requirements set floors at the fixed releases, because pip never upgrades an existing venv: `pillow` 13.0.0 instead of a 12.3.0 carrying 40 CVEs, `virtualenv` 21.14.13, `GitPython` 3.2.1, `filelock` 4.2.1, `tornado` 6.6, `certifi` 2026.10.18 and `nbconvert` 7.17.2. The Transform data venv moves to Pillow 13.0.0 as well
- Odoo 18 and the tooling venv format with black 26.10.1 instead of 24.8.0, installed from PyPI rather than git: 24.8.0 carried CVE-2026-32274, an arbitrary file write through the name of its cache file
- Odoo 18 installs `oauthlib` 4.0.0, which fixes CVE-2026-49264, CVE-2026-49265, CVE-2026-49272 and CVE-2026-118669. `tweepy`, which still demands `oauthlib<4` in its 4.17.0, is left out through `requirement/ignore_requirements.odoo18.0_python3.12.16.txt`: the CybroAddons module `recruitment_twitter` can no longer be installed
- Odoo 18 no longer installs Js2Py, whose sandbox escape (CVE-2024-28397) has no fix and which no longer runs on Python 3.12. `code_generator_demo_converter_js` reads the downloaded JavaScript with tree-sitter instead: it takes the value assigned to the variable from the syntax tree and refuses anything but a literal, where Js2Py translated the file to Python and imported it, running the remote code
- Odoo 18 installs `paramiko` 5.1.0 instead of 3.5.1, which accepted RSA signatures in SHA-1 (CVE-2026-44405). DSA keys are no longer supported, nor are SHA-1 key exchange and GSSAPI: an SSH server older than OpenSSH 7.2 can no longer be reached. `pysftp`, unmaintained and importing DSA support, is gone: `auto_backup` connects through paramiko directly and refuses a server whose key differs from the configured host key, port included. `storage_backend_sftp` and `cetmix_tower_server` no longer try DSA keys. The Odoo 18 lock now holds 5 packages with advisories and no usable fix, down from 9
- The key of the PostgreSQL repository in the Docker images is trusted for that repository only (`signed-by`), instead of for every APT source of the image
- The Docker entrypoint no longer puts the PostgreSQL password on the command lines of Odoo and `wait-for-psql.py`, where any account on the host read it with `ps` for Odoo's whole life: both read a private copy of the configuration (0600), filled from the environment, and a key the configuration already sets keeps its value
- `script/database/download_remote.sh` no longer puts the Odoo master password on curl's command line, where any account on the host read it with `ps` for the whole download: curl reads it from its standard input
- Secrets that carry no `password` in an option or upper-case variable name are redacted too, on screen and in the session log: `odoo-bin -w`, `sshpass -p`, `mysql -p<value>`, `curl -u user:pass`, configuration lines such as `admin_passwd = …`, credentials in a URL, GitHub and GitLab tokens, JSON keys, lower-case variables and private keys, the key or user kept readable. Short options are masked only in their own tool, so `grep -w` or `docker exec -u` stay intact. Logger messages and a crash traceback go through the same masking before they reach the log, where they went unfiltered
- `script/database/db_restore.py` passes Odoo's `db_sslmode` to psql, so a server that demands `verify-full` is not joined without checking its certificate
- Odoo 18 installs oauthlib 4.0.1, which fixes CVE-2026-49272: in the device authorization flow, 4.0.0 handed a Bearer token to anyone knowing a valid client ID. PyPDF2 is pinned at 2.12.1, the version Odoo 18 installs, so `pip-audit` on the requirements audits that version instead of 3.0.1; its PYSEC-2026-1835 (CVE-2023-36464) stays, the advertised fix 3.9.0 being a pypdf version and no PyPDF2 release fixing it
- With `website_event_require_login` on Odoo 18, a public user can no longer register to an event that requires a login by posting the attendee form straight to `/event/<id>/registration/confirm`: the post is sent to `/web/login`. `OCA_event` is cloned from the ERPLibre fork, branch `18.0_dev`, until the fix reaches OCA
- The VM password chosen at deployment never reaches a command line, the deployment spec, `session.json` or a log: VM creation receives only its SHA-512 crypt hash, and the clear value stays in todo's memory, reaching a GNOME guest on ssh's standard input, in a root-only file removed once RDP is configured. grdctl 47 and later read it on their standard input; grdctl 46 (Ubuntu 24.04) takes it only as an argument, which pkexec logs once in the guest's journal. Recreating a GNOME VM after todo restarts asks for the password again and accepts it only if it matches the stored hash

<!-- [fr] -->

- Une clé d'API et un jeton Bearer sont caviardés eux aussi avant qu'une commande soit affichée, journalisée ou réimprimée : `OPENAI_API_KEY=` partait en clair, et un jeton d'en-tête échappait par construction, ne portant ni nom d'option ni nom de variable
- En suivant une redirection, le cache ne transmet plus les identifiants du client (Authorization, Cookie, Proxy-Authorization) à un autre hôte
- Odoo 18 installe `idna` 3.20 au lieu de la 3.6 qu'épinglent ses propres requirements, touchée par CVE-2024-3651
- Odoo 18 installe `requests` 2.34.2 au lieu du 2.31.0 qu'épinglent ses propres requirements, touché par CVE-2024-35195, CVE-2024-47081 et CVE-2026-25645
- Le miroir git du cache QEMU ne clone plus qu'en `http` et `https` : un client pouvait nommer un dépôt `ssh://` ou `git://` dans sa requête et faire se connecter le cache, avec les clés de son compte de service, à un hôte de son choix. Les dépôts servis en HTTPS sont mis en miroir comme avant ; le binaire annonce 0.2.17
- L'installateur de ntfy ne laisse plus de canal d'alerte ouvert : l'accès est refusé par défaut (`auth-default-access: deny-all`), là où le défaut de ntfy laisse quiconque apprend un nom de sujet le lire et y publier, et une configuration déjà en place sans cette directive est refusée au lieu d'être gardée en silence. Le compte d'administration est créé avant le démarrage du service, sa base sous `/var/lib` où le compte `ntfy` peut écrire, et le bandeau final ne dit que ce qui a été vérifié. `NTFY_PUBLIC=1` rétablit un serveur volontairement public
- Odoo 18 épingle la première version qui corrige les CVE connues des versions qu'épinglent ses propres requirements, chaque CVE notée à côté de son épingle : `urllib3` 2.8.0, `werkzeug` 3.1.9, `jinja2` 3.1.6, `lxml` 6.1.3 avec `lxml-html-clean` 0.4.6, `python-ldap` 3.4.8, `certifi` 2026.10.23, `pypdf` 6.21.4 et `pillow` 13.0.0. PyPDF2 2.x, qu'Odoo 18 importe avant `pypdf`, garde CVE-2023-36464, qu'aucune version de PyPDF2 ne corrige ; `python-jose` et `ecdsa` ont elles aussi des CVE sans version corrigée
- Poetry ignore, à la résolution, toute version publiée depuis moins de 7 jours (`solver.min-release-age` dans `poetry.toml`) : une version malveillante d'un paquet légitime est en général retirée en un à trois jours. `poetry install` suit le verrou et n'est jamais retenu. `make poetry_update` exempte les paquets épinglés par `==` dans `requirement/requirements.<version>.txt` ; `POETRY_SOLVER_MIN_RELEASE_AGE_EXCLUDE=nom make poetry_update` en laisse passer un autre, comme l'explique `doc/POETRY.fr.md`
- La passerelle SIP (`script/erplibre_sip_go`) se compile avec `golang.org/x/crypto` 0.58.0 au lieu de 0.48.0, qui portait 30 avis ; 0.58.0 ne laisse que celui de `x/crypto/openpgp`, un paquet sans correctif que la passerelle n'importe pas
- Le verrou d'Odoo 18 épingle ses dépendances transitives à la première version qui corrige leurs CVE connues, de 27 paquets visés par des avis à 9 : `aiohttp` 3.14.4, `anyio` 4.14.2, `authlib` 1.9.1, `cbor2` 5.9.0, `filelock` 4.2.1, `h2` 4.4.1, `hpack` 4.2.0, `joserfc` 1.7.6, `markdownify` 0.14.1, `msgpack` 1.2.3, `multidict` 6.9.1, `pyasn1` 0.6.5, `soupsieve` 2.9.0, `starlette` 1.3.1, `tornado` 6.6, `virtualenv` 21.14.13, `webob` 1.8.11 et `zeep` 4.3.3. `bokeh` reste en 3.6.3 pour le JS de `web_widget_bokeh_chart` ; l'avis vise le serveur bokeh, qu'Odoo ne lance jamais
- Les dépendances d'outillage posent des planchers aux versions corrigées, parce que pip ne met jamais à jour un venv existant : `pillow` 13.0.0 au lieu d'une 12.3.0 qui portait 40 CVE, `virtualenv` 21.14.13, `GitPython` 3.2.1, `filelock` 4.2.1, `tornado` 6.6, `certifi` 2026.10.18 et `nbconvert` 7.17.2. Le venv de Transform data passe lui aussi à Pillow 13.0.0
- Odoo 18 et le venv d'outillage formatent avec black 26.10.1 au lieu de 24.8.0, installé depuis PyPI plutôt que git : 24.8.0 portait CVE-2026-32274, une écriture de fichier arbitraire par le nom de son fichier de cache
- Odoo 18 installe `oauthlib` 4.0.0, qui corrige CVE-2026-49264, CVE-2026-49265, CVE-2026-49272 et CVE-2026-118669. `tweepy`, qui exige encore `oauthlib<4` dans sa 4.17.0, est écarté par `requirement/ignore_requirements.odoo18.0_python3.12.16.txt` : le module CybroAddons `recruitment_twitter` n'est plus installable
- Odoo 18 n'installe plus Js2Py, dont l'évasion de bac à sable (CVE-2024-28397) n'a pas de correctif et qui ne tourne plus sous Python 3.12. `code_generator_demo_converter_js` lit le JavaScript téléchargé avec tree-sitter : il prend dans l'arbre syntaxique la valeur affectée à la variable et refuse tout ce qui n'est pas un littéral, là où Js2Py traduisait le fichier en Python et l'importait, exécutant le code distant
- Odoo 18 installe `paramiko` 5.1.0 au lieu de 3.5.1, qui acceptait les signatures RSA en SHA-1 (CVE-2026-44405). Les clés DSA ne sont plus prises en charge, ni l'échange de clés en SHA-1, ni GSSAPI : un serveur SSH antérieur à OpenSSH 7.2 n'est plus joignable. `pysftp`, abandonné et qui importe la prise en charge DSA, disparaît : `auto_backup` se connecte directement par paramiko et refuse un serveur dont la clé diffère de la clé d'hôte configurée, port compris. `storage_backend_sftp` et `cetmix_tower_server` n'essaient plus les clés DSA. Le verrou d'Odoo 18 ne garde que 5 paquets visés par des avis sans correctif utilisable, au lieu de 9
- La clé du dépôt de PostgreSQL dans les images Docker ne vaut que pour ce dépôt (`signed-by`), au lieu de valoir pour toutes les sources APT de l'image
- L'entrypoint Docker ne met plus le mot de passe PostgreSQL sur la ligne de commande d'Odoo et de `wait-for-psql.py`, où tout compte de l'hôte le lisait par `ps` pendant toute la vie d'Odoo : tous deux lisent une copie privée de la configuration (0600), remplie depuis l'environnement, et une clé que la configuration pose déjà garde sa valeur
- `script/database/download_remote.sh` ne met plus le mot de passe maître d'Odoo sur la ligne de commande de curl, où tout compte de l'hôte le lisait par `ps` pendant tout le téléchargement : curl le lit sur son entrée standard
- Les secrets qui ne portent pas `password` dans un nom d'option ou de variable en majuscules sont caviardés eux aussi, à l'écran et au journal de session : `odoo-bin -w`, `sshpass -p`, `mysql -p<valeur>`, `curl -u user:pass`, les lignes de configuration comme `admin_passwd = …`, les identifiants dans une URL, les jetons GitHub et GitLab, les clés JSON, les variables en minuscules et les clés privées, la clé ou l'utilisateur restant lisible. Les options courtes ne sont masquées que dans leur outil : `grep -w` ou `docker exec -u` restent intacts. Les messages des loggers et le traceback d'un plantage passent par le même caviardage avant d'atteindre le journal, où ils arrivaient sans filtre
- `script/database/db_restore.py` transmet le `db_sslmode` d'Odoo à psql : un serveur qui exige `verify-full` n'est pas joint sans vérifier son certificat
- Odoo 18 installe oauthlib 4.0.1, qui corrige CVE-2026-49272 : dans le flux d'autorisation « device », 4.0.0 remettait un jeton Bearer à qui connaissait un client ID valide. PyPDF2 est épinglé à 2.12.1, la version qu'Odoo 18 installe, si bien que `pip-audit` sur les requirements audite cette version plutôt que 3.0.1 ; son PYSEC-2026-1835 (CVE-2023-36464) demeure, le correctif annoncé 3.9.0 étant une version de pypdf et aucune version de PyPDF2 ne le corrigeant
- Avec `website_event_require_login` sur Odoo 18, un usager public ne peut plus s'inscrire à un événement qui exige une connexion en postant le formulaire directement sur `/event/<id>/registration/confirm` : le post est renvoyé vers `/web/login`. `OCA_event` est cloné depuis le fork ERPLibre, branche `18.0_dev`, le temps que le correctif arrive chez OCA
- Le mot de passe de VM choisi au déploiement n'atteint jamais une ligne de commande, la spec du déploiement, `session.json` ni un journal : la création de la VM n'en reçoit que l'empreinte SHA-512 crypt, et le clair reste dans la mémoire de todo, atteignant un invité GNOME par l'entrée standard de ssh, dans un fichier réservé à root retiré une fois RDP configuré. grdctl 47 et suivants le lisent sur leur entrée standard ; grdctl 46 (Ubuntu 24.04) ne le prend qu'en argument, que pkexec journalise une fois dans le journal de l'invité. Recréer une VM GNOME après un redémarrage de todo redemande le mot de passe, accepté seulement s'il correspond à l'empreinte gardée

<!-- [common] -->

## [1.8.0] - 2026-09-04

<!-- [en] -->
**Migration notes**

Recreating the virtual environment, the Python interpreter and the package
installer being chosen now. Use the installation guide from tool `make`.
Ubuntu 20.04 and 22.04 are no longer supported.

<!-- [fr] -->
**Notes de migration**

Recréer l'environnement virtuel, l'interpréteur Python et l'installateur de
paquets se choisissant désormais. Utiliser le guide d'installation depuis
l'outil `make`. Ubuntu 20.04 et 22.04 ne sont plus supportés.

<!-- [en] -->
## Added
<!-- [fr] -->
## Ajouté
<!-- [en] -->

- Deploy ERPLibre VMs with QEMU/KVM from cloud images: Ubuntu, Debian, Fedora, AlmaLinux, Rocky, openSUSE, Arch, Linux Mint, and Debian on s390x. Hardware, branch and Odoo version are set per machine
- Proxmox VE as a deployment target, its installation including the reboot it needs
- A QEMU menu: network status and repair, 3D acceleration, a diagnostic report, file recovery from a VM that no longer boots, virt-viewer and a remote desktop tunnel
- An install dashboard and Textual forms: deploy, follow, update, restart or delete a VM without leaving the screen
- A mobile development VM: PyCharm, Android Studio, an Android emulator and an adb tunnel
- A VPN tool, five free technologies from the menu, the secrets in a KeePassXC vault and a diagnosis that names the failing stage
- Automated Odoo migration: the tool drives the whole run, goes back to a step, and repairs what a version bump leaves behind
- Migration review: a verdict per step, smoke tests on every public URL, and a filestore check
- A read-only analysis toolkit for an Odoo database, a backup zip included, with PostgreSQL index advice
- Anonymising a production copy without AI, and duplicating a database neutralised for good
- Development assistants installed inside a VM, and a Git and Shell menu that installs what a checkout needs
- A writing convention for what stays in git, held by a `pre-commit` and a `commit-msg` hook
- `long_test/` — tests that create real machines, nested QEMU and Proxmox included, kept out of the unit runner
- NTFY, Forgejo, a local git server, e-mail from the CLI, and SSH configuration with recursive ProxyJump
- The Python interpreter and the package installer are chosen, through EL_PYTHON_PROVIDER and EL_PIP_PROVIDER
- The OCA generative AI policy, Claude Code agents and commands, and the context an assistant is given, shown from the menu
- Unit tests with a bilingual test plan, navigation telemetry for TODO, and Odoo 18 reading STL files

<!-- [fr] -->

- Déployer des VM ERPLibre en QEMU/KVM depuis des images cloud : Ubuntu, Debian, Fedora, AlmaLinux, Rocky, openSUSE, Arch, Linux Mint, et Debian sur s390x. Matériel, branche et version d'Odoo se règlent par machine
- Proxmox VE comme cible de déploiement, son installation comprenant le redémarrage qu'elle exige
- Un menu QEMU : état et réparation du réseau, accélération 3D, un rapport de diagnostic, récupération de fichiers sur une VM qui ne démarre plus, virt-viewer et un tunnel de bureau distant
- Un tableau de bord d'installation et des formulaires Textual : déployer, suivre, mettre à jour, redémarrer ou effacer une VM sans quitter l'écran
- Une VM de développement mobile : PyCharm, Android Studio, un émulateur Android et un tunnel adb
- Un outil VPN, cinq technologies libres au menu, les secrets dans un coffre KeePassXC et un diagnostic qui nomme l'étage fautif
- La migration Odoo automatisée : l'outil mène toute l'exécution, revient à une étape, et répare ce qu'un changement de version laisse derrière lui
- La revue de migration : un verdict par étape, des tests de fumée sur chaque URL publique, et un contrôle du filestore
- Une trousse d'analyse en lecture seule d'une base Odoo, archive de sauvegarde comprise, avec conseil d'index PostgreSQL
- L'anonymisation d'une copie de production sans IA, et la duplication d'une base neutralisée pour de bon
- Des assistants de développement posés dans une VM, et un menu Git et Shell qui installe ce qu'un checkout réclame
- Une convention d'écriture pour ce qui reste dans git, tenue par un hook `pre-commit` et un hook `commit-msg`
- `long_test/` — des tests qui créent de vraies machines, QEMU et Proxmox imbriqués compris, hors du lanceur unitaire
- NTFY, Forgejo, un serveur git local, le courriel depuis le CLI, et la configuration SSH avec ProxyJump récursif
- L'interpréteur Python et l'installateur de paquets se choisissent, par EL_PYTHON_PROVIDER et EL_PIP_PROVIDER
- La politique d'IA générative de l'OCA, les agents et commandes Claude Code, et le contexte donné à un assistant, montré depuis le menu
- Des tests unitaires avec un plan de test bilingue, la télémétrie de navigation de TODO, et Odoo 18 qui lit les fichiers STL

<!-- [en] -->
## Changed
<!-- [fr] -->
## Modifié
<!-- [en] -->

- todo.py split into nine files, one per subject, with a shared base per form
- Every menu entry carries an icon, the menus are grouped into sections, and a countdown prompt gives 15 seconds to decide
- Branch, profile, type and timezone are chosen per VM rather than globally
- Installation covers Fedora, Debian, Ubuntu, Arch and openSUSE; repository sync and Poetry run in parallel, quiet unless EL_VERBOSE asks
- Node.js 22 for Capacitor 8, flanker for Odoo 18, CybroOdoo extras opt-in, and a Poetry dependency declinable per architecture
- A VM boots faster and picks the fastest reachable mirror, Canadian pacman mirrors coming first on Arch
- Staging names the files, never `git add -A`
- Enter targets the highest supported Odoo version, and a VM name drops the `latest` segment

<!-- [fr] -->

- todo.py éclaté en neuf fichiers, un par sujet, avec un socle commun par formulaire
- Chaque entrée de menu porte une icône, les menus sont regroupés en sections, et une invite à compte à rebours laisse 15 secondes pour décider
- La branche, le profil, le type et le fuseau se choisissent par VM plutôt que globalement
- L'installation couvre Fedora, Debian, Ubuntu, Arch et openSUSE ; la synchronisation des dépôts et Poetry tournent en parallèle, silencieux sauf si EL_VERBOSE le demande
- Node.js 22 pour Capacitor 8, flanker pour Odoo 18, les extras CybroOdoo optionnels, et une dépendance Poetry déclinable par architecture
- Une VM démarre plus vite et prend le miroir joignable le plus rapide, les miroirs pacman canadiens passant en tête sur Arch
- L'indexation nomme les fichiers, jamais `git add -A`
- Entrée cible la version d'Odoo la plus élevée supportée, et un nom de VM perd le segment `latest`

<!-- [en] -->
## Fixed
<!-- [fr] -->
## Corrigé
<!-- [en] -->

- The libvirt network no longer counts as its own collision, no longer leaves a host without network at the next boot, and its state is read in English whatever the locale
- QEMU deployment: sudo says why it needs a password, the `libvirt` group replaces it where it suffices, no host reboots unasked, and an orphan disk no longer blocks a creation
- Migration: the database drop, the account.root view Odoo 17 leaves behind, the pricelists a repair invented, and the assumptions the 13-to-18 run rested on
- Anonymisation respects what a value means, and no longer breaks past the 131 072-byte limit of a single argument
- Installation on Debian 13, Fedora, Ubuntu 26.04 and s390x: apt locks, missing compilers and headers, too little memory, and what a recent SWIG or PROJ needs
- Secrets: the KeePassXC vault opens on a server without tkinter, the forgejo installer stops echoing the password it set, and db_restore validates the master one
- A question is seen before it is answered, and one faulty repository no longer takes a whole batch down
- Three screens that fell over, a shrink that would have filled the disk, and a monitor that binned a VM before being sure
- The unit runner globs the whole directory, where it ran 1131 tests of 3703
- Proxmox no longer aims at the host instead of the VM

<!-- [fr] -->

- Le réseau libvirt ne compte plus comme sa propre collision, ne laisse plus un hôte sans réseau au démarrage suivant, et son état est lu en anglais quelle que soit la locale
- Le déploiement QEMU : sudo dit pourquoi il faut un mot de passe, le groupe `libvirt` le remplace là où il suffit, aucun hôte ne redémarre sans qu'on le demande, et un disque orphelin ne bloque plus
- La migration : l'effacement de base, la vue account.root que laisse Odoo 17, les listes de prix qu'une réparation inventait, et les suppositions sur lesquelles tenait le passage de 13 à 18
- L'anonymisation respecte ce qu'une valeur signifie, et ne casse plus au-delà de la limite de 131 072 octets d'un seul argument
- L'installation sur Debian 13, Fedora, Ubuntu 26.04 et s390x : verrous apt, compilateurs et en-têtes manquants, mémoire trop courte, et ce qu'exigent un SWIG ou un PROJ récents
- Les secrets : le coffre KeePassXC s'ouvre sur un serveur sans tkinter, l'installateur forgejo cesse de réafficher le mot de passe qu'il a posé, et db_restore valide celui du maître
- Une question se voit avant qu'on y réponde, et un dépôt fautif n'emporte plus tout un lot
- Trois écrans qui tombaient, une réduction qui aurait rempli le disque, et un suivi qui mettait une VM à la poubelle avant d'en être sûr
- Le lanceur unitaire balaie tout le répertoire, là où il exécutait 1131 tests sur 3703
- Proxmox ne vise plus l'hôte au lieu de la VM

<!-- [en] -->
## Removed
<!-- [fr] -->
## Retiré
<!-- [en] -->

- Ubuntu 20.04 and 22.04 support, on every architecture
- The residue check that called a language broken when its `active` is NULL

<!-- [fr] -->

- Le support d'Ubuntu 20.04 et 22.04, sur toutes les architectures
- Le contrôle de résidus qui jugeait cassée une langue dont `active` est NULL

<!-- [en] -->
## Security
<!-- [fr] -->
## Sécurité
<!-- [en] -->

- Passwords and tokens are redacted before a command is displayed, logged or reprinted
- The Odoo master password and the KeePass one leave the command line, an environment variable carrying them instead

<!-- [fr] -->

- Les mots de passe et jetons sont caviardés avant l'affichage, la journalisation ou le réaffichage d'une commande
- Le mot de passe maître d'Odoo et celui de KeePass quittent la ligne de commande, une variable d'environnement les portant à la place

<!-- [common] -->

## [1.7.0] - 2026-03-11

<!-- [en] -->
**Migration notes**

Recreating the virtual environment, use installation guide from tool `make`.

<!-- [fr] -->
**Notes de migration**

Recréer l'environnement virtuel, utiliser le guide d'installation depuis l'outil `make`.

<!-- [en] -->
## Added
<!-- [fr] -->
## Ajouté
<!-- [en] -->

- Odoo 12.0 to 18.0 in a single workspace, switched without reinstalling: the manifests, the configuration and the addons paths follow the version named in `.odoo-version`
- ERPLibre's Python separated from Odoo's — `.venv.erplibre` carries the repository's own tools, `.venv.odoo<version>` the server — so a tool of the repository no longer depends on the interpreter a given Odoo version imposes
- Auto-installation driven from TODO: the menu lays down the environment it needs, Poetry, the Google Repo manifests and the addons included, rather than printing a command to retype
- Migration of an Odoo database and its modules from TODO, `--neutralize` included, with the repair of the mail module that a move from PostgreSQL 17 to 18 leaves behind
- A hardening script for the installation
- The ERPLibre Home mobile application: TODO compiles it, deploys it, renames the software and changes its menu image
- The RobotLibre code generator, with the queue_job channels its configuration needs
- ERPLibre DevOps, and the automation procedure it describes
- The Selenium grid from `selenium_lib.py`: a KeePass vault opened for the run, file downloads, dark mode, video recording and a scenario library
- A performance script measuring the requests per second a website answers
- Deployment: Cloudflare DNS, nginx with a non-interactive certbot, Apache templates matching the nginx ones, and a systemd unit whose working directory is configurable
- The s390x mainframe architecture
- Addons OnlyOffice, Cetmix, OCA automation, OCA shopfloor, and the design-themes repository
- Database backup and erase commands, and a clearer restore naming
- A security check of the Python environment, from the menu
- TODO shows the documentation, downloads a database and helps with code formatting
- Killing an Odoo process by the port it holds, from the menu
- CLAUDE.md and the agent information document, so an assistant reads the repository's conventions instead of guessing them
- A FAQ entry on wkhtmltopdf for recent distributions

<!-- [fr] -->

- Odoo 12.0 à 18.0 dans un même espace de travail, changés sans réinstaller : les manifestes, la configuration et les chemins d'addons suivent la version nommée dans `.odoo-version`
- Le Python d'ERPLibre séparé de celui d'Odoo — `.venv.erplibre` porte les outils du dépôt, `.venv.odoo<version>` le serveur — si bien qu'un outil du dépôt ne dépend plus de l'interpréteur qu'impose une version d'Odoo
- L'auto-installation pilotée depuis TODO : le menu pose l'environnement dont il a besoin, Poetry, les manifestes Google Repo et les addons compris, au lieu d'afficher une commande à retaper
- La migration d'une base Odoo et de ses modules depuis TODO, `--neutralize` compris, avec la réparation du module mail que laisse un passage de PostgreSQL 17 à 18
- Un script de renforcement de la sécurité de l'installation
- L'application mobile ERPLibre Home : TODO la compile, la déploie, renomme le logiciel et change son image de menu
- Le générateur de code RobotLibre, avec les canaux queue_job que sa configuration réclame
- ERPLibre DevOps, et la procédure d'automatisation qu'il décrit
- La grille Selenium depuis `selenium_lib.py` : un coffre KeePass ouvert pour l'exécution, le téléchargement de fichiers, le mode sombre, l'enregistrement vidéo et une bibliothèque de scénarios
- Un script de performance qui mesure les requêtes par seconde qu'un site répond
- Le déploiement : DNS Cloudflare, nginx avec un certbot non interactif, gabarits Apache alignés sur ceux de nginx, et une unité systemd dont le répertoire de travail se configure
- L'architecture mainframe s390x
- Les addons OnlyOffice, Cetmix, OCA automation, OCA shopfloor, et le dépôt design-themes
- Des commandes de sauvegarde et d'effacement de base, et un nommage plus clair à la restauration
- Une vérification de sécurité de l'environnement Python, depuis le menu
- TODO affiche la documentation, télécharge une base et aide au formatage du code
- Tuer un processus Odoo par le port qu'il occupe, depuis le menu
- CLAUDE.md et le document d'information des agents, pour qu'un assistant lise les conventions du dépôt au lieu de les deviner
- Une entrée de FAQ sur wkhtmltopdf pour les distributions récentes

<!-- [en] -->
## Changed
<!-- [fr] -->
## Modifié
<!-- [en] -->

- Odoo 18.0 becomes the default version of a checkout
- Docker moves to PostgreSQL 18, with the matching client
- The documentation is bilingual, generated by mmg from the `.base.md` sources: a `.md` or `.fr.md` edited directly is lost at the next generation
- The TODO menus are grouped into sections, and the English text serves as the i18n key rather than a code of its own
- The formatting script looks for the changed files in every repository, hidden addons included, and skips a repository that is not installed
- Odoo runs on a custom database, and the menu configures queue_job as well as the SSH forwarding a remote instance needs
- Killing a process by port asks before acting, through an interactive menu
- Neutralising a database goes through Odoo's own `--neutralize`
- LinuxMint 22.3, Ubuntu 25.10, and macOS without Python 3.7
- Odoo 18 dependencies: tldextract, PyYAML, pdfminer.six, and cryptography at its latest version
- A make target runs the unit tests
- The Makefile is split: its commands live in `conf/`, and `Common.Makefile` extends it for a project of one's own

<!-- [fr] -->

- Odoo 18.0 devient la version par défaut d'un checkout
- Docker passe à PostgreSQL 18, avec le client correspondant
- La documentation est bilingue, générée par mmg depuis les sources `.base.md` : un `.md` ou `.fr.md` modifié directement est perdu à la prochaine génération
- Les menus TODO sont regroupés en sections, et le texte anglais sert de clé i18n plutôt qu'un code à part
- Le script de formatage cherche les fichiers modifiés dans chaque dépôt, addons cachés compris, et saute un dépôt qui n'est pas installé
- Odoo tourne sur une base personnalisée, et le menu configure queue_job comme la redirection SSH qu'une instance distante réclame
- Tuer un processus par son port demande confirmation, par un menu interactif
- La neutralisation d'une base passe par le `--neutralize` d'Odoo
- LinuxMint 22.3, Ubuntu 25.10, et macOS sans Python 3.7
- Dépendances Odoo 18 : tldextract, PyYAML, pdfminer.six, et cryptography à sa dernière version
- Une cible make lance les tests unitaires
- Le Makefile est éclaté : ses commandes vivent dans `conf/`, et `Common.Makefile` l'étend pour un projet à soi

<!-- [en] -->
## Fixed
<!-- [fr] -->
## Corrigé
<!-- [en] -->

- The documentation accents, and the markdown generation running in parallel
- `git_tool` returns nothing instead of raising where `.git` is absent
- `poetry iscompatible` no longer crashes on a version carrying a letter, an alpha or a release candidate
- pymssql compiles again, and the Odoo 18 requirements leave pyssql out of a production install
- wkhtmltopdf is no longer offered where it does not exist: no package is published for s390x on Ubuntu 25.10
- Selenium: the snap Firefox path, a 60-second timeout when reaching for an element, execution in a private window, and a login that waits for Odoo 18
- The formatting script ignores the files and directories it must not touch
- `db_drop_all` runs its shell command, and the backup processing keeps the permissions of what it writes
- TODO: the first import, the regeneration of `.repo/local_manifests`, the database open dialog, and a missing Odoo version reported instead of a crash
- The code generator: creating a project, extracting a class carrying a selection, and reading a model through the Python 3.11 `ast` module rather than astor
- Docker: the duplicated Odoo 18 build target, and the compose file pinned to an image that works

<!-- [fr] -->

- Les accents de la documentation, et la génération markdown qui tourne en parallèle
- `git_tool` rend vide au lieu de lever là où `.git` est absent
- `poetry iscompatible` ne casse plus sur une version portant une lettre, une alpha ou une candidate
- pymssql se compile de nouveau, et les dépendances Odoo 18 laissent pyssql hors d'une installation de production
- wkhtmltopdf n'est plus proposé là où il n'existe pas : aucun paquet n'est publié pour s390x sur Ubuntu 25.10
- Selenium : le chemin du Firefox snap, un délai de 60 secondes pour atteindre un élément, l'exécution en fenêtre privée, et une connexion qui attend Odoo 18
- Le script de formatage ignore les fichiers et répertoires qu'il ne doit pas toucher
- `db_drop_all` exécute sa commande shell, et le traitement des sauvegardes garde les permissions de ce qu'il écrit
- TODO : le premier import, la régénération de `.repo/local_manifests`, le dialogue d'ouverture de base, et une version d'Odoo manquante signalée au lieu d'un plantage
- Le générateur de code : la création d'un projet, l'extraction d'une classe portant une sélection, et la lecture d'un modèle par le module `ast` de Python 3.11 plutôt que par astor
- Docker : la cible de compilation Odoo 18 en double, et le fichier compose épinglé sur une image qui fonctionne

<!-- [common] -->

## [1.6.0] - 2025-04-25

<!-- [en] -->
## Added
<!-- [fr] -->
## Ajouté
<!-- [en] -->

- Support multiple Odoo versions (12.0, 14.0, 16.0) in same workspace
    - This will help for the migration of modules
- Selenium script for increasing open software client interface and automating some actions.
    - Video recording
    - Support scrolling and word generating
- FAQ about kill git-daemon
- Supports Arch Linux, Ubuntu 23.10 to 25.04
- ADD repo JayVora-SerpentCS_SerpentCS_Contributions
- ADD repo CybroOdoo_CybroAddons

<!-- [fr] -->

- Support de plusieurs versions Odoo (12.0, 14.0, 16.0) dans le même espace de travail
    - Cela aidera pour la migration des modules
- Script Selenium pour augmenter l'interface client logiciel libre et automatiser certaines actions.
    - Enregistrement vidéo
    - Support du défilement et de la génération de mots
- FAQ sur comment tuer git-daemon
- Support d'Arch Linux, Ubuntu 23.10 à 25.04
- AJOUT du dépôt JayVora-SerpentCS_SerpentCS_Contributions
- AJOUT du dépôt CybroOdoo_CybroAddons

<!-- [en] -->
## Changed
<!-- [fr] -->
## Modifié
<!-- [en] -->

- Refactor image_db regeneration, use configuration JSON to build image
- Guide for moving dev to prod
- Update Docker buster to bullseye
- Improve format script to help code-generator
- Improve PyCharm script
- Support OSX for open-terminal
- Remove docker-compose and replace by docker compose
- Update Poetry 1.3.1 to 1.5.1
- Test can be launched with a json configuration and support log/result individually
- Script to search docker compose into the system
- Script search class model can output into json format and support field information
- Improve Docker minimal installation docs in README for Ubuntu, test with
  Debian (https://github.com/ERPLibre/ERPLibre/issues/73)
- Statistic script showing evolution module into ERPLibre supporting Odoo 17 and Odoo 18
- Latest version wkhtmltopdf 0.12.6.1-3

<!-- [fr] -->

- Refactorisation de la régénération image_db, utilisation de la configuration JSON pour construire l'image
- Guide pour le passage de dev à prod
- Mise à jour Docker buster vers bullseye
- Amélioration du script de formatage pour aider le code-generator
- Amélioration du script PyCharm
- Support d'OSX pour open-terminal
- Suppression de docker-compose et remplacement par docker compose
- Mise à jour de Poetry 1.3.1 vers 1.5.1
- Les tests peuvent être lancés avec une configuration JSON et supportent les logs/résultats individuellement
- Script pour rechercher docker compose dans le système
- Le script de recherche de modèle de classe peut produire en format JSON et supporte les informations de champ
- Amélioration de la documentation d'installation Docker minimale dans le README pour Ubuntu, test avec
  Debian (https://github.com/ERPLibre/ERPLibre/issues/73)
- Script de statistiques montrant l'évolution des modules dans ERPLibre supportant Odoo 17 et Odoo 18
- Dernière version wkhtmltopdf 0.12.6.1-3

<!-- [en] -->
### Fixed
<!-- [fr] -->
### Corrigé
<!-- [en] -->

- NPM installed locally and not globally
- Improve python code writer efficiency
- Config generator supporting space into ERPLibre directory
- Script to update Poetry to support @ URL
- OSX and recent Ubuntu installation
- Cloudflare script integration

<!-- [fr] -->

- NPM installé localement et non globalement
- Amélioration de l'efficacité du générateur de code Python
- Le générateur de configuration supporte les espaces dans le répertoire ERPLibre
- Script de mise à jour de Poetry pour supporter les URL avec @
- Installation OSX et Ubuntu récent
- Intégration du script Cloudflare

<!-- [common] -->

## [1.5.0] - 2023-07-07

<!-- [en] -->
**Migration notes**

Recreating the virtual environment

<!-- [fr] -->
**Notes de migration**

Recréer l'environnement virtuel

<!-- [common] -->

```bash
rm -rf ~/.poetry
rm -rf ~/.pyenv

rm ./get-poetry.py
rm -rf ./.venv

make install
```

<!-- [en] -->

Do a backup of your database and update all modules :

<!-- [fr] -->

Faire une sauvegarde de votre base de données et mettre à jour tous les modules :

<!-- [common] -->

```bash
./run.sh --no-http --stop-after-init -d DATABASE -u all
```

<!-- [en] -->
## Added
<!-- [fr] -->
## Ajouté
<!-- [en] -->

- Support Ubuntu 22.04 with installation script
- Module mail_history and fetchmail_thread_default in base image DB
- Makefile can generate image DB in parallel with `image_db_create_all_parallel`
- Makefile can run all code_generator with `run_parallel_cg` and `run_parallel_cg_template`
- Script to generate Pycharm configuration and exclude directory
- Support docker alpha+beta
- Limit memory execution when install in develop
- Template nginx configuration
- Script code count statistic
- Script show OCA evolution module statistic
- Windows development support, check documentation installation
- New project (code generator to create module) support params configuration
- Module sync_external_model to synchronise Odoo models with module

<!-- [fr] -->

- Support d'Ubuntu 22.04 avec script d'installation
- Module mail_history et fetchmail_thread_default dans l'image DB de base
- Le Makefile peut générer l'image DB en parallèle avec `image_db_create_all_parallel`
- Le Makefile peut exécuter tous les code_generator avec `run_parallel_cg` et `run_parallel_cg_template`
- Script pour générer la configuration PyCharm et exclure les répertoires
- Support docker alpha+beta
- Limitation de la mémoire d'exécution lors de l'installation en développement
- Template de configuration nginx
- Script de statistiques de comptage de code
- Script montrant l'évolution des modules OCA
- Support du développement Windows, consulter la documentation d'installation
- Nouveau projet (code generator pour créer un module) supporte la configuration par paramètres
- Module sync_external_model pour synchroniser les modèles Odoo avec un module

<!-- [en] -->
## Changed
<!-- [fr] -->
## Modifié
<!-- [en] -->

- Odoo 12.0 update from 22-07-2020 to 01-01-2023
- Update pip dependency with security update
    - Pillow==9.3.0
    - psycopg2==2.9.5
    - Werkzeug==0.16.1
    - check diff of file pyproject.toml for all information
- Update to Python==3.7.16
- Update poetry==1.3.1
- Update multilingual-markdown==1.0.3
- Update imagedb with all Odoo update
- Repo documentation-user from Odoo change to documentation
- Repo odooaktiv/QuotationRevision is deleted
- Update all repo (91) to end of 2022
- Rename module project_task_subtask_time_range => project_time_budget
- Rename module project_task_time_range => project_time_range
- Refactor script emplacement, create directory in ./script/ per subject
- Use command parallel in Makefile
- Update sphinx version
- Improve script location

<!-- [fr] -->

- Mise à jour Odoo 12.0 du 22-07-2020 au 01-01-2023
- Mise à jour des dépendances pip avec correctif de sécurité
    - Pillow==9.3.0
    - psycopg2==2.9.5
    - Werkzeug==0.16.1
    - vérifier le diff du fichier pyproject.toml pour toutes les informations
- Mise à jour vers Python==3.7.16
- Mise à jour poetry==1.3.1
- Mise à jour multilingual-markdown==1.0.3
- Mise à jour imagedb avec toutes les mises à jour Odoo
- Le dépôt documentation-user d'Odoo change pour documentation
- Le dépôt odooaktiv/QuotationRevision est supprimé
- Mise à jour de tous les dépôts (91) à fin 2022
- Renommage du module project_task_subtask_time_range => project_time_budget
- Renommage du module project_task_time_range => project_time_range
- Refactorisation de l'emplacement des scripts, création de répertoires dans ./script/ par sujet
- Utilisation de la commande parallel dans le Makefile
- Mise à jour de la version sphinx
- Amélioration de l'emplacement des scripts

<!-- [en] -->
### Fixed
<!-- [fr] -->
### Corrigé
<!-- [en] -->

- Debian 11 installation script
- Test result
- OSX installation (not finish to support)
- Poetry update support '~='

<!-- [fr] -->

- Script d'installation Debian 11
- Résultats de tests
- Installation OSX (support non terminé)
- La mise à jour de Poetry supporte '~='

<!-- [en] -->
### Removed
<!-- [fr] -->
### Supprimé
<!-- [en] -->

- Ubuntu 18.04 is broken, need to install manually nodejs and npm
- Module contract_portal and remove signature in portal contract, need an update
- Downgrade module helpdesk_mgmt to remove email team and tracking field
    - Module helpdesk_partner
    - Module helpdesk_service_call
    - Module helpdesk_supplier
    - Module helpdesk_mrp
    - Module helpdesk_mailing_list
    - Module helpdesk_join_team
- Module project_time_management
- Support of vatnumber, too old
- Deprecated python dependency like pycrypto

<!-- [fr] -->

- Ubuntu 18.04 est cassé, besoin d'installer manuellement nodejs et npm
- Module contract_portal et suppression de la signature dans le portail de contrat, nécessite une mise à jour
- Rétrogradation du module helpdesk_mgmt pour supprimer l'équipe email et le champ de suivi
    - Module helpdesk_partner
    - Module helpdesk_service_call
    - Module helpdesk_supplier
    - Module helpdesk_mrp
    - Module helpdesk_mailing_list
    - Module helpdesk_join_team
- Module project_time_management
- Support de vatnumber, trop ancien
- Dépendances Python dépréciées comme pycrypto

<!-- [common] -->

## [1.4.0] - 2022-10-05

<!-- [en] -->
**Migration note**

- Update module `website`,`website_form_builder`.
- For dev, run `poetry cache clear --all pypi`

<!-- [fr] -->
**Note de migration**

- Mettre à jour les modules `website`,`website_form_builder`.
- Pour le développement, exécuter `poetry cache clear --all pypi`

<!-- [en] -->
### Added
<!-- [fr] -->
### Ajouté
<!-- [en] -->

- Script run_parallel_test.sh to execute all tests in parallel for better execution speed
- Documentation to use docker in production
- Add repo:
    - Ajepe odoo-addons to support restful
    - OmniaGIT Odoo PLM
    - MathBenTech family-management
    - erplibre-3D-printing-addons
- Add module:
    - iohub_connector to support mqtt
    - website_snippet_all to install all snippets, extracted from all themes
    - website_blog_snippet_all to install website_snippet_all with website_blog and associated snippet
    - sinerkia_jitsi_meet to integrate Jitsi
    - erplibre_website_snippets_jitsi to integrate Jitsi in snippet, work in progress
- Add module by default:
    - auto_backup
    - muk_website_branding
    - website_snippet_anchor
    - website_anchor_smooth_scroll
    - crm_team_quebec
    - partner_no_vat
- Documentation Odoo dev
- Format command supported addons
- Install theme with Odoo command
- Script to install theme addons
- Image website with default theme
- Image erplibre demo
- Test with coverage

<!-- [fr] -->

- Script run_parallel_test.sh pour exécuter tous les tests en parallèle pour une meilleure vitesse d'exécution
- Documentation pour utiliser Docker en production
- Ajout de dépôts :
    - Ajepe odoo-addons pour supporter restful
    - OmniaGIT Odoo PLM
    - MathBenTech family-management
    - erplibre-3D-printing-addons
- Ajout de modules :
    - iohub_connector pour supporter mqtt
    - website_snippet_all pour installer tous les snippets, extraits de tous les thèmes
    - website_blog_snippet_all pour installer website_snippet_all avec website_blog et les snippets associés
    - sinerkia_jitsi_meet pour intégrer Jitsi
    - erplibre_website_snippets_jitsi pour intégrer Jitsi dans les snippets, travail en cours
- Ajout de modules par défaut :
    - auto_backup
    - muk_website_branding
    - website_snippet_anchor
    - website_anchor_smooth_scroll
    - crm_team_quebec
    - partner_no_vat
- Documentation Odoo dev
- Commande de formatage pour les addons supportés
- Installation de thème avec la commande Odoo
- Script pour installer les addons de thème
- Image du site web avec thème par défaut
- Image démo erplibre
- Tests avec couverture

<!-- [en] -->
### Changed
<!-- [fr] -->
### Modifié
<!-- [en] -->

- Downgrade sphinx to 1.6.7 to support Odoo dev documentation
- Update to poetry==1.1.14
- Update pip dependency with security update
    - Pillow==9.0.1
    - PyPDF2==1.27.8
    - lxml==4.9.1
- Code generator export website with attachments and scss design file with documentation
- Code generator support multiple snippets
- Into repo Numigi_odoo-project-addons rename module project_template to project_template_numigi
- Into repo Numigi_odoo-product-addons rename module product_dimension to product_dimension_numigi
- Into repo Numigi_odoo-partner-addons, re-enable auto-install module
- Into repo muk-it_muk_website, re-enable auto-install module

<!-- [fr] -->

- Rétrogradation de sphinx à 1.6.7 pour supporter la documentation Odoo dev
- Mise à jour vers poetry==1.1.14
- Mise à jour des dépendances pip avec correctif de sécurité
    - Pillow==9.0.1
    - PyPDF2==1.27.8
    - lxml==4.9.1
- Le code generator exporte le site web avec les pièces jointes et le fichier de design scss avec documentation
- Le code generator supporte les snippets multiples
- Dans le dépôt Numigi_odoo-project-addons, renommage du module project_template en project_template_numigi
- Dans le dépôt Numigi_odoo-product-addons, renommage du module product_dimension en product_dimension_numigi
- Dans le dépôt Numigi_odoo-partner-addons, réactivation du module auto-install
- Dans le dépôt muk-it_muk_website, réactivation du module auto-install

<!-- [en] -->
### Fixed
<!-- [fr] -->
### Corrigé
<!-- [en] -->

- Poetry supports insensitive python dependency
- Code generator new project supports relative path and check duplicated paths
- Muk web theme table header background-color and on hover for Many2many
- Script docker-compose use lowercase name
- website_form_builder HTML support and allow option to align send button
- Odoo cherry-pick 2 commits bus fix
- Minor fix css color into module hr_theme from repo CybroOdoo_OpenHRMS
- Typo in project task when logging time

<!-- [fr] -->

- Poetry supporte les dépendances Python insensibles à la casse
- Le nouveau projet du code generator supporte les chemins relatifs et vérifie les chemins dupliqués
- Couleur d'arrière-plan de l'en-tête de tableau du thème web Muk et survol pour Many2many
- Le script docker-compose utilise des noms en minuscules
- website_form_builder support HTML et option pour aligner le bouton d'envoi
- Cherry-pick Odoo de 2 commits correctif bus
- Correction mineure de couleur CSS dans le module hr_theme du dépôt CybroOdoo_OpenHRMS
- Faute de frappe dans la tâche de projet lors de la saisie du temps

<!-- [en] -->
### Removed
<!-- [fr] -->
### Supprimé
<!-- [en] -->

- Module package erplibre from ERPLibre_erplibre_addons and use instead image creation, check Makefile

<!-- [fr] -->

- Paquet de module erplibre de ERPLibre_erplibre_addons, utiliser à la place la création d'image, voir le Makefile

<!-- [common] -->

## [1.3.0] - 2022-01-25

<!-- [en] -->
**Migration note**

With new version of poetry, a bug occurs in the update. The solution is to delete the directory to let it
recreate. `rm -rf ~/.poetry`

<!-- [fr] -->
**Note de migration**

Avec la nouvelle version de poetry, un bogue survient lors de la mise à jour. La solution est de supprimer le répertoire pour le laisser
se recréer. `rm -rf ~/.poetry`

<!-- [en] -->
### Added
<!-- [fr] -->
### Ajouté
<!-- [en] -->

- Code generator supports view : activity, calendar, diagram, form, graph, kanban, pivot, search, timeline and tree
- Code generator supports portal view field and form creation
- Code generator generates generic snippets for demo_portal
- Code generator generates code_generator with code_generator_code_generator
- Code generator tests mariadb migrator
- Code generator supports javascript interpretation for snippet
- Code generator supports inheritance
- Code generator new project to create the suite of generation code
- Script to test the generation of module `code_generator`
- Make test_full_fast to run all test in parallel
- Module `web_timeline` and `web_diagram_position` in base image.
- Module `odoo-formio` from novacode-nl
- Module `design_themes` from Odoo
- Format python header with isort

<!-- [fr] -->

- Le code generator supporte les vues : activity, calendar, diagram, form, graph, kanban, pivot, search, timeline et tree
- Le code generator supporte la création de champs de vue portail et de formulaires
- Le code generator génère des snippets génériques pour demo_portal
- Le code generator génère code_generator avec code_generator_code_generator
- Le code generator teste le migrateur mariadb
- Le code generator supporte l'interprétation javascript pour les snippets
- Le code generator supporte l'héritage
- Nouveau projet du code generator pour créer la suite de génération de code
- Script pour tester la génération du module `code_generator`
- Make test_full_fast pour exécuter tous les tests en parallèle
- Module `web_timeline` et `web_diagram_position` dans l'image de base.
- Module `odoo-formio` de novacode-nl
- Module `design_themes` d'Odoo
- Formatage de l'en-tête Python avec isort

<!-- [en] -->
### Changed
<!-- [fr] -->
### Modifié
<!-- [en] -->

- Update to Python==3.7.12
- Update to poetry==1.1.12
- Update pip dependency with security update
    - Pillow==9.0.0
    - lxml==4.7.1
    - babel==2.9.1
    - pyyaml==6.0
    - reportlab==3.6.5
- Web diagram module has all color of the rainbow in option
- Refactor and simplify code of code_generator, better support of code reader

<!-- [fr] -->

- Mise à jour vers Python==3.7.12
- Mise à jour vers poetry==1.1.12
- Mise à jour des dépendances pip avec correctif de sécurité
    - Pillow==9.0.0
    - lxml==4.7.1
    - babel==2.9.1
    - pyyaml==6.0
    - reportlab==3.6.5
- Le module web diagram a toutes les couleurs de l'arc-en-ciel en option
- Refactorisation et simplification du code du code_generator, meilleur support du lecteur de code

<!-- [en] -->
### Fixed
<!-- [fr] -->
### Corrigé
<!-- [en] -->

- Downgrade Werkzeug==0.11.15, only this version is supported by Odoo 12.0. This fixes some http request behind a proxy.

<!-- [fr] -->

- Rétrogradation Werkzeug==0.11.15, seule cette version est supportée par Odoo 12.0. Cela corrige certaines requêtes HTTP derrière un proxy.

<!-- [common] -->

## [1.2.1] - 2021-09-28

<!-- [en] -->
### Added
<!-- [fr] -->
### Ajouté
<!-- [en] -->

- doc/migration.md

<!-- [fr] -->

- doc/migration.md

<!-- [en] -->
### Changed
<!-- [fr] -->
### Modifié
<!-- [en] -->

- Update pip dependency with security update
    - Jinja2==2.11.3
    - lxml==4.6.3
    - cryptography==3.4.8
    - psutil==5.6.6
    - Pillow==8.3.2
    - Werkzeug==0.15.3
- Script separate generate_config.sh from install_locally.sh
- Improve developer documentation
- More Docker script

<!-- [fr] -->

- Mise à jour des dépendances pip avec correctif de sécurité
    - Jinja2==2.11.3
    - lxml==4.6.3
    - cryptography==3.4.8
    - psutil==5.6.6
    - Pillow==8.3.2
    - Werkzeug==0.15.3
- Séparation du script generate_config.sh de install_locally.sh
- Amélioration de la documentation développeur
- Plus de scripts Docker

<!-- [en] -->
#### Code generator
<!-- [fr] -->
#### Code generator
<!-- [en] -->

- Improve db_servers generation code
- Improve wizard generate UI menu

<!-- [fr] -->

- Amélioration du code de génération db_servers
- Amélioration du menu UI de l'assistant de génération

<!-- [en] -->
### Fixed
<!-- [fr] -->
### Corrigé
<!-- [en] -->

- Mobile view menu item in Web interface from muk_web_theme

<!-- [fr] -->

- Élément de menu vue mobile dans l'interface Web de muk_web_theme

<!-- [common] -->

## [1.2.0] - 2021-07-21

<!-- [en] -->
**Migration note**

Because addons repository has change, config file need to be updated.

- When upgrading to version 1.2.0:
    - From docker
        - Clone project if only download docker-compose
<!-- [fr] -->
**Note de migration**

Parce que le dépôt d'addons a changé, le fichier de configuration doit être mis à jour.

- Lors de la mise à niveau vers la version 1.2.0 :
    - Depuis docker
        - Cloner le projet si vous avez seulement téléchargé docker-compose
<!-- [common] -->
            - `git init`
            - `git remote add origin https://github.com/erplibre/erplibre`
            - `git fetch`
            - `mv ./docker-compose.yml /tmp/temp_docker-compose.yml`
            - `git checkout master`
            - `mv /tmp/temp_docker-compose.yml ./docker-compose.yml`
<!-- [en] -->
        - Update `./docker-compose.yml` depending of difference with git.
        - Run script `make docker_exec_erplibre_gen_config`
        - Restart the docker `make docker_restart_daemon`
    - From vanilla
        - Run script `make install_dev`
        - Restart your daemon
        - Regenerate master password manually

<!-- [fr] -->
        - Mettre à jour `./docker-compose.yml` selon les différences avec git.
        - Exécuter le script `make docker_exec_erplibre_gen_config`
        - Redémarrer le docker `make docker_restart_daemon`
    - Depuis une installation vanilla
        - Exécuter le script `make install_dev`
        - Redémarrer votre daemon
        - Régénérer le mot de passe maître manuellement

<!-- [en] -->
### Added
<!-- [fr] -->
### Ajouté
<!-- [en] -->

- Adapt script to give an execution status
- Multilingual markdown
- Guide to use Cloudflare with DDNS
- Script to check git diff and ignore date
- Repo with ERPLibre image
- Improve git repo usage, filter repo by use case
- ERPLibre theme website of TechnoLibre
- ERPLibre website snippet
    - Basic HTML snippets
    - Snippet card
    - Snippet timelines
- Module contract_digitized_signature with contract_portal
- Module disable auto_backup
- Odoo cli db command to manipulate restoration db
- Odoo cli i18n command to generate i18n pot files

<!-- [fr] -->

- Adaptation du script pour donner un statut d'exécution
- Markdown multilingue
- Guide pour utiliser Cloudflare avec DDNS
- Script pour vérifier le diff git et ignorer la date
- Dépôt avec l'image ERPLibre
- Amélioration de l'utilisation du dépôt git, filtrer les dépôts par cas d'utilisation
- Thème de site web ERPLibre de TechnoLibre
- Snippet de site web ERPLibre
    - Snippets HTML de base
    - Snippet carte
    - Snippets chronologie
- Module contract_digitized_signature avec contract_portal
- Module disable auto_backup
- Commande CLI Odoo db pour manipuler la restauration de base de données
- Commande CLI Odoo i18n pour générer les fichiers pot i18n

<!-- [en] -->
#### Makefile
<!-- [fr] -->
#### Makefile
<!-- [en] -->

- Format code
- Code generator test
- Addons installation
- OS installation
- Restore database
- Docker execution

<!-- [fr] -->

- Formatage du code
- Test du code generator
- Installation des addons
- Installation du système d'exploitation
- Restauration de base de données
- Exécution Docker

<!-- [en] -->
#### Code generator
<!-- [fr] -->
#### Code generator
<!-- [en] -->

- Code generator for Odoo module, depending of ERPLibre
- Support map geospatial
- Support i18n
- Script to transform Python and XML to Python code writer script to regenerate themselves

<!-- [fr] -->

- Code generator pour les modules Odoo, dépendant d'ERPLibre
- Support des cartes géospatiales
- Support i18n
- Script pour transformer Python et XML en script d'écriture de code Python pour se régénérer eux-mêmes

<!-- [en] -->
### Changed
<!-- [fr] -->
### Modifié
<!-- [en] -->

- Update Python dependency with Poetry
- Format all Python code with black
- Module auto_backup with sftp host key
- Module muk_website_branding use ERPLibre branding
- Update docs with vscode support, custom document layout, custom email template and trick to use params to share
  variable

<!-- [fr] -->

- Mise à jour des dépendances Python avec Poetry
- Formatage de tout le code Python avec black
- Module auto_backup avec clé d'hôte sftp
- Le module muk_website_branding utilise le branding ERPLibre
- Mise à jour de la documentation avec le support vscode, mise en page de document personnalisée, modèle d'email personnalisé et astuce pour utiliser les paramètres de partage
  de variables

<!-- [en] -->
#### Docker
<!-- [fr] -->
#### Docker
<!-- [en] -->

- Use buster python 3.7.7 image to remove pyenv
- Update Postgresql to support Postgis
- Support volume addons /ERPLibre/addons/addons

<!-- [fr] -->

- Utilisation de l'image buster python 3.7.7 pour supprimer pyenv
- Mise à jour de PostgreSQL pour supporter PostGIS
- Support du volume addons /ERPLibre/addons/addons

<!-- [en] -->
### Fixed
<!-- [fr] -->
### Corrigé
<!-- [en] -->

- Ubuntu installation
- Poetry installation
- Geospatial with postgis can be installed

<!-- [fr] -->

- Installation Ubuntu
- Installation de Poetry
- Le géospatial avec PostGIS peut être installé

<!-- [common] -->

## [1.1.1] - 2020-12-11

<!-- [en] -->
### Added
<!-- [fr] -->
### Ajouté
<!-- [en] -->

- Developer, test, migration and user documentation
- Branding ERPLibre with muk_branding
- Uninstall module from parameter Odoo
- Makefile to generate ERPLibre documentation WIP
- Docker support volume on /etc/odoo
- Docker support update database

<!-- [fr] -->

- Documentation développeur, test, migration et utilisateur
- Branding ERPLibre avec muk_branding
- Désinstallation de module depuis les paramètres Odoo
- Makefile pour générer la documentation ERPLibre (travail en cours)
- Support Docker du volume sur /etc/odoo
- Support Docker de la mise à jour de base de données

<!-- [en] -->
### Changed
<!-- [fr] -->
### Modifié
<!-- [en] -->

- Better documentation on how to use ERPLibre and release
- Support wkhtmltox_0.12.6-1

<!-- [fr] -->

- Meilleure documentation sur l'utilisation d'ERPLibre et les versions
- Support de wkhtmltox_0.12.6-1

<!-- [en] -->
### Fixed
<!-- [fr] -->
### Corrigé
<!-- [en] -->

- db_backup to accept public host key on sftp
- Docker dependency
- Freeze poetry version 1.0.10

<!-- [fr] -->

- db_backup pour accepter la clé d'hôte publique sur sftp
- Dépendances Docker
- Gel de la version poetry 1.0.10

<!-- [common] -->

## [1.1.0] - 2020-09-30

<!-- [en] -->
### Added
<!-- [fr] -->
### Ajouté
<!-- [en] -->

- Docker
- Pyenv to manage python version
- Poetry to manage python dependencies
    - Script poetry_update to search all dependencies in addons
- Travis CI WIP
- TODO.md
- Guide to update all repositories with community
- Update manifest
    - Add missing OCA repos
    - Add medical, property management and more
    - Add cloud/saas repo

<!-- [fr] -->

- Docker
- Pyenv pour gérer les versions Python
- Poetry pour gérer les dépendances Python
    - Script poetry_update pour rechercher toutes les dépendances dans les addons
- Travis CI (travail en cours)
- TODO.md
- Guide pour mettre à jour tous les dépôts avec la communauté
- Mise à jour du manifeste
    - Ajout des dépôts OCA manquants
    - Ajout de médical, gestion immobilière et plus
    - Ajout du dépôt cloud/saas

<!-- [en] -->
### Changed
<!-- [fr] -->
### Modifié
<!-- [en] -->

- Update to Odoo Community 12.0 and all addons
- Rename venv to .venv
- More documentation on how to use ERPLibre

<!-- [fr] -->

- Mise à jour vers Odoo Community 12.0 et tous les addons
- Renommage de venv en .venv
- Plus de documentation sur l'utilisation d'ERPLibre

<!-- [common] -->

## [1.0.1] - 2020-07-14

<!-- [en] -->
### Added
<!-- [fr] -->
### Ajouté
<!-- [en] -->

- Improved documentation with development and production environment
- Improved documentation with git repo
- Move default.xml manifest to root, the default location
- Support default.staged.xml to update prod with dev
- Feature to show diff between manifests or between repo of different manifests
- Update manifest
    - Muk theme in erplibre_base
    - Add draft account invoice approbation in portal
    - New module sale_fix_update_price_unit_when_update_qty
    - New module account_invoice_approbation
    - New module sale_margin_editor

<!-- [fr] -->

- Amélioration de la documentation avec l'environnement de développement et de production
- Amélioration de la documentation avec le dépôt git
- Déplacement du manifeste default.xml à la racine, l'emplacement par défaut
- Support de default.staged.xml pour mettre à jour la prod avec le dev
- Fonctionnalité pour afficher le diff entre les manifestes ou entre les dépôts de différents manifestes
- Mise à jour du manifeste
    - Thème Muk dans erplibre_base
    - Ajout du brouillon d'approbation de facture dans le portail
    - Nouveau module sale_fix_update_price_unit_when_update_qty
    - Nouveau module account_invoice_approbation
    - Nouveau module sale_margin_editor

<!-- [en] -->
### Fixed
<!-- [fr] -->
### Corrigé
<!-- [en] -->

- Production installation with git_repo

<!-- [fr] -->

- Installation de production avec git_repo

<!-- [common] -->

## [1.0.0] - 2020-07-04

<!-- [en] -->
### Added
<!-- [fr] -->
### Ajouté
<!-- [en] -->

- Environment of development, discovery and production with documentation and script.
- Google git-repo to support addons repository instead of using Git submodule.

<!-- [fr] -->

- Environnement de développement, découverte et production avec documentation et scripts.
- Google git-repo pour supporter le dépôt d'addons au lieu d'utiliser les sous-modules Git.

<!-- [en] -->
### Removed
<!-- [fr] -->
### Supprimé
<!-- [en] -->

- Git submodule

<!-- [fr] -->

- Sous-modules Git

<!-- [common] -->

## [0.1.1] - 2020-04-28

<!-- [en] -->
### Added
<!-- [fr] -->
### Ajouté
<!-- [en] -->

- Support helpdesk supplier, helper, employee and services
- Support [SanteLibre.ca](https://santelibre.ca) with MRP, website, hr, ecommerce
- Donation module with thermometer for website
- Script to fork project and all repos in submodule to create ERPLibre

<!-- [fr] -->

- Support du helpdesk fournisseur, assistant, employé et services
- Support de [SanteLibre.ca](https://santelibre.ca) avec MRP, site web, RH, commerce en ligne
- Module de don avec thermomètre pour le site web
- Script pour forker le projet et tous les dépôts en sous-module pour créer ERPLibre

<!-- [common] -->

## [0.1.0] - 2020-04-20

<!-- [en] -->
### Added
<!-- [fr] -->
### Ajouté
<!-- [en] -->

- Move project from https://github.com/mathbentech/InstallScript to ERPLibre.
- Support of Odoo Community 12.0 2019-11-19 94bcbc92e5e5a6fd3de7267e3c01f8c11fb045f4.

<!-- [fr] -->

- Déplacement du projet de https://github.com/mathbentech/InstallScript vers ERPLibre.
- Support d'Odoo Community 12.0 2019-11-19 94bcbc92e5e5a6fd3de7267e3c01f8c11fb045f4.

<!-- [en] -->
### Changed
<!-- [fr] -->
### Modifié
<!-- [en] -->

- Support scrummer, project, sale, website, helpdesk and hr
- Support Nginx and improve installation

<!-- [fr] -->

- Support de scrummer, projet, vente, site web, helpdesk et RH
- Support de Nginx et amélioration de l'installation

<!-- [en] -->
### Fixed
<!-- [fr] -->
### Corrigé
<!-- [en] -->

- Support only python3.6 and python3.7, python3.8 causes error in runtime.

<!-- [fr] -->

- Support uniquement de python3.6 et python3.7, python3.8 cause des erreurs à l'exécution.

<!-- [common] -->

[Unreleased]: https://github.com/ERPLibre/ERPLibre/compare/v1.8.0...HEAD

[1.8.0]: https://github.com/ERPLibre/ERPLibre/compare/v1.7.0...v1.8.0

[1.7.0]: https://github.com/ERPLibre/ERPLibre/compare/v1.6.0...v1.7.0

[1.6.0]: https://github.com/ERPLibre/ERPLibre/compare/v1.5.0...v1.6.0

[1.5.0]: https://github.com/ERPLibre/ERPLibre/compare/v1.4.0...v1.5.0

[1.4.0]: https://github.com/ERPLibre/ERPLibre/compare/v1.3.0...v1.4.0

[1.3.0]: https://github.com/ERPLibre/ERPLibre/compare/v1.2.1...v1.3.0

[1.2.1]: https://github.com/ERPLibre/ERPLibre/compare/v1.2.0...v1.2.1

[1.2.0]: https://github.com/ERPLibre/ERPLibre/compare/v1.1.1...v1.2.0

[1.1.1]: https://github.com/ERPLibre/ERPLibre/compare/v1.0.1...v1.1.1

[1.1.0]: https://github.com/ERPLibre/ERPLibre/compare/v1.0.1...v1.1.0

[1.0.1]: https://github.com/ERPLibre/ERPLibre/compare/v1.0.0...v1.0.1

[1.0.0]: https://github.com/ERPLibre/ERPLibre/compare/v0.1.1...v1.0.0

[0.1.1]: https://github.com/ERPLibre/ERPLibre/compare/v0.1.0...v0.1.1

[0.1.0]: https://github.com/ERPLibre/ERPLibre/releases/tag/v0.1.0
