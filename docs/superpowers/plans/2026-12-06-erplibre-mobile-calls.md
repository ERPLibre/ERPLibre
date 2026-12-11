# ERPLibre mobile app — phone-integrated calls — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Phase 0 decides, on the user's real phone, whether the WebView can
carry a phone-grade call (go/no-go on engine A) and gives the bench what calls
need (STUN, `bench_emu`, a headless Odoo web peer, a smoke test, golden
fixtures). Phase 1 ships voice calls in direct chats, groups and channels, with
self-managed Telecom and a call foreground service, while the app runs.

**Architecture:** Odoo 18's P2P call protocol is reimplemented in TypeScript as
pure modules (`callProtocol`, `callMachine`) tested on fixtures captured from
two real Odoo web clients; `callMesh` and `callMedia` hold the
`RTCPeerConnection`s and tracks in the WebView; `callService` wires them to
the bus, `jsonRoute` and the native plugin `ErplibreCall`. Native Java owns the
device side: Telecom `ConnectionService`, foreground service, notifications,
audio routes. The bench (ERPLibre) adds a STUN responder, a third user and a
headless Chromium running the real Odoo web client as the interop reference.

**Tech Stack:** App: Capacitor 8, Owl 2.8 (AOT), TypeScript strict, Vitest 4,
Android Java (minSdk 24, target/compile 36, androidx core 1.15), JUnit 4 +
MockWebServer. Bench: Python 3 stdlib (`socket`, `struct`, `wave`,
`http.server`, `hmac`), `websocket-client` and `selenium` 4 already in
`.venv.erplibre`, `/usr/bin/chromium`, `unittest`. Odoo 18 `mail`.

**Spec:** `docs/superpowers/specs/2026-12-06-erplibre-mobile-calls-design.md`
(ERPLibre branch `dev/mobile_calls`). Section numbers (§) below are the spec's.

## Global Constraints

- Odoo 18.0 only. Calls are enabled only when the server explicitly reports major version 18 in `server_version_info`; the client's fallback to 18 when it is missing does not count.
- Wire protocol unchanged: routes `/mail/rtc/channel/join_call {channel_id, check_rtc_session_ids, camera}`, `/mail/rtc/channel/leave_call {channel_id}`, `/mail/rtc/channel/cancel_call_invitation {channel_id, member_ids}`, `/mail/rtc/session/notify_call_members {peer_notifications}`, `/mail/rtc/session/update_and_broadcast {session_id, values}`, `/discuss/channel/ping {channel_id, rtc_session_id, check_rtc_session_ids}` — all JSON POST through `OdooRpcClient.jsonRoute`.
- Envelope `[selfSessionId, [targetIds], JSON.stringify({event, channelId, payload})]`, batched every 100 ms. Events `offer {sdp, sequence}`, `answer {sdp}`, `ice-candidate {candidate}`, `disconnect`. Data channel `"notifications"`, `{negotiated: true, id: 1}`, same `{event, channelId, payload}` JSON, events `info` and `broadcast`.
- Only the answering side adds transceivers, order **0 audio, 1 camera (video), 2 screen (video)**, when the peer connection has none after `setRemoteDescription` of the received offer. Odoo then renegotiates (`peer_to_peer.js`, offer handling and `negotiationneeded`): the answerer answers the data-channel-only offer, and the transceivers its answer could not negotiate make it send its OWN offer `{sdp, sequence: peer.sequence}`; the first caller answers that 3-m-line offer. Every accepted offer, after `setRemoteDescription` and before `createAnswer`, puts the local track on each transceiver (`replaceTrack`; transceiver 0 = microphone) and sets its direction from `getRecommendedTransceiverDirection` (`accepted` defaults to true for all three) — including transceivers that `setRemoteDescription` itself created. `hasPriority = remoteId > selfId`; on glare the priority side rolls back. Global sequence counter starts at 1; an offer is accepted when `sequence >= session.sequence` (a session never broadcast counts 0). On data channel open: `info` carrying `peer_to_peer.js`'s `_localInfo` `{isSelfMuted, isRaisingHand: false, isDeaf, isTalking, isCameraOn, isScreenSharingOn: false}`, then `broadcast {sequence}`. `JSON.stringify` drops `isSelfMuted` and `isDeaf` while they are undefined, so a session that never changed state sends the four other keys only (`datachannel_info.json`); `isSelfMuted` and `isDeaf` each appear once that state is set: a mute adds `isSelfMuted` (five keys), and `isDeaf` follows the server's `update_and_broadcast` echo.
- Default ICE when `iceServers` is `False`: `[{urls: ["stun:stun1.l.google.com:19302", "stun:stun2.l.google.com:19302"]}]`.
- Timers: ping every 30 s (session GC after 75 s idle); ring timeout 30 s; `waiting` gives up after 60 s; `reconnecting` gives up after 60 s; answered-elsewhere window 2 s; ICE recovery backoff 2 s doubling to 30 s; `update_and_broadcast` debounced 3 s.
- One call at a time across all accounts. Call key `(configId, channelId)`; invitation key `(configId, channelId, invitingSessionId)`. Decline and missed NEVER call `leave_call`: they call `cancel_call_invitation {channel_id, member_ids: [own member id]}`.
- SFU: `join_call` returning `serverInfo`, or `sfu_hot_swap`, leaves the call with « this server routes this call through an SFU, which the app does not support yet ».
- Telecom: one `PhoneAccount`, handle id `erplibre-calls`, `CAPABILITY_SELF_MANAGED` (video capabilities only from phase 3), registered at the first call; address `erplibre:<configId>/<channelId>`; `EXTRA_LOG_SELF_MANAGED_CALLS` never set. The app never sets `AudioManager` mode or `setSpeakerphoneOn` on API 26+.
- Permissions: never request `BLUETOOTH_CONNECT`, location or contacts unless the spike (Task 0.6) proves one is needed. `RECORD_AUDIO` is asked before `join_call`; a refusal sends nothing to the server.
- `getUserMedia` audio: `echoCancellation`, `noiseSuppression`, `autoGainControl` all true.
- Notification channels: `chat_call_incoming` (IMPORTANCE_HIGH, default ringtone `USAGE_NOTIFICATION_RINGTONE`, vibration, `FLAG_INSISTENT`, `CATEGORY_CALL`), `chat_call_silent` (silent, non-insistent, no full-screen intent).
- Phase 1 incoming and silent invitations are plain `NotificationCompat` notifications (`CATEGORY_CALL`, `PRIORITY_HIGH`, Answer and Decline actions), never `CallStyle.forIncomingCall`: with targetSdk 36, API 31+ refuses a CallStyle notification that is neither attached to a foreground service nor carries a full-screen intent (`IllegalArgumentException`), and a ringing phase-1 call has neither (the call service starts on answer). Only the ongoing notification is a `CallStyle.forOngoingCall`, posted through `startForeground`. CallStyle incoming with its full-screen intent comes in phase 2.
- License: `mail` is LGPL-3.0; a function ported rather than rewritten keeps a one-line origin note `Ported from Odoo 18 mail/static/src/discuss/call/common/<file>.js (LGPL-3.0).`
- App: unit tests in `src/__tests__/*.test.ts`; `featureCatalog.ts` and `permissionsAudit.test.ts` change in the SAME commit as the permission or feature; native plugins: Java class + TS bridge in `src/plugins/` + `registerPlugin` in `MainActivity.java`; i18n in `src/i18n/en.ts` and `src/i18n/fr.ts`; `src/__owl-precompiled__.ts` is generated and gitignored.
- Bench: STUN on UDP `<lan-ip>:3478`; the web peer's control server binds `127.0.0.1` only and requires its token; the emulator never gets `-allow-host-audio`; `script/` never imports `long_test/`; unit tests in `test/` need no Odoo, adb or network; writes only under `private/mobile_bench/` and `cache/mobile_bench/`.
- Comments say how the code works, present tense, nothing identifying (no hostname, IP, serial, user path, customer); examples are invented and use reserved ranges (`192.0.2.0/24`, `example.com`, phone number `5550100`).
- Commits: ERPLibre convention in both repos (`[ADD]/[IMP]/[FIX]/[UPD]/[REF] scope: subject`, English, ≤ 72; English body ≤ 8 lines ending with `Checked: …`; blank; `--- FR ---`; blank; French subject under the same tag; French body ≤ 8 lines; blank; single trailer `Assisted-by: Claude Opus 5.5`; never `Co-authored-by` for an AI, never `Claude-Session`). Stage files by name, never `git add -A`. ERPLibre: `python3 script/analyse/check_comment_hygiene.py --staged` before each commit. Never push.
- Steps marked **(with the user)** touch the user's phone (adb, install, calls) and run only while the user is present and agrees; nothing else ever runs adb against the real phone.
- Docs: edit `.base.md` only, regenerate with `source .venv.erplibre/bin/activate && mmg --yes <file>`.

## Review Focus

