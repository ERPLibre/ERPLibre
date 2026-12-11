# ERPLibre mobile pairing (Odoo 18 modules) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Ship the Odoo 18 module `erplibre_mobile_pairing` (devices, QR and login
pairing, expiring per-device API keys, renewal, revocation, a post-commit ntfy
"changed" signal to a user's phones) and two auto-installed bridges:
`erplibre_mobile_pairing_totp_mail` (email 2FA for pairing) and
`erplibre_mobile_pairing_project` (the signal when a note, a task without project,
changes).

**Architecture:** The module stores one `erplibre.mobile.device` per phone, pointing
at a native `res.users.apikeys` row that Odoo checks on every `/jsonrpc` call. Four
JSON routes (`type='http'`, `auth='none'`, CSRF off) pair, renew and describe the
server; the activity ping is a model method called over `/jsonrpc` with the key. Every
key removal clears the registry cache, because `res.users.check` caches
`(uid, password)`. A device-model helper queues, per transaction, the ntfy topics of
the active devices of given users and posts to them after the commit; the Project
bridge calls it from `project.task`, so the main module never depends on `project`.

**Tech Stack:** Odoo 18.0 Community (Python 3.12), `auth_totp`, `auth_signup`,
`base_setup`, `requests`, `auth_totp_mail_enforce` and `project` (one bridge each);
tests with `TransactionCase` and `HttpCase`.

**Spec:** `docs/superpowers/specs/2026-12-04-erplibre-mobile-pairing-design.md`
(ERPLibre root). The user's raw answers: `tasks/2026-12-04-projet1-decisions.md`.

---

## HTTP contract

This section is the only input of the app plan. Everything here is normative.

### Conventions

- `{url}`: the server base URL, no trailing slash (`https://odoo.example.org`).
- Request bodies are JSON objects, `Content-Type: application/json`. Unknown fields
  are ignored. Strings are trimmed by the server before validation.
- Every response of the routes below, success or error, is
  `Content-Type: application/json; charset=utf-8` with `Cache-Control: no-store`.
- Datetimes are UTC strings `YYYY-MM-DDTHH:MM:SSZ` (`2027-01-03T12:00:00Z`).
- Success bodies carry `"ok": true`. Error bodies are exactly:
  `{"ok": false, "error": <code>, "message": <string>}`, plus the extra fields
  listed for that code. `message` is English, for logs only: the app shows its own
  text, chosen by `error`.
- A response whose body is not JSON with an `ok` key (HTML 404, 405, 500 page) is not
  part of this contract: a non-JSON 404 means the module is absent or the request did
  not reach the database (see Database binding); any other non-JSON status is a
  transient server failure.
- No route ever returns, logs or echoes a password, a TOTP code or a pairing code. A
  key appears only in the `credentials.key` field of a success.

### Database binding

Odoo serves a module's route only when the request resolves to a database: one
database on the server, a host-based `dbfilter`, or a session cookie bound to one.
Every pairing call therefore follows this procedure:

1. Send the call with the `session_id` cookie held for `{url}`, if any.
2. If the answer is a non-JSON 404, or `database_mismatch`: send
   `GET {url}/web/login?db={db}` (percent-encoded, redirects not followed), keep the
   `session_id` cookie from its `Set-Cookie`, and retry the call once with it.
3. Still a non-JSON 404: the module is not installed on that database; still
   `database_mismatch`: the server's `dbfilter` refuses that database for this host.

The key-mode RPC (`/jsonrpc`) carries the database in its arguments and needs no
binding.

### Error codes

