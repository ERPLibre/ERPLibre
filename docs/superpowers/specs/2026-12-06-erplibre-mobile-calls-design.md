# ERPLibre mobile app — voice and video calls in the chat — design

Status: design reviewed against Odoo 18 and the app by a builder, and the
user's answers to the builder's questions are recorded as decisions 12–15
(§2); not implemented. ERPLibre branch `dev/mobile_calls` carries this
document and the bench additions. The bench lives on `dev/mobile_bench`,
which is not on `master` yet, so the bench work starts once
`dev/mobile_calls` is rebased onto it (or onto a `master` that has it). The
app work goes on an app-repo branch `dev/mobile_calls` created from
`dev/mobile_chat`. The server piece goes on branch `18.0_mobile_chat` of
`ERPLibre_erplibre_addons`, in its own worktree.

## 1. Intent

The app's chat already speaks Odoo 18 Discuss: messages, reactions,
attachments, read state, and pushes to a closed app. Calls are the missing
half. A web user in Odoo can start a call in a conversation, and the app
user cannot join it, cannot answer it, and is not even told about it.

The goal is a phone-grade call: it rings like a phone call, answers from
the lock screen, follows the Bluetooth headset, survives the screen turning
off, and shows video in a floating window. It must also stay a plain Odoo
Discuss call on the wire, so that a person in a browser sees the app user
as just another participant. The design therefore speaks Odoo 18's own
call protocol unchanged and puts all the phone integration on the device
side. The server is complemented in exactly one place, where standard Odoo
has a real gap: it never tells a closed app that someone is calling.

## 2. Decided by the user (as decided)

1. Voice and video calls in the mobile app's chat (Odoo 18 Discuss), for
   direct chats, groups and channels.
2. Interoperable with Odoo web users.
3. Standard Odoo 18 only, with no server module required. The module
   `erplibre_mobile_chat` may be complemented only if a real gap appears,
   and the design must say so.
4. Screen sharing is excluded at first.
5. Integrated with the phone through Android `ConnectionService`
   (self-managed telecom): incoming call screen and ringing, Bluetooth
   headset, audio focus and routing, and an ongoing-call notification with
   hang up and mute.
6. A foreground service of type `phoneCall` / `microphone` / `camera`, as
   Android 14/15 require.
7. The call continues when the user switches app screens (a call bar), and
   in the background with the screen off.
8. Video goes into picture-in-picture.
9. Incoming calls must reach a phone whose app is closed.
10. The entry points already exist, hidden: the chat header's call buttons
    behind `CHAT_CALLS_ENABLED` (app commit `44430be0`), and the profile
    card's hidden « Appeler » (app commit `3fe3e2b3`).
11. The local mobile test bench (ERPLibre `dev/mobile_bench`: local Odoo 18,
    ntfy, TLS, uiautomator scenarios, emulators) must be able to exercise
    calls, for example between the phone and an emulator or a headless peer.
12. **Phase order** is the one of §7: 0 spike and bench peer; 1 voice in
    direct chats, groups and channels, with Telecom and the foreground
    service, app running; 2 ringing a closed app through
    `erplibre_mobile_chat` 18.0.1.7.0; 3 video and PiP; 4 SFU and screen
    share, not committed.
13. **Silencing.** An incoming call in a muted conversation, or inside the
    account's quiet hours, does not ring: it posts a silent « X vous
    appelle » notification. The call settings have « Toujours sonner pour
    les appels », off by default, which makes such calls ring anyway. The
    browser mode (`BrowserMode`) does not apply to calls.
14. **Battery.** `BatteryClimber` stays as it is by default. The call
    settings show the effective push level and, when closed-app ringing is
    off, why. A user option « Garder le temps réel pour les appels », off by
    default, keeps the effective level at 2 or better while calls are
    enabled (§5.6).
15. **Engine B.** If the phase 0 spike fails, the native engine is a pinned
    community libwebrtc AAR under a permissive licence (Apache-2.0 or BSD),
    shipped for arm64-v8a and x86_64 only. The exact build is chosen only
    after the spike.

**The real gap (decision 3).** Standard Odoo 18 sends no Web Push for a call
invitation (§4). Without a push, a closed app cannot ring. The design
complements `erplibre_mobile_chat` for that alone, at version
`18.0.1.7.0`. Everything else works against a stock Odoo 18. Without the new
module version, the app still makes and answers calls while it is open.

## 3. Goals, non-goals, anti-goals

Goals
- An app user and an Odoo web user can call each other in a direct chat,
  each side starting or answering, voice or video, with no setting on the
  server.
- Group calls in `group` and `channel` conversations, mesh, up to about six
  participants with voice and four with video.
- An incoming call rings the phone when the app is in the foreground, in
  the background, or closed while the push stream is open (effective level
  1, or 2 on wifi or plugged in). It shows the system's full-screen
  incoming-call screen when the phone is locked.
- The call survives app navigation, Home, screen-off and lock, and survives
  a GSM call that puts it on hold.
- Every call path has a bench scenario that runs with no human at the PC,
  except the manual Bluetooth checklist.

Non-goals (for now)
- Screen sharing, sending or receiving. A remote screen share is ignored
  and shown as a badge.
- The SFU (`mail.sfu_server_url`, mediasoup). When a call goes through one,
  the app refuses it with a clear message (§5.3).
- Call history beyond what Odoo stores (the "started a live conference"
  notification message in the thread).
- Odoo versions other than 18.0. On another version the call buttons stay
  hidden.
- Calls as a guest (no account), and calls from the Stream Deck or SMS
  gateway parts of the app.
- Android 7.x (API 24–25) telecom integration. There, calls work in the app
  with a plain notification and no `ConnectionService` (§5.5).

Anti-goals (the design must never do these)
- Change the wire protocol, or require a server module for a call between
  two open clients. A web user must never need anything installed.
- Allow two sessions of the same member in one call. Odoo's one-session rule
  stays; answering on the phone ends the browser's session, as in Odoo.
- Write calls into the system call log, or expose a phone number or Odoo
  data to the system dialer. Self-managed calls stay out of the dialer.
- Request `BLUETOOTH_CONNECT`, location, or contacts unless the spike (§7)
  proves one is needed.
- Ring a device after the caller hung up because a push arrived late.
- Open the host computer's microphone or camera for an emulator without the
  user asking (bench).

## 4. Constraints (facts that shape the design)

**Odoo 18.** All the call code is in `mail` (there is no `discuss` addon):
the model `discuss.channel.rtc.session`, the routes in
`mail/controllers/discuss/rtc.py`, the client in
`mail/static/src/discuss/call/common/` (`peer_to_peer.js`,
`rtc_service.js`).
- **Routes**, all JSON POST, so `OdooRpcClient.jsonRoute` calls them:
  `join_call {channel_id, check_rtc_session_ids, camera}`, `leave_call
  {channel_id}`, `cancel_call_invitation {channel_id, member_ids}`,
  `notify_call_members {peer_notifications}`, `update_and_broadcast
  {session_id, values}`, `/discuss/channel/ping {channel_id, rtc_session_id,
  check_rtc_session_ids}`.
