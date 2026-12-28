# ERPLibre mobile test bench — design

Status: design settled, not implemented. Branch `dev/mobile_bench`, based
on `dev/todo_mobile_uiautomator`. Plan:
`docs/superpowers/plans/2026-12-06-erplibre-mobile-bench.md`.

## 1. Intent

The uiautomator scenarios of the mobile app (`migration_history`,
`create_and_sync`, `sync_stars`, `chat_push`) need a server to talk to. Today
that server is whatever `private/mobile/uiautomator.env` points at, so every
run that writes asks for confirmation and leaves its traces on a server that
also serves other things. Chat push also needs a working ntfy server and a
Web Push device registered on the server side, which no single command sets up.

The bench gives this computer a **disposable** server stack that the phone
reaches over Wi-Fi. One TUI drives it: Odoo 18 with a throwaway database, a
private ntfy, http and https entry points, the phone over adb Wi-Fi, the
bench APK, the bench application inside the app, the scenarios, and Android
emulators as extra targets. Because the database is disposable, a test run
needs no confirmation, and a broken state is fixed by **reset**, not by
investigation.

## 2. Decided by the user (as decided)

1. A local Odoo 18 instance from this ERPLibre checkout serves a dedicated,
   disposable database `mobile_bench`, which the TUI can create, reset and
   drop. It has Discuss, `erplibre_mobile_chat`, `project` and `crm`, and two
   test users: `bench_phone` (the account the phone's app uses) and
   `bench_peer` (the other person, driven from the PC over JSON-RPC). It
   listens on the computer's LAN address so the phone reaches it over Wi-Fi.
2. A local ntfy server, reusing TODO's ntfy deployment or its binary, with
   Odoo configured to publish chat pushes to it.
3. BOTH http and https:
   - http goes with the app's « Autoriser http » and a bench APK built with
     `-PlanCleartext`.
   - https uses a local test CA plus a server certificate for the LAN
     IP/hostname, and Odoo and ntfy are served over TLS.
   - The TUI helps install the CA on the phone (Android user CA).
   - Only the bench/debug build trusts user CAs.
4. The phone is detected over USB and then switched to adb over Wi-Fi. This
   continues `_mobile_wifi_auto`, pairing and disconnect with
   auto-reconnect, a remembered address, and a status that is always visible.
5. The bench APK is installed with `adb install -r` only. The bench never
   uninstalls and never clears data.
6. A SECOND application, pointing at the bench, is added in Services ›
   « Applications ». The user's existing demo application is never touched.
7. The scenarios run AGAINST THE BENCH, and the bench writes their config
   itself with no confirmation prompt. The TUI shows the result of each check
   and the failure screenshots.
8. The AVDs `ERPLibre_API_29` / `ERPLibre_API_24` can be started from the
   TUI as extra targets for the same tests (keyboard check on old Android).
9. TODO › Execute › Mobile gets an entry that opens the TUI.
10. The TUI is Textual, like the repo's other `*_tui.py`.
11. `erplibre_mobile_chat` comes from THIS checkout's
    `odoo18.0/addons/ERPLibre_erplibre_addons`, ref
    `ERPLibre/18.0_mobile_chat` (commit `c9d42c8` when the design was
    settled, module version `18.0.1.6.0`). The TUI shows the exported commit
    and lets the user fetch the ref again over the repo's https remote.
12. The phone's app is debug-signed by this computer: `adb install -r` of a
    local debug build replaces it and keeps its data. The bench still
    refuses `INSTALL_FAILED_UPDATE_INCOMPATIBLE` with a message, as a safety
    net, and never uninstalls to get past it.
13. `bench_setup` lives in the app repo's `test-uiautomator` (branch
    `dev/mobile_uiautomator`) and is written AFTER the `chat_push` work in
    progress there is committed. The bench calls `run.py bench_setup` by
    name, so the ERPLibre side needs only that name and is built first.
14. The app needs a WebView at least as recent as its Vite build target
    (Chrome ~107). The emulators' stock WebView 74 shows the app's
    « update WebView » message, which the app gains separately. The bench
    reports the WebView version of each target and does not run scenarios
    on a target below the floor.

## 3. Goals, non-goals, anti-goals

Goals
- From a cold computer, one TUI session goes to "scenarios green on the phone
  over https" with these manual steps only:
  - plug in USB once;
  - install the CA once;
  - touch the biometric sensor if the app asks.
