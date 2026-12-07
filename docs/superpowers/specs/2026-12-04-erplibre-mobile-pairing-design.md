# Pairing the mobile app with Odoo through API keys — design

Status: approved 2026-12-04. Project 1 of the mobile roadmap.

## Intent

Today an Application record in the mobile app (`src/models/application.ts`)
holds URL, database, username and password, typed by hand. Sync opens a web
session with the password (`/web/session/authenticate`), reuses it for 24
hours and calls `/web/dataset/call_kw` with the session cookie.

Goal: an Odoo module, `erplibre_mobile_pairing`, creates that record for the
app, and the app talks to Odoo with a per-device, expiring, revocable API key
for everything except the chat. The user can always see that a password is
stored on the phone, and can forget it.

## Goals

- Two ways to pair, both supported:
  1. **QR code shown in Odoo**, scanned by the app. The QR holds the server
     URL, the database and a one-time code valid 10 minutes; the app trades
     the code for the record and the key. A photo of the QR is useless once
     scanned or expired.
  2. **Login from the app**: URL, username, password (plus the 6-digit 2FA
     code when the user has 2FA) typed once; the app asks the module for a key.
- Who pairs: each user for themself (Odoo › My profile › Security, next to
  Odoo's own API keys) and an administrator for any user (button on the user
  form).
- The key serves every RPC of the app (notes sync, NFC Odoo contacts, maps
  later) — everything except the chat.
- Key lifetime: a module setting, **30 days by default**, editable by an
  administrator.
- Renewal, silent when possible: a few days before expiry the app asks for a
  new key with the still-valid one; once expired, it uses the stored
  password (and asks for the 2FA code if the user has 2FA). Expired with no
  stored password: the record shows "Key expired" and offers both a new QR
  scan and a login.
- Periodic re-confirmation: a module setting (90 days by default) since
  pairing or the last confirmation. Past it, renewal with the key alone is
  refused; the password (+ 2FA) or a new QR confirms again. With a stored
  password and no 2FA this stays silent.
- A **device record** per paired phone in Odoo: name, pairing date, key
  expiry, last activity, phone model, app version. Revoking a device revokes
  its key AND refuses every later renewal for it, password included; the
  phone must be paired again. The app never re-pairs on its own after a
  revocation, and the revoke dialog advises changing the password when the
  phone is lost. Two module settings, off by default, go further: the
  revoke action offers to reset the user's password; a hardware identifier
  of a revoked phone (one that survives a reinstall) is refused by
  `pair/login`.
- The record the app receives carries: URL, database, username, device name,
  sync settings (auto-sync, interval) taken from module defaults in Odoo
  Settings, and ntfy settings: server URL and token from the defaults, and a
  topic of its own per device (settings prefix + random part), on which the
  server publishes for that device.
- Chat password: offered right after a QR scan (skippable); otherwise asked
  at the first chat opening; then stored encrypted. Login pairing stores the
  password it was given. For a 2FA user, when the chat session has expired
  the app asks for the 6-digit code and reopens the session with the stored
  password (the session is then reused for 24 hours, as today:
  `SESSION_MAX_AGE_MS`, `syncService.ts`). The chat lives on the app branch
  `dev/mobile_chat`; this project adds the password and code prompts there.
- Email 2FA (`auth_totp_mail_enforce`): supported when that module is
  installed AND a pairing setting enables it, through a bridge module
  `erplibre_mobile_pairing_totp_mail` (auto-installed with both). The app
  then offers "Send me a code" on login pairing and renewal.
- **The stored password is shown**: on the Application record ("Password:
  stored encrypted on this device", with a Forget button and the key's expiry
  date); a warning at the moment the password is typed; a Show button behind
  the phone's unlock (device credential).
- Existing records (password only): a "Switch to an API key" button appears
  when the server has the module; a per-record setting switches back to
  password mode.
- Odoo 18 only.

## Non-goals

- The chat keeps the web session and the password: Odoo 18 API keys do not
  open web sessions.
- No pairing for Odoo 12–17; the app keeps password mode there.
- No push of settings after pairing: later changes in Odoo defaults do not
  rewrite paired phones.

## Anti-goals

- A key or password ever shown in clear in Odoo after creation, put in a QR
  code, written to logs, or sent anywhere but the paired server.
- A revoked phone that can get a key back on its own.
- A non-admin user able to pair a phone for someone else.