- **A replayed or late invitation.** After an app restart or a bus reconnect, Odoo replays bus rows above the saved id; a `rtcInvitingSession` of a call already over must not ring. Expected: rtc notifications at or below the account's `counterBusId` floor are dropped before `callService`, and an invitation whose inviting session is absent from the channel's `rtcSessions` does not ring. Tests in Task 1.10 (`replayed invitation below the floor never rings`) and Task 1.9 (`invitation from an unknown inviting session is ignored`).
- **The same user answers in the browser while the phone rings.** Expected: the phone ends with `answered_elsewhere` and never calls `leave_call` (it would end the browser's call). Test in Task 1.3 (`cancelled then own session from another device within 2 s → answered_elsewhere, no leave_call effect`).
- **The network drops mid-call** (Wi-Fi off for 5 s, the bus closes). Expected: `reconnecting`, peers keep media, recovery without leaving; only after 60 s `ended(network)`. Tests in Task 1.3 (`busLost then busBack within 60 s → active`) and Task 1.5 (`ICE failed → disconnect sent, peer re-offered after 2 s, then 4 s`); scenario `call_reconnect` in Task 1.14.
- **Microphone permission refused at the first call.** Expected: no `join_call`, no Telecom call, a message. Test in Task 1.9 (`denied microphone sends no rpc and places no native call`).
- **Odoo's renegotiation.** The first offer carries only the data channel; the audio m-line exists only after the answerer's own offer. Expected: the answerer re-offers with the peer's sequence after adding the transceivers, and the caller answers that offer with its microphone on transceiver 0 in `sendrecv`. Tests in Task 1.5 (`answerer re-offers after adding transceivers`, `caller answers the 3-m-line renegotiation with its mic on transceiver 0, sendrecv`); measured end to end by M1 and M7 (Task 0.6) and `call_out_voice` / `call_in_voice_foreground`.
- **The app swiped from Recents mid-call.** Expected: native `leave_call` and Telecom disconnect LOCAL, so the web peer sees the session deleted within seconds, not after 75 s. Test in Task 1.7 (`OdooActionsTest.leaveCallPostsTheChannel`) and check `task_removed` of scenario `call_out_voice` in Task 1.13.

---

## Branches and working copies

| Repo | Branch | Working copy | Created in |
|---|---|---|---|
| ERPLibre | `dev/mobile_calls` rebased onto `dev/mobile_bench` | worktree `erplibre_mobile_wt/calls` beside the main checkout | Task 0.1 |
| App (`mobile/erplibre_home_mobile`) | `dev/mobile_calls` from `dev/mobile_chat` | worktree `mobile/erplibre_home_mobile_calls` | Task 0.1 |
| App | `spike/mobile_calls` from `dev/mobile_calls`, throwaway, never merged | same worktree, switched for Task 0.5–0.6 only | Task 0.5 |

App paths below are relative to the app worktree; ERPLibre paths to the calls
worktree. App tests: `npx vitest run <file>`; Java tests:
`(cd android && ./gradlew :app:testDebugUnitTest --tests '<class>')`;
ERPLibre tests: `.venv.erplibre/bin/python -m unittest test.<module> -v`.

**Building the app worktree.** `mobile/compile_and_run.sh` builds
`./mobile/erplibre_home_mobile`, the main app checkout on `dev/mobile_chat`,
which holds neither the spike nor the calls. Task 0.1 gives it a
`MOBILE_APP_DIR` override (default `mobile/erplibre_home_mobile`, relative to
the ERPLibre root or absolute) that also prints the directory and its branch
first. Every install below uses one of these two commands; `<app worktree>`
is `<main checkout>/mobile/erplibre_home_mobile_calls`.

```bash
# BUILD_ONLY — in the app worktree, no device: the --bench Gradle flags, no install
BUNDLE_SKIP_REPOS=1 BUNDLE_SKIP_ERPLIBRE=1 BUNDLE_SKIP_WHISPER=1 npm run build \
  && npx cap sync android \
  && (cd android && ./gradlew :app:assembleDebug -PlanCleartext -PtrustUserCa)

# BUILD_INSTALL — from the ERPLibre calls worktree (it has --bench and MOBILE_APP_DIR)
MOBILE_APP_DIR=<app worktree> BUNDLE_SKIP_REPOS=1 BUNDLE_SKIP_ERPLIBRE=1 \
  BUNDLE_SKIP_WHISPER=1 CAP_TARGET=<serial> ./mobile/compile_and_run.sh --bench
# add ALL_ABIS=1 for an emulator (x86_64)
```

`BUILD_INSTALL`'s first line must read `Application : <app worktree>
(<expected branch>)`; any other directory or branch stops the step. The bench
TUI's build (`Bench.build_install`) copies `os.environ`, so a TUI started with
`MOBILE_APP_DIR` exported builds the worktree as well; without it, it builds
the main checkout.

## File Structure

| Path | Responsibility | Task |
|---|---|---|
| ERPLibre `mobile/compile_and_run.sh`, `test/test_mobile_bundle_transfer.py` | `MOBILE_APP_DIR`: build an app worktree | 0.1 |
| ERPLibre `script/todo/mobile_bench.py` | `PORTS["stun"]`, third user, « Bench channel », secrets, `stun_uri`, `uia_env` call keys, call scenario names | 0.2, 0.3, 0.4, 1.12 |
| ERPLibre `script/todo/mobile_bench_stun.py` (new) | RFC 5389 Binding responder, probe | 0.2 |
| ERPLibre `script/todo/mobile_bench_callpeer.py` (new) | Headless Odoo web client peer and its control server | 0.4 |
| ERPLibre `script/todo/mobile_bench_server.py` | Post-install (users, chats, ICE row), STUN and peer processes, `set_stun` | 0.2, 0.3, 0.4 |
| ERPLibre `script/todo/mobile_bench_control.py` | Services list, start/stop, LAN change rewrites the ICE row | 0.2, 0.4, 1.12 |
| ERPLibre `script/todo/mobile_bench_phone.py` | Emulator flags | 1.12 |
| ERPLibre `script/todo/mobile_bench_sfu_stub.py` (new) | Loopback SFU stub for `call_sfu_refused` | 1.12 |
| ERPLibre `script/todo/mobile_bench_tui.py`, `script/todo/todo_i18n.py` | Tests panel: call scenarios, peer and STUN status | 1.12 |
| ERPLibre `test/test_todo_mobile_bench_calls.py` (new) | STUN codec, peer pure parts and routing with a fake driver | 0.2, 0.4, 1.12 |
| ERPLibre `long_test/mobile_bench_calls_smoke.py` (new) | Two web peers call each other; captures fixtures | 0.4 |
| ERPLibre `long_test/mobile_bench_calls_spike.py` (new) | Measures the phase 0 gate on the phone | 0.6 |
| ERPLibre `script/todo/README.base.md` (+ generated) | Bench call tools | 0.4, 1.12 |
| App `src/services/chat/call/callKinds.ts` (new) | `chatCallKinds()` | 1.1 |
| App `src/services/chat/call/callProtocol.ts` (new) | Pure protocol rules | 1.2 |
| App `src/services/chat/call/callMachine.ts` (new) | Pure reducer and effects | 1.3 |
| App `src/services/chat/call/callMedia.ts` (new) | Microphone track, mute/hold, remote audio, talking detector | 1.4 |
| App `src/services/chat/call/callMesh.ts` (new) | One `RTCPeerConnection` per remote session | 1.5 |
| App `src/plugins/callPlugin.ts` (new), `src/__mocks__/callNative.ts` (new) | `ErplibreCall` bridge and its fake | 1.6 |
| App `android/app/src/main/java/ca/erplibre/home/call/` (new) | Plugin, Telecom, service, notifications, routes, legacy backend | 1.6, 1.7, 1.8 |
| App `android/…/chatpush/OdooActions.java`, `ChatPushRuntime.java` | Native `leave_call` | 1.7 |
| App `android/app/src/main/AndroidManifest.xml`, `MainActivity.java` | Permissions, components, plugin | 1.6, 1.7 |
| App `src/services/chat/call/callService.ts` (new) | Wiring: effects runner, rpc, heartbeat, silencing | 1.9 |
| App `src/services/odoo/odooRpcClient.ts`, `src/services/chat/chatService.ts`, `chatStore.ts`, `chatLifecycle.ts`, `chatSettings.ts`, `src/js/app.ts` | Server major, rtc bus routing, store rtc, background bus, `alwaysRingCalls`, wiring | 1.1, 1.10 |
| App `src/components/chat/chat_call_*` (new), `chatHeaderActions.ts`, `chat_thread_component.ts`, `chat_info_component.ts`, `chat_list_component.ts`, `src/components/root/root_component.ts`, `src/js/routes.ts`, `src/i18n/*.ts` | UI | 1.1, 1.11 |
| App `src/data/featureCatalog.ts`, `src/__tests__/permissionsAudit.test.ts` | Catalog and permission audit | 1.6, 1.11 |
| App `test-uiautomator/uia/callpeer.py`, `uia/dumpsys_call.py`, `uia/webview_stats.py`, `scenarios/call_*.py` (new) | Layer 3 | 1.13, 1.14 |
| App `CHANGELOG.base.md`, `README.base.md` (+ generated) | User documentation | 1.15 |

---

# PHASE 0 — spike and bench peer

### Task 0.1: Branches, working copies and the worktree build

**Files:**
- Modify: ERPLibre `mobile/compile_and_run.sh` (`MOBILE_APP_DIR`)
- Test: ERPLibre `test/test_mobile_bundle_transfer.py` (`TestLeScriptDeConstruction`)

- [ ] **Step 1: Rebase the ERPLibre branch onto the bench.** In the calls worktree: `git rebase dev/mobile_bench`. Expected: the spec and this plan commits sit on top of `44d9ebea` (or the current `dev/mobile_bench` tip); `ls script/todo/mobile_bench*.py` lists five files.
- [ ] **Step 2: Run the bench unit tests on the rebased branch.** `.venv.erplibre/bin/python -m unittest test.test_todo_mobile_bench test.test_mobile_bench_tui -v` — Expected: all pass (baseline).
- [ ] **Step 3: Create the app worktree.** `git -C mobile/erplibre_home_mobile worktree add ../erplibre_home_mobile_calls -b dev/mobile_calls dev/mobile_chat`, then `npm ci` in it. Expected: `npm test` green (baseline count noted in `tasks/mobile_calls.md`).
- [ ] **Step 4: Record the baselines** in ERPLibre `tasks/mobile_calls.md` (unversioned): both test counts and the two branch tips.
- [ ] **Step 5: Failing tests for `MOBILE_APP_DIR`** in `TestLeScriptDeConstruction`. They run the real script with `bash`, `cwd` a temporary ERPLibre root, and a `PATH` whose first entry holds a fake `npm` that appends `"$PWD $*"` to a record file and exits 1 on `run` (so the script stops at `npm run build || exit 1`, before any network, Gradle or adb):
  - `test_mobile_app_dir_choisit_le_depot_construit`: `MOBILE_APP_DIR=<tmp>/app` → exit 1, every record line starts with `<tmp>/app`, the output's first line is `Application : <tmp>/app (<branch or « hors git »>)`.
  - `test_sans_mobile_app_dir_le_depot_par_defaut`: no variable, `<tmp>/mobile/erplibre_home_mobile/` present → records under it.
  - `test_un_mobile_app_dir_absent_est_refuse`: `MOBILE_APP_DIR=<tmp>/absent` → exit 1, no record, the message names `MOBILE_APP_DIR` and the directory.
- [ ] **Step 6: Run** `.venv.erplibre/bin/python -m unittest test.test_mobile_bundle_transfer -v` — Expected: the three new tests FAIL.
- [ ] **Step 7: Implement.** `APP_DIR="${MOBILE_APP_DIR:-mobile/erplibre_home_mobile}"` before the existence check (line 115 today), which tests `"${APP_DIR}"` and names the variable when it is set; `cd "${APP_DIR}"` instead of `cd mobile/erplibre_home_mobile` (line 146 today); right after it, `echo "Application : $(pwd) ($(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo 'hors git'))"`. Document the variable as a new section 8 of the script's header (after « 7. Bench build ») (one paragraph and the `BUILD_INSTALL` example of this plan with `<app worktree>`).
- [ ] **Step 8: Run** the same command — Expected: PASS, the existing tests of the file unchanged.
- [ ] **Step 9: Commit** `[IMP] mobile: compile_and_run.sh builds the checkout MOBILE_APP_DIR names` (files: `mobile/compile_and_run.sh`, `test/test_mobile_bundle_transfer.py`).

### Task 0.2: Bench STUN responder and its ICE server row

**Files:**
- Create: `script/todo/mobile_bench_stun.py`
- Modify: `script/todo/mobile_bench.py` (`PORTS`, new `stun_uri`), `script/todo/mobile_bench_server.py` (`POST_INSTALL`, `build_template` env, new `set_stun`, `start_stun`, `stop_stun`, `stun_marker`), `script/todo/mobile_bench_control.py` (`SERVICES`, `_start_all`, `_stop_all`, the three `set_base_url` call sites)
- Test: `test/test_todo_mobile_bench_calls.py` (new), `test/test_todo_mobile_bench.py` (services order, ports)

**Interfaces:**
- Consumes: `srv.spawn(name, argv, p, popen, env)`, `srv.adopt(...)`, `srv.stop(...)`, `srv.psql(sql, db, run, variables)`, `mb.lan_listen_ip(lan_ip)`, `srv._SIGNAL_CACHE_DEFAULT`.
- Produces:
  - `mobile_bench.PORTS["stun"] = 3478`; `mobile_bench.stun_uri(lan_ip, ports) -> str` → `"<lan_ip>:<ports['stun']>"` (the `uri` column; Odoo prefixes `stun:`).
  - `mobile_bench_stun.MAGIC = 0x2112A442`; `parse_binding_request(data: bytes) -> bytes | None` (the 12-byte transaction id); `binding_success(txid: bytes, host: str, port: int) -> bytes`; `probe(host: str, port: int, timeout: float = 1.0) -> bool`; `serve(host: str, port: int, stop: threading.Event | None = None) -> None`; `main(argv) -> int` (`--host`, `--port`).
  - `mobile_bench_server.stun_marker(p) -> str`, `start_stun(p, lan_ip, ports, popen=subprocess.Popen, run=subprocess.run) -> int` (pid; adopts a running one), `stop_stun(p, **kw)`, `set_stun(uri, run=subprocess.run)` (replaces every `server_type='stun'` row of `mobile_bench` by one row `uri`, then signals the cache like `set_base_url`).
  - `mobile_bench_control.SERVICES = ("odoo", <http proxy>, <https proxy>, "ntfy", "stun")` (`"callpeer"` appended in Task 0.4).

- [ ] **Step 1: Write the failing codec tests** in `test/test_todo_mobile_bench_calls.py`:

```python
TXID = bytes(range(12))
REQ = bytes.fromhex("0001 0000 2112a442".replace(" ", "")) + TXID

def test_binding_request_gives_its_transaction_id(self):
    self.assertEqual(TXID, stun.parse_binding_request(REQ))

def test_request_with_attributes_is_accepted(self):  # length 8, one SOFTWARE-like attr
    data = bytes.fromhex("00010008 2112a442") + TXID + bytes.fromhex("80220004 74657374")
    self.assertEqual(TXID, stun.parse_binding_request(data))

def test_not_a_binding_request_is_none(self):
    for bad in (b"", REQ[:19], b"\x01" + REQ[1:],                  # response type
                REQ[:4] + b"\x00\x00\x00\x00" + REQ[8:],             # wrong cookie
                bytes.fromhex("00010004 2112a442") + TXID,           # length beyond data
                b"\xc0" + REQ[1:]):                                  # top bits set
        self.assertIsNone(stun.parse_binding_request(bad))

def test_success_carries_the_xor_mapped_address(self):
    self.assertEqual(
        bytes.fromhex("0101000c 2112a442") + TXID + bytes.fromhex("00200008 0001 e242 e112a648"),
        stun.binding_success(TXID, "192.0.2.10", 50000))

def test_ipv6_source_is_refused(self):
    with self.assertRaises(ValueError):
        stun.binding_success(TXID, "2001:db8::1", 50000)
```

  Plus `test_post_install_adds_the_stun_row` (the `POST_INSTALL` text names `mail.ice.server`, `"server_type": "stun"` and `os.environ["BENCH_STUN_URI"]`, and `compile(srv.POST_INSTALL, "post", "exec")` succeeds), `test_set_stun_passes_the_uri_as_a_variable` (fake `run`: the SQL has `:'uri'`, deletes `server_type = 'stun'` rows, inserts one, contains `_SIGNAL_CACHE_DEFAULT`; the uri is only in `variables`), `test_start_stun_binds_the_lan_address` (fake popen: argv is `[python, "-m", "script.todo.mobile_bench_stun", "--host", <lan_listen_ip>, "--port", "3478"]`), and in `test_todo_mobile_bench.py` update the `SERVICES` and `PORTS` expectations.

- [ ] **Step 2: Run** `.venv.erplibre/bin/python -m unittest test.test_todo_mobile_bench_calls test.test_todo_mobile_bench -v` — Expected: FAIL (`ModuleNotFoundError: script.todo.mobile_bench_stun`).
- [ ] **Step 3: Implement** `mobile_bench_stun.py` (stdlib `socket`/`struct`/`ipaddress`; `serve` answers each valid request with `binding_success` to the datagram's source and ignores everything else, never raising on a bad packet; `probe` sends one request with a random txid and checks the answer's txid), the `PORTS` entry and `stun_uri`, then in `POST_INSTALL` one `env["mail.ice.server"].create({"server_type": "stun", "uri": os.environ["BENCH_STUN_URI"]})` and `BENCH_STUN_URI` in `build_template`'s env (`mb.stun_uri(lan, ports)`; `build_template` gains a `stun_uri` keyword the control passes). `start_stun` follows `start_ntfy`'s shape (spawn, adopt with `probe` as health, `port_owner` message when 3478 is taken). In the control: start STUN after ntfy in `_start_all` (a failure leaves the bench degraded, like ntfy), stop it first in `_stop_all`, and call `srv.set_stun(mb.stun_uri(lan, ports))` next to each of the three `srv.set_base_url(...)` calls.
- [ ] **Step 4: Run** the same command — Expected: PASS, and the whole `test.test_todo_mobile_bench` still passes (the template key changes because `POST_INSTALL` changed; existing templates rebuild on the next create).
- [ ] **Step 5: Commit** `[ADD] todo mobile: bench STUN responder and its ICE server row` (files: the five above).

### Task 0.3: Third bench user and the call conversations

**Files:**
- Modify: `script/todo/mobile_bench.py` (`USERS`, `CHANNEL_PUBLIC`, `new_secrets`, `uia_env`), `script/todo/mobile_bench_server.py` (`POST_INSTALL`, `build_template` env), `script/todo/mobile_bench_control.py` (`users()`)
- Test: `test/test_todo_mobile_bench.py`

**Interfaces:**
- Consumes: Task 0.2's `build_template(..., stun_uri=...)`.
- Produces:
  - `USERS = ("bench_phone", "bench_peer", "bench_emu")`; `CHANNEL_PUBLIC = "Bench channel"`.
  - `new_secrets()` also draws `BENCH_EMU_PASSWORD` and `BENCH_CALLPEER_TOKEN` (32 base64url chars each); `Bench._secrets` adds missing keys to an existing `bench.env` as it already does.
  - `uia_env(*, scheme, u, serial, secrets, ntfy_link, channel_id=None, callpeer_url=None)`: for an emulator serial (`emulator-\d+`) `UIA_SELF_LOGIN`/`UIA_SELF_PASSWORD` are `bench_emu`'s; always adds `UIA_EMU_LOGIN`, `UIA_EMU_PASSWORD`; adds `UIA_CALLPEER_URL` (or `""`) and `UIA_CALLPEER_TOKEN`.
  - `Bench.users()` returns the three logins.

- [ ] **Step 1: Write the failing tests:** `test_new_secrets_draws_five_values` (keys set equal to the five names); `test_uia_env_logs_an_emulator_in_as_bench_emu` (`serial="emulator-5554"` → `UIA_SELF_LOGIN == "bench_emu"`, `UIA_PEER_LOGIN == "bench_peer"`); `test_uia_env_keeps_bench_phone_for_a_phone` (`serial="0123456789ABCDEF"` → `bench_phone`); `test_uia_env_carries_the_peer_url_and_token`; `test_post_install_creates_the_call_conversations` — `POST_INSTALL` names `bench_emu`, `BENCH_EMU_PASSWORD`, `channel_get(` twice (phone–peer and peer–emu), `"Bench channel"`, `channel_create(`, and asserts three members in « Bench chat »; `test_build_template_passes_the_emu_password` (fake `run`, env holds `BENCH_EMU_PASSWORD` and never in argv).
- [ ] **Step 2: Run** `.venv.erplibre/bin/python -m unittest test.test_todo_mobile_bench -v` — Expected: the new tests FAIL.
- [ ] **Step 3: Implement.** In `POST_INSTALL`: add `("bench_emu", "Bench emulator", "BENCH_EMU_PASSWORD")` to the user loop; add `bench_emu`'s partner to « Bench chat »'s `channel_partner_ids` and to `attendus` (three members); create the direct chat with `env["discuss.channel"].with_user(telephone).channel_get([pair.partner_id.id])`, and the peer–emu direct chat with `env["discuss.channel"].with_user(pair).channel_get([emu.partner_id.id])` (the smoke's decline round needs a `chat` between two web peers that rings no device); create « Bench channel » with `env["discuss.channel"].with_user(pair).channel_create("Bench channel", None)` then `add_members(partner_ids=[telephone.partner_id.id, emu.partner_id.id])`; assert its type is `channel`. `uia_env` and `users()` as in Interfaces.
- [ ] **Step 4: Run** the same — Expected: PASS.
- [ ] **Step 5: Commit** `[ADD] todo mobile: bench_emu user, direct chat and Bench channel`.

### Task 0.4: Headless Odoo web peer, smoke test and golden fixtures

**Files:**
- Create: `script/todo/mobile_bench_callpeer.py`, `long_test/mobile_bench_calls_smoke.py`
- Modify: `script/todo/mobile_bench_server.py` (`start_callpeer`, `stop_callpeer`, `callpeer_url`), `script/todo/mobile_bench_control.py` (`SERVICES` + `"callpeer"`, start/stop, env writing passes `callpeer_url`), `script/todo/README.base.md` (+ `mmg --yes`)
- Test: `test/test_todo_mobile_bench_calls.py`

**Interfaces:**
- Consumes: `mb.USERS`, `mb.DB`, `mb.PORTS["odoo"]`, `bench.env` values (passwords, `BENCH_CALLPEER_TOKEN`) through the spawned process's environment only.
- Produces (`mobile_bench_callpeer`):
  - `COMMANDS = ("login", "open", "call", "accept", "decline", "hangup", "mute", "state", "stats", "capture", "mail_data")` (`mute`, `capture` and `mail_data` extend the spec's list: the smoke needs a mute to capture `update_and_broadcast`, `capture` records the fixtures, and `mail_data` posts the app's own `/mail/data {init_messaging: {}, channels_as_member: true}` from the page and returns its `result`).
  - `chromium_argv(binary: str, profile: Path, wav: Path) -> list[str]`: `[binary, "--headless=new", "--remote-debugging-port=0", f"--user-data-dir={profile}", "--use-fake-ui-for-media-stream", "--use-fake-device-for-media-stream", f"--use-file-for-fake-audio-capture={wav}", "--disable-features=WebRtcHideLocalIpsWithMdns", "--no-first-run", "--no-default-browser-check", "about:blank"]` (mDNS is off so a phone that cannot resolve `.local` names still reaches the peer's host candidates).
  - `write_tone_wav(path: Path, hz: int = 440, seconds: int = 5, rate: int = 48000) -> None` (mono, 16-bit, amplitude 0.3 of full scale, stdlib `wave`).
  - `devtools_port(profile: Path) -> int | None` (first line of `DevToolsActivePort`).
  - `authorized(header: str | None, token: str) -> bool` (`hmac.compare_digest` on `"Bearer <token>"`).
  - `js_for(command: str, args: dict) -> str`: the page expression; argument values only through `json.dumps`; `ValueError` for an unknown command, a non-int `channel_id`, a `kind` other than `voice`/`video`, a `user` outside `mb.USERS`.
  - `INIT_SCRIPT: str`: wraps `RTCPeerConnection` (instances in `window.__benchPeers`), defines `window.__benchStats()` (per connection: `iceConnectionState`; inbound audio `packetsReceived`, `totalAudioEnergy`, `audioLevel`; outbound audio `packetsSent`), and the capture hooks (`XMLHttpRequest` and `fetch` bodies and answers of `/mail/rtc/`, `/mail/data` and `/discuss/channel/ping`; data channel `send` and `message`; once `odoo.__WOWL_DEBUG__` exists, `bus_service.subscribe` on the four rtc types and `mail.record/insert`) into `window.__benchCapture`.
  - `choose_driver(which=shutil.which) -> str`: `"selenium"` when `chromedriver` is on PATH, else `"cdp"`. Both drivers expose `cdp(method: str, params: dict) -> dict` and `close()`; `SeleniumDriver` passes `Service(executable_path=<that path>)` (Selenium Manager never runs) and uses `execute_cdp_cmd`; `CdpDriver` uses `websocket-client` on the page target from `http://127.0.0.1:<devtools_port>/json/list`.
  - `class CallPeers(base_url: str, users: dict[str, str], db: str, driver_factory, browser_factory)`: one Chromium per peer name (own profile, so own cookies); `run(peer: str, command: str, args: dict) -> dict` evaluates `js_for` with `Runtime.evaluate {awaitPromise: true, returnByValue: true}`; `close_all()`.
  - `serve(peers: CallPeers, token: str, host: str = "127.0.0.1", port: int = 0, port_file: Path | None = None)`: `GET /health` → 200; `POST /peer/<name>/<command>` with JSON args → 200 JSON; 401 without the token, 404 unknown command, 400 bad args, 502 with the page error text.
  - Page commands (Odoo 18 web client, `env = odoo.__WOWL_DEBUG__.root.env`, `store = env.services["mail.store"]`, `rtc = store.rtc`): `login {user}` (on `/web/login`, `fetch("/web/session/authenticate", …{db, login, password}`), then `/odoo/discuss`); `open {channel_id}` (`/odoo/discuss?active_id=discuss.channel_<id>`); `call {channel_id, kind}` (`rtc.toggleCall(store.Thread.get({model: "discuss.channel", id}), {camera: kind === "video"})`); `accept` (`rtc.toggleCall(store.ringingThreads[0])`); `decline` (`rtc.leaveCall(store.ringingThreads[0])`); `hangup` (`rtc.leaveCall()`); `mute` (`rtc.toggleMicrophone()`); `state` → `{channelId, selfSessionId, sessionIds, ringing}` from `rtc.state.channel`, `rtc.selfSession`, `store.ringingThreads`; `stats` → `__benchStats()`; `capture {action: "start"|"dump"}`. Names are those of `mail/static/src/discuss/call/common/rtc_service.js` in the checkout; confirm each before writing it.
  - `mobile_bench_server.start_callpeer(p, secrets, popen=subprocess.Popen) -> int`, `stop_callpeer(p, **kw)`, `callpeer_url(p) -> str | None` (`http://127.0.0.1:<port>` from `cache/mobile_bench/callpeer/port`).
  - `long_test/mobile_bench_calls_smoke.py --root <checkout> [--capture <dir>]`, exit 0 pass / 1 fail / 2 refused (bench Odoo not running). `shorten_sdp(text: str) -> str` keeps the `v=`, `m=`, `a=mid:`, `a=sendrecv|recvonly|sendonly|inactive` and `a=sctp-port` lines and drops the rest.
  - Fixture files written by `--capture` (consumed by Task 1.2; already committed in the app, see Step 8): `join_call_first.json`, `join_call_second.json`, `notify_call_members.json`, `peer_notification_offer.json`, `peer_notification_answer.json`, `peer_notification_ice.json`, `record_insert_rtc_add.json`, `record_insert_rtc_delete.json`, `record_insert_inviting.json`, `record_insert_inviting_cleared.json`, `update_and_broadcast.json`, `datachannel_info.json`, `datachannel_broadcast.json`, `ping.json`, `record_insert_invited_add.json`, `record_insert_invited_delete.json`, `mail_data_ringing.json` (seventeen files; the last three come from round 5 of the smoke: Odoo sends `invitedMembers` as `[["ADD", […]]]` / `[["DELETE", […]]]` commands, and `/mail/data` of an invited member carries `rtcInvitingSession`, `invitedMembers` and `rtcSessions` together).

- [ ] **Step 1: Write the failing tests** (no browser, no network): `test_argv_never_lets_selenium_manager_or_mdns_in` (argv as above; `--remote-debugging-port=0`); `test_tone_wav_is_mono_16_bit_48k` (read back with `wave`: 1 channel, sampwidth 2, rate 48000, frames 240000, peak sample ≤ 0.3 × 32767 + 1); `test_devtools_port_reads_the_first_line` / `…_absent_is_none`; `test_authorized_needs_the_exact_bearer_token`; `test_js_for_encodes_arguments_as_json` (a channel id `"1);alert(1"` raises `ValueError`; `call` with `kind="video"` yields `camera: true`; `mail_data` posts exactly `{"init_messaging": {}, "channels_as_member": true}`); `test_js_for_refuses_an_unknown_user`; `test_choose_driver` (fake `which`); `test_server_routes_to_the_peer` (start `serve` on `127.0.0.1:0` in a thread with a fake `CallPeers`; no token → 401; `POST /peer/a/state` → the fake's answer; `POST /peer/a/nope` → 404; bad args → 400) — loopback only; `test_shorten_sdp_keeps_media_and_direction_lines`; `test_callpeer_gets_its_passwords_from_the_environment` (fake popen: env holds the three passwords and the token, argv holds none).
- [ ] **Step 2: Run** `.venv.erplibre/bin/python -m unittest test.test_todo_mobile_bench_calls -v` — Expected: new tests FAIL (`ModuleNotFoundError: …callpeer`).
- [ ] **Step 3: Implement** the module, the server functions (spawn `[python, "-m", "script.todo.mobile_bench_callpeer", "--base", "http://127.0.0.1:18069", "--db", mb.DB, "--port-file", <file>]` with the secrets in its env; `--base` is loopback, a secure context, so no CA is needed) and the control wiring (start after STUN; the uiautomator env gets `callpeer_url(p)`).
- [ ] **Step 4: Run** the unit tests — Expected: PASS.
- [ ] **Step 5: Write the smoke test.** It refuses (exit 2) unless the bench Odoo answers. Peers `a` = `bench_peer` and `b` = `bench_emu`; the channel ids are read through `srv.psql` (read only): « Bench chat » by name, the peer–emu direct chat by its two members' partners. Rounds 1–4 run in « Bench chat » (a group, so joining rings the other members); with `--capture`, `capture start` on both first. Sequence and pass conditions:
  1. `a: login, open, call voice`; `b: login`; within 10 s `b.state.ringing` contains the channel.
  2. `b: accept`; within 15 s both `stats` show `iceConnectionState` `connected` or `completed` and inbound `packetsReceived > 0`.
  3. Sample 20 s: on each side inbound `packetsReceived` grows by ≥ 800 (50 packets/s × 20 s × 0.8) and `totalAudioEnergy` grows (> 0).
  4. `a: mute` (produces `update_and_broadcast`), then `a: hangup`; within 10 s `a`'s old session id is absent from `b.state.sessionIds`; `b: hangup`.
  5. Decline in a direct chat: `a: open <peer–emu chat>, call voice`; within 10 s `b.state.ringing` contains it and `a`'s capture holds a `mail.record/insert` whose channel has `invitedMembers` `[["ADD", [<b's member>]]]`; `b: mail_data` (its answer has the chat with `rtcInvitingSession`, `invitedMembers` and `rtcSessions` holding `a`'s session); `b: decline`; within 10 s `a`'s capture holds `invitedMembers` `[["DELETE", [<b's member>]]]` for that chat and `a.state.sessionIds` is still `a`'s own only; `a: hangup`.
  6. With `--capture`: `capture dump` on both, SDP bodies through `shorten_sdp`, written as the seventeen files above (`record_insert_invited_add.json` and `record_insert_invited_delete.json` are `a`'s round-5 inserts holding `invitedMembers`; `mail_data_ringing.json` is `b`'s round-5 `mail_data` answer).
- [ ] **Step 6: Run the smoke** on a started bench (TUI `s`): `.venv.erplibre/bin/python long_test/mobile_bench_calls_smoke.py --root <main checkout, the one holding odoo18.0/> --capture cache/mobile_bench/call_fixtures` — Expected: exit 0, seventeen files. If Odoo's websocket refuses the loopback origin, the peer base becomes the bench's https URL with the bench CA passed through `--ignore-certificate-errors-spki-list=<CA SPKI>`; record which one held in `tasks/mobile_calls.md`.
- [ ] **Step 7: Document** in `script/todo/README.base.md` (bench section): the STUN service, the web peer, its token, the smoke test. `source .venv.erplibre/bin/activate && mmg --yes script/todo/README.base.md`.
- [ ] **Step 8: Commit** `[ADD] todo mobile: headless Odoo web peer for calls and its smoke test` (module, server, control, smoke, tests, README trio). The fixtures are not committed here: the seventeen files are already present in the app on `dev/mobile_calls` (commit `8ba5dba4`, `src/__tests__/fixtures/call/*.json` beside `PROVENANCE.md`), and no later task copies them again.

### Task 0.5: The spike app (throwaway)

Throwaway code on `spike/mobile_calls`; never merged, no TDD. It exists to
answer §11 facts 1–7 and is the only thing the measurements of Task 0.6 run.

**Files (app worktree, branch `spike/mobile_calls` from `dev/mobile_calls`):**
- Create: `src/debug/callSpike.ts`, `src/components/debug/call_spike_component.ts`, `android/app/src/main/java/ca/erplibre/home/spike/SpikeCallPlugin.java`, `SpikeConnectionService.java`, `SpikeForegroundService.java`
- Modify: `src/js/routes.ts` (`/debug/call-spike`), `src/services/chat/chatService.ts` (raw rtc bus sink), `MainActivity.java` (plugin, `onPause` switch, PiP, intent extra), `AndroidManifest.xml` (`MANAGE_OWN_CALLS`, `FOREGROUND_SERVICE_PHONE_CALL`, `FOREGROUND_SERVICE_MICROPHONE`, the two services, `supportsPictureInPicture`)

- [ ] **Step 1: Minimal protocol in `callSpike.ts`:** join (`join_call`), offer to every present session with one sequence, answer an incoming offer adding the three transceivers in Odoo's order when the connection has none, Odoo's renegotiation both ways — (a) on `negotiationneeded` (it fires once the answer to a data-channel-only offer leaves the added transceivers unnegotiated) send our own offer `{sdp, sequence: <peer's sequence>}`; (b) after every accepted offer's `setRemoteDescription` and before `createAnswer`, `replaceTrack(mic)` on transceiver 0 and set the three directions (`sendrecv` for audio with a mic, `recvonly` for the two video ones) — ICE candidates both ways through a 100 ms `notify_call_members` batch, data channel `notifications` id 1 sending `info` then `broadcast {sequence}`, ping every 30 s, leave. Every 10 s it logs one console line `[spike] {"t":<ms>,"kind":"stats","in":<inbound audio packetsReceived>,"inE":<totalAudioEnergy>,"out":<packetsSent>,"lost":<packetsLost>}`; each ping logs `[spike] {"t":…,"kind":"ping"}`; the first inbound audio packet after a join logs `kind:"first_audio"`. Debug builds forward the console to logcat (`ConsoleLogChromeClient`).
- [ ] **Step 2: Native side.** `SpikeCallPlugin` (`placeCall`, `answer`, `routes`, `setRoute`, `end`, `pip`, `setPauseWebView`); a self-managed `PhoneAccount`, `SpikeConnectionService` whose connection calls `setAudioModeIsVoip(true)`, `setActive()`, and reports endpoints (`onAvailableCallEndpointsChanged` on 34+, `onCallAudioStateChanged` below); `SpikeForegroundService` started from the visible activity with `phoneCall|microphone`. `MainActivity.onPause`: when the switch is ON, call `getBridge().getWebView().onPause()` after `super.onPause()`, and `onResume` resumes it; OFF leaves the app default, a WebView never paused (M4, Task 0.6 Step 6). An intent extra `spike_join=<channelId>` makes the page join at boot; `onCreate` logs `[spike] {"kind":"activity_create","t":…}` natively.
- [ ] **Step 3: The page** (`/debug/call-spike`): account picker (first chat source), channel id, buttons Call / Answer last invite / Hang up / one button per endpoint / Pause WebView on/off / PiP (enters PiP with a `RemoteAction` « Hang up » whose broadcast logs `kind:"pip_action"`) / a `<video>` showing the first remote video track.
- [ ] **Step 4: Build the bench APK without a device** with `BUILD_ONLY` (section « Building the app worktree ») in the app worktree, after `git branch --show-current` prints `spike/mobile_calls` — Expected: build succeeds, `android/app/build/outputs/apk/debug/app-debug.apk` is newer than the commit. (`./mobile/compile_and_run.sh --bench` alone would build the main checkout, which has no spike page.)
- [ ] **Step 5: Commit on `spike/mobile_calls`** `[ADD] spike: throwaway WebView call page with Telecom and service`. Done: the branch tip is `0f82c8b9`, on top of `8ba5dba4` (the fixtures) and the cleaned `dev/mobile_chat` `46861ffc`.

### Task 0.6: Phase 0 gate on the real phone (with the user)

**Files:**
- Create: ERPLibre `long_test/mobile_bench_calls_spike.py`
- Record (unversioned): ERPLibre `tasks/mobile_calls_spike.md`

**Interfaces:**
- Consumes: Task 0.4's `CallPeers`/control API, `srv.psql`, `adb logcat`.
- Produces: `long_test/mobile_bench_calls_spike.py --serial <serial> --channel <id> --minutes 10 [--measure m1|m2|m4|m5]` prints one table: per 10 s window the peer's inbound `packetsReceived` delta and `audioLevel`, the server's `now() - write_date` of the phone's rtc session (psql on `mobile_bench`, read only), and the phone's `[spike]` lines from logcat; then the verdict of each measure below.

- [ ] **Step 1: Write and commit the measurement script** (ERPLibre) `[ADD] todo mobile: phase 0 call gate measurements on a phone`; unit-free (it is a `long_test`), `--help` runs without a device.
- [ ] **Step 2 (with the user): Prepare.** Phone on the bench Wi-Fi, bench started, spike APK installed with `BUILD_INSTALL` (`CAP_TARGET` = the serial the user gives; first line `Application : <app worktree> (spike/mobile_calls)`; exit 3 = another signature: stop and ask, never uninstall), `/debug/call-spike` opens, logged in as `bench_phone`, microphone allowed, battery exemption granted. Record model, Android version, WebView major in `tasks/mobile_calls_spike.md`.
- [ ] **Step 3 (with the user): M1 — 10 minutes in the background, screen off (GATE).** The phone calls the web peer in the direct chat; peer accepts; the user presses Home then the power button; a sound source plays continuously next to the phone. Pass when, over 600 s: every 10 s window shows peer inbound `packetsReceived` delta ≥ 400; peer `audioLevel` > 0.01 in ≥ 90 % of samples; the phone's final `in` minus its first `in` ≥ 28 500 and `inE` grew; the user hears the peer's 440 Hz tone at minutes 1, 5 and 10 with the screen off; the rtc session still exists at the end.
- [ ] **Step 4 (with the user): M2 — timers in that state.** From the same run: max gap between consecutive `kind:"ping"` lines ≤ 35 s, and `now() - write_date` ≤ 45 s at every poll. Fail is not a no-go: it switches on the native ping (Task 1.7 Step 7).
- [ ] **Step 5 (with the user): M3 — Telecom routes move playout AND capture (GATE).** For each route the phone offers among earpiece, speaker, wired headset and Bluetooth headset (each one the user owns): select it with the page's button; playout passes when the user hears the tone on that route only; capture passes when, the phone held at least 2 m away (or its built-in mic covered for wired), the user's speech into the route's microphone gives peer `audioLevel` > 0.05 during speech and < 0.02 during silence; `dumpsys audio` names the matching communication device (`TYPE_BLUETOOTH_SCO` for Bluetooth). If Bluetooth capture stays on the built-in mic, grant `BLUETOOTH_CONNECT` by hand and repeat: a pass then is a GO with that permission (Task 1.7 Step 8).
- [ ] **Step 6 (with the user): M4 — `WebView.onPause`.** Capacitor's `Bridge.shouldKeepRunning()` defaults to true and the app does not override it, so `super.onPause()` never pauses the WebView. The spike's switch reads: ON = `MainActivity.onPause` calls `getBridge().getWebView().onPause()` (and `onResume` resumes it), OFF = the app default, a WebView never paused. Two 60 s background runs, switch ON then OFF. A stall is peer inbound delta < 2 850 over 60 s. The OFF run measures what phase 1 ships; the ON run shows what a WebView pause would cost. Either way phase 1 keeps the default during a call (Task 1.7 Step 6); an OFF stall is a stall of the default itself and is recorded as M1's.
- [ ] **Step 7 (with the user): M5 — cold start to two-way audio.** Five runs: the user swipes the app from Recents; the script starts `MainActivity` with `--es spike_join <channel>` while the peer is in the call; time = peer's first inbound packet after start minus `activity_create`, and the phone's `first_audio` minus `activity_create`. Record the median; target < 4 s. On mobile data only if the user has a reachable Odoo 18 test server, otherwise « not measured ».
- [ ] **Step 8 (with the user): M6 — PiP.** During a video call from the peer (`call video`, fake camera), the PiP button: the `<video>` keeps playing in the PiP window and the « Hang up » action logs `pip_action`. Recorded for phase 3.
- [ ] **Step 9 (with the user): M7 — interop both ways (GATE).** The peer calls the phone (accept on the page) and the phone calls the peer, 20 s each: peer inbound delta ≥ 800 and phone `in` delta ≥ 800 both times.
- [ ] **Step 10: Decide and record** in `tasks/mobile_calls_spike.md`: GO when M1, M3 and M7 pass (with their recorded workaround); the M2, M5, M6 outcomes switch the conditional steps of Task 1.7 and feed phase 2–3; M4 is recorded and changes nothing in phase 1 (Task 1.7 Step 6). NO-GO when M1, M3 or M7 fails with no workaround: stop here; phase 1 is re-planned on engine B (decision 15). Tell the user the decision and its numbers before Task 1.1.
- [ ] **Step 11 (with the user): Settle D1 — an invitation while the app is in the background.** Today `ChatLifecycle.follow(false)` stops every bus when the app leaves the foreground (`chatLifecycle.ts`), and phase 1 has no call push, so a background app (process alive, no call) hears no invitation. Spec §7 lists `call_in_voice_background` in phase 1's « Done when », while §5.6 leaves rings outside the foreground to the call push. Ask the user to choose, and record the answer in `tasks/mobile_calls.md`:
  - **D1 = keep (default, keeps §7 as approved):** in the background the buses of call-capable accounts (server major 18, voice on in the build) keep running while the process lives; the others stop as today. Battery: one open websocket per Odoo 18 account while Android keeps the process; documented in Task 1.15. Task 1.10 implements it.
  - **D1 = push:** `call_in_voice_background` moves to phase 2 (rung by the call push); phase 1 keeps only the live call's bus. The edits are listed in Task 1.10 under « If D1 = push ».

---

# PHASE 1 — voice calls, app running

All tasks below run in the app worktree on `dev/mobile_calls`, except
Task 1.12 (ERPLibre). The fixtures are already in `src/__tests__/fixtures/call/`
(commit `8ba5dba4`); nothing copies them again.

### Task 1.1: Server major and `chatCallKinds()`

**Files:**
- Create: `src/services/chat/call/callKinds.ts`, `src/__tests__/callKinds.test.ts`
- Modify: `src/services/odoo/odooRpcClient.ts` (`SessionInfo.serverMajor`), `src/services/chat/chatService.ts` (`serverMajor()`), `src/components/chat/chatHeaderActions.ts`, `chat_thread_component.ts`, `chat_info_component.ts`
- Test: `src/__tests__/chatThreadHeader.test.ts`, the `sessionInfo` tests in the existing rpc client test file

**Interfaces:**
- Produces:
  - `SessionInfo.serverMajor: number | null` — `server_version_info[0]` when it is a number, else `null`.
  - `ChatService.serverMajor(configId: string): number | null` — in memory, set by `load()` from its `sessionInfo`; `null` before the first load.
  - `CALL_BUILD = { voice: false, video: false }` (voice turned on in Task 1.15; video in phase 3); `interface CallKinds { voice: boolean; video: boolean }`; `chatCallKinds(env: { peerConnection: boolean; serverMajor: number | null }, build = CALL_BUILD): CallKinds` — each kind is `build.<kind> && env.peerConnection && env.serverMajor === 18`.
  - `HeaderContext.calls: boolean` becomes `HeaderContext.callKinds: CallKinds` plus `liveCall: boolean` (used in Task 1.11); `CHAT_CALLS_ENABLED` is removed. `video_call` needs `callKinds.video`, `voice_call` needs `callKinds.voice`, `call_settings` either.

- [ ] **Step 1: Failing tests:** `voice only with an explicit 18` (`{true, 18}` with build voice → `{voice: true, video: false}`; `serverMajor: null` → both false; `17` → both false; `peerConnection: false` → both false); header: `video_call` absent while `callKinds.video` is false and `voice_call` present; `sessionInfo` maps `server_version_info: [18, 0, 0, "final", 0, ""]` → 18, absent → null, `["18"]` → null.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/callKinds.test.ts src/__tests__/chatThreadHeader.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement**; the thread and info components compute `callKinds` from `chatCallKinds({peerConnection: typeof RTCPeerConnection === "function", serverMajor: chat.serverMajor(configId)})`.
- [ ] **Step 4: Run** `npm test` — Expected: all pass.
- [ ] **Step 5: Commit** `[REF] chat: call buttons follow chatCallKinds and the server major`.

### Task 1.2: `callProtocol` — Odoo 18 P2P rules, pure

**Files:**
- Create: `src/services/chat/call/callProtocol.ts`, `src/__tests__/callProtocol.test.ts`
- Present, not re-copied: `src/__tests__/fixtures/call/*.json` (the seventeen files of Task 0.4, committed in `8ba5dba4` beside `PROVENANCE.md`); a loader that lists the directory keeps `*.json` only

**Interfaces:**
- Produces:
  - `ODOO_DEFAULT_ICE: RTCIceServer[]` (Global Constraints value); `iceServersOf(rtc: { iceServers: RTCIceServer[] | false }): RTCIceServer[]`.
  - `type P2pEvent = "offer" | "answer" | "ice-candidate" | "disconnect" | "info" | "broadcast"`; `interface P2pMessage { event: P2pEvent; channelId: number; payload: any }`; `encodeMessage(m: P2pMessage): string`; `decodeMessage(text: string, channelId: number): P2pMessage | null` (null: bad JSON, unknown event, other channel).
  - `type PeerNotification = [number, number[], string]`; `BATCH_MS = 100`; `class NotifyBatcher { constructor(flush: (batch: PeerNotification[]) => Promise<void>, timers?: Timers, delayMs?: number); push(n: PeerNotification): void; flushNow(): Promise<void>; dispose(): void }` — one flush per window, in push order.
  - `hasPriority(selfId: number, remoteId: number): boolean`; `class SequenceCounter { next(): number }` (1, 2, …); `acceptOffer(offerSeq: number, knownSeq: number | undefined): boolean` (`knownSeq ?? 0`).
  - `TRANSCEIVER_KINDS = ["audio", "video", "video"] as const`; `transceiverDirection(accepted: boolean, canUpload: boolean): RTCRtpTransceiverDirection` (ported from `getRecommendedTransceiverDirection`).
  - `interface RtcSession { sessionId: number; memberId: number | null; partnerId: number | null; name: string; isCameraOn?: boolean; isSelfMuted?: boolean; isDeaf?: boolean; isScreenSharingOn?: boolean }`.
  - `interface RtcStoreDelta { channels: { channelId: number; add: RtcSession[]; remove: number[]; replaceSessions: boolean; inviting?: RtcSession | false; invitedAdd: number[]; invitedRemove: number[]; replaceInvited: boolean }[]; rtc?: { iceServers: RTCIceServer[] | false; selfSessionId: number | null; serverInfo: unknown | null } }` (`invitedAdd`/`invitedRemove` are `discuss.channel.member` ids). `parseRtcStore(store: any): RtcStoreDelta` reads `discuss.channel[].rtcSessions` and `discuss.channel[].invitedMembers` in BOTH forms Odoo's `Store.many` produces: a command list (`[["ADD", ids]]`, `[["DELETE", ids]]`, several commands in one key applied in order, ids as numbers or `{id}`), or a plain list (`REPLACE`: `add`/`invitedAdd` hold the whole set and `replaceSessions`/`replaceInvited` is true). It also reads `rtcInvitingSession`, the `discuss.channel.rtc.session` and `discuss.channel.member`/`res.partner` rows for names, and the `Rtc` key. A channel row with none of these keys is left out of `channels`.
  - `peerNotificationOf(payload: any): { sender: number; contents: string[] } | null`.
  - `interface LocalMediaState { muted?: boolean; deaf?: boolean; talking: boolean; cameraOn: boolean }`; `infoPayload(s: LocalMediaState)` → `{isSelfMuted, isRaisingHand: false, isDeaf, isTalking, isCameraOn, isScreenSharingOn: false}`, without `isSelfMuted`/`isDeaf` while they are undefined (Odoo's `_localInfo` once through `JSON.stringify`).

- [ ] **Step 1: Failing tests** (fixtures loaded by name with `readFileSync`; any glob over the directory takes `*.json` only):
  - `parses join_call_first: self session, no others, iceServers` → `rtc.selfSessionId` is a number, `channels[0].add` holds only the self session, `iceServersOf` gives the bench `stun:` row.
  - `parses join_call_second: the other session is added`; `record_insert_rtc_delete removes by id`; `record_insert_inviting gives the inviting session with its name`; `record_insert_inviting_cleared gives inviting false`.
  - `record_insert_invited_add gives invitedAdd with the callee's member id`; `record_insert_invited_delete gives invitedRemove with the same id and an empty invitedAdd`.
  - `mail_data_ringing gives the inviting session, the caller's session in add and the callee in invitedAdd` (the cold-start answer).
  - `one key holding ADD then DELETE applies both in order` and `a plain list replaces` (synthetic stores, both for `rtcSessions` and `invitedMembers`).
  - `notify_call_members round-trips`: each fixture entry decodes with its channel and re-encodes to the same string; `decodeMessage` of the same text with another channel id → null; `"{"` → null; `{"event":"trackChange",…}` → null.
  - `peer_notification_offer gives sender and an offer with sdp and sequence`.
  - `datachannel_info on open equals the fixture`: `infoPayload({talking: false, cameraOn: false})` `toEqual` the fixture's `data.payload` exactly, the four keys `isRaisingHand`, `isTalking`, `isCameraOn`, `isScreenSharingOn`; `info carries isSelfMuted and isDeaf once set`: `infoPayload({muted: true, talking: false, cameraOn: false})` adds only `isSelfMuted: true`; with `deaf: false` also given, `isDeaf: false` is added as well.
  - `batcher flushes once per 100 ms window in order` (fake timers: three pushes → one flush of three; a push after the flush → second flush).
  - `priority and sequence`: `hasPriority(5, 7) === true`, `hasPriority(7, 5) === false`; `acceptOffer(3, undefined)`, `acceptOffer(3, 3)` true, `acceptOffer(2, 3)` false; a fresh `SequenceCounter` gives 1 then 2.
  - `directions`: `(true,true)→"sendrecv"`, `(true,false)→"recvonly"`, `(false,true)→"sendonly"`, `(false,false)→"inactive"`.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/callProtocol.test.ts` — Expected: FAIL (module missing).
- [ ] **Step 3: Implement** `callProtocol.ts` (no DOM, no Capacitor import).
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `[ADD] chat: Odoo 18 call protocol rules on the captured fixtures` (files: `callProtocol.ts` and its test; the fixtures are already committed).

### Task 1.3: `callMachine` — lifecycle reducer, pure

**Files:**
- Create: `src/services/chat/call/callMachine.ts`, `src/__tests__/callMachine.test.ts`

**Interfaces:**
- Consumes: `RtcSession` (Task 1.2).
- Produces:
  - `type CallPhase = "idle" | "ringing" | "joining" | "waiting" | "connecting" | "active" | "held" | "reconnecting" | "ended"`.
  - `type EndCause = "local" | "remote" | "no_answer" | "rejected" | "missed" | "cancelled" | "answered_elsewhere" | "kicked" | "network" | "error" | "sfu_unsupported" | "busy"`.
  - `interface CallSnapshot { phase: CallPhase; configId: string | null; channelId: number | null; channelType: "chat" | "group" | "channel" | null; name: string; invitingSessionId: number | null; selfMemberId: number | null; selfSessionId: number | null; remoteIds: number[]; everRemote: boolean; everActive: boolean; muted: boolean; silent: boolean; cause: EndCause | null }`; `IDLE: CallSnapshot`.
  - `type CallEvent` = `{type:"invite"; configId; channelId; channelType; invitingSessionId; selfMemberId; name; silent}` | `{type:"inviteCleared"}` | `{type:"start"; configId; channelId; channelType; name}` | `{type:"answer"}` | `{type:"decline"}` | `{type:"ringTimeout"}` | `{type:"joined"; selfSessionId; remoteIds: number[]; sfu: boolean}` | `{type:"joinFailed"}` | `{type:"sessionsAdded"; ids: number[]; ownElsewhere?: boolean}` | `{type:"sessionsRemoved"; ids: number[]}` | `{type:"invitationsWithdrawn"}` | `{type:"waitTimeout"}` | `{type:"elsewhereTimeout"}` | `{type:"peerUp"; id: number}` | `{type:"allPeersFailing"}` | `{type:"peersRecovered"}` | `{type:"busLost"}` | `{type:"busBack"}` | `{type:"reconnectTimeout"}` | `{type:"ownSessionEnded"}` | `{type:"hold"}` | `{type:"unhold"}` | `{type:"mute"; muted: boolean}` | `{type:"hangup"}` | `{type:"sfuHotSwap"}` | `{type:"telecomRefused"}` | `{type:"permissionDenied"}`.
  - `type CallEffect` = `{kind:"rpc"; route:"join_call"|"leave_call"|"cancel_call_invitation"|"update_and_broadcast"}` | `{kind:"native"; op:"startOutgoing"|"reportIncoming"|"setState"|"setMuted"|"end"; state?: "dialing"|"connecting"|"active"|"held"; cause?: EndCause}` | `{kind:"media"; op:"start"|"stop"|"mute"|"unmute"|"hold"|"unhold"}` | `{kind:"mesh"; op:"connect"|"add"|"remove"|"close"; ids?: number[]}` | `{kind:"timer"; name:"ring"|"wait"|"reconnect"|"elsewhere"; ms: number | null}` | `{kind:"notice"; what:"missed"|"sfu"|"kicked"|"busy_invite"|"mic_denied"|"error"}`. The service fills route params from the snapshot.
  - `RING_MS = 30_000`, `WAIT_MS = 60_000`, `RECONNECT_MS = 60_000`, `ELSEWHERE_MS = 2_000`; `reduce(s: CallSnapshot, e: CallEvent): { state: CallSnapshot; effects: CallEffect[] }`.
  - Rule for `ended(cause)`: effects in order — `rpc leave_call` when `selfSessionId !== null` and cause ≠ `kicked`; `mesh close`; `media stop`; `native end(cause)`; `notice missed` for `missed`; every timer cancelled (`ms: null`); then the state is `IDLE` with `cause` kept on the returned snapshot until the next event.
  - `invite` while not `idle` → no state change, `notice busy_invite` (§8 « X is calling in Y »).
  - Group and channel calls never end on their own when others leave: only `hangup` ends them (no auto-leave in phase 1, a §10 choice). Inviting more members into a running call is left to phase 3.

- [ ] **Step 1: Failing tests** — one `it` per row of the §5.4 table, named after it. The ones that pin a rule:

```ts
it("decline sends cancel_call_invitation and never leave_call", () => {
  const r = reduce(ringing(), { type: "decline" });
  expect(routes(r)).toEqual(["cancel_call_invitation"]);
  expect(r.state.cause).toBe("rejected");
});
it("ring timeout is missed: cancel only, missed notice", () => {
  const r = reduce(ringing(), { type: "ringTimeout" });
  expect(routes(r)).toEqual(["cancel_call_invitation"]);
  expect(notices(r)).toEqual(["missed"]);
});
it("cleared then own session from another device within 2 s → answered_elsewhere, no leave_call", () => {
  const a = reduce(ringing(), { type: "inviteCleared" });
  expect(a.state.phase).toBe("ringing");                     // holds for ELSEWHERE_MS
  const b = reduce(a.state, { type: "sessionsAdded", ids: [41], ownElsewhere: true });
  expect(b.state.cause).toBe("answered_elsewhere");
  expect(routes(b)).toEqual([]);
});
it("cleared and nothing within 2 s → cancelled", () => { /* elsewhereTimeout → cause cancelled, no rpc */ });
it("joined with serverInfo → sfu_unsupported, leave_call, sfu notice", () => {});
it("chat waiting: invitations withdrawn and nobody ever joined → no_answer (cancel then leave)", () => {
  expect(routes(r)).toEqual(["cancel_call_invitation", "leave_call"]);
});
it("waiting 60 s → no_answer", () => {});
it("chat: other session leaves after active → remote; group stays active", () => {});
it("own session ended → kicked, no leave_call", () => {});
it("busLost then busBack within 60 s → active; reconnectTimeout → network with leave_call", () => {});
it("hold mutes mic and remote and sends update_and_broadcast; unhold restores", () => {});
it("permission denied before join → ended error with no rpc and no native start", () => {});
it("telecom refused → busy: decline when ringing, leave when joined", () => {});
it("invite while active → busy_invite notice, state unchanged", () => {});
it("first peerUp moves connecting → active and native setState active", () => {});
```

  `routes(r)` and `notices(r)` are small helpers in the test file that filter `r.effects`.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/callMachine.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** `reduce` (no I/O, no clock: the timers are effects).
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `[ADD] chat: call lifecycle state machine as a pure reducer`.

### Task 1.4: `callMedia` — microphone, mute, hold, talking

**Files:**
- Create: `src/services/chat/call/callMedia.ts`, `src/__tests__/callMedia.test.ts`

**Interfaces:**
- Produces:
  - `AUDIO_CONSTRAINTS = { echoCancellation: true, noiseSuppression: true, autoGainControl: true }`.
  - `TALK = { threshold: 0.02, sampleMs: 100, onAfter: 2, offAfter: 5 }` (RMS of the analyser's time-domain data; talking after 2 samples above, silent after 5 below — the threshold the spec leaves to the builder).
  - `talkingStep(prev: { talking: boolean; above: number; below: number }, rms: number): { talking: boolean; above: number; below: number }`.
  - `class CallMediaError extends Error { constructor(readonly reason: "denied" | "unavailable") }`.
  - `class CallMedia { constructor(deps: { getUserMedia(c: MediaStreamConstraints): Promise<MediaStream>; audioContext(): AudioContext | null; timers: Timers; container(): HTMLElement }); startAudio(): Promise<MediaStreamTrack>; setMuted(m: boolean): void; setHeld(h: boolean): void; attachRemote(id: number, track: MediaStreamTrack): void; detachRemote(id: number): void; onTalking: ((t: boolean) => void) | null; stop(): void }`.

- [ ] **Step 1: Failing tests:** `asks audio with the three processing flags and no video`; `NotAllowedError → CallMediaError denied`; `mute disables the track and keeps it`; `hold disables the track and mutes every remote audio element; unhold restores the mute state that preceded it`; `attachRemote adds one autoplay audio element per id, detach removes it`; `talkingStep turns on after two loud samples and off after five quiet ones`; `stop ends the track and clears the talking timer`.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/callMedia.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `[ADD] chat: call media, microphone track, hold and talking detector`.

### Task 1.5: `callMesh` — one peer connection per remote session

**Files:**
- Create: `src/services/chat/call/callMesh.ts`, `src/__tests__/callMesh.test.ts`, `src/__tests__/setup/fakePeerConnection.ts`

**Interfaces:**
- Consumes: Task 1.2's `P2pMessage`, `hasPriority`, `acceptOffer`, `TRANSCEIVER_KINDS`, `transceiverDirection`, `infoPayload`, `LocalMediaState`.
- Produces:
  - `BACKOFF = { startMs: 2_000, maxMs: 30_000 }`.
  - `interface PeerStats { ice: RTCIceConnectionState; inPackets: number; inEnergy: number; outPackets: number; lost: number }`.
  - `interface MeshDeps { selfId: number; channelId: number; iceServers: RTCIceServer[]; createPc(c: RTCConfiguration): RTCPeerConnection; send(targets: number[], m: P2pMessage): void; audioTrack(): MediaStreamTrack | null; local(): LocalMediaState; knownSequence(id: number): number | undefined; onRemoteTrack(id: number, track: MediaStreamTrack): void; onPeerState(id: number, s: "connecting" | "up" | "recovering" | "closed"): void; onInfo(id: number, info: any): void; onBroadcast(id: number, sequence: number): void; timers: Timers }`.
  - `class CallMesh { constructor(d: MeshDeps); offerTo(ids: number[], sequence: number): void; onSignal(sender: number, m: P2pMessage): Promise<void>; remove(id: number): void; replaceAudio(t: MediaStreamTrack | null): Promise<void>; sendInfo(): void; stats(): Promise<Map<number, PeerStats>>; close(): void }`.
  - Rules: the joiner calls `offerTo` for every present session with one `sequence`; a session added later offers to us. The first offer carries only the data channel. Handling an accepted offer, in Odoo's order: rollback on glare when we have priority; `setRemoteDescription`; when `getTransceivers()` is then empty, add three in `TRANSCEIVER_KINDS` order; then on EVERY accepted offer, for each of the three transceivers present (ours or created by `setRemoteDescription`), `sender.replaceTrack(<local track>)` — `audioTrack()` on transceiver 0, `null` on 1 and 2 in phase 1 — and `direction = transceiverDirection(true, !!track)` (`sendrecv` for audio with a mic, `recvonly` for the two video ones; a received screen or camera track is ignored in phase 1); then `createAnswer`/`setLocalDescription` and send `answer`. Renegotiation: the mesh listens to `negotiationneeded` as Odoo does — create an offer, `setLocalDescription`, send `offer {sdp, sequence: peer.sequence}` — so the answerer that added transceivers to a data-channel-only offer re-offers once its answer is set, and the first caller answers that 3-m-line offer by the rule above. `up` = ICE `connected`/`completed` AND a `broadcast` received. After sending an offer or an answer, a check at the peer's current delay recovers a peer not yet `connected`/`completed`; on ICE `failed`/`disconnected` the same recovery: `send([id], disconnect)`, close, `offerTo([id], peer.sequence)` after the delay, which doubles up to 30 s and resets once `up`. An incoming `disconnect` closes the peer without re-offering. `info` is sent on data channel open, then `broadcast {sequence}`; `sendInfo` resends `info` on every open channel.

- [ ] **Step 1: Failing tests** with a pairwise fake (`fakePeerConnection.ts`: `createOffer/createAnswer/setLocal/RemoteDescription/addTransceiver/getTransceivers/createDataChannel/getStats/close`, ICE state settable, two fakes linked so a description set on one is visible to the other; its descriptions list their m-lines, `setRemoteDescription` creates a `recvonly` transceiver with a null sender track for each media m-line it does not know, and it fires `negotiationneeded` when it returns to `stable` with a transceiver no m-line negotiates, and once after `createDataChannel` on a fresh connection, as browsers do):
  - `offer carries only the data channel; the answerer adds audio, video, video in order`.
  - `answerer re-offers after adding transceivers`: after its answer, the answerer sends a second `offer` to the caller with `sequence` equal to the peer's sequence and m-lines `application, audio, video, video`; the caller sends no offer of its own.
  - `caller answers the 3-m-line renegotiation with its mic on transceiver 0, sendrecv`: on that offer, the caller's transceiver 0 got `replaceTrack(mic)` and direction `sendrecv`, 1 and 2 `recvonly`, all before `createAnswer`; its answer reaches the answerer, whose own transceiver 0 is `sendrecv` with its mic.
  - `every accepted offer updates the transceivers again`: a later offer on the same connection re-applies `replaceTrack` and the directions; with `audioTrack()` null, transceiver 0 is `recvonly`.
  - `data channel open sends info then broadcast with the peer sequence` (exact order and payloads).
  - `glare: the side whose remote id is greater rolls back and answers`.
  - `an offer with a lower sequence than known is ignored`.
  - `up only after ICE connected AND broadcast`.
  - `ICE failed → disconnect sent, peer re-offered after 2 s, then 4 s on a second failure; reset after up`.
  - `answer timeout: not connected after the delay → recovery`.
  - `incoming disconnect closes without re-offer`; `remove closes and sends nothing`.
  - `replaceAudio uses replaceTrack on transceiver 0, never addTransceiver`.
  - `stats sums inbound audio packets and energy per peer`.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/callMesh.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** (offer/answer/rollback/recovery bodies carry the LGPL origin note when ported from `peer_to_peer.js`).
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `[ADD] chat: call mesh, one peer connection per session as Odoo does`.

### Task 1.6: `ErplibreCall` bridge, pure native helpers, permissions

**Files:**
- Create: `src/plugins/callPlugin.ts`, `src/__mocks__/callNative.ts`, `src/__tests__/callPlugin.test.ts`, `android/app/src/main/java/ca/erplibre/home/call/CallCauses.java`, `CallRegistry.java`, `CallRoutes.java`, `android/app/src/test/java/ca/erplibre/home/call/CallCausesTest.java`, `CallRegistryTest.java`, `CallRoutesTest.java`
- Modify: `android/app/src/main/AndroidManifest.xml` (permissions), `src/data/featureCatalog.ts`, `src/__tests__/permissionsAudit.test.ts`

**Interfaces:**
- Consumes: `EndCause` (Task 1.3).
- Produces:
  - TS: `interface CallEndpoint { id: string; kind: "earpiece" | "speaker" | "wired" | "bluetooth"; name: string }`; `interface CallLabels { incoming: string; ongoing: string; answer: string; decline: string; hangup: string; mute: string; unmute: string; missed: string }`; `type CallNativeEvent = { callId: string; type: "answer" | "reject" | "hangup" | "mute" | "hold" | "unhold" | "endpoints" | "endpoint" | "silence"; muted?: boolean; endpoints?: CallEndpoint[]; endpoint?: string }`; `interface CallNative { startOutgoing(o: { callId: string; name: string; labels: CallLabels }): Promise<{ ok: boolean }>; reportIncoming(o: { callId: string; name: string; silent: boolean; labels: CallLabels }): Promise<{ ok: boolean }>; setState(o: { callId: string; state: "dialing" | "connecting" | "active" | "held"; micLive: boolean }): Promise<void>; setMuted(o: { callId: string; muted: boolean }): Promise<void>; requestEndpoint(o: { callId: string; endpointId: string }): Promise<void>; end(o: { callId: string; cause: EndCause }): Promise<void>; onEvent(fn: (e: CallNativeEvent) => void): () => void }`; `callId(configId: string, channelId: number): string` → `"<configId>/<channelId>"`; `createCallNative(p)`; `callNative: CallNative | null` (null off a native platform). `setVideo` and `setPip` come in phase 3.
  - Java `CallCauses.disconnectCode(String cause) -> int` (the §5.4 table: `local`→LOCAL, `remote`/`no_answer`→REMOTE, `rejected`→REJECTED, `missed`→MISSED, `cancelled`→CANCELED, `answered_elsewhere`→ANSWERED_ELSEWHERE, `kicked`→OTHER, `network`/`error`/`sfu_unsupported`→ERROR, `busy`→BUSY, unknown→ERROR); `CallCauses.isKnown(String) -> boolean`.
  - Java `CallRegistry` (one call at a time): `static CallRegistry get()`, `synchronized boolean begin(String callId)` (true when free or the same id), `synchronized void end(String callId)` (ignores another id), `synchronized String current()`. Phase 2 adds dedup and tombstones here.
  - Java `CallRoutes.Route { String id; String kind; String name }`; `static List<Route> fromMask(int routeMask, List<String> bluetoothNames)` (≤ 33; ids `earpiece`, `speaker`, `wired`, `bt:<index>`); `static JSONArray toJson(List<Route>)`. On API 31–33 a Bluetooth name needs `BLUETOOTH_CONNECT`, so the caller passes `"Bluetooth"` for each device it cannot name.
  - Manifest: `MANAGE_OWN_CALLS`, `FOREGROUND_SERVICE_PHONE_CALL`, `FOREGROUND_SERVICE_MICROPHONE`. Audit: `LOGICAL_TO_ANDROID.own_calls = ["android.permission.MANAGE_OWN_CALLS"]`; the two `FOREGROUND_SERVICE_*` in `INFRA_ALLOWLIST`. Catalog: node `chat.calls` (label « Appels » / "Calls") with child `chat.calls.voice` claiming `microphone` and `own_calls`, `files` = the call modules and `call/`.

- [ ] **Step 1: Failing tests:** `CallCausesTest` one assertion per table row plus unknown; `CallRegistryTest` (`begin("a/1")`, `begin("b/2")` false, `begin("a/1")` true, `end("b/2")` keeps `a/1`, `end("a/1")` then `begin("b/2")` true); `CallRoutesTest` (mask EARPIECE|SPEAKER|BLUETOOTH with one name → three routes in that order, JSON keys `id`, `kind`, `name`); `callPlugin.test.ts` (`callId("x", 7) === "x/7"`; off native `callNative` is null; `createCallNative` forwards `onEvent` and unsubscribes); `permissionsAudit` and `featureCatalog` tests pass with the new entries.
- [ ] **Step 2: Run** `(cd android && ./gradlew :app:testDebugUnitTest --tests 'ca.erplibre.home.call.*')` and `npx vitest run src/__tests__/callPlugin.test.ts src/__tests__/permissionsAudit.test.ts src/__tests__/featureCatalog.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** both — Expected: PASS.
- [ ] **Step 5: Commit** `[ADD] chat: ErplibreCall bridge, call causes, registry and permissions`.