- `reset` returns the server to a known state in seconds (template copy), not
  minutes (module install).
- The bench survives the phone's IP or the PC's IP changing. It re-detects,
  reconnects and re-issues the server certificate under the same CA, so the
  phone needs no new CA import.
- Every pure function has an offline unit test that runs in seconds.

Non-goals
- Production-like deployment. That is done by nginx/certbot/systemd elsewhere.
- Multi-version Odoo. The bench is 18.0 only and refuses to start on another
  `.odoo-version`.
- Running several benches in parallel, or sharing the bench with other
  computers.
- Replacing `long_test/mobile_sync*.py` from `dev/mobile_chat`. Those keep
  their own `.synctest` package and CDP door.

Anti-goals (the bench must never do these)
- Touch the user's demo application in the app, its credentials or its data:
  no edit, no delete, no `pm clear`, no uninstall.
- Write anywhere outside `private/mobile_bench/` and `cache/mobile_bench/`,
  except where it reads `private/mobile/uiautomator.env`, which it never
  writes.
- Drop or reset a database whose name is not `mobile_bench` or
  `mobile_bench_tpl`. This is a hard-coded check, not a setting.
- Install or modify system services: no sudo, and the system `ntfy` service
  is left alone.
- Bind Odoo to a non-loopback interface, or bind anything to `0.0.0.0`.

## 4. Constraints (facts that shape the design)

- Odoo 18 has no HTTP TLS option. With `workers = 0` the bus websocket is
  served on the web port.
- `erplibre_mobile_chat` is not on the checked-out branch of the addons
  repo. It lives on branch `18.0_mobile_chat` of `ERPLibre_erplibre_addons`,
  reachable as the remote-tracking ref `ERPLibre/18.0_mobile_chat` (remote
  `ERPLibre`, https). It depends on `mail` only. The same ref also carries
  `erplibre_turn` and `erplibre_mobile_gateway`, which the bench does not
  export.
- The bench runs from an ERPLibre checkout that has `odoo18.0/`. A git
  worktree of the ERPLibre repo has no `odoo18.0/` (Google Repo manages it
  in the main checkout only), so the offline unit tests never need it and
  the real smoke check takes the checkout root as an argument.
- The app is built with Vite; its WebView floor is the Vite build target
  (Chrome ~107). The API 29 emulator image ships WebView 74.
- `adb install -r` answers `INSTALL_FAILED_UPDATE_INCOMPATIBLE` when the
  installed app is signed with another key. Getting past it needs an
  uninstall, which erases the app's data.
- The module has no ntfy setting. The phone registers a Web Push device whose
  endpoint is a URL on ntfy. Odoo POSTs to that endpoint with `requests`
  (2 s timeout, using the VAPID keys in `ir.config_parameter`). The
  `odoo=` part of the `erplibre-ntfy:setup` link gives the ntfy URL as Odoo
  reaches it.
- `uia/device.py` hard-codes `PACKAGE = "ca.erplibre.home"`. The bench APK is
  therefore the user's package, installed with `install -r`, so data is kept.
- Neither `network_security_config*.xml` trusts user CAs.
- `compile_and_run.sh` builds `:app:assembleDebug` and runs `install -r`.
  `ALL_ABIS=1` is needed for the x86_64 emulators.
- The `chat_push` scenario needs an APK built from the chat code
  (`dev/mobile_chat`, the main app checkout). The scenarios themselves run
  from the `_uia` worktree (`dev/mobile_uiautomator`).
- `private/` is versioned, so secrets need a `.gitignore` entry, as
  `/private/sceau/` already has.
- Unit tests live in `test/` and must run in seconds without Odoo, adb or a
  network.

## 5. Decisions

### 5.1 Branch base

| Option | For | Against |
|---|---|---|
| `master` | Merges alone | Duplicates or waits for `mobile_uia.py`, menu [1]–[13], `private_dir` |
| **`dev/todo_mobile_uiautomator`** | Reuses `mobile_uia`, `mobile_build`, the menu numbering test | Merge order: that branch goes first |
| `dev/mobile_chat` | Has the harness and ntfy tooling | 322 unmerged commits; the bench would depend on all of them |