- **Sessions.** One per channel member (`UNIQUE(channel_member_id)`):
  joining unlinks the member's other session, which sends it
  `rtc.session/ended`. `leave_call` unlinks the member's session whatever
  device holds it. A session idle for more than 75 s is deleted; the web
  client pings every 30 s. When the last session leaves, every invitation
  is cancelled.
- **Ringing.** Joining an empty call invites the other members, except in a
  `channel`: **a public channel never rings** (`add_members` with
  `invite_to_rtc_call` still does). The invitee gets `rtcInvitingSession` on
  its partner bus channel, which the app's `ChatSocket` already receives.
  A web client auto-declines after 30 s and rings even in a muted
  conversation. It does not leave a 1:1 call when the other side leaves.
- **No call push.** `_rtc_invite_members` uses the bus only, and the
  « started a live conference » message is a `notification`, which
  `_notify_get_recipients` drops before Web Push.
- **P2P protocol.** Signaling is a JSON string `{event, channelId, payload}`
  relayed by `notify_call_members` (batched every 100 ms) and delivered as
  `discuss.channel.rtc.session/peer_notification`. Events: `offer` `{sdp,
  sequence}`, `answer` `{sdp}`, `ice-candidate` `{candidate}`, `disconnect`.
  Each peer connection has a negotiated data channel `"notifications"`, id
  1, carrying `info` and `broadcast`. Only the answering side adds the
  transceivers, in the order **0 audio, 1 camera, 2 screen**, when the
  received offer has none. The side whose remote id is greater rolls back on
  glare. An offer is accepted when `sequence >= session.sequence`. **A web
  peer surfaces remote tracks only after `broadcast {sequence}`**, and
  re-creates a connection whose ICE is not connected after about 3–4.5 s.
  Leaving sends no P2P message: the others see `rtcSessions DELETE`.
- **ICE.** `join_call` returns `iceServers` (Twilio, `mail.ice.server` rows
  such as those of `erplibre_turn`, or `False` for Google STUN). An
  unreachable STUN server makes `peer_to_peer.js` recover in a loop, so an
  offline LAN needs a reachable one.
- **SFU.** Used only when `mail.sfu_server_url` is set and the server
  answers, with 3 or more sessions; `join_call` then returns `serverInfo`,
  and `sfu_hot_swap` can arrive later. An unreachable SFU URL leaves the
  call in P2P.

**The app.**
- The native `ChatSocket` bus is stopped in the background
  (`chatLifecycle.ts`); `ChatService.applyOne` handles no rtc type.
- Native code holds each account's session (`NativeSession`). `OdooDirect`
  is read-only; the write routes are in `OdooActions`, which checks
  `alive()` first. Native actions reach JS through a store JS drains at
  start (`chatPushActions.ts`).
- Pushes arrive over ntfy and are parsed by `PushPayload`, which ignores an
  unknown control type, so a new type is backward compatible.
- **Push levels** run from 1 to 5 (`PushLevelPolicy`): 1 keeps the ntfy
  stream open; 2 keeps it open on wifi or plugged in and polls every 15 min
  otherwise; 3 polls every 15 min, 4 every 60, and 5 is off. A build without
  `realtime` maps 1–2 to 3. `BatteryClimber` raises the effective level from
  the power state (reasons `saver`, `below_one`, `below_two`), so a chosen
  1 or 2 can silently become a polling level. Only an open stream can ring
  within 30 s.
- Quiet hours are per account (`QuietHours`): a message push inside them is
  posted silently.
- The WebView is Capacitor 8, https scheme (a secure context), `KeepRunning`
  true, media playback without a gesture; camera and microphone are granted
  after the runtime permission, and `getUserMedia` already works. The
  WebView floor is Chrome ~107.

**Android.** minSdk 24, target and compile 36, androidx core 1.15
(`NotificationCompat.CallStyle`).
- Self-managed `ConnectionService` exists from API 26. API 34 replaces the
  audio route API with `CallEndpoint`. A self-managed app plays its own
  ringtone.
- From Android 14 each foreground service type needs its
  `FOREGROUND_SERVICE_*` permission. Only `phoneCall` also needs
  `MANAGE_OWN_CALLS`; a `microphone` service alone does not. `microphone`
  and `camera` cannot start from the background.
- `USE_FULL_SCREEN_INTENT` is restricted from Android 14
  (`canUseFullScreenIntent()`). PiP exists from API 26, auto-enter from 31.
- The manifest lacks `MANAGE_OWN_CALLS`, the three
  `FOREGROUND_SERVICE_*` types and `USE_FULL_SCREEN_INTENT`; `CAMERA` comes
  only from a plugin merge. `MainActivity` (singleTask, the only WebView)
  has no `supportsPictureInPicture`. The `phone/` package is a PSTN
  dialer-role probe; it does not see self-managed calls and stays separate.

## 5. Decisions

### 5.1 Where WebRTC runs