## Constraints from Odoo 18 (checked in `odoo/addons/base/models/res_users.py`)

- `/jsonrpc` checks credentials through `res.users.check`, cached on
  (uid, password) (`res_users.py:983-984`); deleting a key does not clear
  that cache. Revoke, renew and expiry must clear the registry cache, or a
  removed key keeps working in workers that cached it.
- `_generate` gives the key to `env.user` (`res_users.py:2445`): keys are
  generated as the target user (`with_user(target).sudo()`), never as the
  administrator who pairs, nor as the empty user of an `auth='none'` route.
- Odoo 18 never opens a web session from a bare password for a 2FA user
  (`addons/web/controllers/session.py:39-42`): the chat needs the code.

- API keys (`res.users.apikeys`) have `expiration_date`. A non-system user
  may not create a key without one, nor one longer than the largest
  `api_key_duration` of their groups (1 day when unset). The module therefore
  generates keys in sudo with its own expiry, bounded by its setting.
- A key authenticates `/jsonrpc` (`object.execute_kw(db, uid, key, …)`) with
  scope `rpc`, not `/web/session/authenticate`.
- With 2FA on, Odoo refuses the bare password for RPC; the login pairing
  therefore checks the TOTP code server-side.

## Approaches

1. **Odoo's native API keys + a device model + three JSON routes**
   (chosen). The module stores only a device record pointing at the native
   key; Odoo checks the key on every RPC. Revocation, expiry and the existing
   "API keys" UI keep working.
2. Own token table and own auth on custom routes. Rejected: the app would
   need custom endpoints for every model it touches, and the module would
   re-implement what Odoo already checks.
3. Store the password only, no key. Rejected: it is what exists, and the
   user wants revocable, expiring per-device access.

## How it works

### Module `erplibre_mobile_pairing` (ERPLibre_erplibre_addons, Odoo 18)

- `erplibre.mobile.device`: user, name, state (`pending`, `active`,
  `revoked`), pairing date, key expiry, last activity, phone model, app
  version, link to the current `res.users.apikeys` row, one-time code hash
  and its deadline (pending only). Record rules: a user sees their own
  devices; an administrator sees all.
- Settings: key lifetime in days (default 30), re-confirmation period in
  days (default 90), auto-sync, interval, ntfy URL, token and topic prefix,
  revoke-offers-password-reset (off), block-revoked-hardware-id (off), email
  2FA for pairing (off; visible with the bridge module).
- UI: "Pair a phone" in My profile › Security and on the user form (admin);
  a dialog shows the QR code and the deadline; device list with Revoke.
- Routes (JSON, `auth='none'`, CSRF off, rate-limited per IP and per device):
  - `pair/claim` — one-time code → key, record payload. The code is stored
    hashed, single use, 10 minutes.
  - `pair/login` — login, password, optional TOTP code → same payload.
  - `pair/renew` — old key (valid) or login + password (+ TOTP) → new key;
    the previous key is deleted. Refused for a revoked device.
  Every reply that carries a key sets `Cache-Control: no-store`.
- Last activity: updated by the renew route and by a light `ping` the app
  sends with its key during sync.

### App (erplibre_home_mobile)

- `Application` gains: auth mode (`password` | `apikey`), uid, encrypted
  key, key expiry, device id, device name. Migration adds the columns; every
  existing record stays in password mode.
- An RPC transport chosen by auth mode: session cookie
  (`/web/dataset/call_kw`, as today) or key (`/jsonrpc` `execute_kw`).
  syncService and the NFC partner search go through it; the chat always
  uses the session.
- Add-application screen: "Scan a QR code" and "Log in" next to the manual
  form. After a scan, an optional chat-password step.
- Application record: auth mode, key expiry, device name, the stored-password
  notice with Forget and Show (device unlock), "Switch to an API key" (when
  `pair/claim` answers on that server), "Use the password" switch.
- Renewal check at app start and before each sync: under 5 days left →
  renew with the key; expired → renew with the password, asking for the TOTP
  code when needed; revoked → stop sync, mark the record, offer to pair again.
- Feature catalogue: a node for pairing.

## Left to the builder

- Exact route paths, rate-limit values, the renewal threshold (5 days is the
  proposal), QR payload encoding (an `erplibre://pair?...` URI is the
  proposal), how the app detects the module (a `pair/info` route answering
  without auth is the proposal).
- Whether the QR scanner reuses an existing camera component.