**Chosen: `dev/todo_mobile_uiautomator`.** Code from `dev/mobile_chat` is
ported selectively:
- `script/todo/ntfy_mobile.py` and its unit tests are brought over
  **byte-identical** (`git checkout dev/mobile_chat -- <file>`), so the later
  merge of `dev/mobile_chat` resolves trivially.
- From `long_test/mobile_sync_odoo.py` and `long_test/mobile_sync_ntfy.py`,
  only the functions the bench needs are re-written into
  `script/todo/mobile_bench_server.py`. `script/` never imports `long_test/`.

### 5.2 Odoo instance and database

| Option | For | Against |
|---|---|---|
| Main `config.conf` + `./run.sh -d mobile_bench` | No new config | Shares port 8069, `list_db`, the full addons path; conflicts with the user's dev instance |
| `./odoo_bin.sh db create` | Existing CLI | Needs `erplibre_odoo_cli_base`, uses the main rc, no template |
| **Own conf + `odoo-bin -i` template + `createdb -T` copy** | Isolated, seconds-fast reset, proven in `mobile_sync_odoo` | One more conf generator to maintain |

**Chosen: own conf + template.**
- Conf is `private/mobile_bench/odoo.conf` (0600), rendered by a pure
  function:
  - `http_interface = 127.0.0.1`, `http_port = 18069`, `workers = 0`,
    `max_cron_threads = 1` (the chat push queue needs crons)
  - `proxy_mode = True`, `list_db = False`, `dbfilter = ^mobile_bench$`
  - `admin_passwd` = a random value
  - `data_dir` = `cache/mobile_bench/data`, `logfile` =
    `cache/mobile_bench/log/odoo.log`
  - SMTP pointed at a dead local port
  - `addons_path` = Odoo core + `ERPLibre_erplibre_addons` +
    `cache/mobile_bench/addons_extra`
- **Module source.** `erplibre_mobile_chat` is exported with
  `git -C odoo18.0/addons/ERPLibre_erplibre_addons archive <ref>
  erplibre_mobile_chat | tar -x -C cache/mobile_bench/addons_extra`.
  - The repo is this checkout's `odoo18.0/addons/ERPLibre_erplibre_addons`
    and the ref is `ERPLibre/18.0_mobile_chat`. The ref is already fetched;
    the export reads it as it stands and never fetches on its own.
  - « Fetch again » (Server panel, `m`) runs
    `git -C <repo> fetch ERPLibre 18.0_mobile_chat` over the https remote.
    It updates only the remote-tracking ref: no checkout, merge or reset.
    It needs no SSH key.
  - This leaves the Google Repo checkout's branch and working tree untouched.
    No worktree is added inside a repo-managed directory.
  - The exported commit sha, its subject and the module's manifest
    `version` are recorded in `state.json` and shown in the Server panel
    (for example `c9d42c8 18.0.1.6.0`). After a fetch, a ref that moved past
    the exported sha shows « newer commit available »; `create`/`reset`
    export it and the template key marks the template stale.
  - The repo path and ref are settings. Another local clone that already has
    the branch can be named.
- **Template `mobile_bench_tpl`.**
  1. Run `odoo-bin -c odoo.conf -d mobile_bench_tpl -i
     mail,project,crm,erplibre_mobile_chat --without-demo=all
     --stop-after-init`.
  2. Run `odoo-bin shell` with the post-install script:
     - users `bench_phone` and `bench_peer` (internal, random passwords);
     - a group channel "Bench chat" with both users;
     - a project "Bench project" for the note-sync scenarios;
     - VAPID keys pre-generated with
       `env["mail.push.device"].get_web_push_vapid_public_key()`;
     - `web.base.url` set to the active scheme's URL, with
       `web.base.url.freeze = True`.
  3. Store the template key (module sha + Odoo core commit + post-install
     script hash) in `COMMENT ON DATABASE`. A changed key marks the template
     **stale**.
  4. Build under a temporary name, then rename it atomically.
- **Actions.**
  - **create**: builds the template if it is missing or stale, then copies
    it (`createdb -T mobile_bench_tpl --strategy=file_copy` + filestore copy
    + a new `database.uuid`).
  - **reset**: stop Odoo → terminate connections → drop `mobile_bench` →
    copy the template.
  - **drop**: drops `mobile_bench` and its filestore. **drop all** also drops
    the template.
  - Every drop goes through `assert_bench_db(name)`, which accepts only these
    two names.