| Option | For | Against |
|---|---|---|
| **A. WebView `RTCPeerConnection`** | No native media dependency; `getUserMedia` already works; the protocol code sits next to the chat code in TS; the same code is exercised in headless Chromium against a real Odoo; the SFU door (Odoo's JS client) stays open | The call lives in `MainActivity`'s WebView, so removing the task ends it; Chromium's audio handling must cooperate with Telecom; background throttling of a hidden page (both to verify) |
| B. Native libwebrtc (`org.webrtc` AAR) | Survives activity death; direct control of the audio device; the classic VoIP stack | +10–25 MB per ABI; no official maintained Maven build; a second protocol implementation in Java; signaling must move native too; video must be drawn natively over the WebView UI |
| C. Hybrid (native audio, WebView video) | Robust audio | Two engines, two SDP negotiations per peer; rejected |

**Chosen: A, behind a gate.**
- Phase 0 (§7) is a spike on a real phone. It must show:
  - that a WebView call keeps sending and receiving audio for 10 minutes in
    the background with the screen off, behind the foreground service and a
    Telecom connection, while its 30 s timers still fire;
  - that Telecom's route changes (earpiece, speaker, Bluetooth) apply to the
    WebView's capture and playout.
- If either fails with no workaround, the media engine moves to B, built on
  a pinned community libwebrtc AAR under a permissive licence (Apache-2.0
  or BSD), for arm64-v8a and x86_64 only (decision 15). The build is picked
  after the spike. The pure modules (`callProtocol`, `callMachine`) and
  their fixtures carry over as the Java port's specification and test
  vectors.
- Accepted limitation of A: swiping the app out of Recents destroys the
  WebView. `CallForegroundService.onTaskRemoved` then calls `leave_call`
  natively (`OdooActions`) and disconnects the Telecom call with cause
  LOCAL, so no ghost session waits 75 s.
- During a call, `MainActivity` does not pause the WebView on `onPause`
  (Capacitor already keeps timers running). The spike checks whether
  `WebView.onPause()` stalls media; if it does, the call skips it.

### 5.2 Signaling: speak Odoo 18's P2P protocol

| Option | For | Against |
|---|---|---|
| **Reimplement the Odoo 18 P2P protocol in TS** | Exact interop; small (one envelope, four bus events, two data-channel events); fully testable with fixtures captured from the real web client | Must track Odoo's protocol if it changes (pinned to 18.0) |
| Embed Odoo's web client (`discuss.rtc`) in the app | Zero protocol code | Pulls in the whole web client and its session/Origin model, which the native `ChatSocket` exists to avoid; no control of UI, Telecom or PiP |
| Custom signaling through a module | Freedom | Breaks interop and decision 3; rejected |

**Chosen: reimplementation**, as a pure module `callProtocol.ts`. Its rules
mirror `peer_to_peer.js` and `rtc_service.js`:
- **Envelope.** `notify_call_members` sends batches every 100 ms. Each
  entry is `[selfSessionId, [targetIds], JSON.stringify({event,
  channelId, payload})]`. Incoming messages whose `channelId` is not the
  call's are dropped.
- **Peers.** There is one `RTCPeerConnection` per remote session, with
  `iceServers` from `join_call`, or Odoo's Google STUN list when it is
  `False` (parity with web).
  - Create `createDataChannel("notifications", {negotiated: true, id: 1})`.
    The first offer carries only that data channel.
  - Exactly as Odoo: only the answering side adds the three transceivers,
    in Odoo's order audio, video (camera), video (screen), when the
    received offer has none, then renegotiates. The screen transceiver
    stays `recvonly` / inactive; a received screen track is ignored.
  - Directions follow `getRecommendedTransceiverDirection`. Tracks change
    with `replaceTrack`, never by adding transceivers.
- **Glare.** `hasPriority = remoteId > selfId`. On glare the priority side
  rolls back. A global sequence counter starts at 1, and an offer is
  accepted when `sequence >= session.sequence`.
- **Data channel.** When it opens, send `info {isSelfMuted, isRaisingHand:
  false, isDeaf, isTalking, isCameraOn, isScreenSharingOn: false}`, then
  `broadcast {sequence}`. Send `info` again on every state change. Read the
  remote `info` and `broadcast` the same way.
- `isTalking` is computed by a WebAudio level detector on the local track.
  Its threshold is left to the builder. The app keeps its audio track
  enabled unless muted; Odoo's voice-activation gating is not copied.
- **Recovery.** On ICE `failed` / `disconnected`, back off exponentially
  from 2 to 30 s: send `disconnect`, remove the peer, add it again.
- **Heartbeat.** Every 30 s call `/discuss/channel/ping` with
  `check_rtc_session_ids`. The ADD/DELETE answer drives peer add and remove,
  as do bus `rtcSessions` changes.
- **State for non-participants.** Mute, deaf and camera changes also go
  through `update_and_broadcast` (debounced 3 s), so sidebars in web
  clients outside the call stay right.
- **License.** `mail` is LGPL-3.0, which is compatible with the app's
  AGPL-3.0. A function ported rather than rewritten keeps a one-line origin
  note.
- **Bus order.** `applyOne` hands the rtc bus types to `callService` ahead
  of `ChatService.serial`, so a long account reload cannot delay
  signaling. Replayed events (bus id at or below `counterBusId`) and
  events from an unknown sender session are dropped.
- Calls are enabled only when the server explicitly reports major version
  18 in `server_version_info`; the client's fallback to 18 when it is
  missing does not count. The protocol is pinned, and a protocol change in
  a later Odoo is a new design.

### 5.3 Mesh, not SFU

| Option | For | Against |
|---|---|---|
| **P2P mesh only** | Odoo's default; no server component; what every stock server does | Upload grows with n−1; video beyond 4 is heavy on a phone |
| Load Odoo's SFU client bundle (`mail.assets_odoo_sfu`) into the WebView | Large groups | mediasoup client, JWT, hot swap; only useful on servers that run an SFU |

**Chosen: mesh.**
- When `join_call` returns `serverInfo`, or `sfu_hot_swap` arrives during a
  call, the app leaves the call and says « this server routes this call
  through an SFU, which the app does not support yet ».
- Video in a group of more than two is sent at 640×360, 15 fps. A group of
  more than four with video shows a warning but is not blocked.
- SFU support is the first item of the uncommitted phase 4. Choosing the
  WebView engine (A) keeps it reachable.

### 5.4 Call model and lifecycle state machine

There is **one call at a time** in the app, across all accounts. A call is
keyed `(configId, channelId)` (Odoo allows one session per member per
channel). An invitation is keyed `(configId, channelId,
invitingSessionId)`.

JS is the authority on the Odoo side (sessions, peers, media). Native code
is the authority on the device side (Telecom `Connection`, notifications,
foreground service, PiP). The two talk through the Capacitor plugin
`ErplibreCall`.
- JS → native: `startOutgoing`, `reportIncoming`, `setState`, `setMuted`,
  `setVideo`, `requestEndpoint`, `setPip`, `end(cause)`.
- Native → JS (events): `answer`, `reject`, `hangup`, `mute`, `hold`,
  `unhold`, `endpoints`, `endpoint`, `pip`, `silence`.

The JS machine is a pure reducer, `callMachine.ts`: `(state, event) →
{state, effects[]}`. Effects are commands (rpc, native, media), so the whole
lifecycle is unit-tested without a browser.

| State | Entered on | Leaves to |
|---|---|---|
| `idle` | start, after `ended` | `ringing`, `joining` |
| `ringing` | invitation from bus or push (dedup by key) | `joining` (answer); `ended(rejected)` (decline → `cancel_call_invitation`); `ended(missed)` (30 s → `cancel_call_invitation`); `ended(cancelled)` (`rtcInvitingSession: False`, a `call_end` push, or the inviting session deleted); `ended(answered_elsewhere)` (cancelled, then an own session from another device appears within 2 s, or `call_end` with `reason: answered`) |
| `joining` | local start, or answer | `waiting` (alone); `connecting` (others present); `ended(sfu_unsupported)` (`serverInfo`); `ended(error)` |
| `waiting` | joined, no remote session ("Calling…" in a 1:1) | `connecting` (remote session ADD); `ended(no_answer)` in a `chat` when every invitation is withdrawn and nobody ever joined, or after 60 s (`cancel_call_invitation`, then `leave_call`: a callee with no live client never declines); `ended(local)` |
| `connecting` | first remote session known | `active` (first peer: ICE connected and `broadcast` received) |
| `active` | — | `held`/back (Telecom); `reconnecting` (bus lost, or every peer recovering); `ended(remote)` in a `chat` when the other session leaves after having been active; `ended(kicked)` (`rtc.session/ended` for the own session); `ended(local)` |
| `held` | Telecom `onHold` (GSM call) | `active` on `onUnhold`. Hold = mic track disabled + remote audio muted + `info`/`update_and_broadcast` `isSelfMuted` and `isDeaf` true (Odoo has no hold) |
| `reconnecting` | bus closed or all peers failing | `active` on recovery; `ended(network)` after 60 s |
| `ended(cause)` | — | `idle` once these effects have run: `leave_call` when the call was joined (never for `kicked`, nor from `ringing`); close the peers; stop the tracks; Telecom `setDisconnected` + `destroy`; stop the foreground service; post the missed-call notification if any |

- **Decline and missed never call `leave_call`**: it unlinks the member's
  session wherever it is, so a phone timing out just after the same user's
  browser answered would end the browser's call. They call
  `cancel_call_invitation {channel_id, member_ids: [own member id]}`, in JS
  and natively, which stays wire-compatible.
- `ended(remote)` in a `chat` is app-only: Odoo web stays alone in the call
  when the other side leaves.
- Groups and channels stay in the call when others leave; only the user
  hangs up. Whether to leave automatically after N minutes alone is left to
  the builder.
- Telecom `DisconnectCause` mapping:

  | Cause | `DisconnectCause` |
  |---|---|
  | local | LOCAL |
  | remote, no_answer | REMOTE |
  | rejected | REJECTED |
  | missed | MISSED |
  | cancelled | CANCELED |
  | answered_elsewhere | ANSWERED_ELSEWHERE |
  | kicked | OTHER, label « continued on another device » |
  | network, error, sfu_unsupported | ERROR |
  | Telecom refused the call | BUSY |

- **Native mini-machine.** While the WebView is not running (closed app),
  native code owns `ringing` alone. Its states are `RINGING` → `ANSWERED`
  (handover) | `DECLINED` | `MISSED` | `CANCELLED`.
  - Decline and missed call `cancel_call_invitation` natively, through
    `OdooActions` (which already holds the native write routes and checks
    `alive()` first) with the account's `NativeSession`. The call push
    carries the invitee's `member_id` for that.
  - Answer stores a pending action `call_answer {configId, channelId,
    invitingSessionId, video}` and launches `MainActivity`. JS drains it at
    start, as it drains the chat push actions, and enters `joining`.
  - If JS has not attached within 20 s, native code ends the Telecom call
    with ERROR and posts « could not join — open the conversation ».

### 5.5 Telecom integration (self-managed `ConnectionService`)

| Option | For | Against |
|---|---|---|
| **Platform `ConnectionService` in Java** | No new dependency; the app's native code is Java; full control; API 26+ | Must shim the audio route API (`setAudioRoute` ≤ 33 vs `requestCallEndpointChange` ≥ 34) |
| `androidx.core:core-telecom` (`CallsManager`) | Handles the endpoint API split | Kotlin coroutine API, awkward from Java; a new Gradle dependency; minSdk 26 anyway |
| No Telecom, `AudioManager` by hand | Works on API 24 | No Bluetooth/car UI, no GSM interplay; reimplements audio focus; contradicts decision 5 |

**Chosen: platform `ConnectionService`**, plus a small legacy backend for
API 24–25.
- **Phone account.** One `PhoneAccount` for the app, `CallConnectionService`
  with handle id `erplibre-calls`. It has `CAPABILITY_SELF_MANAGED` and,
  from phase 3, `CAPABILITY_VIDEO_CALLING` and
  `CAPABILITY_SUPPORTS_VIDEO_CALLING`. It is registered at the first call
  rather than at app start.
- **Address and log.** The address is `erplibre:<configId>/<channelId>`.
  The display name is the caller's or conversation's name, as Telecom shows
  it on a car or watch. `EXTRA_LOG_SELF_MANAGED_CALLS` is never set, so
  nothing reaches the call log.
- **Placing calls.**
  - Outgoing: `TelecomManager.placeCall` → `onCreateOutgoingConnection`.
  - Incoming: `addNewIncomingCall` → `onCreateIncomingConnection`.
  - When `isOutgoingCallPermitted` / `isIncomingCallPermitted` is false (an
    emergency or other managed call), the call is refused with BUSY and JS
    leaves or declines.
- **Connection.** `PROPERTY_SELF_MANAGED`, `setAudioModeIsVoip(true)`,
  capabilities `HOLD | SUPPORT_HOLD | MUTE`, and `setVideoState` for video.
  - `setActive()` on answer (the UI says "connecting…" until `active`).
  - `setDialing()` for outgoing until `connecting`.
- **Callbacks.** `onAnswer`, `onReject`, `onDisconnect`, `onAbort`,
  `onHold`, `onUnhold`, `onSilence` (volume key stops the ring),
  `onCallAudioStateChanged` (≤ 33), `onAvailableCallEndpointsChanged`,
  `onCallEndpointChanged` and `onMuteStateChanged` (≥ 34). All map to
  plugin events, so a Bluetooth headset button, a car or a watch drives the
  same machine.
- **Incoming UI.** `onShowIncomingCallUi` posts the incoming notification
  (§5.6). With the app in the foreground, the in-app ringing overlay shows
  as well.
- **API 24–25.** `CallLegacyBackend` gives the same plugin surface with no
  Telecom: a plain ongoing notification and a high-priority incoming
  notification with a full-screen intent. `AudioManager` is set to
  `MODE_IN_COMMUNICATION` with audio focus `AUDIOFOCUS_GAIN_TRANSIENT`.
  There is no Bluetooth routing or hold there.

### 5.6 Incoming calls: app running, in background, or closed

| Option | For | Against |
|---|---|---|
| **Bus while running + a module call push for the rest** | Reuses the ntfy path and its encryption; the push stream is already open at an effective level 1 or 2; small server change | Needs `erplibre_mobile_chat` 18.0.1.7.0; a polling level cannot ring |
| Keep an Odoo bus websocket open natively in the background | No module | A second permanent connection next to ntfy; battery; duplicates the push design; rejected |
| Odoo's stock Web Push | — | Does not exist for calls (§4) |

**Chosen: bus + call push, one ringing path.** Both sources feed the native
`CallRegistry`. The first source for a given invitation key creates the
Telecom incoming call; the second is a no-op. Call pushes are therefore
**not** suppressed in the foreground, unlike message pushes: they are
deduplicated instead. When the answering device joins, its own
`_rtc_cancel_invitations` sends it a `call_end`: `CallRegistry` ignores a
`call_end` for a key that is joining or active.

**Server: `erplibre_mobile_chat` 18.0.1.7.0**
- `discuss.channel.member._rtc_invite_members`: after `super()`, for the
  returned members, schedule a control push to each invitee's app devices
  (the set that already receives control pushes):

  ```
  {"erplibre": {"v": 1, "type": "call", "channel_id", "channel_type",
   "channel_name", "member_id": <invitee's member>,
   "session_id": <inviting rtc session>,
   "caller": {"partner_id", "name"}, "video": <inviting is_camera_on>,
   "muted": <invitee's mute_until_dt in the future>, "sent_at": <epoch s>}}
  ```

  `member_id` serves the native decline. In a `chat`, `channel_name` is
  « A, B », so the app shows the caller's name, or the guest's when the
  caller has no `partner_id`.

- `discuss.channel._rtc_cancel_invitations`: read the members that still
  have an invitation (and their `rtc_inviting_session_id`) BEFORE `super()`
  clears it, then push `{"erplibre": {"v": 1, "type": "call_end",
  "channel_id", "session_id", "reason"}}`. This one hook covers decline,
  the caller hanging up, answered on another device, and the web 30 s
  timeout. `reason` is `answered` when the cancel comes from a
  `_rtc_join_call` of the same member (a context flag), empty otherwise.
- In a group, an inviting session deleted while others remain is cleared by
  the foreign key with no bus or push event. The ring is then bounded by
  the 30 s timer; no extra hook.
- `tools/app_push.send()` gains `ttl` (default 60, unchanged) and `urgency`
  (default none). Call pushes use TTL 30 and `Urgency: high`.
- Sends go through `cr.postcommit` like the others, so a rolled-back join
  never rings.
- `erplibre_chat_level` gains a key for the level. The app reads it to show
  whether closed-app ringing is available on this server.
- Module tests: a push per invitee device, none for the caller, none when
  a call is joined in a `channel` (pushes mirror the bus, so an
  `add_members` with `invite_to_rtc_call` into a channel does push),
  `call_end` with its `reason` on each cancel path, `muted` from the
  member, and no push when VAPID keys are missing.

**App**
- `PushPayload.Kind` gains `CALL` and `CALL_END`, read at control version 1
  only. Older apps ignore them, as they ignore any unknown type.
- `PushEngine` routes them to `CallRegistry`. The app's `CURRENT_LEVEL`
  moves to 1.7, as for earlier levels: a 1.6 server reads as outdated, and
  only closed-app ringing depends on it.
- A `call` push older than 45 s (by the ntfy message time) does not ring;
  it becomes a missed-call notification.
- `CallRegistry` keeps a 2-minute tombstone of ended invitation keys, so a
  `call` push delivered after its `call_end` never rings.
- **Ringing.** A notification channel `chat_call_incoming`:
  `IMPORTANCE_HIGH`, default ringtone with `USAGE_NOTIFICATION_RINGTONE`,
  vibration, `FLAG_INSISTENT`, `CATEGORY_CALL`, so Do Not Disturb's "calls"
  rules apply.
  - The notification is `NotificationCompat.CallStyle.forIncomingCall` with
    Answer and Decline (androidx core 1.15 has it).
  - The full-screen intent opens `IncomingCallActivity`: native, light,
    `showWhenLocked`, `turnScreenOn`. It is drawn without booting the
    WebView, so a decline never costs a WebView start.
  - Answer is always a `PendingIntent.getActivity` to `MainActivity`, so the
    microphone foreground service starts from a visible activity (Android 14
    rule).
- **Silencing (decision 13).** An invitation in a muted conversation (the
  push's `muted`, or the chat store's mute for a bus invitation), or inside
  the account's quiet hours, does not ring: it posts a silent,
  non-insistent notification « X vous appelle » with Answer and Decline,
  no full-screen intent, on a second channel `chat_call_silent` (a
  channel's importance sets its sound). The call setting « Toujours sonner
  pour les appels » (off by default) makes those calls ring. The browser
  mode never applies to calls: an active browser of the user does not hold
  or silence the phone's ring, and both ring.
- **Lock screen.** While `MainActivity` is shown over the keyguard for a
  call, the WebView shows only the call screen. Any other route first calls
  `requestDismissKeyguard`, and the app's own lock (biometric) applies as
  usual after that.
- **Full-screen permission.** On API 34+, when `canUseFullScreenIntent()` is
  false, the call settings show the state and open
  `ACTION_MANAGE_APP_USE_FULL_SCREEN_INTENT`. Without it, the heads-up
  CallStyle notification still rings.
- **Missed calls.** A `CATEGORY_MISSED_CALL` notification with « Call back »
  and « Open conversation ».
- **Push level and battery (decision 14).** `BatteryClimber` is unchanged
  by default. The call settings show the effective level, and when a
  closed app cannot ring, why: a chosen level 3–5, level 2 off wifi and
  unplugged, a climb (`saver`, `below_one`, `below_two`), a build without
  `realtime` (`-PnoChatRealtime`), or a server below 18.0.1.7.0.
  - « Garder le temps réel pour les appels », off by default, holds the
    effective level at 2 or better while calls are enabled, whatever level
    was chosen (3–5 included) and whatever the climb (battery saver
    included). Under battery saver Android may still restrict background
    network, which the settings say.

### 5.7 Keeping the call alive

- **`CallForegroundService`** declares
  `foregroundServiceType="phoneCall|microphone|camera"`. `startForeground`
  passes the subset in use:
  - `phoneCall` whenever a Telecom call exists;
  - `microphone` once the track is live;
  - `camera` while the camera is on.

  It calls `startForeground` again with new types when the camera toggles.
  It is started from the visible activity only (outgoing tap, or answer),
  never at boot, so Android 15's boot restriction never applies.
- **Ringing needs no call service.** Telecom's binding of
  `CallConnectionService` keeps the process alive, and in a closed app
  `ChatPushService` is already running.
- **The ongoing notification** is the Telecom call's notification
  (CallStyle `forOngoingCall`). It shows the conversation, the duration,
  Mute and Hang up (broadcasts to a `CallActionReceiver`), and a tap opens
  the call screen.
- **Bus.** `ChatLifecycle.follow(false)` stops every bus EXCEPT the call
  account's while a call is live, and stops that one when the call ends in
  the background.
- **Heartbeat.** The JS ping runs every 30 s. The spike measures whether a
  hidden WebView throttles timers during a call. If it does, the foreground
  service sends the ping natively through `OdooActions` (one more route),
  and JS keeps only the peer work.
- **Proximity.** A voice call on the earpiece holds a
  `PROXIMITY_SCREEN_OFF_WAKE_LOCK`.
- **Camera in the background.** Leaving the app during a video call without
  PiP turns the camera off (broadcast `isCameraOn: false`). Returning turns
  it back on if the user had it on.

### 5.8 Audio routing

- Telecom owns routing, focus and the communication mode. The app never
  sets `AudioManager` mode or `setSpeakerphoneOn` on API 26+.
- **Default route:**
  - voice → Telecom's default (earpiece, or Bluetooth/wired when
    connected);
  - video → speaker unless a headset is connected
    (`requestCallEndpointChange` / `setAudioRoute` right after
    `setActive`).
- **Route button.** The call screen lists the available endpoints (earpiece,
  speaker, wired, each Bluetooth device by Telecom's name) and calls
  `requestEndpoint`.
  - On API 28–33, a specific Bluetooth device goes through
    `requestBluetoothAudio`.
  - `CallAudioEndpoints.java` is the only class that knows the API split.
- **Mute** from Telecom (headset, car, notification) and from the app UI
  ends in one place: `track.enabled = false` plus `info`. The Telecom mute
  state is kept in sync both ways.
- **Constraints.** `getUserMedia` uses `echoCancellation`,
  `noiseSuppression` and `autoGainControl` all true.
- **No `BLUETOOTH_CONNECT`.** Telecom routes Bluetooth itself. If the spike
  shows the WebView capture staying on the built-in mic while Telecom routes
  to a headset, the fallback is to grant `BLUETOOTH_CONNECT`, so Chromium's
  own SCO handling engages. That decision belongs to the builder, with the
  spike's evidence.

### 5.9 Video and picture-in-picture (phase 3)

- **Camera.** The front camera by default, with a flip button. Sending goes
  through `replaceTrack` on transceiver 1. Received camera video shows in a
  tile per participant, and the active speaker gets the large tile.
- **PiP.** `MainActivity` gains `android:supportsPictureInPicture="true"`
  (`configChanges` already covers the resize).
  - The plugin's `setPip({enabled, aspect, actions})` builds
    `PictureInPictureParams`:
    - the aspect comes from the main remote video, clamped to Android's
      limits;
    - the actions are `RemoteAction` Hang up and Mute;
    - `setAutoEnterEnabled(true)` on API 31+ while a video call is live.
  - On API 26–30, `onUserLeaveHint` enters PiP.
  - `onPictureInPictureModeChanged` → a `pip` event → the app renders a
    PiP layout: the main remote tile only, no controls.
- **PiP covers the whole app** (one activity). The in-app call bar, not PiP,
  covers navigation inside the app.
- **Closing the PiP window** keeps the call: it continues as voice in the
  background (camera off), as most phone apps do. Hanging up is explicit.
- Voice calls never enter PiP; the notification and the call bar are
  enough.

### 5.10 Permissions

| Permission | Kind | When |
|---|---|---|
| `MANAGE_OWN_CALLS` | normal | manifest; needed by self-managed Telecom and the `phoneCall` type |
| `FOREGROUND_SERVICE_PHONE_CALL`, `_MICROPHONE`, `_CAMERA` | normal | manifest |
| `RECORD_AUDIO` | runtime (already declared) | asked at the first call, before `join_call`; a refusal cancels the call with nothing sent to the server |
| `CAMERA` | runtime | declared in the app's own manifest (no longer by plugin merge); asked at the first video call or camera toggle; a refusal continues as voice |
| `USE_FULL_SCREEN_INTENT` | special on 34+ | manifest; state shown and settings link in call settings |
| `POST_NOTIFICATIONS` | runtime | already handled by chat notifications; calls reuse it |
| `BLUETOOTH_CONNECT` | runtime | **not requested** unless the spike requires it (§5.8) |

The ask happens in the app UI before the native call starts, so Telecom
never holds a call the media cannot serve. `permissionsAudit.test.ts` and
`featureCatalog.ts` list the new permissions and the call features in the
same commits.

### 5.11 Multi-device and Odoo's one-session rule

- Phone and browser of the same user both ring. Answering on one cancels
  the other's ring (`call_end` push or bus).
- Joining on the phone while the browser is in the call ends the browser's
  session, and the reverse. The app maps its own `rtc.session/ended` to
  `ended(kicked)` and says « continued on another device ».
- No server change relaxes this; it is Odoo's behavior for every client.

### 5.12 In-app UI

- **Flag.** `CHAT_CALLS_ENABLED` becomes `chatCallKinds(): {voice, video}`,
  true only when:
  - `RTCPeerConnection` exists in the WebView;
  - the server is Odoo 18;
  - the build-time switch for that kind is on.

  Voice is switched on at the end of phase 1, video at the end of phase 3.
- **Header.**
  - `voice_call` / `video_call` start a call in the thread.
  - In a conversation with a live call that the user is not in, the
    buttons become a « Join » pill. The thread list shows a call badge from
    the channel's `rtcSessions`. This is how calls in public channels, which
    never ring, are found.
  - `call_settings` opens a sheet: route, camera choice, full-screen
    permission, « Toujours sonner pour les appels » (decision 13), the
    effective push level with the reason closed-app ringing is off, and
    « Garder le temps réel pour les appels » (decision 14), both off by
    default.
- **Profile card.** « Appeler » opens or creates the direct chat (the
  existing `onProfileWrite` path), then starts a voice call. In Info,
  `onCall` is rebound from `onProfileWrite` to that call path. « Appeler »
  stays hidden for oneself and for a partner with no internal user. Phone
  numbers stay `tel:` links; « Appeler » is the Discuss call only.
- **Components.**
  - `chat_call_component`: full screen. Participant grid with avatar, name,
    talking ring, muted/deaf icons and camera tile. Controls: mute, route,
    camera, flip, hang up. Duration, and per-peer quality from `getStats`.
  - `chat_call_bar_component`: mounted at the app shell so it survives
    routing; shows name, duration, mute, hang up; a tap opens the call
    screen.
  - `chat_call_ringing_component`: the in-app incoming overlay.
- **Chat store.** It gains per channel `rtcSessionIds`, `invitedMemberIds`
  and `rtcInvitingSessionId`, fed by `parseStore` and by the rtc bus types,
  which `applyOne` forwards to `callService`:
  - `peer_notification`, `update_and_broadcast`, `ended`, `sfu_hot_swap`;
  - the `rtcSessions`, `rtcInvitingSession` and `invitedMembers` keys of
    `mail.record/insert`.
- **Cold start.** `/mail/data` with `init_messaging` returns pending
  invitations, so an app opened during a ring shows it.

### 5.13 Where the code lives

| Repo / path | Content |
|---|---|
| app `src/services/chat/call/callProtocol.ts` | Pure: envelope encode/decode, batching, priority, sequence rule, transceiver order, Store rtc parsing |
| app `…/call/callMachine.ts` | Pure reducer and effects (§5.4) |
| app `…/call/callMesh.ts`, `callMedia.ts` | `RTCPeerConnection` mesh; `getUserMedia`, tracks, talking detector |
| app `…/call/callService.ts`, `src/plugins/callPlugin.ts` | Wiring with the bus, `jsonRoute`, store, lifecycle and the native plugin (no-op off native) |
| app `src/components/chat/chat_call_*` | Call screen, call bar, ringing overlay, settings sheet |
| app `android/…/home/call/` | `CallPlugin`, `CallConnectionService`, `CallConnection`, `CallRegistry`, `CallNotifier`, `CallForegroundService`, `CallActionReceiver`, `IncomingCallActivity`, `CallAudioEndpoints`, `CallPip`, `CallLegacyBackend` |
| app `android/…/home/chatpush/` | `PushPayload` kinds `CALL`/`CALL_END`, `PushEngine` dispatch, `OdooActions` gains `cancel_call_invitation` and `leave_call` (and the ping, if needed) |
| addons `erplibre_mobile_chat` 18.0.1.7.0 | The two hooks, `send(ttl, urgency)`, the call payloads, the level key, tests |
| ERPLibre `script/todo/mobile_bench_*` | Bench additions (§6) |

## 6. Testing on the local bench

**Layer 1: unit tests, seconds, no network**
- vitest: `callProtocol` and `callMachine`.
  - Every state × event row of §5.4.
  - Glare, sequence and dedup rules.
  - **Golden fixtures**: real `notify_call_members` payloads and
    `peer_notification` / `mail.record/insert` bus messages, captured once
    from two Odoo 18 web clients on the bench (layer 2). The fixtures are
    stored with SDP bodies shortened, and they lock interop.
- Java unit tests: `PushPayload` call kinds, `CallRegistry` (dedup,
  tombstone, staleness), and the DisconnectCause mapping.
- Odoo module tests in `erplibre_mobile_chat` (§5.6).
- ERPLibre `test/test_todo_mobile_bench_calls.py`: the STUN responder's
  codec, and the peer control API routing with a fake driver.

**Layer 2: bench additions (ERPLibre, amending the bench design)**
- **Local STUN.** `script/todo/mobile_bench_stun.py` is a stdlib STUN
  binding responder (RFC 5389, about 80 lines) on UDP `<lan-ip>:3478`.
  - The template's post-install adds `mail.ice.server` `stun:<lan-ip>:3478`.
  - It is rewritten with `web.base.url` when the LAN IP changes.
  - Without it, the offline bench sends every client to Google STUN
    (§4).
  - TURN is out of the bench for now; a `turnserver` binary, if present, is
    the builder's option.
- **Users and conversations.**
  - A third test user, `bench_emu` (`BENCH_EMU_PASSWORD`), is the
    emulator's account, and the emulator setup logs in as it. It joins
    « Bench chat », so a group call has three distinct members: phone,
    emulator and web peer; the post-install member assertion follows.
  - The post-install script creates the direct chat `bench_phone` ↔
    `bench_peer` with `channel_get([peer partner])` run as `bench_phone`
    (Odoo 18 has no `_get_or_create_chat`), and a public channel « Bench
    channel ».
  - The template key changes, so existing templates rebuild.
- **Headless web peer.** `script/todo/mobile_bench_callpeer.py` drives
  `/usr/bin/chromium` through the distribution's `chromium-driver` with the
  selenium of `.venv.erplibre`, or directly over CDP when no driver is
  installed, so Selenium Manager never downloads anything on an offline
  bench. It runs the
  **real Odoo web client** as `bench_peer` or `bench_emu`, so it is the
  interop reference rather than a mock.
  - Flags: `--headless=new --use-fake-ui-for-media-stream
    --use-fake-device-for-media-stream
    --use-file-for-fake-audio-capture=<440 Hz wav>` (the wav is generated
    with the stdlib `wave` module).
  - It opens `http://127.0.0.1:18069` (localhost is a secure context, so no
    CA is needed).
  - A script injected before page load (CDP
    `Page.addScriptToEvaluateOnNewDocument`) wraps `RTCPeerConnection` and
    records instances in `window.__benchPeers`. Stats come from
    `getStats()`, independent of Odoo's internals.
  - It runs as a small control server on `127.0.0.1:<port>` with a random
    token, written to the bench `uiautomator.env` as `UIA_CALLPEER_URL` and
    `UIA_CALLPEER_TOKEN`.
  - Commands: `login`, `open <channel>`, `call voice|video`, `accept`,
    `decline`, `hangup`, `state`, `stats`.
  - The app repo's scenarios drive it over HTTP. No repo imports the
    other's code.
- **Emulator target.** A new AVD `ERPLibre_API_35` (google_apis x86_64,
  stock WebView above the floor, so the bench's WebView check lets it run).
  - It is started with `-camera-front emulated` and without
    `-allow-host-audio` (anti-goal), so it sends silence. Its tests assert
    packets, not energy.
  - `ERPLibre_API_29`/`_24` stay refused by the floor.
- **SFU stub.** For `call_sfu_refused`, a small loopback stub answers
  `GET /v1/channel` with `{uuid, url}`, and the scenario sets
  `mail.sfu_server_url` to it with a `mail.sfu_server_key`. An unreachable
  URL would not do: Odoo then stays in P2P and never sends `serverInfo`.
- **TUI.** The Tests panel lists the call scenarios and shows the web peer's
  and STUN's status. The exact layout is left to the builder.
- **Baseline.** `long_test/mobile_bench_calls_smoke.py` runs two headless
  web peers calling each other on the bench Odoo, with no phone. When it
  fails, the app is not to blame. It also captures the layer 1 fixtures.

**Layer 3: uiautomator scenarios** (app repo `test-uiautomator`, run by name
like the others). Each scenario asserts through:
- the UI;
- the web peer's `stats` (inbound audio packets and energy increasing);
- the app WebView's `getStats` through the existing CDP door of debug
  builds;
- `dumpsys`:

  | Command | Checks |
  |---|---|
  | `telecom` | call state, self-managed |
  | `activity services ca.erplibre.home` | foreground service types |
  | `audio` | mode `IN_COMMUNICATION` |
  | `notification` | CallStyle, full-screen intent |
  | `activity activities` | pinned windowing mode |

| Scenario | Path |
|---|---|
| `call_out_voice` | phone calls web peer in the direct chat; peer accepts; audio both ways 20 s; phone hangs up; peer sees the session deleted |
| `call_in_voice_foreground` | web peer calls; in-app ringing overlay; answer; audio; peer hangs up → `ended(remote)` |
| `call_in_voice_background` | app in background (Home); heads-up CallStyle; Answer opens the call |
| `call_in_voice_locked` | screen off and locked (`keyevent 223`); full-screen `IncomingCallActivity`; answer |
| `call_in_closed` | task removed, `ChatPushService` alive (push level 1); ring by push only; answer cold-starts the WebView; time to audio recorded |
| `call_decline`, `call_missed`, `call_cancelled` | each ends the ring; the web peer sees the invitation withdrawn and keeps its own session; missed shows the notification after 30 s |
| `call_in_muted` | conversation muted, then quiet hours; web peer calls; silent « X vous appelle », no ring; again with « Toujours sonner pour les appels » on: it rings |
| `call_answered_elsewhere` | a second web peer logged in as `bench_phone` accepts; the phone stops ringing |
| `call_kicked` | phone in call; web peer as `bench_phone` joins; phone ends with « continued on another device » |
| `call_screen_off` | active call; screen off 2 min; web peer stats keep growing; session not garbage-collected |
| `call_hold` | `adb emu gsm call` on the emulator target puts the call on hold and back |
| `call_reconnect` | `svc wifi disable` for 5 s then enable; the call recovers |
| `call_video_pip` (phase 3) | video call; Home → PiP window present; close PiP → voice continues |
| `call_group_mesh3` | phone + emulator + web peer in « Bench chat »; each receives the two others |
| `call_channel_join` | web peer starts a call in « Bench channel »; phone does not ring; « Join » pill; join |
| `call_sfu_refused` | `mail.sfu_server_url` set to the SFU stub, three sessions; the app refuses with the SFU message |

"App closed" means the task removed or the process killed with the
realtime service restarting. A force stop is out of scope: Android itself
blocks delivery after it.

**Manual checklist** (in the scenario output, recorded by the user): a
Bluetooth headset (route, mute button, answer button), a car or watch if
available, the earpiece with the proximity screen-off, and a ring under
Doze after 30 minutes idle.

## 7. Phased delivery

The order is the user's decision 12. The split first suggested was
(1) voice 1:1 in-app, (2) groups and video, (3) telecom and closed-app
incoming calls. Telecom and groups move to phase 1:
- **Telecom is the audio backbone, by choice.** Routing, audio focus, the
  Bluetooth headset and GSM hold all come from it. A phase 1 without it
  would ship `AudioManager` code that phase 3 deletes, tested on a path that
  later disappears. It is not forced by the foreground service: a
  `microphone` service alone does not need `MANAGE_OWN_CALLS`, only the
  `phoneCall` type does.
- **A call that dies when the screen turns off is not shippable.** Android
  silences the microphone of a background app without a `microphone`
  foreground service, so phase 1 has the service.
- **Groups cost almost nothing in a mesh.** The protocol is per peer, so a
  group is the same code with a grid. Video is the independent piece (camera
  service type, PiP, layouts), so it goes last.
- **The riskiest unknown goes first**: whether the WebView engine holds up.

| Phase | Content | Done when |
|---|---|---|
| **0. Spike + bench peer** | Throwaway debug page with a minimal protocol; the spike checks of §5.1 and §5.7–5.8 (background/screen-off 10 min, timers, Telecom routes incl. Bluetooth, `WebView.onPause`, cold-start time to audio); bench STUN, `bench_emu`, headless web peer, the smoke test and the captured fixtures | Go/no-go on engine A recorded in `tasks/`; smoke test green |
| **1. Voice calls, app running** | `callProtocol`, `callMachine`, mesh, voice media; direct chats, groups, channels (« Join »); Telecom outgoing and incoming from the bus; call foreground service; ongoing notification; call bar; route button; hold; legacy backend for API 24–25; silencing and « Toujours sonner » for bus invitations; flag voice on | Layer 1 green; scenarios `call_out_voice`, `call_in_voice_foreground`, `_background` (the app process alive), decline/missed/cancelled, `call_in_muted`, kicked, screen_off, hold, reconnect, group_mesh3, channel_join, sfu_refused |
| **2. Ringing a closed app** | Module 18.0.1.7.0 (hooks, payloads, tests); `PushPayload` kinds; `CallRegistry` dedup and tombstones; CallStyle incoming, `IncomingCallActivity`, full-screen permission flow; native decline/missed; answer handover; missed-call notification; silencing from the push's `muted`; effective level and reason in the call settings, « Garder le temps réel pour les appels » | `call_in_voice_locked`, `call_in_closed`, `call_answered_elsewhere` green; manual Doze ring |
| **3. Video and PiP** | Camera send/receive, flip, tiles, group video limits, `camera` service type, speaker default, PiP with actions and auto-enter, camera off in the background; flag video on | `call_video_pip`, and a video variant of `call_out_voice` and `call_group_mesh3`, green |
| 4. Later (not committed) | SFU client via Odoo's bundle; receiving screen share; sending screen share; call history | — |

Each phase merges on its own. Phase 2 is the only one that needs the server
module. Until a server has 18.0.1.7.0, phases 1 and 3 work there in full,
and the app rings only while open.

## 8. Failure modes and recovery

The failure paths tied to one mechanism are decided where it is described:
permissions refused (§5.10), SFU (§5.3), late or stale pushes, full-screen
permission, push level and server version (§5.6), WebView not attached
after Answer (§5.4), removal from Recents (§5.1). The others:

| Situation | Detection | Behavior |
|---|---|---|
| Telecom refuses (emergency call, OEM) | `onCreate*ConnectionFailed`, `is*CallPermitted` | Refused with BUSY: decline or leave; message |
| Bus closed during a call | `ChatSocket` close | `reconnecting`; the bus reconnects; peers keep media meanwhile; 60 s → `ended(network)` |
| All ICE peers failing | ICE state | Backoff recovery (§5.2); the UI shows « reconnecting » |
| No STUN reachable (offline LAN) | `icecandidateerror` | Host candidates still connect on one LAN; the bench provides STUN |
| Native session stale | `alive()` false, or JSON-RPC NotFound on the native call route | Ring ends locally; the caller's timeout and Odoo's 75 s GC clean up |
| Two invitations at once | `CallRegistry` busy | The second shows a non-ringing notification « X is calling in Y »; answering it ends the current call |

## 9. Security and privacy

- Media is DTLS-SRTP end to end in a mesh. The server sees signaling only.
- Call pushes are encrypted like message pushes (Web Push aes128gcm to the
  device's keys). They carry the caller's name and the conversation name,
  the same class of data a message push already carries. They carry no SDP,
  no session token and no URL.
- `OdooActions`'s new write routes (`cancel_call_invitation`,
  `leave_call`, optionally the ping) use
  the account's existing native session. Like the others, they never log the
  session id, a URL or a body.
- Nothing reaches the system call log. The phone account's address is an
  opaque `erplibre:` URI.
- Over the lock screen only the call screen is reachable (§5.6).
- With no `mail.ice.server` rows, both Odoo web and the app contact Google
  STUN, which reveals the client IP to a third party. That is standard
  Odoo's behavior, unchanged here. The admin's remedy is `mail.ice.server`
  or `erplibre_turn`. The call settings show which ICE servers are in use.
- The bench web peer binds loopback only and requires its token. The
  emulator never gets the host microphone without an explicit flag.

## 10. Left to the builder

- The talking detector's threshold, and whether to send `isTalking` at all
  in phase 1.
- Auto-leaving a group call after N minutes alone.
- The exact call screen layout, icons, strings (French and English through
  the app's i18n) and the ringtone choice (system default vs bundled).
- The native ping fallback, wired only if the spike shows throttling.
- `BLUETOOTH_CONNECT`, only with the spike's evidence.
- Inviting more members into a running call (`add_members`
  `invite_to_rtc_call`) from the app: phase 1 if cheap, otherwise phase 3.
- TURN on the bench through a local `turnserver` and `erplibre_turn`.
- Whether « Garder le temps réel pour les appels » (decision 14) should
  instead leave a chosen level 3–5 alone as the user's own choice; that
  reading needs the user's confirmation, and decision 14 changes with it.
- Whether a silent invitation (decision 13) already holds a Telecom
  incoming call, or creates it only on Answer.
- Whether the in-app ringing overlay replaces the heads-up notification in
  the foreground, or both show. Telecom requires a notification either way.
- User documentation: a section in the mobile `.base.md`, regenerated with
  mmg, and the module README.

## 11. Facts to verify on a device (the phase 0 gate)

1. A WebView `RTCPeerConnection` keeps two-way audio for 10 minutes in the
   background with the screen off, behind `CallForegroundService`
   (`phoneCall|microphone`) and an active self-managed Telecom call.
2. JS timers in that state fire within 30 s, so the ping keeps the session
   under 75 s.
3. Telecom routes (earpiece, speaker, wired, Bluetooth) move both the
   WebView's playout and its capture.
4. `WebView.onPause()` does or does not stall media; the call path skips it
   if it does.
5. The time from Answer on the lock screen to two-way audio with a cold
   WebView. The target is under 4 s on a mid-range phone. On mobile data,
   ICE also connects within the web peer's answer timeout (about 3–4.5 s).
6. PiP with a playing `<video>` in the Capacitor WebView, with
   `RemoteAction`s delivered.
7. The bench's headless Odoo web client and the app interoperate on the
   golden fixtures, both as caller and as callee.