### Task 1.7: Telecom, call foreground service, ongoing notification

**Files:**
- Create: `android/app/src/main/java/ca/erplibre/home/call/CallPlugin.java`, `CallBackend.java`, `CallTelecomBackend.java`, `CallConnectionService.java`, `CallConnection.java`, `CallAudioEndpoints.java`, `CallForegroundService.java`, `CallNotifier.java`, `CallActionReceiver.java`
- Modify: `AndroidManifest.xml` (components), `MainActivity.java` (`registerPlugin(CallPlugin.class)`), `chatpush/OdooActions.java` (`leaveCall`), `chatpush/ChatPushRuntime.java` (`leaveCallAsync`)
- Test: `android/app/src/test/java/ca/erplibre/home/chatpush/OdooActionsTest.java`

**Interfaces:**
- Consumes: Task 1.6 (`CallCauses`, `CallRegistry`, `CallRoutes`, the TS `CallNative` method names and event types).
- Produces:
  - `@CapacitorPlugin(name = "ErplibreCall") CallPlugin` implementing the six methods of `CallNative`; events through `notifyListeners("callEvent", …)` with the `CallNativeEvent` keys; `static void emit(JSObject ev)` used by the connection and the receiver.
  - `interface CallBackend { boolean startOutgoing(String callId, String name, JSObject labels); boolean reportIncoming(String callId, String name, boolean silent, JSObject labels); void setState(String callId, String state, boolean micLive); void setMuted(String callId, boolean muted); void requestEndpoint(String callId, String endpointId); void end(String callId, String cause) }`; `CallTelecomBackend` (API 26+); `CallLegacyBackend` comes in Task 1.8.
  - `OdooActions.leaveCall(NativeSession s, long channelId, boolean allowHttp) throws OdooDirectException` → POST `/mail/rtc/channel/leave_call {channel_id}`; `ChatPushRuntime.leaveCallAsync(String configId, long channelId)` (session lookup and `allowHttp` as the action runner does; `alive()` first; never logs the session, URL or body).
  - Notification channels created by `CallNotifier.ensureChannels(Context)`: `chat_call_incoming`, `chat_call_silent` (Global Constraints values) and `chat_call_ongoing` (IMPORTANCE_LOW, no sound); notification ids `9201` ongoing, `9202` incoming, `9203` missed.