- The bench refuses to start when `.odoo-version` is not `18.0` or the
  `.venv.odoo18.0_*` venv is missing. It finds the venv the way
  `versions_installees()` does, never from a hard-coded name.

### 5.3 TLS and the two schemes

| Option | For | Against |
|---|---|---|
| nginx site | Standard | sudo, system config, a system service |
| stunnel / caddy | Small | New dependency |
| **`script/reverse_proxy/main.py` (asyncio, `--tls-cert`)** | Already in repo, no sudo, sets X-Forwarded-* | One process per entry point |

**Chosen: the in-repo reverse proxy for Odoo, ntfy's native TLS for ntfy.**
- Odoo stays on loopback. Two proxy processes face the LAN, and each sets
  `X-Forwarded-Proto` for its own scheme:
  - http: `--listen <lan-ip> --port 18080`
  - https: `--listen <lan-ip> --port 18443 --tls-cert/--tls-key`
- Because `workers = 0`, both use `--websocket-port 18069` (the bus is on the
  web port). One Odoo serves both schemes, and only one code path exposes it.
- ntfy runs from the **binary** `/usr/bin/ntfy` with a bench config. It does
  not use the system service or `_deploy_ntfy_server`, which installs
  system-wide with sudo.
  - `listen-http: <lan-ip>:18090`, `listen-https: <lan-ip>:18453`,
    `cert-file`/`key-file` = the bench server certificate
  - `base-url` = the https URL, `auth-default-access: deny-all`
  - `auth-file` under `private/mobile_bench/ntfy/`, cache under
    `cache/mobile_bench/ntfy/`
  - Accesses come from `ntfy_mobile.access_script`: anonymous write-only on
    `up*`, and the phone gets read-only access on `<prefix>*` with a token.
  - When the binary is missing, the Server panel offers TODO's existing
    "Deploy - Install NTFY notification server" entry. That is the reuse
    path, and it is never run silently.
- Odoo reaches ntfy by plain `http://<lan-ip>:18090`. The setup link carries
  `odoo=` with that URL, so the Odoo process never verifies the bench CA.
  The builder must confirm that the registered endpoint really uses the
  `odoo=` base. If it does not, the fallback is to start Odoo with
  `REQUESTS_CA_BUNDLE` = (certifi bundle + bench CA) concatenated into
  `cache/mobile_bench/ca-bundle.pem`.
- **Certificates** come from `script/reverse_proxy/local_cert.issue(dir,
  names, ca_dir)`:
  - CA in `private/mobile_bench/tls/ca/`, server certificate in
    `private/mobile_bench/tls/server/`.
  - Names: `<lan-ip>`, the hostname, `<hostname>.local`, `localhost`,
    `127.0.0.1`.
  - A separate CA, rather than the Network menu's `~/.erplibre/
    reverse_proxy_tls`, lets the phone drop bench trust without affecting
    anything else.
  - `issue()` gains an optional `ca_name` parameter (the default is
    unchanged), so the phone lists the CA as "ERPLibre mobile bench test CA".
- **App side** (a separate commit in the app repo, on `dev/mobile_chat`,
  the branch the bench APK is built from):
  - A new gradle property `-PtrustUserCa` selects
    `network_security_config_bench.xml`, which allows cleartext and has
    trust anchors `system` + `user`.
  - Release builds and plain `-PlanCleartext` builds are unchanged.
- **ERPLibre side**: `mobile/compile_and_run.sh` belongs to this repo.
  - `--bench` passes `-PlanCleartext -PtrustUserCa`. Gradle ignores a
    property the app does not read, so before the app commit the bench APK
    is a cleartext build that does not trust the bench CA: http works,
    https fails with a certificate error.
  - When `install -r` answers `INSTALL_FAILED_UPDATE_INCOMPATIBLE`, the
    script prints the refusal message and exits with code 3, for the
    bench and for menu [6] alike. It never uninstalls.
  - `<debug-overrides>` was rejected: it would make **every** debug build
    trust user CAs, not only the bench build.

### 5.4 Adding the bench application on the phone

| Option | For | Against |
|---|---|---|
| **uiautomator fills `/applications/add`** | Works on the production-mode bundle the user runs; real UI path | `BiometryUtils.authenticateIfAvailable()` may show a prompt that a person must answer |
| CDP `window.__erplibreTest.addApplication` | No typing | Only on a `npm run build:dev` bundle, and it flips `allowHttp` silently |
| Pairing URI (`dev/mobile_pairing`) | No password typed; tests onboarding | Not in the chat APK branch; needs the pairing server modules on the same db |

**Chosen: uiautomator, as a new scenario `bench_setup`** in
`test-uiautomator` (branch `dev/mobile_uiautomator`, new files only).
- It is written in the app repo AFTER the `chat_push` work in progress in
  that worktree is committed, and it is the last piece built.
- The ERPLibre side knows it only by name: it runs `run.py bench_setup` and
  reads the same summary as for any scenario. Until `run.py --list` names
  it, the Phone panel disables `a` with the reason « bench_setup is not in
  the tests checkout yet ».
- It is idempotent. It opens Applications, and if an entry with the bench
  (url, username) exists it does nothing. Otherwise it fills `#app-add__url`,
  `#app-add__username`, `#app-add__password` and, under the details,
  `#app-add__database`, then submits.