| `error` | HTTP | Extra fields | Meaning |
|---|---|---|---|
| `bad_request` | 400 | `field` (string, the first bad field; `"body"` when the body is not a JSON object) | missing field, wrong type, length or format |
| `database_mismatch` | 409 | `database` (string, the database the request reached) | the request did not reach `db` |
| `code_invalid` | 401 | | pairing code unknown, already used or expired |
| `credentials_invalid` | 401 | | wrong login or password, or (renew) a user other than the device's |
| `totp_required` | 401 | `mfa_type` (`"totp"` or `"totp_mail"`) | the user has 2FA: send `totp_code` |
| `totp_invalid` | 401 | | wrong or stale 6-digit code |
| `mfa_unsupported` | 403 | `mfa_type` (string) | the user's 2FA kind cannot pair here (email 2FA without the bridge or its setting) |
| `user_not_allowed` | 403 | | the user is not an internal user (renew: the device's user is archived or no longer internal; not counted as a failure) |
| `hardware_blocked` | 403 | | `pair/login` from a phone whose `hardware_id` belongs to a revoked device (setting on) |
| `device_unknown` | 404 | | no device with that `device_uuid` |
| `device_revoked` | 403 | | the device is revoked; only a new pairing helps |
| `key_invalid` | 401 | | the key is not this device's current, unexpired key |
| `reconfirm_required` | 403 | `reconfirm_deadline` (datetime) | the re-confirmation period is over: renew with the password, or pair again |
| `rate_limited` | 429 | `retry_after` (int, seconds, 1 to 3600) | too many failures; header `Retry-After` carries the same value |
| `mail_unavailable` | 409 | | (bridge) the user has no email address or the mail could not be sent |

Rate limits: per client IP, 10 failures in 15 minutes; per subject (the login for
`login` and `mail_code`, the `device_uuid` for `renew`), 5 failures in 15 minutes;
and per user, 5 wrong 2FA codes (`totp_invalid`) in 15 minutes, whichever route or
device sent them (the user subject is checked once the password matched, so
`rate_limited` also comes from `login`, `renew` in password mode and `mail_code`
after `credentials_invalid`, while that budget is spent). Subjects are namespaced
per kind (login, device, user), so a typed login can never address the budget of a
device or of a user.
Failures counted: `code_invalid`, `credentials_invalid`, `totp_invalid`,
`hardware_blocked`, `device_unknown`, `device_revoked`, `key_invalid`. The check runs
before any credential is examined, so a correct password is refused while limited.
A request that loses Odoo's serialization retries (concurrent failures on one key)
answers a non-JSON HTTP 500: clients treat it as a transient failure and retry later.

### Field formats (requests)

| Field | Type | Rule |
|---|---|---|
| `db` | string | 1-128 chars |
| `code` | string | exactly 32 chars of `[A-Za-z0-9_-]` |
| `login` | string | 1-256 chars |
| `password` | string | 1-4096 chars, never trimmed |
| `totp_code` | string | exactly 6 digits `^[0-9]{6}$` |
| `key` | string | exactly 40 chars of `[0-9a-f]` |
| `device_uuid` | string | canonical lowercase UUID, 36 chars |
| `device_name` | string | 1-64 chars, optional |
| `phone_model` | string | 1-128 chars, optional |
| `app_version` | string | 1-32 chars, optional |
| `hardware_id` | string | 1-128 chars, optional; an identifier that survives a reinstall (Capacitor `Device.getId().identifier`) |

An optional field sent as `null` or `""` counts as absent.

### QR code

The QR code shown in Odoo encodes one URI, parameters in this order, values
percent-encoded (RFC 3986, space as `%20`):

```
erplibre://pair?v=1&url={url}&db={db}&code={code}&exp={unix_seconds}
```

- `v`: contract version, `1`. The app refuses any other value.
- `url`: Odoo's `web.base.url`.
- `db`: the database name.
- `code`: the one-time code (32 chars `[A-Za-z0-9_-]`), single use, valid 10 minutes.
- `exp`: the code deadline, Unix seconds UTC; for display only, the server decides.

Example: `erplibre://pair?v=1&url=https%3A%2F%2Fodoo.example.org&db=demo_db&code=CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC&exp=1796385600`

The app parses parameters in any order. Nothing else is ever in the QR code.

### `GET {url}/erplibre_mobile/pair/info`

Detection, no authentication, no side effect. Query: `db` (optional; when given and
different from the database reached: `database_mismatch`).

Success 200:

| Field | Type | Value |
|---|---|---|
| `ok` | bool | `true` |
| `module` | string | `"erplibre_mobile_pairing"` |
| `api_version` | int | `1` |
| `odoo_version` | string | `"18.0"` |
| `database` | string | the database reached |
| `features` | object | `{"qr": true, "login": true, "totp_mail": bool}`; `totp_mail` is true when the bridge is installed and its setting is on |
| `key_lifetime_days` | int | the setting, default 30 |
| `reconfirm_days` | int | the setting, default 90 |

Errors: `database_mismatch`.

### `POST {url}/erplibre_mobile/pair/claim`

Trades the QR code for a key.

Request: `db` (required), `code` (required), `device_name`, `phone_model`,
`app_version`, `hardware_id`, `device_uuid` (optional: the uuid of a device this
phone already holds for the same user; when it is that user's active device, that
device is re-paired and the QR's pending device is dropped; otherwise ignored and a
new device is made).

Device name: the name typed in Odoo's QR dialog, else `device_name`, else
`phone_model`, else `"Mobile device"`.

Success 200: the **pairing response** below.

Errors: `bad_request`, `database_mismatch`, `rate_limited`, `code_invalid`,
`user_not_allowed`. The code is consumed by the first claim that reaches it, even
when that claim then fails.

### `POST {url}/erplibre_mobile/pair/login`

Login pairing, and "Switch to an API key" for an existing password record.

Request: `db`, `login`, `password` (required); `totp_code` (required when the user
has 2FA); `device_name`, `phone_model`, `app_version`, `hardware_id`, `device_uuid`
(optional, same meaning as in `claim`).

Device name: `device_name`, else `phone_model`, else `"Mobile device"`.

Check order: `bad_request`, `database_mismatch`, `rate_limited`, `hardware_blocked`,
`credentials_invalid`, `user_not_allowed`, `rate_limited` (the user's 2FA budget),
`mfa_unsupported`, `totp_required`, `totp_invalid`. No device is created before every check passes.

Success 200: the **pairing response**.

### `POST {url}/erplibre_mobile/pair/renew`

Issues a new key for an existing device and deletes the previous one.

Request, key mode: `db`, `device_uuid`, `key`. Password mode: `db`, `device_uuid`,
`login`, `password`, `totp_code` (when the user has 2FA). Key mode applies when `key`
is present. Both modes accept `phone_model` and `app_version` (stored when given).

Check order: `bad_request`, `database_mismatch`, `rate_limited`, `device_unknown`,
`device_revoked`, `user_not_allowed` (both modes: the device's user is archived or no
longer internal); key mode: `reconfirm_required` (deadline passed), `key_invalid`;
password mode: `credentials_invalid` (the login must authenticate as the device's
user), `rate_limited` (the user's 2FA budget), `mfa_unsupported`, `totp_required`, `totp_invalid`.

Password mode resets the re-confirmation period; key mode does not.

Success 200: `{"ok": true, "credentials": {...}}`, the `credentials` object of the
pairing response. Settings are never re-sent: a later change of the Odoo defaults does
not rewrite a paired phone.

### `POST {url}/erplibre_mobile/pair/mail_code` (bridge module only)

Sends the 6-digit email 2FA code ("Send me a code"). Absent (non-JSON 404) without
`erplibre_mobile_pairing_totp_mail`.

Request: `db`, `login`, `password` (required).

Success 200: `{"ok": true}`. The code is valid one hour and is then sent as
`totp_code` to `login` or `renew` (password mode).

Errors: `bad_request`, `database_mismatch`, `rate_limited` (also when Odoo's own
limit of 10 mails per hour is reached; `retry_after` 3600), `credentials_invalid`,
`rate_limited` again once the password matched, while the user's 2FA budget is spent,
`mfa_unsupported` (the user is not on email 2FA, or the setting is off),
`mail_unavailable`.

### Pairing response (claim, login)

```json
{
  "ok": true,
  "application": {
    "url": "https://odoo.example.org",
    "database": "demo_db",
    "username": "jane@example.org",
    "odoo_version": "18.0",
    "device_uuid": "3f0c2a8e-6d1b-4c55-9a47-0b5e2d7c9f10",
    "device_name": "Pixel test",
    "auto_sync": false,
    "poll_interval_minutes": 5,
    "ntfy_url": "",
    "ntfy_topic": "erplibre-q8Zt0bWc3Jm1xYr5Lp2N4a",
    "ntfy_token": ""
  },
  "credentials": {
    "uid": 7,
    "key": "0123456789abcdef0123456789abcdef01234567",
    "key_expiry": "2027-01-03T12:00:00Z",
    "reconfirm_deadline": "2027-03-04T12:00:00Z"
  }
}
```

| Field | Type | App `Application` field | Notes |
|---|---|---|---|
| `application.url` | string | `url` | Odoo's `web.base.url`; the app keeps the URL it reached the server with, and uses this one only when it has none |
| `application.database` | string | `database` | |
| `application.username` | string | `username` | the user's login |
| `application.odoo_version` | string | `odooVersion` | `"18.0"` |
| `application.device_uuid` | string | device id | sent back in `renew`, `ping` and later `device_uuid` fields |
| `application.device_name` | string | device name | |
| `application.auto_sync` | bool | `autoSync` | module default |
| `application.poll_interval_minutes` | int, one of 1, 5, 15, 30 | `pollIntervalMinutes` | module default |
| `application.ntfy_url` | string, may be `""` | `ntfyUrl` | module default |
| `application.ntfy_topic` | string `[A-Za-z0-9_-]{1,64}` | `ntfyTopic` | this device's own topic: prefix + 22 random chars |
| `application.ntfy_token` | string, may be `""` | `ntfyToken` | module default |
| `credentials.uid` | int | uid | first argument after `db` in `execute_kw` |
| `credentials.key` | string, 40 hex | encrypted key | shown once, never again |
| `credentials.key_expiry` | datetime | key expiry | now + key lifetime |
| `credentials.reconfirm_deadline` | datetime | re-confirmation deadline | last confirmation + re-confirmation period |

The app sets auth mode `apikey`. After `claim` it stores no password (it may offer the
chat password); after `login` it stores the password it was given.

### Key-mode RPC and `ping`

Every RPC of the app in key mode (notes sync, NFC contact search, later maps) is:

```
POST {url}/jsonrpc
{"jsonrpc": "2.0", "method": "call", "id": <int>,
 "params": {"service": "object", "method": "execute_kw",
            "args": [<db>, <uid>, <key>, <model>, <method>, <args list>, <kwargs object>]}}
```

A refused key answers HTTP 200 with an `error` object whose `data.name` is
`"odoo.exceptions.AccessDenied"`: the app then renews (below).

The activity ping is such a call, sent once per sync:

- `model` `"erplibre.mobile.device"`, `method` `"mobile_ping"`, args
  `[<device_uuid>]`, kwargs `{"app_version": <string>}` (kwargs may be `{}`).
- `result` for the caller's own device: `{"state": "active", "key_expiry": <datetime>,
  "reconfirm_deadline": <datetime>}`; for any other uuid: `{"state": "unknown"}`.

### Client rules the server relies on

- Renewal, checked at app start and before each sync, on `key_expiry`:
  - less than 5 days left: `renew` in key mode. `reconfirm_required` there: `renew`
    in password mode with the stored password (silent without 2FA; with 2FA, ask the
    code), and without a stored password keep the key until it expires.
  - expired, or `key_invalid`: `renew` in password mode as above; without a stored
    password the record shows "Key expired" and offers a new QR scan and a login.
  - `device_revoked`: stop sync, mark the record revoked, offer to pair again. Never
    re-pair on its own.
- `totp_required` with `mfa_type: "totp_mail"` and `features.totp_mail`: offer "Send
  me a code" (`mail_code`), then resend with `totp_code`.
- The app never sends a key or password anywhere but `{url}`, and never puts either
  in a log.

---

## Global Constraints

- Odoo 18.0 only; all three modules `"version": "18.0.1.0.0"`, `"license": "AGPL-3"`,
  `"author": "TechnoLibre"`, `"website": "https://erplibre.ca"` (as
  `erplibre_mobile_gateway`).
- Repository: `odoo18.0/addons/ERPLibre_erplibre_addons` (own git repo, class
  `erplibre`), branch `dev/mobile_pairing` from `ERPLibre/18.0`. All file paths below
  are relative to that repo; all commands run from the ERPLibre root with
  `A=odoo18.0/addons/ERPLibre_erplibre_addons`.
- Python header of every new `.py`:
  `# © 2026 TechnoLibre (http://www.technolibre.ca)` /
  `# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).`
- Source strings, comments and docstrings in English, ASCII punctuation; French in
  `i18n/fr_CA.po` (as `erplibre_info`). Comments say how the code works; no incident,
  host, database, person or address (`.claude/rules/04-code-conventions.md`).
- Test values are invented: logins `pair_a@example.org`, URLs under `example.org`,
  database `demo_db`, hardware ids `hw-example-*`. Never a real name, host or base.
- Settings (ICP keys, defaults): `erplibre_mobile_pairing.key_lifetime_days` 30
  (7-365: the app renews in key mode when fewer than 5 days are left, so a lifetime
  at or under 5 days would renew at every sync and flush the registry caches each
  time), `erplibre_mobile_pairing.reconfirm_days` 90 (1-3650),
  `erplibre_mobile_pairing.auto_sync` False, `erplibre_mobile_pairing.poll_interval_minutes`
  `"5"` (`1`, `5`, `15`, `30`), `erplibre_mobile_pairing.ntfy_url` `""`,
  `erplibre_mobile_pairing.ntfy_token` `""`, `erplibre_mobile_pairing.ntfy_topic_prefix`
  `"erplibre-"` (`^[A-Za-z0-9_-]{0,32}$`),
  `erplibre_mobile_pairing.revoke_offers_password_reset` False,
  `erplibre_mobile_pairing.block_revoked_hardware` False,
  `erplibre_mobile_pairing.totp_mail_enabled` False (bridge).
- Pairing code: `secrets.token_urlsafe(24)` (32 chars), stored only as its SHA-256
  hex, single use, 10 minutes. Topic suffix: `secrets.token_urlsafe(16)` (22 chars).
  Hardware id and rate-limit subjects stored only as SHA-256 hex.
- Keys are generated with
  `env['res.users.apikeys'].with_user(device.user_id).sudo()._generate(None, name, expiry)`,
  never as the admin or the empty user of an `auth='none'` route. Key name:
  `"ERPLibre mobile: <device name>"`.
- Every removal of a device key (rotation, revocation, expiry, native deletion) is
  followed by `self.env.registry.clear_cache()`.
- Pairing for another user requires `base.group_system`; pairing targets internal
  users only (`user._is_internal()`).
- Datetimes compared in SQL take `fields.Datetime.now()` as a parameter, never SQL
  `now()`, so tests can move time.
- Commits: `[TAG] scope: subject` (English, imperative, <= 72 chars), English body,
  `--- FR ---`, French subject under the same tag, French body, <= 8 lines per
  language, then `Assisted-by: {MODEL}` resolved by the snippet of
  `conf/template_claude_commands_commit.md`. No `Co-authored-by` for an AI, no
  session trailer. Each commit stages by name exactly the files of its task's
  **Files** block, never `git add -A`; Task 1 shows the full message layout, later
  tasks give the subject and what the body says.
- Test run (first time per task, then `-u` instead of `-i` on the same base):
  `./odoo_bin.sh db drop --if-exists test_mobile_pairing && ./test.sh -d test_mobile_pairing --db-filter test_mobile_pairing -i erplibre_mobile_pairing --test-tags /erplibre_mobile_pairing:<Class>`;
  passes when the log ends with `0 failed, 0 error(s) of N tests` and N counts the
  tests of the class.
- Every test class is `@tagged("post_install", "-at_install")`: at install time the
  module's routes are not served yet. Every task that adds a `tests/test_*.py` imports
  it in `tests/__init__.py` and stages that file with its own.

## Review Focus

1. **Key deleted from Odoo's own "API Keys" list** - the user expects the phone to be
   cut off and the device shown as revoked, not silently re-keyed by the stored
   password. Test: `test_native_key_delete_revokes_device` (Task 2).
2. **`auth_totp.device` shares the `res.users.apikeys` class** - `_inherit` copies the
   `unlink` override onto the trusted-browser model, whose ids collide with API key
   ids; deleting a trusted browser must never revoke a phone. Test:
   `test_totp_device_unlink_leaves_devices` (Task 2).
3. **A key cached by a worker** - a key used once, then revoked or rotated, must be
   refused on the very next RPC. Tests: `test_xmlrpc_key_refused_after_revoke`,
   `test_xmlrpc_rotated_key_refused` (Task 2).
4. **A transient wizard created over RPC with someone else's `user_id`** - a non-admin
   must not get a QR code for another user by skipping the button. Test:
   `test_wizard_rpc_other_user_refused` (Task 3).
5. **A password typed into the login field** - attempt rows and logs must hold neither
   the login in clear nor any password, key or code. Tests:
   `test_attempt_subject_is_hashed`, `test_login_logs_no_secret` (Task 5).
6. **A write rolled back after the hook ran** - the phones must hear nothing, and a
   ntfy server that hangs or refuses must not fail the user's save. Tests:
   `test_rollback_publishes_nothing`, `test_publish_failure_never_raises` (Task 9).

---

## File structure

`erplibre_mobile_pairing/`

| File | Responsibility |
|---|---|
| `__init__.py`, `__manifest__.py` | module declaration |
| `const.py` | ICP keys, defaults, bounds, durations, rate-limit values, regexes |
| `exceptions.py` | `ERRORS` table and `PairingError`, shared by models and controllers |
| `tools.py` | pure helpers: `hash_secret`, `new_code`, `new_topic`, `build_pairing_uri`, `to_iso`; `ntfy_publish` (the one outgoing HTTP call) |
| `models/erplibre_mobile_device.py` | device model: settings reader, pending code, pairing, key lifecycle, revoke, ping, cron, autovacuum, post-commit ntfy queue |
| `models/erplibre_mobile_pairing_attempt.py` | failure log and rate limit |
| `models/res_users.py` | device one2many, pair action, password check, MFA hooks, feature hook |
| `models/res_users_apikeys.py` | `unlink` override: native deletion revokes the device, clears the cache |
| `models/res_config_settings.py` | settings fields and bounds |
| `wizard/erplibre_mobile_pairing_wizard.py` + `_views.xml` | QR dialog |
| `wizard/erplibre_mobile_device_revoke_wizard.py` + `_views.xml` | revoke dialog |
| `controllers/main.py` | the four routes and their JSON helpers |
| `views/erplibre_mobile_device_views.xml` | list, form, search, action, menu |
| `views/res_users_views.xml` | device block in My profile › Account Security and on the user form |
| `views/res_config_settings_views.xml` | "ERPLibre Mobile" settings app |
| `security/erplibre_mobile_pairing_security.xml`, `security/ir.model.access.csv` | record rules, ACL |
| `data/ir_cron_data.xml` | key expiry cron |
| `i18n/erplibre_mobile_pairing.pot`, `i18n/fr_CA.po` | translations |
| `readme/DESCRIPTION.md`, `readme/CONFIGURE.md`, `readme/USAGE.md` | module readme fragments |
| `tests/common.py`, `tests/test_*.py` | tests |

`erplibre_mobile_pairing_totp_mail/`: `__init__.py`, `__manifest__.py`,
`models/res_users.py`, `models/res_config_settings.py`, `controllers/main.py`,
`views/res_config_settings_views.xml`, `i18n/*`, `readme/DESCRIPTION.md`,
`tests/__init__.py`, `tests/test_totp_mail.py`.

`erplibre_mobile_pairing_project/`: `__init__.py`, `__manifest__.py`,
`models/__init__.py`, `models/project_task.py` (note owners; create, write and unlink
call the device helper), `readme/DESCRIPTION.md`, `tests/__init__.py`,
`tests/test_note_signal.py`. No `i18n/`: no translatable string.

Repo root: `README.base.md` (one row per module), regenerated `README.md`,
`README.fr.md`.

---

### Task 1: Module skeleton, device model, settings, access rules

**Files:**
- Create: `erplibre_mobile_pairing/__init__.py`, `__manifest__.py`, `const.py`,
  `models/__init__.py`, `models/erplibre_mobile_device.py`,
  `models/res_config_settings.py`, `views/res_config_settings_views.xml`,
  `security/erplibre_mobile_pairing_security.xml`, `security/ir.model.access.csv`
- Test: `erplibre_mobile_pairing/tests/__init__.py`, `tests/common.py`,
  `tests/test_device_access.py`

**Interfaces:**
- Produces: model `erplibre.mobile.device` with fields `name` (Char, required),
  `user_id` (M2O `res.users`, required, index, `ondelete='cascade'`), `state`
  (Selection `pending`/`active`/`revoked`, required, default `pending`, index),
  `device_uuid` (Char, required, default `str(uuid.uuid4())`, `copy=False`, unique SQL
  constraint `device_uuid_unique`), `paired_at`, `confirmed_at`, `key_expiry`,
  `last_activity`, `revoked_at` (Datetime), `phone_model`, `app_version`,
  `ntfy_topic` (Char), `apikey_id` (M2O `res.users.apikeys`, readonly; Odoo creates no
  FK to this `_auto=False` table, so readers always go through `.exists()`),
  `code_hash` (Char, index, `groups=fields.NO_ACCESS`), `code_deadline` (Datetime),
  `hardware_hash` (Char, index, `groups=fields.NO_ACCESS`), `reconfirm_deadline`
  (Datetime, computed, not stored: `confirmed_at + reconfirm_days`). `_order =
  "paired_at desc, id desc"`.
- Produces: `@api.model _get_pairing_settings(self) -> dict` with keys
  `key_lifetime_days`, `reconfirm_days`, `auto_sync`, `poll_interval_minutes` (int),
  `ntfy_url`, `ntfy_token`, `ntfy_topic_prefix`, `revoke_offers_password_reset`,
  `block_revoked_hardware`; an unparsable stored value falls back to the default.
- Produces: `const.py` names `ICP_PREFIX`, `DEFAULTS` (dict keyed as above),
  `KEY_LIFETIME_BOUNDS = (7, 365)`, `RECONFIRM_BOUNDS = (1, 3650)`,
  `POLL_INTERVALS = ("1", "5", "15", "30")`, `TOPIC_PREFIX_RE`, `CODE_VALIDITY =
  timedelta(minutes=10)`, `RATE_WINDOW_SECONDS = 900`, `RATE_MAX_PER_IP = 10`,
  `RATE_MAX_PER_SUBJECT = 5`, `DEFAULT_DEVICE_NAME = "Mobile device"`, `API_VERSION = 1`.

- [ ] **Step 1: Create the branch**

```bash
git -C $A fetch ERPLibre && git -C $A switch -c dev/mobile_pairing ERPLibre/18.0
```
Expected: `Switched to a new branch 'dev/mobile_pairing'`.

- [ ] **Step 2: Write the failing tests**

`tests/common.py`: `PairingSetupMixin` whose classmethod `_setup_pairing(cls)`
(called from `setUpClass`) creates
`user_a`, `user_b` (internal, logins `pair_a@example.org`, `pair_b@example.org`,
passwords `Pair-A-example-1`, `Pair-B-example-2`), `user_portal` (`base.group_portal`,
`pair_portal@example.org`), takes `admin = env.ref("base.user_admin")`, and sets ICP
`base.login_cooldown_after` to `0` (Odoo's in-memory login cooldown would otherwise
leak between tests), and helper `_device(user, state="active", **vals)` that creates
a device in sudo; `PairingCommon(PairingSetupMixin, TransactionCase)` uses it.

`tests/test_device_access.py`, class `TestDeviceAccess(PairingCommon)`,
`@tagged("post_install", "-at_install")`:

```python
def test_settings_defaults(self):
    self.assertEqual(self.env["erplibre.mobile.device"]._get_pairing_settings(), {
        "key_lifetime_days": 30, "reconfirm_days": 90, "auto_sync": False,
        "poll_interval_minutes": 5, "ntfy_url": "", "ntfy_token": "",
        "ntfy_topic_prefix": "erplibre-", "revoke_offers_password_reset": False,
        "block_revoked_hardware": False})

def test_settings_roundtrip(self):
    # res.config.settings create + execute() with lifetime 45, reconfirm 120,
    # auto_sync True, interval "15", ntfy_url "https://ntfy.example.org",
    # token "tk_example", prefix "demo-", both security options True
    # -> _get_pairing_settings() returns exactly those values (interval 15 as int)

def test_settings_bounds(self):
    # each of: lifetime 0, lifetime 366, reconfirm 0, prefix "bad prefix!",
    # ntfy_url "ftp://ntfy.example.org" -> execute() raises ValidationError
```

Also: `test_user_sees_only_own_devices` (`Device.with_user(user_a).search([])` equals
the device of `user_a` only), `test_admin_sees_all` (both devices),
`test_user_cannot_write_create_unlink` (each raises `AccessError` as `user_a` on own
device), `test_code_hash_not_readable` (`device.with_user(user_a).read(["code_hash"])`
raises `AccessError`), `test_device_uuid_unique` (duplicate uuid raises
`IntegrityError` under `mute_logger("odoo.sql_db")`),
`test_reconfirm_deadline` (`confirmed_at` 2026-12-04 12:00 -> deadline
2027-03-04 12:00).

- [ ] **Step 3: Run the tests, expect failure**

Run the test command with `-i erplibre_mobile_pairing --test-tags /erplibre_mobile_pairing:TestDeviceAccess`.
Expected: the module is not found / install fails.

- [ ] **Step 4: Implement**

- `__manifest__.py`: `depends` `["base_setup", "auth_totp", "auth_signup"]`, `category`
  `"Technical"`, `data` in order: security XML, ACL CSV, settings view.
  `installable` True, `application` False.
- `security/erplibre_mobile_pairing_security.xml`: rule `rule_device_own` (groups
  `base.group_user`, domain `[('user_id', '=', user.id)]`), rule `rule_device_all`
  (groups `base.group_system`, `[(1, '=', 1)]`).
- `security/ir.model.access.csv`: `access_device_user` (`base.group_user`, 1,0,0,0),
  `access_device_system` (`base.group_system`, 1,1,0,1). Every mutation by a user
  goes through a method that checks ownership and then uses `sudo()`.
- `models/res_config_settings.py`: fields `erplibre_mobile_key_lifetime_days`,
  `erplibre_mobile_reconfirm_days` (Integer), `erplibre_mobile_auto_sync` (Boolean),
  `erplibre_mobile_poll_interval` (Selection over `POLL_INTERVALS`, labels
  "1 minute" ... "30 minutes"), `erplibre_mobile_ntfy_url`, `erplibre_mobile_ntfy_token`,
  `erplibre_mobile_ntfy_topic_prefix` (Char), `erplibre_mobile_revoke_offers_password_reset`,
  `erplibre_mobile_block_revoked_hardware` (Boolean), each with its
  `config_parameter` and default from `DEFAULTS`; `set_values()` validates the bounds,
  the prefix regex and an `http://`/`https://` ntfy URL before `super()`, raising
  `ValidationError`.
- `views/res_config_settings_views.xml`: inherit `base.res_config_settings_view_form`,
  xpath `//form` inside, `<app string="ERPLibre Mobile" name="erplibre_mobile_pairing">`
  with blocks `erplibre_mobile_pairing_keys` (lifetime, reconfirm),
  `erplibre_mobile_pairing_sync` (auto-sync, interval), `erplibre_mobile_pairing_ntfy`
  (URL, token with `password="True"`, prefix), `erplibre_mobile_pairing_security`
  (the two security options). The bridge anchors on the last block's `name`.

- [ ] **Step 5: Run the tests, expect pass**

Same command. Expected: `0 failed, 0 error(s) of 9 tests`.

- [ ] **Step 6: Commit**

```bash
git -C $A add erplibre_mobile_pairing/__init__.py erplibre_mobile_pairing/__manifest__.py \
  erplibre_mobile_pairing/const.py erplibre_mobile_pairing/models \
  erplibre_mobile_pairing/views/res_config_settings_views.xml erplibre_mobile_pairing/security \
  erplibre_mobile_pairing/tests
git -C $A commit -F- <<'EOF'
[ADD] erplibre_mobile_pairing: device model, settings, access rules

The mobile app needs one record per paired phone that only its owner and
an administrator can read, and never write directly: state changes go
through checked methods. Key lifetime, re-confirmation period and the
sync and ntfy defaults are module settings with bounds.

--- FR ---

[ADD] erplibre_mobile_pairing: modèle d'appareil, réglages, droits d'accès

L'app mobile a besoin d'une fiche par téléphone apparié, lisible par son
seul propriétaire et par un administrateur, jamais modifiable directement :
l'état change par des méthodes qui vérifient. Durée de la clé, période de
re-confirmation et défauts de synchro et ntfy sont des réglages bornés.

Assisted-by: {MODEL}
EOF
```

---

### Task 2: Key lifecycle (issue, check, rotate, revoke, expire, native deletion)

**Files:**
- Modify: `erplibre_mobile_pairing/models/erplibre_mobile_device.py`,
  `models/__init__.py`, `__manifest__.py` (add `data/ir_cron_data.xml`)
- Create: `erplibre_mobile_pairing/models/res_users_apikeys.py`,
  `data/ir_cron_data.xml`
- Test: `erplibre_mobile_pairing/tests/test_device_keys.py`; `tests/common.py` gains
  `PairingHttpCase`

**Interfaces:**
- Consumes: Task 1 model and settings.
- Produces on `erplibre.mobile.device` (all private, all callable on any env, they
  sudo internally where needed):
  - `_issue_key(self) -> str`: `ensure_one`; drops the current key (`_drop_key`),
    generates a global key (scope `None`) as the device's user (Global Constraints),
    finds its row by `SELECT id FROM res_users_apikeys WHERE user_id=%s AND index=%s
    ORDER BY id DESC LIMIT 1` (index = `key[:8]`), writes `apikey_id` and
    `key_expiry = now + key_lifetime_days`; returns the 40-hex key.
  - `_check_key(self, key: str) -> bool`: `ensure_one`; reads the hashed `key` column
    of `apikey_id` only (`SELECT key FROM res_users_apikeys WHERE id=%s AND user_id=%s
    AND (expiration_date IS NULL OR expiration_date >= %s)`, now as parameter), then
    `KEY_CRYPT_CONTEXT.verify(key, hashed)` (from `odoo.addons.base.models.res_users`).
    A key of another device of the same user is refused.
  - `_drop_key(self) -> None`: removes `apikey_id.exists()` through
    `with_context(erplibre_mobile_pairing_key_rotation=True).sudo()._remove()`, sets
    `apikey_id` False, clears the registry cache. Device state unchanged.
  - `_revoke(self) -> None`: writes `state='revoked'`, `revoked_at=now`, clears
    `code_hash`, then `_drop_key()`.
  - `_cron_expire_keys(self) -> None`: `_drop_key()` on active devices whose
    `key_expiry <= now` and `apikey_id` is set.
- Produces on `res.users.apikeys`: `unlink()` override. Only when
  `self._name == "res.users.apikeys"` and the rotation context key is absent: active
  devices whose `apikey_id` is in `self.ids` get `state='revoked'`, `revoked_at`,
  `apikey_id=False` before `super().unlink()`. Always (same `_name` guard) clears the
  registry cache after `super()`.
- Produces: cron `ir_cron_erplibre_mobile_expire_keys`, `model._cron_expire_keys()`,
  every 15 minutes, `base.user_root`, no `noupdate`.

- [ ] **Step 1: Write the failing tests**

`tests/common.py`: `PairingHttpCase(PairingSetupMixin, HttpCase)` with `setUp`
calling `self.authenticate(None, None)` (binds the session cookie to the test
database, the app's Database binding step), `_post(route, payload) -> Response` via
`self.opener.post(self.base_url() + route, json=payload, timeout=12)`, and
`_post_raw(route, data: bytes)`.

`tests/test_device_keys.py`, class `TestDeviceKeys(PairingHttpCase)` (`HttpCase`
for `self.xmlrpc_object`), `device_a` an active device of `user_a`:

```python
def test_issue_key_belongs_to_device_user(self):
    key = self.device_a._issue_key()
    self.assertRegex(key, r"^[0-9a-f]{40}$")
    self.assertEqual(self.device_a.apikey_id.user_id, self.user_a)
    self.assertFalse(self.device_a.apikey_id.scope)
    self.assertEqual(self.device_a.apikey_id.expiration_date, self.device_a.key_expiry)
    # key_expiry within 60 s of now + 30 days

def test_issue_key_as_admin_targets_user(self):
    self.device_a.with_user(self.admin)._issue_key()
    self.assertEqual(self.device_a.apikey_id.user_id, self.user_a)
```

Also: `test_check_key` (true for the key; false for `"0" * 40`, for the key of a second
device of `user_a`, and after `UPDATE res_users_apikeys SET expiration_date` to one
minute ago), `test_issue_key_replaces_previous` (first row no longer `exists()`,
`_check_key(first)` false, state still `active`), `test_xmlrpc_key_refused_after_revoke`
(`execute_kw(db, uid, key, "res.users", "read", [[uid]], {"fields": ["login"]})`
succeeds, then `_revoke()`, then the same call raises `xmlrpc.client.Fault`),
`test_xmlrpc_rotated_key_refused` (same with `_issue_key()` instead of `_revoke()`,
old key refused, new key accepted), `test_revoke` (state `revoked`, `revoked_at` set,
key row gone), `test_native_key_delete_revokes_device`
(`device.apikey_id.with_user(user_a)._remove()` -> state `revoked`, `apikey_id`
empty), `test_totp_device_unlink_leaves_devices` (insert by SQL a row into
`auth_totp_device` with `id = device_a.apikey_id.id`, then
`env["auth_totp.device"].browse(that_id).sudo().unlink()` -> device still `active`,
`_check_key` still true), `test_cron_expire_keys` (one `execute_kw` with the key
succeeds, then `key_expiry` and the row's `expiration_date` are set in the past ->
after `_cron_expire_keys()` the row is gone, `apikey_id` empty, state `active`, and the
same `execute_kw` raises `xmlrpc.client.Fault`: the cron cleared the cache).

- [ ] **Step 2: Run, expect failure**

`-u erplibre_mobile_pairing --test-tags /erplibre_mobile_pairing:TestDeviceKeys`.
Expected: `AttributeError` on `_issue_key`.

- [ ] **Step 3: Implement the interfaces above**

Comment on the `with_user(...).sudo()` call: `_generate` writes the key for
`env.user` and checks the duration against that user's groups unless in sudo. Comment
on each `clear_cache()`: `res.users.check` caches `(uid, password)` per worker.

- [ ] **Step 4: Run, expect pass**

Expected: `0 failed, 0 error(s) of 10 tests`.

- [ ] **Step 5: Commit**

Subject `[ADD] erplibre_mobile_pairing: per-device API key issue, rotation, revoke`.
Body (EN then FR, <= 8 lines each): keys are generated as the device's user in sudo,
since `_generate` gives the key to `env.user` and caps a non-admin at one day; every
removal clears the registry cache because `res.users.check` keeps accepting a deleted
key in a worker that cached it; deleting the key from Odoo's own list revokes the
device; expiry is enforced by a 15-minute cron.

---

### Task 3: Pending pairing code and the QR dialog

**Files:**
- Create: `erplibre_mobile_pairing/tools.py`, `models/res_users.py`,
  `wizard/__init__.py`, `wizard/erplibre_mobile_pairing_wizard.py`,
  `wizard/erplibre_mobile_pairing_wizard_views.xml`
- Modify: `erplibre_mobile_pairing/__init__.py`, `models/__init__.py`,
  `models/erplibre_mobile_device.py`, `security/ir.model.access.csv`, `__manifest__.py`
- Test: `erplibre_mobile_pairing/tests/test_pairing_wizard.py`

**Interfaces:**
- Produces in `tools.py`: `hash_secret(value: str) -> str` (SHA-256 hex),
  `new_code() -> str`, `new_topic(prefix: str) -> str`,
  `build_pairing_uri(url: str, db: str, code: str, deadline: datetime) -> str`
  (`urlencode` of `v, url, db, code, exp` with `quote_via=quote`),
  `to_iso(dt) -> str | None` (`"%Y-%m-%dT%H:%M:%SZ"`, falsy -> `None`).
- Produces on `erplibre.mobile.device`:
  - `@api.model _create_pending(self, user, name=False) -> tuple` returns
    `(device, code)`; device `state='pending'`, `code_hash=hash_secret(code)`,
    `code_deadline=now + CODE_VALIDITY`, `name = name or DEFAULT_DEVICE_NAME`, and a
    boolean `name_from_odoo` (stored, default False) set when `name` was given.
  - `@api.model _consume_code(self, code: str) -> recordset`: flush the model, then
    `UPDATE erplibre_mobile_device SET code_hash = NULL WHERE code_hash = %s AND state
    = 'pending' AND code_deadline >= %s RETURNING id`, invalidate the model, return the
    browsed device (empty when nothing matched). The single UPDATE is what makes the
    code single use under concurrent claims.
- Produces on `res.users`: `erplibre_mobile_device_ids` (One2many `user_id`), added to
  `SELF_READABLE_FIELDS`; `action_erplibre_mobile_pair(self)` decorated
  `@check_identity` (import from `odoo.addons.base.models.res_users`), returning
  `self._erplibre_mobile_open_pairing_wizard()`;
  `_erplibre_mobile_check_can_pair(self) -> None` (`ensure_one`; `AccessError` unless
  `self == env.user` or `env.user._is_system()`; `UserError` unless
  `self._is_internal()` and active); `_erplibre_mobile_open_pairing_wizard(self) ->
  dict` (checks, creates the wizard, returns its `ir.actions.act_window`,
  `target='new'`).
- Produces: transient `erplibre.mobile.pairing.wizard`: `user_id` (M2O, required,
  readonly), `device_name` (Char), `state` (`name`/`qr`, default `name`),
  `device_id` (M2O device, readonly), `code_deadline` (related
  `device_id.code_deadline`), `qr_image` (Binary, `attachment=False`).
  `action_show_qr(self) -> dict`: re-runs `user_id._erplibre_mobile_check_can_pair()`
  as the current user, `_create_pending` in sudo, QR PNG from
  `env["ir.actions.report"].barcode("QR", uri, width=300, height=300)` with
  `uri = build_pairing_uri(self.get_base_url(), self.env.cr.dbname, code, deadline)`,
  `state='qr'`, returns the reopened wizard action. The code itself is never stored.
  `action_done(self) -> dict`: clears `qr_image`, closes.
- ACL: wizard rows for `base.group_user` (1,1,1,0).

- [ ] **Step 1: Write the failing tests**

`tests/test_pairing_wizard.py`, classes `TestPairingTools(TransactionCase)` and
`TestPairingWizard(PairingCommon)`:

```python
def test_build_pairing_uri(self):
    self.assertEqual(
        build_pairing_uri("https://odoo.example.org", "demo_db", "C" * 32,
                          datetime(2026, 12, 4, 12, 0, 0)),
        "erplibre://pair?v=1&url=https%3A%2F%2Fodoo.example.org&db=demo_db"
        "&code=" + "C" * 32 + "&exp=1796385600")

def test_new_code_and_topic(self):
    self.assertRegex(new_code(), r"^[A-Za-z0-9_-]{32}$")
    self.assertNotEqual(new_code(), new_code())
    self.assertRegex(new_topic("erplibre-"), r"^erplibre-[A-Za-z0-9_-]{22}$")

def test_to_iso(self):
    self.assertEqual(to_iso(datetime(2026, 12, 4, 12, 0, 0)), "2026-12-04T12:00:00Z")
    self.assertIsNone(to_iso(False))
```

Also: `test_create_pending` (state, hash equals `hash_secret(code)`, the code string
appears in no stored value of `device.sudo().read()[0]`, deadline within 60 s of now +
10 min), `test_consume_code_single_use` (first call returns the device, second empty),
`test_consume_code_expired` (deadline one minute ago -> empty),
`test_consume_code_unknown` (empty), `test_user_pairs_self` (as `user_a`: open, then
`action_show_qr()` -> `state == "qr"`, `base64.b64decode(qr_image)[:8] ==
b"\x89PNG\r\n\x1a\n"`, one pending device of `user_a`), `test_user_cannot_pair_other`
(`user_b.with_user(user_a)._erplibre_mobile_open_pairing_wizard()` raises
`AccessError`), `test_wizard_rpc_other_user_refused` (wizard created as `user_a` with
`user_id = user_b`, `action_show_qr()` raises `AccessError`, no device created),
`test_admin_pairs_other` (as `admin`, device of `user_b`), `test_share_user_refused`
(target `user_portal` -> `UserError`), `test_pair_action_checks_identity`
(`getattr(type(self.env["res.users"]).action_erplibre_mobile_pair,
"__has_check_identity", False)` is true), `test_done_clears_qr`.

- [ ] **Step 2: Run, expect failure** (`--test-tags /erplibre_mobile_pairing:TestPairingTools,/erplibre_mobile_pairing:TestPairingWizard`; `ImportError` on `tools`).

- [ ] **Step 3: Implement the interfaces above.** Wizard form view: `state == 'name'`
  shows `device_name` and a "Show QR code" button; `state == 'qr'` shows `qr_image`
  (`widget="image"`), `code_deadline`, the line "Scan this code with the ERPLibre app
  before the deadline. It works once." and a "Done" button.

- [ ] **Step 4: Run, expect pass** (`0 failed, 0 error(s) of 14 tests`).

- [ ] **Step 5: Commit**

Subject `[ADD] erplibre_mobile_pairing: one-time QR pairing code and dialog`. Body:
the code is stored only hashed and consumed by one UPDATE so two scans cannot both
win; the dialog re-checks who may pair for whom, since a transient record can be
created over RPC with any user; pairing sits behind Odoo's identity check like its
own API key wizard.

---

### Task 4: JSON routes `info` and `claim`, rate limit

**Files:**
- Create: `erplibre_mobile_pairing/controllers/__init__.py`, `controllers/main.py`,
  `exceptions.py`, `models/erplibre_mobile_pairing_attempt.py`
- Modify: `erplibre_mobile_pairing/__init__.py`, `models/__init__.py`,
  `models/erplibre_mobile_device.py`, `models/res_users.py`,
  `security/ir.model.access.csv`
- Test: `erplibre_mobile_pairing/tests/test_route_claim.py`

**Interfaces:**
- Produces: model `erplibre.mobile.pairing.attempt` (`ip` Char index, `subject` Char
  index (SHA-256 hex or False), `route` Char); `@api.model _retry_after(self, ip,
  subject=False) -> int` (0 when allowed; else the seconds, rounded up, until the
  oldest counted failure leaves the window: 1 to 900); `@api.model _record_failure(self, ip, subject,
  route) -> None`; `@api.autovacuum _gc_attempts` (rows older than one day). ACL: no
  row (sudo only).
- Produces on `res.users`: `@api.model _erplibre_mobile_pairing_features(self) ->
  dict` returning `{"qr": True, "login": True, "totp_mail": False}` (the bridge
  overrides it).
- Produces on `erplibre.mobile.device`:
  - `@api.model _pair(self, user, values: dict, pending=None) -> tuple` returns
    `(device, key)`. `values` keys: `device_name`, `phone_model`, `app_version`,
    `hardware_id`, `device_uuid`. Reuses `user`'s active device with
    `values["device_uuid"]` (then unlinks `pending`), else activates `pending`, else
    creates one. Activation sets `state='active'`, `paired_at`, `confirmed_at`,
    `last_activity` to now, `phone_model`, `app_version`,
    `hardware_hash=hash_secret(hardware_id)` when given, `ntfy_topic` when empty
    (`new_topic(prefix)`), and the name rule of the contract (`name_from_odoo` wins).
    Ends with `_issue_key()`.
  - `_credentials_payload(self, key) -> dict` and `_pairing_payload(self, key) ->
    dict`: exactly the contract's `credentials` and full pairing response, minus
    `ok`.
- Produces in `controllers/main.py`, class `ErplibreMobilePairingController`:
  - `exceptions.py`: `ERRORS = {code: (status, counted)}` matching the contract
    table and its counted-failure list; `class PairingError(Exception)` with `code`,
    `extra` (dict). Models raise it too (Task 5).
  - `_json_body(self) -> dict` (`bad_request`, `field="body"`), `_field(self, body,
    name, required=False) -> str | None` (validates against the contract's format
    table with a `FIELD_RULES` dict of regex and max length), `_check_db(self, db)`,
    `_reply(self, data: dict, status=200)` (adds `Cache-Control: no-store`),
    `_error(self, err: PairingError, ip, subject, route)` (records a counted failure,
    builds the body, adds `Retry-After` for 429), `_rate(self, ip, subject)`.
  - routes `@http.route("/erplibre_mobile/pair/info", type="http", auth="none",
    methods=["GET"], csrf=False, readonly=True)` and
    `@http.route("/erplibre_mobile/pair/claim", type="http", auth="none",
    methods=["POST"], csrf=False)`. Each works on `request.env(user=SUPERUSER_ID)`
    (an `auth='none'` request has no user; the superuser gives records a real
    `create_uid`), catches `PairingError` only, and logs `device_uuid`, user id and
    error code, nothing else.

- [ ] **Step 1: Write the failing tests**

`tests/test_route_claim.py`, class `TestRouteClaim(PairingHttpCase)`:

```python
def test_info(self):
    res = self.url_open("/erplibre_mobile/pair/info")
    self.assertEqual(res.status_code, 200)
    self.assertEqual(res.headers["Cache-Control"], "no-store")
    self.assertEqual(res.json(), {
        "ok": True, "module": "erplibre_mobile_pairing", "api_version": 1,
        "odoo_version": "18.0", "database": self.env.cr.dbname,
        "features": {"qr": True, "login": True, "totp_mail": False},
        "key_lifetime_days": 30, "reconfirm_days": 90})

def test_claim_success(self):
    device, code = Device._create_pending(self.user_a)
    res = self._post(CLAIM, {"db": db, "code": code, "device_name": "Pixel test",
        "phone_model": "Pixel 9", "app_version": "1.2.3", "hardware_id": "hw-example-1"})
    body = res.json()
    self.assertEqual(res.status_code, 200)
    self.assertEqual(res.headers["Cache-Control"], "no-store")
    self.assertEqual(set(body["application"]), {"url", "database", "username",
        "odoo_version", "device_uuid", "device_name", "auto_sync",
        "poll_interval_minutes", "ntfy_url", "ntfy_topic", "ntfy_token"})
    self.assertEqual(set(body["credentials"]), {"uid", "key", "key_expiry",
        "reconfirm_deadline"})
    self.assertEqual(body["credentials"]["uid"], self.user_a.id)
    self.assertEqual(body["application"]["device_name"], "Pixel test")
    self.assertRegex(body["application"]["ntfy_topic"], r"^erplibre-[A-Za-z0-9_-]{22}$")
    # device active, phone_model "Pixel 9", app_version "1.2.3",
    # sudo hardware_hash == hash_secret("hw-example-1"), _check_key(key) true,
    # apikey_id.user_id == user_a (generated as the target, not the route's superuser)
```

Also: `test_info_db_mismatch` (`?db=other_demo_db` -> 409, `database` equals the test
db), `test_claim_name_from_odoo_wins` (pending named "Office phone" -> that name),
`test_claim_code_reuse` (second claim -> 401 `code_invalid`), `test_claim_expired` (->
401 `code_invalid`), `test_claim_bad_request` (body `b"not json"` -> 400 `field ==
"body"`; no `code` -> `field == "code"`; 31-char code -> `field == "code"`),
`test_claim_rate_limited_per_ip` (10 unknown codes -> 401 each, 11th -> 429,
`1 <= retry_after <= 900`, header `Retry-After` equal), `test_claim_reuses_device`
(active device of `user_a` with uuid U + pending -> response uuid U, pending record
gone, `user_a` still has one device), `test_claim_other_user_uuid_ignored` (uuid of
`user_b`'s device -> a new device of `user_a`), `test_claim_share_user` (pending for
`user_portal` made in sudo -> 403 `user_not_allowed`), `test_claim_no_secret_echo`
(inside `self.assertLogs("odoo", level="DEBUG")`: a success then a reuse; the code
string is absent from every response text and from the logs, the key from the logs).

- [ ] **Step 2: Run, expect failure** (`:TestRouteClaim`; 404 on the routes).

- [ ] **Step 3: Implement the interfaces above.** Claim flow: body, `db`, rate
  (subject False), `_consume_code` (empty -> `code_invalid`), user internal and active
  (else `user_not_allowed`), `_pair(user, values, pending=device)`, reply.

- [ ] **Step 4: Run, expect pass** (`0 failed, 0 error(s) of 12 tests`).

- [ ] **Step 5: Commit**

Subject `[ADD] erplibre_mobile_pairing: pairing info and QR claim routes`. Body: the
routes answer JSON with a real HTTP status and `no-store`, take the database from the
body and refuse one the request did not reach, and count failures per IP before any
code is looked up; the reply carries the record the app builds from it and the key
shown once.

---

### Task 5: `login` route, 2FA, hardware block

**Files:**
- Modify: `erplibre_mobile_pairing/controllers/main.py`, `models/res_users.py`
- Test: `erplibre_mobile_pairing/tests/test_route_login.py`

**Interfaces:**
- Produces on `res.users`:
  - `@api.model _erplibre_mobile_check_password(self, login: str, password: str) ->
    res.users`: in sudo, `with Users._assert_can_auth(user=login)`: search
    `_get_login_domain(login)` ordered by `_get_login_order()`, limit 1, then
    `user.with_user(user)._check_credentials({"login": login, "password": password,
    "type": "password"}, {"interactive": True})`. Raises `AccessDenied`. Does not call
    `_login`/`_update_last_login`: email 2FA codes derive from `login_date`, and a new
    login between "send me a code" and the code check would void the code.
  - `@api.model _erplibre_mobile_mfa_supported(self, mfa_type) -> bool`: `mfa_type in
    (None, "totp")`.
  - `_erplibre_mobile_check_mfa(self, totp_code) -> None` (`ensure_one`): `mfa_type =
    self._mfa_type()`; None -> return; unsupported -> `PairingError("mfa_unsupported",
    mfa_type=...)`; no code -> `PairingError("totp_required", mfa_type=...)`;
    `self._totp_check(totp_code)` raising `AccessDenied` -> `PairingError("totp_invalid")`.
- Produces: route `/erplibre_mobile/pair/login` (POST, as in Task 4), check order of
  the contract; subject `hash_secret(login.strip().lower())`; hardware block when
  `block_revoked_hardware` and a `revoked` device of any user has
  `hardware_hash == hash_secret(hardware_id)`.

- [ ] **Step 1: Write the failing tests**

`tests/test_route_login.py`, class `TestRouteLogin(PairingHttpCase)`. TOTP helper:
write `totp_secret = base64.b32encode(b"pairing-example-key!").decode()` on `user_a`
in sudo; current code `str(hotp(base64.b32decode(secret), int(time.time() // 30))).zfill(6)`
(`from odoo.addons.auth_totp.models.totp import hotp`).

```python
def test_login_success(self):
    res = self._post(LOGIN, {"db": db, "login": "pair_a@example.org",
        "password": "Pair-A-example-1", "phone_model": "Pixel 9"})
    self.assertEqual(res.status_code, 200)
    self.assertEqual(res.json()["application"]["username"], "pair_a@example.org")
    self.assertEqual(res.json()["application"]["device_name"], "Pixel 9")

def test_attempt_subject_is_hashed(self):
    self._post(LOGIN, {"db": db, "login": "Pair_A@example.org", "password": "wrong-example"})
    attempt = self.env["erplibre.mobile.pairing.attempt"].sudo().search([], limit=1)
    self.assertEqual(attempt.subject, hash_secret("pair_a@example.org"))
    self.assertNotIn("pair_a", str(attempt.read()[0]))
```

Also: `test_login_wrong_password` and `test_login_unknown_login` (both 401
`credentials_invalid`, same `message`), `test_login_rate_limited_per_login` (5 wrong
-> 6th with the right password -> 429), `test_login_totp_required` (401, `mfa_type ==
"totp"`, no device created), `test_login_totp_invalid` (a code differing from the
current one -> 401 `totp_invalid`), `test_login_totp_ok` (200),
`test_login_totp_code_shape` (`"12345"` -> 400 `field == "totp_code"`),
`test_login_mfa_unsupported` (`patch.object(type(self.env["res.users"]), "_mfa_type",
lambda self: "totp_mail")` -> 403, `mfa_type == "totp_mail"`),
`test_login_share_user` (403 `user_not_allowed`), `test_login_hardware_blocked`
(setting on, a revoked device of `user_b` with `hardware_hash ==
hash_secret("hw-example-lost")` -> 403; setting off -> 200),
`test_login_reuses_own_device` (own active uuid kept), `test_login_revoked_uuid_new_device`
(own revoked uuid -> new uuid), `test_login_logs_no_secret` (`with
self.assertLogs("odoo", level="DEBUG") as logs`: a success then a failure; neither the
password nor the returned key appears in `"\n".join(logs.output)`).

- [ ] **Step 2: Run, expect failure** (`:TestRouteLogin`; non-JSON 404).
- [ ] **Step 3: Implement the interfaces above.**
- [ ] **Step 4: Run, expect pass** (`0 failed, 0 error(s) of 15 tests`).
- [ ] **Step 5: Commit**

Subject `[ADD] erplibre_mobile_pairing: login pairing with password and TOTP`. Body:
the password is checked without recording a login, so an email code stays valid; a
2FA user must send the 6-digit code because Odoo refuses the bare password for RPC;
rate-limit subjects are hashed so a password typed as login is never stored; an
optional setting refuses a phone whose hardware id belongs to a revoked device.

---

### Task 6: `renew` route and the activity ping

**Files:**
- Modify: `erplibre_mobile_pairing/controllers/main.py`,
  `models/erplibre_mobile_device.py`
- Test: `erplibre_mobile_pairing/tests/test_route_renew.py`

**Interfaces:**
- Produces: route `/erplibre_mobile/pair/renew` (POST), contract check order, subject
  `hash_secret("device:" + device_uuid)`. Key mode: deadline passed ->
  `reconfirm_required` with `reconfirm_deadline`; `_check_key` false -> `key_invalid`.
  Password mode: `_erplibre_mobile_check_password` must return `device.user_id`, else
  `credentials_invalid`; then `_erplibre_mobile_check_mfa`; sets `confirmed_at=now`.
  Both: `_touch(phone_model, app_version)`, `_issue_key()`, reply
  `{"ok": True, "credentials": device._credentials_payload(key)}`.
- Produces on `erplibre.mobile.device`: `_touch(self, phone_model=None,
  app_version=None) -> None` (sudo write of `last_activity` and the given values);
  public `@api.model mobile_ping(self, device_uuid, app_version=None) -> dict`:
  searches in sudo an active device with that uuid and `user_id == self.env.uid`;
  found -> `_touch(app_version=...)`, returns `{"state": "active", "key_expiry":
  to_iso(...), "reconfirm_deadline": to_iso(...)}`; else `{"state": "unknown"}` and
  writes nothing. Non-string `device_uuid` -> `{"state": "unknown"}`.

- [ ] **Step 1: Write the failing tests**

`tests/test_route_renew.py`, class `TestRouteRenew(PairingHttpCase)`, each test
starting from a device of `user_a` paired by `_pair` (holding `key`):

```python
def test_renew_with_key(self):
    with self.assertLogs("odoo", level="DEBUG") as logs:
        res = self._post(RENEW, {"db": db, "device_uuid": self.device.device_uuid, "key": self.key})
    new = res.json()["credentials"]["key"]
    self.assertEqual(res.status_code, 200)
    self.assertEqual(res.headers["Cache-Control"], "no-store")
    self.assertNotIn(self.key, "\n".join(logs.output))
    self.assertNotIn(new, "\n".join(logs.output))
    self.assertNotEqual(new, self.key)
    self.assertFalse(self.device._check_key(self.key))
    self.assertTrue(self.device._check_key(new))
    self.assertEqual(self.device.confirmed_at, confirmed_before)

def test_renew_reconfirm_required(self):
    self.device.sudo().confirmed_at = fields.Datetime.now() - timedelta(days=91)
    res = self._post(RENEW, {"db": db, "device_uuid": uuid, "key": self.key})
    self.assertEqual((res.status_code, res.json()["error"]), (403, "reconfirm_required"))
    res = self._post(RENEW, {"db": db, "device_uuid": uuid,
        "login": "pair_a@example.org", "password": "Pair-A-example-1"})
    self.assertEqual(res.status_code, 200)
    # confirmed_at within 60 s of now
```

Also: `test_renew_old_key_refused` (after one renew, the first key -> 401
`key_invalid`), `test_renew_expired_key` (row expiration one minute ago -> 401
`key_invalid`), `test_renew_password_after_expiry` (200), `test_renew_password_other_user`
(`user_b`'s credentials -> 401 `credentials_invalid`), `test_renew_revoked` (key mode
and password mode -> 403 `device_revoked`), `test_renew_unknown_device` (random uuid
-> 404 with JSON `error == "device_unknown"`), `test_renew_totp` (TOTP on `user_a`:
password mode without code -> 401 `totp_required`; with code -> 200),
`test_renew_bad_request` (neither key nor login -> 400; `device_uuid` `"not-a-uuid"`
-> 400 `field == "device_uuid"`), `test_renew_rate_limited_per_device` (5 wrong keys
-> 6th with the right key -> 429), `test_ping_updates_activity`
(`Device.with_user(user_a).mobile_ping(uuid, app_version="1.2.4")` -> state
`active`, `app_version == "1.2.4"`, `last_activity` moved), `test_ping_other_user`
(as `user_b` -> `{"state": "unknown"}`, `last_activity` unchanged),
`test_ping_over_xmlrpc_with_key` (`execute_kw(db, uid, key, "erplibre.mobile.device",
"mobile_ping", [uuid], {"app_version": "1.2.5"})["state"] == "active"`).

- [ ] **Step 2: Run, expect failure** (`:TestRouteRenew`).
- [ ] **Step 3: Implement the interfaces above.**
- [ ] **Step 4: Run, expect pass** (`0 failed, 0 error(s) of 14 tests`).
- [ ] **Step 5: Commit**

Subject `[ADD] erplibre_mobile_pairing: key renewal route and activity ping`. Body:
renewal with the still-valid key is refused past the re-confirmation period, renewal
with the password confirms again, and a revoked device is refused in both modes; the
previous key is deleted at once; the ping goes through `/jsonrpc` with the key, so it
needs no database binding.

---

### Task 7: Revoke dialog, device views, profile and user form

**Files:**
- Create: `erplibre_mobile_pairing/wizard/erplibre_mobile_device_revoke_wizard.py`,
  `wizard/erplibre_mobile_device_revoke_wizard_views.xml`,
  `views/erplibre_mobile_device_views.xml`, `views/res_users_views.xml`
- Modify: `erplibre_mobile_pairing/wizard/__init__.py`,
  `models/erplibre_mobile_device.py`, `security/ir.model.access.csv`, `__manifest__.py`
- Test: `erplibre_mobile_pairing/tests/test_revoke_wizard.py`

**Interfaces:**
- Produces on `erplibre.mobile.device`: public `action_open_revoke_wizard(self) ->
  dict` (`ensure_one`; `AccessError` unless owner or system; returns the wizard
  action with `default_device_id`); `@api.autovacuum _gc_pending_devices` (pending
  devices whose `code_deadline` is more than one day old are unlinked).
- Produces: transient `erplibre.mobile.device.revoke.wizard`: `device_id` (M2O,
  required), `offer_password_reset` (Boolean, computed from
  `revoke_offers_password_reset`), `reset_password` (Boolean). `action_confirm(self)`:
  owner-or-system check on `device_id` (else `AccessError`), `device_id.sudo()._revoke()`,
  then when `offer_password_reset and reset_password`:
  `device_id.user_id.sudo().action_reset_password()`. Form text (always shown):
  "Revoking deletes this phone's API key and refuses every renewal, even with the
  password. The phone must be paired again. If the phone was lost or stolen, change
  the password."
- Views: device list (`name`, `user_id`, `state` badge, `paired_at`, `key_expiry`,
  `last_activity`, `phone_model`, `app_version`, Revoke button invisible when
  `state == 'revoked'`), readonly form, search (filters Active / Pending / Revoked,
  group by user), action `action_erplibre_mobile_device`, menu
  `menu_erplibre_mobile_device` "Mobile devices" under `base.menu_users`, groups
  `base.group_system`.
- `views/res_users_views.xml`: inherit `base.view_users_form_simple_modif`, xpath
  `//page[@name='page_account_security']` inside, group "Mobile devices" with the
  "Pair a phone" button (`action_erplibre_mobile_pair`) and
  `erplibre_mobile_device_ids` as a readonly list with the Revoke button; same block in
  `base.view_users_form`, `//page[@name='account_security']`, `groups="base.group_system"`.

- [ ] **Step 1: Write the failing tests**

`tests/test_revoke_wizard.py`, class `TestRevokeWizard(PairingCommon)`:
`test_owner_revokes` (as `user_a`: open action, create wizard, `action_confirm()` ->
`revoked`), `test_other_user_cannot_revoke` (as `user_b` on `user_a`'s device:
`action_open_revoke_wizard` and `action_confirm` both raise `AccessError`),
`test_admin_revokes_any`, `test_reset_offer_follows_setting`
(`offer_password_reset` false by default, true after setting the ICP),
`test_reset_password_called` (setting on, `reset_password` true,
`patch.object(type(self.env["res.users"]), "action_reset_password")` called once with
`user_a`), `test_reset_ignored_when_setting_off` (not called),
`test_profile_reads_devices` (`user_a.with_user(user_a).read(["erplibre_mobile_device_ids"])`
lists only `user_a`'s devices), `test_gc_pending_devices`.

- [ ] **Step 2: Run, expect failure** (`:TestRevokeWizard`).
- [ ] **Step 3: Implement the interfaces above.**
- [ ] **Step 4: Run, expect pass** (`0 failed, 0 error(s) of 8 tests`); the install
  validates the inherited views.
- [ ] **Step 5: Commit**

Subject `[ADD] erplibre_mobile_pairing: revoke dialog and device lists`. Body: users
see and revoke their phones next to Odoo's own API keys, administrators on the user
form and in a menu; the dialog always advises changing the password for a lost phone
and, when the setting is on, offers the password reset mail.

---

### Task 8: Bridge module `erplibre_mobile_pairing_totp_mail`

**Files:**
- Create: `erplibre_mobile_pairing_totp_mail/__init__.py`, `__manifest__.py`,
  `models/__init__.py`, `models/res_users.py`, `models/res_config_settings.py`,
  `controllers/__init__.py`, `controllers/main.py`,
  `views/res_config_settings_views.xml`, `tests/__init__.py`, `tests/test_totp_mail.py`

**Interfaces:**
- Consumes: `ErplibreMobilePairingController` and its helpers, `PairingError`,
  `res.users._erplibre_mobile_check_password`, `_erplibre_mobile_mfa_supported`,
  `_erplibre_mobile_pairing_features`, `PairingHttpCase`.
- Produces: manifest `depends` `["erplibre_mobile_pairing", "auth_totp_mail_enforce"]`,
  `auto_install` True, `category` `"Technical"`.
- Produces on `res.users`: `_erplibre_mobile_mfa_supported` returns `super()` or
  (`mfa_type == "totp_mail"` and ICP `erplibre_mobile_pairing.totp_mail_enabled`);
  `_erplibre_mobile_pairing_features` sets `totp_mail` to that ICP value.
- Produces: setting `erplibre_mobile_totp_mail_enabled` (Boolean, that ICP), shown in
  the block `erplibre_mobile_pairing_security`
  (xpath `//block[@name='erplibre_mobile_pairing_security']` inside).
- Produces: controller subclass with route `/erplibre_mobile/pair/mail_code` (POST):
  body, db, rate (login subject), password check, `user._mfa_type() == "totp_mail"` and
  setting on (else `mfa_unsupported`), `user.sudo()._send_totp_mail_code()`;
  `AccessDenied` -> `rate_limited` with `retry_after=3600`; `UserError` ->
  `mail_unavailable`.

- [ ] **Step 1: Write the failing tests**

`tests/test_totp_mail.py`, class `TestTotpMail(PairingHttpCase)`; `setUpClass` sets
ICP `auth_totp.policy` to `all_required` and `erplibre_mobile_pairing.totp_mail_enabled`
to `True`; `user_a.email = "pair_a@example.org"`:

```python
def test_login_with_mail_code(self):
    res = self._post(LOGIN, {"db": db, "login": LOGIN_A, "password": PWD_A})
    self.assertEqual((res.status_code, res.json()["mfa_type"]), (401, "totp_mail"))
    code = self.user_a.sudo()._get_totp_mail_code()[0]
    res = self._post(LOGIN, {"db": db, "login": LOGIN_A, "password": PWD_A, "totp_code": code})
    self.assertEqual(res.status_code, 200)
```

Also: `test_info_feature` (`features.totp_mail` true; false after clearing the ICP),
`test_mail_code_sends` (patched `_send_totp_mail_code` on the registry class called
once, 200 `{"ok": true}`), `test_mail_code_setting_off` (403 `mfa_unsupported`),
`test_mail_code_wrong_password` (401 `credentials_invalid`, mail not sent),
`test_mail_code_rate_limited` (patched to raise `AccessDenied` -> 429,
`retry_after == 3600`), `test_mail_code_no_email` (patched to raise `UserError` ->
409 `mail_unavailable`), `test_login_mail_code_invalid` (401 `totp_invalid`),
`test_login_mail_setting_off` (403 `mfa_unsupported`).

- [ ] **Step 2: Run, expect failure**

```bash
./odoo_bin.sh db drop --if-exists test_mobile_pairing_mail
./test.sh -d test_mobile_pairing_mail --db-filter test_mobile_pairing_mail \
  -i erplibre_mobile_pairing_totp_mail --test-tags /erplibre_mobile_pairing_totp_mail
```
Expected: module not found.

- [ ] **Step 3: Implement the interfaces above.**
- [ ] **Step 4: Run, expect pass** (`0 failed, 0 error(s) of 9 tests`).
- [ ] **Step 5: Commit**

Subject `[ADD] erplibre_mobile_pairing_totp_mail: email 2FA for phone pairing`. Body:
users under Odoo's email 2FA could not pair, since no app holds their code; the bridge
installs itself with both modules, stays off until its setting is on, and sends the
code through Odoo's own template and its limit of ten mails per hour.

---

### Task 9: ntfy publish helper on the device model

**Files:**
- Modify: `erplibre_mobile_pairing/const.py`, `tools.py`,
  `models/erplibre_mobile_device.py`
- Test: `erplibre_mobile_pairing/tests/test_ntfy_signal.py`, `tests/__init__.py`,
  `tests/common.py`

**Interfaces:**
- Consumes: `_get_pairing_settings` (`ntfy_url`, `ntfy_token`), device `state` and
  `ntfy_topic` (Tasks 1, 4).
- Produces in `const.py`: `NTFY_MESSAGE = "changed"`, `NTFY_TIMEOUT_SECONDS = 3`,
  `NTFY_POSTCOMMIT_KEY = "erplibre_mobile_pairing.ntfy"`.
- Produces in `tools.py`: `ntfy_publish(url: str, topic: str, token: str) -> None`:
  `requests.post(f"{url.rstrip('/')}/{topic}", data=NTFY_MESSAGE.encode(),
  headers={"Authorization": f"Bearer {token}"} if token else {},
  timeout=NTFY_TIMEOUT_SECONDS)`; raises what `requests` raises.
- Produces on `erplibre.mobile.device`: `@api.model _ntfy_signal_users(self, users) ->
  None`, the entry point of `erplibre_mobile_pairing_project` (Task 10) and of any
  later module whose records the app syncs. No-op when `ntfy_url` is empty or `users`
  is empty. Otherwise reads in sudo the topics of `users`' devices with `state ==
  'active'` and a topic, and adds them to the set in
  `self.env.cr.postcommit.data[NTFY_POSTCOMMIT_KEY]` (with the url and token read
  now); the first call of a transaction creates that entry and registers one
  `postcommit` callback. The callback publishes each topic of the set once, catches
  every exception per topic and logs a warning with the exception class only (no
  topic, no token, no URL). It touches no cursor: the topics are read before commit.
  A rolled-back transaction clears `postcommit`, so it publishes nothing. The main
  module itself calls it from nowhere: it has no record the app syncs.

- [ ] **Step 1: Write the failing tests**

`tests/test_ntfy_signal.py`, class `TestNtfySignal(NtfySetupMixin, PairingCommon)`.
`setUp`: ICP
`erplibre_mobile_pairing.ntfy_url` `https://ntfy.example.org`, `.ntfy_token`
`tk_example`; active devices `device_a1` (topic `erplibre-example-a1`) and `device_a2`
(`erplibre-example-a2`) of `user_a`, a revoked device of `user_a`
(`erplibre-example-a3`), an active device of `user_b` (`erplibre-example-b1`);
`self.post = patch("odoo.addons.erplibre_mobile_pairing.tools.requests.post")`
started, stopped by `addCleanup`. `tests/common.py` gains `NtfySetupMixin` holding
this setup and the helper `_commit(self)`: `self.env.flush_all()` then
`self.env.cr.postcommit.run()` (what `Cursor.commit` runs after the commit); Task 10
reuses both.

```python
def test_signal_each_active_device_after_commit(self):
    self.env["erplibre.mobile.device"]._ntfy_signal_users(self.user_a)
    self.post.assert_not_called()  # nothing leaves before the commit
    self.env.cr.postcommit.run()
    self.assertEqual(sorted(c.args[0] for c in self.post.call_args_list), [
        "https://ntfy.example.org/erplibre-example-a1",
        "https://ntfy.example.org/erplibre-example-a2"])
    for call in self.post.call_args_list:
        self.assertEqual(call.kwargs["data"], b"changed")
        self.assertEqual(call.kwargs["headers"], {"Authorization": "Bearer tk_example"})
        self.assertEqual(call.kwargs["timeout"], NTFY_TIMEOUT_SECONDS)

def test_rollback_publishes_nothing(self):
    self.env["erplibre.mobile.device"]._ntfy_signal_users(self.user_a)
    self.env.cr.postcommit.clear()  # what Cursor.rollback does
    self.env.cr.postcommit.run()
    self.post.assert_not_called()
```

Also: `test_one_publish_per_device_per_transaction` (calls with `user_a`, `user_a`
again and `user_a | user_b` in one transaction -> 3 posts, topic `erplibre-example-b1`
among them), `test_no_ntfy_url_skips` (ICP cleared -> no call, and
`NTFY_POSTCOMMIT_KEY not in self.env.cr.postcommit.data`), `test_no_token_no_header`
(token cleared -> `headers == {}`), `test_publish_failure_never_raises`
(`self.post.side_effect = requests.ConnectionError("example")`; `_commit()` raises
nothing, both devices attempted; inside `assertLogs(level="WARNING")` the output
holds neither `erplibre-example-a`, `tk_example` nor `ntfy.example.org`).

- [ ] **Step 2: Run, expect failure** (`-u erplibre_mobile_pairing --test-tags
  /erplibre_mobile_pairing:TestNtfySignal`; `ImportError` on `NTFY_TIMEOUT_SECONDS`).
- [ ] **Step 3: Implement the interfaces above.** Comment on the callback: it runs
  after the commit, inside the request that wrote, so its exceptions are caught (an
  error there would reach the user although the write is saved) and its timeout is
  short.
- [ ] **Step 4: Run, expect pass** (`0 failed, 0 error(s) of 6 tests`).
- [ ] **Step 5: Commit**

Subject `[ADD] erplibre_mobile_pairing: post-commit ntfy signal to user devices`.
Body: a module whose records the phone syncs can now wake the phones of their owners
at once instead of at the next poll; the helper posts a bare "changed" to the topic
of each active device, once per device and transaction, after the commit so a
rollback sends nothing; a short timeout bounds the wait and a failed post is only
logged; no ntfy URL, no post.

---

### Task 10: Bridge module `erplibre_mobile_pairing_project`

**Files:**
- Create: `erplibre_mobile_pairing_project/__init__.py`, `__manifest__.py`,
  `models/__init__.py`, `models/project_task.py`, `readme/DESCRIPTION.md`,
  `tests/__init__.py`, `tests/test_note_signal.py`

**Interfaces:**
- Consumes: `erplibre.mobile.device._ntfy_signal_users` (Task 9), `PairingCommon`,
  `NtfySetupMixin`.
- Produces: manifest `depends` `["erplibre_mobile_pairing", "project"]`,
  `auto_install` True, `category` `"Technical"`, no `data` (no view, no field, no
  string to translate: no `i18n/`). `erplibre_mobile_pairing` never depends on
  `project`.
- Produces on `project.task` (`models/project_task.py`, `_inherit = "project.task"`):
  `_erplibre_mobile_note_owners(self) -> res.users`: over the records with no
  `project_id` (the app's notes, as its sync domain `[("project_id", "=", False)]`),
  `user_ids`, or `create_uid` when `user_ids` is empty; read in sudo. `create` (after
  `super()`), `write` (owners before `super()` union owners after, so a note moved
  into a project still signals) and `unlink` (owners before `super()`) call
  `env["erplibre.mobile.device"]._ntfy_signal_users(owners)`. The message carries no
  task field: the app answers any message on its topic with a pull sync
  (`notificationService.onNtfyMessage`), and a sync the app pushed itself only
  triggers one more pull, which writes nothing.

- [ ] **Step 1: Write the failing tests**

`tests/test_note_signal.py`, class `TestNoteSignal(NtfySetupMixin, PairingCommon)`
(imported from `odoo.addons.erplibre_mobile_pairing.tests.common`), `user_a` and
`user_b` added to `project.group_project_user`; helper `_note(user, **vals)` creates
as `user` a task with `project_id` False and `user_ids` `[Command.set(user.ids)]`.

```python
def test_create_signals_owner_devices(self):
    self._note(self.user_a)
    self.env.flush_all()
    self.post.assert_not_called()
    self.env.cr.postcommit.run()
    self.assertEqual(sorted(c.args[0] for c in self.post.call_args_list), [
        "https://ntfy.example.org/erplibre-example-a1",
        "https://ntfy.example.org/erplibre-example-a2"])
```

Also: `test_write_signals` and `test_unlink_signals` (note created and `_commit()`-ed
first, mock reset, then the operation -> 2 calls),
`test_note_moved_into_project_signals` (write `project_id` on a note -> 2 calls),
`test_project_task_not_signalled` (task in a project assigned to `user_a` -> no
call), `test_creator_owns_unassigned_note` (note without `user_ids` created as
`user_a` -> 2 calls), `test_no_content_in_message` (note named
`"Private example text"`: absent from `str(self.post.call_args_list)`).

- [ ] **Step 2: Run, expect failure**

```bash
./odoo_bin.sh db drop --if-exists test_mobile_pairing_project
./test.sh -d test_mobile_pairing_project --db-filter test_mobile_pairing_project \
  -i erplibre_mobile_pairing_project --test-tags /erplibre_mobile_pairing_project
```
Expected: module not found.

- [ ] **Step 3: Implement the interfaces above.** `readme/DESCRIPTION.md`: the bridge
  wakes the owner's phones when a note (a task without project) is created, changed
  or deleted, and installs itself when both modules are present.
- [ ] **Step 4: Run, expect pass** (`0 failed, 0 error(s) of 7 tests`).
- [ ] **Step 5: Commit**

Subject `[ADD] erplibre_mobile_pairing_project: wake phones on note change`. Body: a
note created, changed or deleted in Odoo reached the phone only at its next poll;
the bridge calls the pairing module's ntfy helper for the note's owners, so the main
module needs no `project`; it installs itself when both are present and the message
holds no note content.

---

### Task 11: Translations, readmes, full run, formatting

**Files:**
- Create: `erplibre_mobile_pairing/i18n/erplibre_mobile_pairing.pot`, `i18n/fr_CA.po`,
  `readme/DESCRIPTION.md`, `readme/CONFIGURE.md`, `readme/USAGE.md`;
  `erplibre_mobile_pairing_totp_mail/i18n/erplibre_mobile_pairing_totp_mail.pot`,
  `i18n/fr_CA.po`, `readme/DESCRIPTION.md` (the Project bridge wrote its own readme in
  Task 10 and has no string to translate)
- Modify: `README.base.md` (repo root), then regenerated `README.md`, `README.fr.md`

- [ ] **Step 1: Export the templates**

```bash
./odoo_bin.sh -d test_mobile_pairing_mail --i18n-export=$A/erplibre_mobile_pairing/i18n/erplibre_mobile_pairing.pot \
  --modules=erplibre_mobile_pairing --stop-after-init
./odoo_bin.sh -d test_mobile_pairing_mail --i18n-export=$A/erplibre_mobile_pairing_totp_mail/i18n/erplibre_mobile_pairing_totp_mail.pot \
  --modules=erplibre_mobile_pairing_totp_mail --stop-after-init
```
Expected: both `.pot` files written. Copy each to `fr_CA.po`, set `Language: fr_CA`,
translate every `msgstr` (French typography in `msgstr`).

- [ ] **Step 2: Readmes**

`readme/DESCRIPTION.md`: what the module does (devices, QR and login pairing, per-device
expiring keys, renewal, revocation, ping, the ntfy helper that the Project bridge
uses) and that the chat keeps the web session.
`CONFIGURE.md`: the settings of Global Constraints and their defaults. `USAGE.md`: My
profile › Account Security › Pair a phone; Settings › Users & Companies › Mobile
devices; the four routes with a pointer to the plan's HTTP contract. Root
`README.base.md`: a row for each of the three modules in the EN and FR tables of
"Telephony and SMS" (the section of `erplibre_mobile_gateway`). Then
`./generate_readme.sh README.base.md` from `$A`.

- [ ] **Step 3: Full run of the three modules on fresh bases**

```bash
./odoo_bin.sh db drop --if-exists test_mobile_pairing
./test.sh -d test_mobile_pairing --db-filter test_mobile_pairing -i erplibre_mobile_pairing --test-tags /erplibre_mobile_pairing
./odoo_bin.sh db drop --if-exists test_mobile_pairing_mail
./test.sh -d test_mobile_pairing_mail --db-filter test_mobile_pairing_mail \
  -i erplibre_mobile_pairing_totp_mail,erplibre_mobile_pairing_project \
  --test-tags /erplibre_mobile_pairing,/erplibre_mobile_pairing_totp_mail,/erplibre_mobile_pairing_project
```
Expected: `0 failed, 0 error(s)`, no `ERROR` log line, the main suite counting 88 tests
(9 + 10 + 14 + 12 + 15 + 14 + 8 + 6) without `project` installed, and the second run
104 (88 + 9 + 7). The main suite must also pass with both bridges installed: email
2FA is off by default, and the ntfy URL is empty by default.

- [ ] **Step 4: Format and hygiene**

```bash
./.venv.erplibre/bin/python script/maintenance/format_addon.py $A/erplibre_mobile_pairing $A/erplibre_mobile_pairing_totp_mail $A/erplibre_mobile_pairing_project
./.venv.erplibre/bin/python script/maintenance/format_addon.py --check $A/erplibre_mobile_pairing $A/erplibre_mobile_pairing_totp_mail $A/erplibre_mobile_pairing_project
python3 script/analyse/check_comment_hygiene.py $(git -C $A ls-files -mo --exclude-standard | sed "s|^|$A/|")
```
Expected: `--check` exits 0; no red `identifiant` finding; every yellow line re-read.

- [ ] **Step 5: Commit**

Subject `[ADD] erplibre_mobile_pairing: French translation and readmes`. Body: the
modules ship English sources; this adds the fr_CA catalogue, the module readmes and
the repository index rows.

---

## Self-review notes

- Spec coverage: two pairing paths (Tasks 3-5), self and admin pairing (Task 3),
  key for every RPC but the chat (contract, key-mode RPC), lifetime setting (Tasks 1-2),
  silent renewal and re-confirmation (Task 6), device record and revocation with both
  options (Tasks 2, 5, 7), payload with sync and per-device ntfy topic (Task 4), email
  2FA bridge (Task 8), `no-store` (Task 4), cache clearing and `with_user().sudo()`
  generation (Task 2), detection route (Task 4), ntfy signal on note changes (helper
  Task 9, Project bridge Task 10).
  App-side items (stored password display, chat prompts, transport) belong to the app
  plan.
- Choices left open by the spec and fixed here: route paths under
  `/erplibre_mobile/pair/`, the ping as a `/jsonrpc` model method (no database
  binding needed), rate limits 10 per IP and 5 per subject in 15 minutes, a 5-day
  renewal threshold, the `erplibre://pair` URI, the info route, pairing limited to
  internal users, Odoo's own API key deletion counted as a revocation; for the ntfy
  signal, an auto-installed `erplibre_mobile_pairing_project` bridge so the main
  module never depends on `project` (the notes are `project.task`), a note's owners as
  `user_ids` else `create_uid`, the body `"changed"`, a 3-second timeout.