- [ ] **Step 1: Failing JUnit:** `leaveCallPostsTheChannel` (MockWebServer: one POST to `/mail/rtc/channel/leave_call`, body params `{"channel_id": 7}`, session cookie sent) and `leaveCallOnADeadSessionIsSessionExpired` (mirror of the existing `aDeadSession…` test).
- [ ] **Step 2: Run** `(cd android && ./gradlew :app:testDebugUnitTest --tests 'ca.erplibre.home.chatpush.OdooActionsTest')` — Expected: FAIL.
- [ ] **Step 3: Implement `leaveCall` and `leaveCallAsync`**; run the test — Expected: PASS.
- [ ] **Step 4: Implement Telecom.** `CallTelecomBackend` registers the `PhoneAccount` (`PhoneAccountHandle(new ComponentName(ctx, CallConnectionService.class), "erplibre-calls")`, `CAPABILITY_SELF_MANAGED`) at the first call; `startOutgoing` checks `CallRegistry.begin` then `isOutgoingCallPermitted` (false → `false`, JS maps it to `telecomRefused`) then `placeCall(Uri.parse("erplibre:" + callId), extras)`; `reportIncoming` checks `CallRegistry.begin` and `isIncomingCallPermitted` the same way, then with `silent=false` → `addNewIncomingCall`, with `silent=true` → no Telecom call, only `CallNotifier.silent(...)` (Answer creates the Telecom incoming call and answers it at once; decision of §10). `CallConnection`: `PROPERTY_SELF_MANAGED`, `setAudioModeIsVoip(true)`, capabilities `CAPABILITY_HOLD | CAPABILITY_SUPPORT_HOLD | CAPABILITY_MUTE`, `setDialing()` for outgoing, `setActive()` on answer and on `setState(active)`; callbacks `onAnswer`, `onReject`, `onDisconnect`, `onAbort`, `onHold`, `onUnhold`, `onSilence`, `onCallAudioStateChanged`, `onAvailableCallEndpointsChanged`, `onCallEndpointChanged`, `onMuteStateChanged` → `CallPlugin.emit`. `onShowIncomingCallUi` → `CallNotifier.incoming(...)`: a plain high-priority notification on `chat_call_incoming` (`CATEGORY_CALL`, `PRIORITY_HIGH`, `setOngoing(true)`, actions Answer = `PendingIntent.getActivity` to `MainActivity` with extra `call_answer=<callId>`, Decline = broadcast to `CallActionReceiver`), NOT `CallStyle.forIncomingCall` and no full-screen intent in phase 1 (Global Constraints: API 31+ rejects such a CallStyle while no call service runs); `CallNotifier.silent(...)` is the same on `chat_call_silent`. `CallNotifier.ongoing(...)` alone uses `CallStyle.forOngoingCall`, always through `startForeground`. `end(cause)` → `setDisconnected(new DisconnectCause(CallCauses.disconnectCode(cause)))`, `destroy()`, `CallRegistry.end`, cancel notifications; `end` with `missed` also posts `CallNotifier.missed(name)` (`CATEGORY_MISSED_CALL`, id 9203, tap opens the conversation; « Call back » comes in phase 2). `onCreate*ConnectionFailed` → emit `hangup` with cause `busy`.
- [ ] **Step 5: Implement the service and routes.** `CallForegroundService` (manifest `foregroundServiceType="phoneCall|microphone"`, exported false) is started by `startOutgoing` and by the `answer` path while `MainActivity` is visible; `startForeground(9201, CallNotifier.ongoing(...), PHONE_CALL | (micLive ? MICROPHONE : 0))` again on each `setState`; ongoing = `CallStyle.forOngoingCall` with Mute and Hang up broadcasts and a tap opening `MainActivity` at `/chat/call`; `onTaskRemoved` → `ChatPushRuntime.leaveCallAsync`, `end(callId, "local")`, `stopSelf`. While the route is the earpiece it holds a `PROXIMITY_SCREEN_OFF_WAKE_LOCK`. `CallAudioEndpoints` is the only class that knows the API split: ≥ 34 `requestCallEndpointChange`, 28–33 `setAudioRoute` or `requestBluetoothAudio`, 26–27 `setAudioRoute`; it emits `endpoints` / `endpoint` with `CallRoutes` JSON. `MainActivity` handles `call_answer` in `onCreate` and `onNewIntent` by emitting `answer` for that call id (plugin keeps it until JS listens).
- [ ] **Step 6: Check that nothing pauses the WebView during a call.** Phase 1 keeps the app default (`Bridge.shouldKeepRunning()` true, so `super.onPause()` leaves the WebView running) and adds no pause. `grep -rn "getWebView().onPause\|shouldKeepRunning" android/app/src/main/java` and `grep -rn "KeepRunning" capacitor.config.* android/app/src/main/res` (the preference Bridge.shouldKeepRunning() reads can also be set there) — Expected: no match in either; any change that introduces a pause must first leave a live call out of it (M4's ON run gives its cost).
- [ ] **Step 7 (conditional, M2 failed): native ping.** `OdooActions.ping(s, channelId, rtcSessionId, allowHttp)` → `/discuss/channel/ping`, JUnit like Step 1; `CallForegroundService` runs it every 30 s while the call is live; `setState` gains `rtcSessionId`; JS keeps its own ping only while visible.
- [ ] **Step 8 (conditional, M3 needed it): `BLUETOOTH_CONNECT`** declared, asked with the microphone before the first call, mapped in the audit to logical `bluetooth` claimed by `chat.calls.voice`; otherwise skipped.
- [ ] **Step 9: Build** `(cd android && ./gradlew :app:assembleDebug)` and run all JUnit — Expected: build OK, tests PASS. `grep -n "forIncomingCall\|setFullScreenIntent" android/app/src/main/java/ca/erplibre/home/call/CallNotifier.java` — Expected: no match (the posted notification itself is checked on the emulator by `incoming_notification_posted`, Task 1.13).
- [ ] **Step 10: Commit** `[ADD] chat: self-managed Telecom calls with their foreground service`.

### Task 1.8: Legacy backend for API 24–25

**Files:**
- Create: `android/app/src/main/java/ca/erplibre/home/call/CallLegacyBackend.java`
- Modify: `CallPlugin.java` (backend choice by `Build.VERSION.SDK_INT < 26`)

**Interfaces:**
- Consumes: `CallBackend` (Task 1.7), `CallNotifier`, `CallForegroundService`.
- Produces: `CallLegacyBackend implements CallBackend`: no Telecom; `startOutgoing`/answer start `CallForegroundService` (no type argument below API 29) with the ongoing notification; incoming → the same plain `CallNotifier.incoming(...)` as Task 1.7 (heads-up through `PRIORITY_HIGH`; the full-screen intent comes in phase 2 for every API); `AudioManager.setMode(MODE_IN_COMMUNICATION)` and `requestAudioFocus(…, AUDIOFOCUS_GAIN_TRANSIENT)` on active, restored and abandoned on `end`; `requestEndpoint` supports only `earpiece`/`speaker` (`setSpeakerphoneOn`, allowed below 26); hold never emitted.

- [ ] **Step 1: Implement**; the backend choice is a one-line `static CallBackend forSdk(int sdk, Context c)` with a JUnit `forSdkPicksLegacyBelow26` (returns the class name chosen; constructors take a `Context` the test passes as `null` because they defer every system call).
- [ ] **Step 2: Run** `(cd android && ./gradlew :app:testDebugUnitTest --tests 'ca.erplibre.home.call.*')` — Expected: PASS.
- [ ] **Step 3: Commit** `[ADD] chat: call backend without Telecom for Android 7`.

### Task 1.9: `callService` — the wiring

**Files:**
- Create: `src/services/chat/call/callService.ts`, `src/__tests__/callService.test.ts`

**Interfaces:**
- Consumes: Tasks 1.2–1.6 (`parseRtcStore`, `peerNotificationOf`, `decodeMessage`, `NotifyBatcher`, `SequenceCounter`, `acceptOffer`, `iceServersOf`, `reduce`, `CallMedia`, `CallMesh`, `CallNative`, `callId`), `ChatSettings.alwaysRingCalls` (Task 1.10 adds the field; the test injects it).
- Produces:
  - `CALL_ROUTES = { join_call: "/mail/rtc/channel/join_call", leave_call: "/mail/rtc/channel/leave_call", cancel_call_invitation: "/mail/rtc/channel/cancel_call_invitation", notify: "/mail/rtc/session/notify_call_members", update_and_broadcast: "/mail/rtc/session/update_and_broadcast", ping: "/discuss/channel/ping" } as const`; `CALL_BUS_TYPES = ["discuss.channel.rtc.session/peer_notification", "discuss.channel.rtc.session/update_and_broadcast", "discuss.channel.rtc.session/ended", "discuss.channel.rtc.session/sfu_hot_swap"] as const`; `PING_MS = 30_000`; `UPDATE_DEBOUNCE_MS = 3_000`.
  - `isSilenced(o: { muteUntilDt: string | null; now: Date; quiet: { on: boolean; from: number; to: number }; alwaysRing: boolean }): boolean` — muted conversation or inside quiet hours (crossing midnight when `from > to`), unless `alwaysRing`.
  - `interface CallServiceDeps { route(configId: string, path: string, params: object): Promise<any>; native: CallNative | null; media(): CallMedia; mesh(d: MeshDeps): CallMesh; microphone(): Promise<boolean>; channel(configId: string, channelId: number): Promise<{ channelType: "chat" | "group" | "channel"; name: string; muteUntilDt: string | null } | null>; selfMemberId(configId: string, channelId: number): Promise<number | null>; selfPartnerId(configId: string): Promise<number | null>; quiet(configId: string): Promise<{ on: boolean; from: number; to: number }>; settings(): { alwaysRingCalls: boolean }; labels(): CallLabels; now(): Date; timers: Timers }`.
  - `class CallService { constructor(d: CallServiceDeps); snapshot: CallSnapshot; onChange: (() => void) | null; onEnded: ((configId: string) => void) | null; start(configId: string, channelId: number): Promise<void>; answer(): Promise<void>; decline(): Promise<void>; hangup(): Promise<void>; setMuted(m: boolean): void; requestEndpoint(id: string): void; endpoints: CallEndpoint[]; onBus(configId: string, type: string, payload: any): void; onStoreRtc(configId: string, d: RtcStoreDelta): void; liveConfigId(): string | null; roster(configId: string, channelId: number): { sessionIds: number[]; invitingSessionId: number | null }; iceServersInUse(): RTCIceServer[] | null }`.
  - Behavior pinned here: microphone asked before `join_call` (`permissionDenied` otherwise); `join_call` params `{channel_id, check_rtc_session_ids, camera: false}`; heartbeat `ping {channel_id, rtc_session_id, check_rtc_session_ids}` every 30 s, its ADD/DELETE answer fed back through `parseRtcStore`; mute/hold/deaf → `info` at once and `update_and_broadcast {session_id, values: {is_muted, is_deaf}}` debounced 3 s; `peer_notification` from a sender not in the roster is dropped; the roster keeps per channel the session ids and the invited member ids, applying each delta's `add`/`remove`/`replaceSessions` and `invitedAdd`/`invitedRemove`/`replaceInvited`; in `waiting`, when a delta leaves the live channel's invited set empty after it was not (every callee declined, or Odoo cancelled the invitations) the service raises `invitationsWithdrawn`, which the machine turns into `no_answer` in a chat (cancel then leave; `cancel_call_invitation` then carries `{channel_id}` only, so Odoo cancels any invitation still pending) and ignores in a group or channel; an invitation (`inviting` in a delta) rings only when its session is in the channel's roster and the channel type is not `channel`, silently when `isSilenced`; `rtc.session/ended` for the own session → `ownSessionEnded`; a remote ADD whose partner is the self partner while ringing (after `inviteCleared`) → `sessionsAdded {ownElsewhere: true}`; `serverInfo` non-null or `sfu_hot_swap` → `sfuHotSwap`/`joined {sfu: true}`; native events map to `answer`/`decline`/`hangup`/`mute`/`hold`/`unhold`; the account's `BrowserMode` is never consulted for calls; on `busy_invite` the service keeps that invitation and the ringing overlay offers « {name} appelle dans {channel} » with Answer, which hangs the current call up and then answers the kept one (Decline cancels it as a normal decline); in development builds `globalThis.__erplibreCallStats = () => mesh.stats()` for Task 1.13's helper.

- [ ] **Step 1: Failing tests** (fake `route` recording calls, `fakeCallNative`, fake media and mesh, fake timers):
  - `denied microphone sends no rpc and places no native call`.
  - `outgoing in a chat: join_call, native startOutgoing then setState dialing, waiting; remote ADD → connecting → active on peerUp`.
  - `invitation from an unknown inviting session is ignored`.
  - `callee declines in a chat → no_answer: cancel then leave`: start in a chat, `onStoreRtc` with `parseRtcStore(record_insert_invited_add.json)` then `parseRtcStore(record_insert_invited_delete.json)` → routes `join_call`, `cancel_call_invitation {channel_id}`, `leave_call`, native `end(no_answer)`; the same two deltas in a group leave the call `waiting`.
  - `invitation in a public channel never rings`.
  - `muted conversation rings silently; alwaysRingCalls rings it` and `quiet hours crossing midnight` (`isSilenced` table: 23:00–07:00 at 01:00 → true, at 12:00 → false).
  - `peer_notification from an unknown sender is dropped`.
  - `ping every 30 s with check ids; DELETE in the answer removes the peer`.
  - `mute sends info at once and one update_and_broadcast after 3 s for three toggles`.
  - `serverInfo on join leaves with the sfu notice`.
  - `native hangup event ends local with leave_call`; `own session ended → kicked notice, no leave_call`.
  - `a second start while a call is live is refused`.
  - `answering a busy invitation hangs up the current call, then joins the other channel`.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/callService.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** (effects executor: each `CallEffect` from `reduce` → one call on deps; timers by name; `rpc` params built from the snapshot).
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `[ADD] chat: call service wiring bus, routes, media and Telecom`.

### Task 1.10: Chat integration — rtc bus ahead of the queue, background bus, settings

**Files:**
- Modify: `src/services/chat/chatService.ts`, `src/services/chat/chatStore.ts`, `src/services/chat/chatLifecycle.ts`, `src/services/chat/chatSettings.ts`, `src/js/app.ts`
- Test: `src/__tests__/chatServiceCalls.test.ts` (new), `src/__tests__/chatLifecycle.test.ts`, `src/__tests__/chatSettings.test.ts`

**Interfaces:**
- Consumes: `CallService` (Task 1.9), `CALL_BUS_TYPES`, `parseRtcStore`.
- Produces:
  - The per-channel rtc state of §5.12 (`rtcSessionIds`, `invitedMemberIds`, `rtcInvitingSessionId`) lives in `CallService`'s in-memory roster, not in SQLite: it is volatile, and a cold start reads it again from `/mail/data`. `chatStore.parseStore` is unchanged; `parseRtcStore` reads the same Store answer beside it.
  - `ChatService.attachCalls(calls: CallService): void`; `ChatService.calls: CallService | null`.
  - In `applyBus`, BEFORE `serial`: each notification with `id > callFloor(configId)` whose type is in `CALL_BUS_TYPES` goes to `calls.onBus`; a `mail.record/insert` whose `parseRtcStore` delta is not empty goes to `calls.onStoreRtc` (the rest of it still goes through `applyStore` in the queue). `callFloor` is an in-memory `Map<string, number>` set to `counterBusId` at the end of `load()` and raised with `raiseBusId`.
  - `load()`: after `/mail/data`, `calls?.onStoreRtc(configId, parseRtcStore(result))` (cold start shows a pending invitation).
  - `ChatService.stopRealtime(opts?: { keep?: ReadonlySet<string> })`: every bus stops except those in `keep`.
  - `ChatLifecycle.callKeep(): Set<string>` — the live call's account (`chat.calls?.liveConfigId()`), plus, with D1 = keep (Task 0.6 Step 11), every account whose `chatCallKinds({peerConnection: typeof RTCPeerConnection === "function", serverMajor: chat.serverMajor(id)}, callBuild).voice` is true (`callBuild` is a second `ChatLifecycle` constructor parameter defaulting to `CALL_BUILD`, which the tests inject). `follow(false)` → `stopRealtime({ keep: callKeep() })`; `calls.onEnded = (configId) => { if (!active && !callKeep().has(configId)) chat.stopSourceRealtime(configId) }`. While `CALL_BUILD.voice` is false (until Task 1.15) `callKeep()` is empty without a live call, so the background behaviour of today is unchanged.
  - Battery (D1 = keep): one bus websocket per Odoo 18 account stays open in the background while Android keeps the process; Android's freezer or Doze may still cut it, which the README states (Task 1.15).
  - `ChatSettings.alwaysRingCalls: boolean` (default `false`; a stored non-boolean reads false).
  - `app.ts`: builds `CallService` with `callNative`, `OdooRpcClient.callWithAuth` + `jsonRoute` for `route`, the repository for channel/member/quiet, the i18n labels; `syncService.chat.attachCalls(callService)`.

- [ ] **Step 1: Failing tests:** `rtc bus types reach the call service while the queue is busy` (a `serial` task held on a promise; `peer_notification` delivered before it resolves); `replayed invitation below the floor never rings` (a `mail.record/insert` with `rtcInvitingSession` at bus id ≤ `counterBusId` → `onStoreRtc` not called); `load hands /mail/data rtc state to the call service` (the `/mail/data` answer is `mail_data_ringing.json`: `onStoreRtc` receives the inviting session and the invited member, and with a real `CallService` and fakes the phase becomes `ringing`); in `chatLifecycle.test.ts`: `background keeps the call account's bus` (two accounts, neither call-capable for `callKeep` — build voice injected false —, a fake `liveConfigId()` naming one → the other's bus stopped, the call one running); with D1 = keep, `background keeps the bus of call-capable accounts` (accounts on 18 and 17, voice on, no call → the 18 bus runs, the 17 bus stopped), `voice off in the build stops every bus in background as today`, and `a call ending in the background keeps a call-capable account's bus`; `a call ending in the background stops the bus of an account that is not call-capable`; `alwaysRingCalls defaults to false`.
- **If D1 = push:** `callKeep()` holds only the live call's account and the three D1 = keep tests are left out; `call_in_voice_background` is removed from `CALL_SCENARIOS` (Task 1.12), from Task 1.13's files and from Task 1.15 Step 4, and added to phase 2's « Done when » (outline below); the README states that phase 1 rings only while the app is in the foreground.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/chatServiceCalls.test.ts src/__tests__/chatLifecycle.test.ts src/__tests__/chatSettings.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `npm test` — Expected: all pass.
- [ ] **Step 5: Commit** `[ADD] chat: rtc bus routed ahead of the queue, call bus kept in background` (the body names the D1 choice).

### Task 1.11: Call screens, call bar, ringing overlay, Join pill, « Appeler »

**Files:**
- Create: `src/components/chat/chat_call_component.ts/.scss`, `chat_call_bar_component.ts/.scss`, `chat_call_ringing_component.ts/.scss`, `chat_call_settings_component.ts/.scss`, tests `src/__tests__/chatCallComponent.test.ts`, `chatCallBar.test.ts`, `chatCallRinging.test.ts`, `chatCallSettings.test.ts`
- Modify: `src/components/chat/chatHeaderActions.ts` (`join_call`), `chat_thread_component.ts`, `chat_info_component.ts`, `chat_list_component.ts`, `src/components/root/root_component.ts`, `src/js/routes.ts`, `src/i18n/en.ts`, `src/i18n/fr.ts`, `src/data/featureCatalog.ts`
- Test: `src/__tests__/chatThreadHeader.test.ts`, `chatListComponent.test.ts`, `chatInfoComponent.test.ts`

**Interfaces:**
- Consumes: `CallService` (snapshot, `onChange`, `start`, `answer`, `decline`, `hangup`, `setMuted`, `requestEndpoint`, `endpoints`, `roster`, `iceServersInUse`), `chatCallKinds`, `ChatSettings.alwaysRingCalls`.
- Produces:
  - Route `{ pathname: "/chat/call", component: ChatCallComponent }` before `/chat/:source/:channelId`.
  - `HeaderActionId` gains `"join_call"` (`icon: "📞"`, `label: "chat.header_join_call"`, `call: true`, `always: true`); with `HeaderContext.liveCall` true (roster has sessions and the user is not in this call) it replaces `voice_call` and `video_call`.
  - `ChatCallComponent`: participants (avatar initials, name, talking ring, muted/deaf icons), controls mute, route (opens `ChatCallSettingsComponent`), hang up; duration; per-peer quality from `getStats` (`inPackets` delta per 2 s: good ≥ 80, poor otherwise); « connecting… » until `active`; « reconnecting » in `reconnecting`.
  - `ChatCallBarComponent` in the root template after `<main>`: shown when phase ∉ {idle, ringing} and the route is not `/chat/call`; name, duration, mute, hang up; tap → `/chat/call`.
  - `ChatCallRingingComponent` in the root: shown in `ringing` while the app is in the foreground (the notification shows as well — §10 choice); Answer / Decline.
  - `ChatCallSettingsComponent` (header `call_settings`): routes from `calls.endpoints` (only during a call), « Toujours sonner pour les appels » toggle (`alwaysRingCalls`), ICE servers in use (`iceServersInUse()`, or « Google STUN (défaut d'Odoo) » / "Google STUN (Odoo's default)" when null after a join without rows).
  - List: a 📞 badge on a conversation whose `roster().sessionIds` is not empty.
  - Info: `onCall.bind="onProfileCall"` (opens or creates the direct chat through the existing `onProfileWrite` path, then `calls.start`); « Appeler » hidden for oneself and for a partner without internal user (existing rules).
  - i18n keys (fr / en): `chat.header_join_call` « Rejoindre » / "Join"; `chat.call_calling` « Appel… » / "Calling…"; `chat.call_connecting` « Connexion… » / "Connecting…"; `chat.call_reconnecting` « Reconnexion… » / "Reconnecting…"; `chat.call_incoming` « {name} vous appelle » / "{name} is calling"; `chat.call_busy_invite` « {name} appelle dans {channel} » / "{name} is calling in {channel}"; `chat.call_answer` « Répondre » / "Answer"; `chat.call_decline` « Refuser » / "Decline"; `chat.call_hangup` « Raccrocher » / "Hang up"; `chat.call_mute` « Couper le micro » / "Mute"; `chat.call_unmute` « Activer le micro » / "Unmute"; `chat.call_route` « Sortie audio » / "Audio output"; `chat.call_missed` « Appel manqué de {name} » / "Missed call from {name}"; `chat.call_kicked` « Poursuivi sur un autre appareil » / "Continued on another device"; `chat.call_sfu_unsupported` « Ce serveur fait passer cet appel par un SFU, que l'application ne prend pas encore en charge » / "This server routes this call through an SFU, which the app does not support yet"; `chat.call_mic_denied` « Le micro est refusé : l'appel n'est pas lancé » / "Microphone refused: the call was not started"; `chat.call_always_ring` « Toujours sonner pour les appels » / "Always ring for calls"; `chat.call_ice` « Serveurs ICE » / "ICE servers".
  - Catalog: `chat.calls.ui` leaf (screen, bar, overlay, settings), `demo: { kind: "route", url: "/chat" }`.

- [ ] **Step 1: Failing mounted tests:** header `join pill replaces the call buttons while a call runs without the user`; list `badge on a conversation with sessions`; bar `hidden on /chat/call and while ringing, shown otherwise; tap navigates`; ringing `Answer calls answer, Decline calls decline`; call screen `mute toggles setMuted and the label`, `reconnecting shows the banner`; settings `always-ring toggle persists alwaysRingCalls`; info `Appeler starts a voice call after the direct chat opens`.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/chatCall*.test.ts src/__tests__/chatThreadHeader.test.ts src/__tests__/chatListComponent.test.ts src/__tests__/chatInfoComponent.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement**; touch targets ≥ 44×44 px as the chat's other buttons (`chatTouchTargets.test.ts` covers the new classes).
- [ ] **Step 4: Run** `npm test` and `npx vite build` — Expected: PASS, build OK.
- [ ] **Step 5: Commit** `[ADD] chat: call screen, call bar, ringing overlay and Join pill`.

### Task 1.12: Bench for phase 1 — emulator target, SFU stub, call scenarios (ERPLibre)

**Files:**
- Create: `script/todo/mobile_bench_sfu_stub.py`
- Modify: `script/todo/mobile_bench.py` (`CALL_SCENARIOS`, `SCENARIOS`), `script/todo/mobile_bench_phone.py` (`start_emulator` argv), `script/todo/mobile_bench_control.py` (call scenarios need the web peer; SFU stub start/stop around `call_sfu_refused`), `script/todo/mobile_bench_tui.py` (Tests panel status lines), `script/todo/todo_i18n.py`, `script/todo/README.base.md` (+ `mmg`)
- Test: `test/test_todo_mobile_bench_calls.py`, `test/test_todo_mobile_bench.py`, `test/test_mobile_bench_tui.py`

**Interfaces:**
- Consumes: Task 0.4 (`callpeer_url`, `SERVICES`), existing `_SCENARIOS_NTFY` pattern.
- Produces:
  - `CALL_SCENARIOS = ("call_out_voice", "call_in_voice_foreground", "call_in_voice_background", "call_decline", "call_missed", "call_cancelled", "call_in_muted", "call_kicked", "call_screen_off", "call_hold", "call_reconnect", "call_group_mesh3", "call_channel_join", "call_sfu_refused")`, appended to `SCENARIOS`; the control refuses them (reason « web peer not running ») unless `callpeer` is alive; `call_hold` and `call_group_mesh3` also need a running `ERPLibre_API_35` emulator.
  - `start_emulator(...)` argv: `[emulator, "-avd", avd, "-no-boot-anim", "-camera-front", "emulated"]`, never `-allow-host-audio`.
  - `mobile_bench_sfu_stub`: `answer(path: str, auth: str | None) -> tuple[int, dict]` (`GET /v1/channel` with an `Authorization: jwt …` header → `200, {"uuid": <uuid4>, "url": "http://127.0.0.1:<port>"}`; else 404/401); `serve(port: int = 0, port_file: Path | None = None)` on `127.0.0.1`; `enable(url: str, run)` / `disable(run)` set and clear `mail.sfu_server_url` and `mail.sfu_server_key` on `mobile_bench` through `srv.psql` variables, with the cache signal.

- [ ] **Step 1: Failing tests:** `emulator argv has the emulated front camera and never host audio`; `call scenarios are refused without the web peer`; `sfu stub answers only GET /v1/channel with a jwt header`; `enable passes url and key as psql variables`; TUI `Tests panel shows peer and STUN status`.
- [ ] **Step 2: Run** `.venv.erplibre/bin/python -m unittest test.test_todo_mobile_bench_calls test.test_todo_mobile_bench test.test_mobile_bench_tui -v` — Expected: FAIL.
- [ ] **Step 3: Implement**; document the emulator target in `script/todo/README.base.md`: the AVD `ERPLibre_API_35` (`system-images;android-35;google_apis;x86_64`) is created with the Emulators menu of `dev/mobile_emulators` when that branch is merged, otherwise `avdmanager create avd -n ERPLibre_API_35 -k "system-images;android-35;google_apis;x86_64"`; `mmg --yes`.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** `[ADD] todo mobile: bench call scenarios, emulator camera, SFU stub`.
- [ ] **Step 6 (with the user): create the AVD** if absent (≈ 1.5 GB download): the command above, then start it from the bench TUI, install the app worktree on it with `BUILD_INSTALL` plus `ALL_ABIS=1` and `CAP_TARGET=emulator-<port>` (first line `Application : <app worktree> (dev/mobile_calls)`), and run `bench_setup` on it with the TUI started with `MOBILE_APP_DIR=<app worktree>` exported, so any rebuild it triggers stays on the worktree — Expected: the app logged in as `bench_emu`, its chat header shows no call button yet (`CALL_BUILD.voice` is still false).

### Task 1.13: uiautomator helpers and the one-to-one scenarios

**Files (app worktree):**
- Merge first: `git merge dev/mobile_uiautomator` (brings `test-uiautomator/`; `[ADD]` scenarios stay on this branch's history).
- Create: `test-uiautomator/uia/callpeer.py`, `uia/dumpsys_call.py`, `uia/webview_stats.py`, `scenarios/call_common.py`, `scenarios/call_out_voice.py`, `call_in_voice_foreground.py`, `call_in_voice_background.py`, `call_decline.py`, `call_missed.py`, `call_cancelled.py`, `call_in_muted.py`, `call_kicked.py`, tests `test-uiautomator/tests/test_callpeer.py`, `test_dumpsys_call.py`, fixtures `tests/fixtures/dumpsys_telecom.txt`, `dumpsys_services.txt`, `dumpsys_audio.txt`, `dumpsys_notification.txt` (from the emulator, redacted, no serial; the notification one taken while an invitation rings)
- Modify: `test-uiautomator/scenarios/__init__.py`, `uia/config.py` (`CallConfig`)

**Interfaces:**
- Consumes: bench env keys `UIA_CALLPEER_URL`, `UIA_CALLPEER_TOKEN`, `UIA_EMU_LOGIN`, `UIA_EMU_PASSWORD` (Task 0.3), the peer API (Task 0.4), `globalThis.__erplibreCallStats` (Task 1.9), `uia/odoo.py` `OdooClient`.
- Produces:
  - `CallPeer(url: str, token: str, name: str)` with `login(user)`, `open(channel_id)`, `call(channel_id, kind="voice")`, `accept()`, `decline()`, `hangup()`, `mute()`, `state() -> dict`, `stats() -> list[dict]`; `CallPeerError` carries the HTTP status, never the token.
  - `dumpsys_call.telecom_calls(text) -> list[dict]` (`state`, `self_managed`), `fgs_types(text, package) -> set[str]`, `audio_mode(text) -> str`, `call_notifications(text, package) -> list[dict]` (`category`, `channel`, `style`).
  - `webview_stats.inbound(device) -> dict[int, dict]` (adb forward to `localabstract:webview_devtools_remote_<pid>`, CDP `Runtime.evaluate` of `__erplibreCallStats()`; debug builds only).
  - `call_common`: `direct_chat_id(cfg)`, `channel_id(cfg, name)`, `assert_audio_both_ways(ctx, peer, seconds=20)` (peer inbound delta ≥ 0.8 × 50 × seconds and energy growing; app inbound the same), `wait_session_gone(peer, session_id, timeout=10)`.
  - Each scenario module: `NAME`, `CHECKS`, `run(ctx)` as the existing ones. `call_out_voice` checks: `audio_both_ways`, `telecom_self_managed` (`dumpsys telecom` shows one self-managed call ACTIVE), `fgs_phone_call_microphone`, `audio_mode_in_communication`, `hangup_seen_by_peer`, `task_removed` (in a second call: `am stack remove` of the app task → the peer sees the session gone within 10 s). `call_in_voice_foreground` and `call_in_voice_background` check `incoming_notification_posted` while the peer's call rings: `dumpsys notification --noredact` parsed by `call_notifications(text, package)` holds exactly one entry with `category == "call"` and `channel == "chat_call_incoming"`, and `logcat -d` holds no `IllegalArgumentException` from `NotificationManager` for the package; then Answer is pressed on that notification.

- [ ] **Step 1: Failing offline tests:** `test_callpeer.py` (fake HTTP server: bearer sent, 401 → `CallPeerError(401)`, JSON round-trip) and `test_dumpsys_call.py` (each parser on its fixture).
- [ ] **Step 2: Run** `python3 -m unittest discover -s test-uiautomator/tests` — Expected: FAIL.
- [ ] **Step 3: Implement** helpers and the eight scenario modules following §6 layer 3 (paths of the scenario table); `call_in_muted` mutes the conversation through `OdooClient` as `bench_phone`, then sets quiet hours in Options, then toggles « Toujours sonner pour les appels » and expects a ring.
- [ ] **Step 4: Run** the offline tests — Expected: PASS.
- [ ] **Step 5: Commit** `[ADD] uiautomator: call helpers and one-to-one call scenarios`.

### Task 1.14: Group, channel and robustness scenarios

**Files:**
- Create: `test-uiautomator/scenarios/call_screen_off.py`, `call_hold.py`, `call_reconnect.py`, `call_group_mesh3.py`, `call_channel_join.py`, `call_sfu_refused.py`
- Modify: `test-uiautomator/scenarios/__init__.py`

**Interfaces:**
- Consumes: Task 1.13 helpers; for `call_hold` the emulator console `adb -s emulator-55xx emu gsm call 5550100` / `gsm cancel 5550100`; for `call_group_mesh3` a second `Device` on the emulator serial; for `call_sfu_refused` the SFU stub (Task 1.12) enabled by the bench before the run, and two peers plus the phone (three sessions).
- Produces: the six modules; `call_screen_off` keeps the screen off 2 minutes and checks peer stats growing and the server session younger than 75 s (`OdooClient` read of the channel's `rtcSessions` as `bench_peer`); `call_reconnect` runs `svc wifi disable`, waits 5 s, `svc wifi enable`, then expects `active` within 60 s and audio both ways.

- [ ] **Step 1: Implement**; each module's offline import test in `test_helpers.py` (`NAME` in `SCENARIOS`, `CHECKS` non-empty).
- [ ] **Step 2: Run** `python3 -m unittest discover -s test-uiautomator/tests` — Expected: PASS.
- [ ] **Step 3: Commit** `[ADD] uiautomator: group, channel, hold, reconnect and SFU call scenarios`.

### Task 1.15: Voice on, documentation, acceptance (with the user)

**Files:**
- Modify: `src/services/chat/call/callKinds.ts` (`CALL_BUILD.voice = true`), `src/data/featureCatalog.ts` (drop « hidden » wording of the call nodes), `CHANGELOG.base.md`, `README.base.md` (+ `mmg --yes` both), tests whose expectations depend on `CALL_BUILD`

- [ ] **Step 1: Flip the switch**, update tests, `npm test` and `(cd android && ./gradlew :app:testDebugUnitTest)` — Expected: PASS.
- [ ] **Step 2: Document** in `README.base.md` (user section « Appels » / "Calls": starting, answering, Join, routes, « Toujours sonner », SFU limit, Android 7 limits, and the D1 outcome — with D1 = keep, the battery note of Task 1.10: the realtime connection of Odoo 18 accounts stays open in the background so a call rings while the app process lives, and Android may still cut it; with D1 = push, calls ring only while the app is in the foreground until phase 2) and `CHANGELOG.base.md`; regenerate with mmg.
- [ ] **Step 3: Commit** `[ADD] chat: voice calls switched on in direct chats, groups, channels`.
- [ ] **Step 4 (with the user): Phase 1 acceptance on the bench.** Bench started, web peer and STUN up, the phone installed with `BUILD_INSTALL` (`CAP_TARGET` = the serial the user gives; first line `Application : <app worktree> (dev/mobile_calls)`) and the emulator `ERPLibre_API_35` the same way with `ALL_ABIS=1`, running for the two scenarios that need it; the chat header shows the voice call button on both (voice on). Run from the TUI (or `python3 run.py <name> --serial <serial>`): `call_out_voice`, `call_in_voice_foreground`, `call_in_voice_background`, `call_decline`, `call_missed`, `call_cancelled`, `call_in_muted`, `call_kicked`, `call_screen_off`, `call_hold`, `call_reconnect`, `call_group_mesh3`, `call_channel_join`, `call_sfu_refused` — Expected: each PASS; failures fixed (systematic-debugging) and re-run. Layer 1 (`npm test`, JUnit, ERPLibre unit tests) green.
- [ ] **Step 5 (with the user): Manual checklist**, recorded in the scenario output and in `tasks/mobile_calls.md`: Bluetooth headset (route listed by name, audio both ways, its mute button, its answer button), a car or watch if available, earpiece with proximity screen-off, ring with the app in background after 30 minutes idle (app process alive).
- [ ] **Step 6: Report** the acceptance table to the user; phase 1 merges on its own when they agree.

---

# Phases 2 and 3 — outline (each gets its own plan)

**Phase 2 — ringing a closed app.** Addons `erplibre_mobile_chat` 18.0.1.7.0
on branch `18.0_mobile_chat` in its own worktree: hooks on
`_rtc_invite_members` (push `call` per invitee device) and
`_rtc_cancel_invitations` (read invitees before `super()`, push `call_end` with
`reason`), `app_push.send(ttl, urgency)` (TTL 30, `Urgency: high`),
`CallStyle.forIncomingCall` with its full-screen intent (phase 1's plain
incoming notification is replaced),
`cr.postcommit`, level key in `erplibre_chat_level`, module tests of §5.6.
App: `PushPayload.Kind` `CALL`/`CALL_END` (control v1), `PushEngine` routing,
`CURRENT_LEVEL` 1.7, `CallRegistry` dedup of bus and push by invitation key
with a 2-minute tombstone and the 45 s staleness rule, `IncomingCallActivity`
(`showWhenLocked`, `turnScreenOn`, no WebView), full-screen intent and its
permission flow (`USE_FULL_SCREEN_INTENT`), native mini-machine with
`OdooActions.cancelCallInvitation` for decline/missed, answer handover
(`call_answer` pending action drained by JS, 20 s attach limit), missed-call
notification with « Call back » / « Open conversation », silencing from the
push's `muted`, lock-screen call-only routing, call settings showing the
effective push level and why closed-app ringing is off, « Garder le temps
réel pour les appels ». Done when `call_in_voice_locked`, `call_in_closed`,
`call_answered_elsewhere` (and `call_in_voice_background` when D1 = push)
pass and the manual Doze ring is recorded.

**Phase 3 — video and PiP.** Camera send/receive on transceiver 1 with
`replaceTrack`, flip, tiles with the active speaker large, 640×360 at 15 fps
in groups over two, warning over four, `CAMERA` in the app's own manifest and
`FOREGROUND_SERVICE_CAMERA` with the `camera` service type, speaker default for
video, `setVideo`/`setPip` on the plugin, `supportsPictureInPicture` with
`RemoteAction`s and auto-enter on 31+, `onUserLeaveHint` on 26–30, camera off
in the background without PiP, PhoneAccount video capabilities, `CALL_BUILD.video`
on. Done when `call_video_pip` and video variants of `call_out_voice` and
`call_group_mesh3` pass. Phase 0's M6 result decides whether PiP needs extra
work.