- It never opens the edit route of any entry, and it never presses delete.
- If a biometric prompt appears, the TUI shows "Touch the sensor on the phone"
  and waits up to 60 s.
- For http, it turns on Options › Synchronisation Odoo › « Autoriser http »
  (`UIA_ALLOW_HTTP=1`). The TUI notes that this option is global for the app.
- It then pastes the ntfy setup link into Options › Notifications du
  clavardage for the bench account only.
- The add mechanism is one function, `add_application(method)`, so pairing
  can replace typing once `dev/mobile_pairing` is in the APK branch.

One bench application per scheme: `http://<lan-ip>:18080` and
`https://<lan-ip>:18443` differ in URL, so they are distinct app keys. The
default scheme is https.

### 5.5 Where the code lives and how it is tested

| File | Role |
|---|---|
| `script/todo/mobile_bench.py` | Pure: names/ports/URLs, conf and server.yml rendering, `state.json` and env I/O, `assert_bench_db`, LAN-IP choice, run.py summary parsing |
| `script/todo/mobile_bench_server.py` | Side effects with injected `run`/`popen`: template, copy, drop, start/stop Odoo/ntfy/proxies, pidfiles, health checks |
| `script/todo/mobile_bench_phone.py` | adb: remembered address, reconnect loop step, CA push, APK install variant, emulator start/stop/boot wait |
| `script/todo/mobile_bench_tui.py` | Textual app (`build_app(bench, ...)`, `run_tui`) |
| `script/todo/ntfy_mobile.py` | Byte-identical port from `dev/mobile_chat` |
| `script/todo/mobile_adb.py` | Gains `remembered_address`/`reconnect` helpers, also used by menu [2]–[4] |

- The TUI follows the repo pattern: textual is imported lazily inside
  `build_app`, `textual_setup.ensure()` is called, background work goes
  through `@work` + `call_from_thread`, and builds run under `App.suspend`.
  The `bench` object is injected, so tests pass a fake.
- Launch is **out of process**, like `_coverage_tui`:
  `todo_journal.lancer_au_terminal([sys.executable,
  "script/todo/mobile_bench_tui.py"], check=False, jusqu_au_bout=True)`.
  A TUI crash never takes TODO down.
- Servers run in their own session (`start_new_session`) with pidfiles in
  `cache/mobile_bench/run/`.
  - On quit, the TUI asks "stop servers / leave running" (default: stop).
  - On start, it adopts live pidfiles after a health check:
    `/web/webclient/version_info` for Odoo, `/v1/health` for ntfy.
- Tests:
  - `test/test_todo_mobile_bench.py` covers the pure functions. It asserts in
    particular that drop refuses other names, that the env carries only bench
    URLs, that secret files are 0600, and that `.gitignore` covers
    `/private/mobile_bench/`.
  - `test/test_mobile_bench_tui.py` uses `app.run_test(size=(140, 50))` with
    a fake bench: panel states, key bindings, and the result table filled
    from a canned run.py output.
  - `test/test_todo_menu.py` `TestMobileMenuNumbering` covers entry [14].
  - An optional real check, `long_test/mobile_bench_smoke.py`, does
    create → start → JSON-RPC login as `bench_peer` → reset → drop. No phone.

## 6. TUI

A header line is always visible:
`Server ● running https  |  LAN <lan-ip>  |  Phone ● <model> wifi  |  CA ✓ |
Template ✓ <sha7>`. Each item turns yellow or red with a one-word reason.
Panels are tabs (`TabbedContent`), keys `1`–`5`.

**Server**
- States: `no db` → `building template` → `stopped` → `starting` →
  `running` / `degraded (<service> down)` / `error`.
- The panel shows the URLs of both schemes, the ports, the module source
  sha, and the certificate expiry.
- Actions:
  - `c` create, `r` reset, `d` drop, `D` drop all
  - `s` start/stop all
  - `h` default scheme http/https
  - `k` re-issue the server certificate (same CA)
  - `m` refresh the module source
  - `u` users and passwords (shown, copied on request)

**Phone**
- The panel shows the device list (USB, Wi-Fi, emulator), the remembered
  address, the auto-reconnect switch, the installed bench variant, and the
  bench applications found.
- Actions:
  - `w` USB → Wi-Fi (`_mobile_wifi_auto` logic)
  - `p` pair (Android 11+), `x` disconnect
  - `b` build + install the bench APK (`compile_and_run.sh --bench`,
    `CAP_TARGET`, `ALL_ABIS=1`; `install -r` only). An
    `INSTALL_FAILED_UPDATE_INCOMPATIBLE` answer stops here with: « the app
    on this device is signed with another key; installing would need an
    uninstall, which erases its data; the bench never uninstalls ».
  - `a` run `bench_setup` (add the application + the ntfy link)
  - `n` chat push prerequisites. Each command is listed before it runs:
    the `POST_NOTIFICATIONS` grant on API 33+, and
    `dumpsys deviceidle whitelist +ca.erplibre.home`.
  - `i` CA install helper:
    1. `adb push ca.crt /sdcard/Download/erplibre-bench-ca.crt`
    2. open the security settings
    3. show the per-Android-version path: Settings › Security › Encryption
       & credentials › Install a certificate › CA certificate
- The CA state is `unknown` until an https probe succeeds through the app.
  `bench_setup` over https sets it to `confirmed`, and a TLS error during
  setup sets it to `not installed` with the steps above.

**Tests**
- Target selector: phone or a running emulator. Scenario checklist with
  `migration_history`, `create_and_sync`, `sync_stars`, `chat_push`
  (disabled with a reason when its prerequisites are not met).
- `enter` runs the selection. It writes `private/mobile_bench/uiautomator.env`
  and runs `run.py` from the tests checkout (default: the `_uia` worktree)
  with `UIA_CONFIG=<that file>` and `SSL_CERT_FILE=<bench ca.crt>`, so the
  stdlib JSON-RPC client trusts the bench.
- There is no confirmation prompt.
- A results `DataTable` shows scenario › check › status › detail, parsed from
  the `[OK|ÉCHEC / FAIL|IGNORÉ / SKIP]` summary. The exit code maps to
  `mobile_uia.meaning()`.
- Failure screenshots are the `test-uiautomator/out/*.png` files newer than
  the run start. The TUI previews them inline when the optional
  `textual-image` is available, and otherwise opens them with `xdg-open`. The
  matching `.xml` is summarised as the visible texts.

**Emulators**
- AVDs from `emulator -list-avds`, filtered to `ERPLibre_*`.
- States: `stopped` → `booting` (until `sys.boot_completed=1`) → `ready
  emulator-55xx`.
- Actions:
  - `e` start (`~/Android/Sdk/emulator/emulator -avd NAME -no-boot-anim`),
    `q` stop (`adb emu kill`)
  - install the bench APK, `bench_setup`, CA install helper (same as Phone)
- An emulator reaches `<lan-ip>` directly, so the same URLs and certificate
  apply.
- Each ready target (phone or emulator) shows its WebView version, read
  with `dumpsys package` on `com.google.android.webview`, then
  `com.android.webview`. Below the floor (`WEBVIEW_MIN_MAJOR = 107`) the
  target is marked « WebView <major> < 107: the app shows its update
  message » and the Tests panel does not run scenarios on it.

**Log**
- `RichLog` tails Odoo, ntfy, the two proxies, the adb actions and run.py,
  with a source filter and `f` follow.
- Every action logs the exact command it runs.

## 7. Files

| Path | Content | Mode |
|---|---|---|
| `private/mobile_bench/` | Bench secrets and environment; **gitignored** (new `/private/mobile_bench/` line) | 0700 |
| `…/bench.env` | admin, `bench_phone` and `bench_peer` passwords, ntfy token and prefix | 0600 |
| `…/state.json` | Remembered adb address, last LAN IP, ports, scheme, installed variant, module sha, tests checkout path | 0600 |
| `…/uiautomator.env` | `UIA_SYNC_SERVER`, `UIA_SYNC_PROJECT`, `UIA_SERIAL`, `UIA_CHAT_SERVER`, `UIA_CHAT_DB=mobile_bench`, `UIA_SELF_*`, `UIA_PEER_*`, `UIA_CHAT_CHANNEL`, `UIA_ALLOW_HTTP` | 0600 |
| `…/odoo.conf` | Bench Odoo config (holds `admin_passwd`) | 0600 |
| `…/tls/ca/ca.{crt,key}` | Bench CA | key 0600 |
| `…/tls/server/server.{crt,key}` | LAN server certificate | key 0600 |
| `…/ntfy/server.yml`, `user.db` | ntfy config and auth database | 0600 |
| `cache/mobile_bench/` | `data/` filestore, `log/`, `run/*.pid`, `addons_extra/`, `ntfy/cache.db`, optional `ca-bundle.pem` | — |

The user's `private/mobile/uiautomator.env` is never written. The bench env
is written with `mobile_uia.write_file` (atomic, 0600, dir 0700). Before
writing, it checks that every URL key points at the bench's own address.

## 8. Phone connection details

- After a successful Wi-Fi connect, `host:port` and the phone's model and
  serial are stored in `state.json`.
- A Textual interval (5 s) runs one reconnect step:
  1. If the remembered address is in `adb devices`: nothing to do.
  2. Otherwise `connect_retry` on the remembered address.
  3. If that fails and the phone is on USB: `wifi_ip` + `enable_tcpip` +
     connect, and store the new address ("phone IP changed").
  4. If it fails and there is no USB: try mDNS `find_connect_port`, for
     Android 11+ wireless debugging, where the port changes.
  5. Otherwise the status is `lost: plug USB or pair`.
- The PC's LAN IP is the IPv4 of the interface on the same subnet as the
  phone's `wifi_ip`. Without a phone, it is the source address of the
  default route. When it changes, the header turns yellow and one action
  re-issues the certificate, restarts the proxies and ntfy, and rewrites
  `web.base.url` and the env.
  - The CA is unchanged, so the phone keeps trusting it.
  - The app's bench application then points at a stale URL. `bench_setup`
    adds the new one, and the old bench entry is listed for the user to
    remove by hand. The bench never deletes it.

## 9. Security notes

- The CA private key exists only in `private/mobile_bench/tls/ca/ca.key`
  (0600, dir 0700, gitignored, so it is never committed even on a private
  fork).
- Only `ca.crt` leaves the computer, pushed to the phone's Download folder.
  The key never goes to the phone or to an emulator.
- A user CA on the phone can sign any name, so the TUI shows how to remove
  it (Settings › Security › User credentials) when the bench is retired.
  Optional hardening for the builder: `nameConstraints` on the CA, limited
  to private address ranges, `.local` and the hostname. Conscrypt honours
  name constraints.
- Test accounts exist only on `mobile_bench`. Their passwords are random per
  template build and are stored only in `bench.env`.
- Odoo binds loopback only. The proxies and ntfy bind the LAN IP only, never
  `0.0.0.0`.
- `list_db = False`, `dbfilter ^mobile_bench$` and a random `admin_passwd`.
- ntfy is deny-all by default.
- The http scheme sends credentials in clear on the LAN. The TUI labels it
  "http (cleartext)", and the `-PlanCleartext` warning of
  `compile_and_run.sh` stays.
- The bench APK (`-PlanCleartext -PtrustUserCa`) replaces the user's app
  binary while keeping data. The Phone panel shows the installed variant and
  offers "install the normal build" (`compile_and_run.sh` without the flags,
  still `install -r`).
- Both builds are debug builds signed by this computer's debug key, the key
  the installed app already carries, so `install -r` keeps the data. A
  device whose app carries another key answers
  `INSTALL_FAILED_UPDATE_INCOMPATIBLE`; the bench stops with its message
  and never uninstalls.

## 10. Failure modes and recovery

| Situation | Detection | Recovery shown in the TUI |
|---|---|---|
| Port busy (18069/18080/18443/18090/18453) | Bind check before start | Names the owner (`ss -ltnp`), proposes the next free port, stores it in `state.json` |
| Phone IP changed | Reconnect step 3 | Automatic over USB; otherwise "plug USB or pair" |
| PC LAN IP changed | Interface check on each tick | One action: re-issue cert, restart proxies/ntfy, rewrite base URL and env |
| CA not installed | TLS error in `bench_setup`, or the app shows a certificate error | CA helper (`i`) with the Android path; http fallback suggested |
| Server cert expired (397 days) | Expiry in the Server panel | `k` re-issues under the same CA |
| `erplibre_mobile_chat` missing | `addons_extra` empty, or `git archive` fails | Shows the fetch command and the repo/ref setting; create is disabled |
| Fetch of `18.0_mobile_chat` fails (offline, remote error) | `git fetch` exit code | Shows git's output; the last exported sha stays in use |
| App signed with another key | `INSTALL_FAILED_UPDATE_INCOMPATIBLE` from `install -r` | Refusal message; never uninstalls |
| WebView below the floor | `dumpsys package` version < 107 | Target marked; scenarios not run on it |
| `bench_setup` absent | Not in `run.py --list` | `a` disabled with the reason |
| Template stale | Key in `COMMENT ON DATABASE` differs | Banner; `create`/`reset` rebuild it |
| PostgreSQL down or role missing | `psql -l` fails | Shows the error; the bench does not start PostgreSQL |
| ntfy binary missing | `shutil.which("ntfy")` | Offers TODO's Deploy ntfy entry (sudo, explicit) |
| Odoo exits at start | Pid gone, last 40 log lines | Log tab opens on the Odoo source |
| adb `unauthorized` | Device state | "Accept the debugging prompt on the phone" |
| Phone cannot reach the PC (firewall, client isolation) | `toybox nc -z` from the device, if present | Lists the ports to open; `adb reverse` is a diagnostic only |
| Biometric prompt during `bench_setup` | Prompt on screen | Waits 60 s for a touch, then fails with "not_started" |
| Screen locked | `screen_state` | `wake_and_unlock`; otherwise asks the user |
| No `/dev/kvm` for emulators | Check before start | Emulators tab disabled with the reason |
| `run.py` exit 2 | `meaning(2)` | Shows the prerequisite it printed |

## 11. Left to the builder

- Exact Textual layout, colours and key letters (the ones above are a
  starting point). Whether the TUI strings go through `todo_i18n`. Follow
  what `couverture_tui.py` does.
- Whether `max_cron_threads = 1` is enough for the chat push queue, or the
  module sends synchronously.
- Confirming the `odoo=` endpoint path, or wiring the `REQUESTS_CA_BUNDLE`
  fallback (§5.3).
- Whether to keep both bench applications (http and https) or one at a time.
- The CA `nameConstraints` hardening; automatic CA install on `google_apis`
  emulators via `adb root`.
- The inline screenshot preview dependency (`textual-image`) or the
  `xdg-open` fallback alone.
- User documentation: a section in the relevant mobile `.base.md`,
  regenerated with mmg.

## 12. Build order

The ERPLibre side comes first and is complete on its own: it needs only
the scenario name `bench_setup`. The two app-repo pieces come last.

1. `.gitignore` + `mobile_bench.py` (pure) + its tests.
2. `mobile_bench_server.py`: module export from
   `ERPLibre/18.0_mobile_chat`, fetch again, template, copy/reset/drop,
   Odoo start/stop. Smoke check with JSON-RPC.
3. Certificates (`local_cert.issue(ca_name=)`), the two proxies, ntfy with
   http + https, accesses and the setup link.
4. `mobile_adb` memory and reconnect step; `compile_and_run.sh --bench`
   and its `INSTALL_FAILED_UPDATE_INCOMPATIBLE` refusal;
   `mobile_bench_phone.py` (CA push, install variant, WebView version,
   emulators).
5. `mobile_bench_tui.py` + TUI tests.
6. TODO › Execute › Mobile entry [14] "Mobile test bench (TUI)" + numbering
   test, and the user documentation.
7. App repo, `dev/mobile_chat`: `-PtrustUserCa` and
   `network_security_config_bench.xml`.
8. App repo, `dev/mobile_uiautomator`, once `chat_push` is committed there:
   `test-uiautomator` scenario `bench_setup`.
