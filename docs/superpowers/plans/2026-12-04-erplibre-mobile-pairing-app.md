# ERPLibre mobile pairing (app side) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The mobile app pairs with an Odoo 18 server running `erplibre_mobile_pairing`
(QR scan or login), talks to it with a per-device expiring API key for every RPC but
the chat, renews that key on its own when it can, and always shows the user that a
password is stored on the phone.

**Architecture:** `Application` gains pairing fields (auth mode, uid, encrypted key,
expiry, re-confirmation deadline, device uuid and name, key state). A `PairingClient`
speaks the module's HTTP contract; a `KeyRenewalService` runs the renewal state
machine and is the `KeyGuard` that `SyncService` consults before every key-mode call.
`SyncService` picks its transport per record: the session cookie
(`/web/dataset/call_kw`, as today) or the key (`/jsonrpc` `execute_kw`). A
`PromptService` asks for a password or a 6-digit code from anywhere, through one
modal mounted in the root component; the chat plan reuses it.

**Tech Stack:** Capacitor 8 (Android), Owl 2.8 (AOT-precompiled `xml` templates),
TypeScript, Vite 8, Vitest 4; native Java plugins (`RawHttpPlugin`, new
`QrScanPlugin` on Google's ML Kit code scanner); `@aparajita/capacitor-biometric-auth`
10 (device credential), `@capacitor/device`, `@capacitor/app`.

**Spec:** `docs/superpowers/specs/2026-12-04-erplibre-mobile-pairing-design.md`
(ERPLibre root). Server side and the **binding HTTP contract**:
`docs/superpowers/plans/2026-12-04-erplibre-mobile-pairing-module.md`, section
"HTTP contract". This plan consumes that section as written and never redefines it.

## Global Constraints

- Repository `mobile/erplibre_home_mobile` (own git repo, remote `TechnoLibre`, class
  `erplibre` per `script/git/commit_convention.py`). Work on branch
  `dev/mobile_pairing` from `TechnoLibre/main` (`5f2cf01`), in the worktree
  `mobile/erplibre_home_mobile_pairing`. All file paths below are relative to that
  worktree; commands run from the ERPLibre root with `M=mobile/erplibre_home_mobile_pairing`.
- The checkout `mobile/erplibre_home_mobile` (branch `dev/mobile_nfc`) is not touched.
- Odoo 18 only: pairing is offered when `pair/info` answers; Odoo 12-17 records stay in
  password mode, unchanged.
- Contract values used verbatim: QR URI `erplibre://pair?v=1&url=&db=&code=&exp=`
  (`v` must be `1`, `code` 32 chars `[A-Za-z0-9_-]`), routes under
  `{url}/erplibre_mobile/pair/` (`info` GET, `claim`, `login`, `renew`, `mail_code`
  POST), JSON bodies, error body `{"ok": false, "error", "message", ...extra}`, the
  database binding procedure (cookie, `GET {url}/web/login?db=` without following
  redirects, one retry), key RPC `POST {url}/jsonrpc` `execute_kw`, refused key =
  HTTP 200 with `error.data.name == "odoo.exceptions.AccessDenied"`, ping
  `erplibre.mobile.device.mobile_ping([device_uuid], {app_version})` once per sync.
- Renewal threshold: `RENEW_THRESHOLD_MS = 5 * 24 * 60 * 60 * 1000`. TOTP code:
  `^[0-9]{6}$`. At most 3 code attempts per prompt.
- Field limits sent to the server (truncate, never send longer): `device_name` 64,
  `phone_model` 128, `app_version` 32, `hardware_id` 128. Optional fields that are
  empty are omitted from the body.
- A key or a password is never written to a log, an error message, a dialog, or any
  host but the record's `{url}`. The QR scanner never logs the scanned value.
- After `claim` no password is stored, unless the user types the chat password
  offered next and Odoo accepts it (Task 9); after `login` the password typed is stored
  (encrypted, `encryptCredential`). A refused password is never stored. The app never
  re-pairs by itself after `device_revoked`.
- Migration version `2026120403` (`2026120401` is taken by `dev/mobile_nfc`,
  `2026120402` by `dev/mobile_map`).
- Owl templates stay static `xml` literals with no `${}` interpolation (AOT
  precompile); every user-visible string goes through `t()` with keys in both
  `src/i18n/fr.ts` and `src/i18n/en.ts` (`i18nKeyUsage.test.ts` enforces it). Keys of
  this plan live under `pairing.`.
- Test values are invented: `https://odoo.example.org`, database `demo_db`, login
  `pair_a@example.org`, password `Pair-A-example-1`, key
  `0123456789abcdef0123456789abcdef01234567`, device uuid
  `3f0c2a8e-6d1b-4c55-9a47-0b5e2d7c9f10`, hardware id `hw-example-1`, code
  `CCCCCCCCCCCCCCCCCCCCCCCCCCCCCCCC`. Never a real host, base or person.
- Comments say how the code works (`.claude/rules/04-code-conventions.md`): no
  incident, host, database, person or address.
- Feature catalogue (`src/data/featureCatalog.ts`) updated in the commit that adds the
  feature (`.claude/rules/01-feature-catalog.md` of the app).
- Commits: `[TAG] scope: subject` (English, imperative, <= 72 chars), English body,
  `--- FR ---`, French subject under the same tag, French body, <= 8 lines per
  language, then `Assisted-by: {MODEL}` resolved by the snippet of
  `conf/template_claude_commands_commit.md`. No AI in `Co-authored-by`, no session
  trailer. Stage by name exactly the files of the task's **Files** block, never
  `git add -A`. Task 1 shows the full layout; later tasks give subject and body gist.
- Test command: `(cd $M && npx vitest run <files>)`; the whole suite: `(cd $M && npm test)`.
  Build check: `(cd $M && npx vite build)`. Java compile check:
  `(cd $M/android && ./gradlew :app:compileDebugJavaWithJavac)`.

## Review Focus

1. **Editing a paired record in the edit form** - the form state carries no pairing
   field, and `updateApplication` writes every column: saving would wipe the key and
   drop the record to password mode. `AppService.edit` merges the form over the stored
   record. Test: `edit keeps the pairing fields the form does not carry` (Task 1).
2. **Two renewals at once** (app start check and a poll timer, or two records sharing
   nothing but timing) - the server deletes the previous key on each renew, so a second
   key-mode renew with the old key gets `key_invalid` and would fall back to the
   password needlessly. One renewal in flight per record. Test:
   `concurrent renew calls send one request` (Task 6).
3. **A revoked record that still holds a password** - sync must stop, not fall back to
   the session cookie with that password. Tests: `revoked key-mode creds never use the
   session` (Task 4), `revoked is final without a new pairing` (Task 6).
4. **A secret in an error text** - a failed key RPC, a failed pairing call or a
   rejected renew builds a message from the request; neither the key, the password,
   the code nor the TOTP code may appear in it. Tests: `key RPC error never contains
   the key` (Task 4), `errors never echo secrets` (Task 3).
5. **A QR that is not ours** (another app's code, `v=2`, missing `code`, a code of the
   wrong length, a `url` that is not http(s) or carries user info) - refused before any
   request, with a readable message. Test: `parsePairingUri refuses` table (Task 3).
6. **A chat password mistyped right after a scan** - stored, it would make every later
   renewal and chat login fail on a wrong password. It is checked with Odoo first and
   never stored when refused; Skip stays possible. Tests: `refused chat password is
   never stored`, `2FA: code asked, then stored` (Task 9).

---

## File structure

| File | Responsibility |
|---|---|
| `src/models/application.ts` | `Application` + `ApplicationPairing`, `AuthMode`, `KeyState`, `PASSWORD_MODE` |
| `src/services/migrations/addApplicationPairingColumns.ts` | migration wrapper |
| `src/services/databaseService.ts` | pairing columns, read/write, `setApplicationPairing`, `setApplicationPassword` |
| `src/services/appService.ts` | `edit` merges over the stored record; `setPairing`, `setPassword`, `findByUrlAndUser` |
| `src/plugins/rawHttpPlugin.ts`, `android/.../RawHttpPlugin.java` | new `request()` (GET/POST, redirects optional, every `Set-Cookie`) |
| `src/utils/odooUrl.ts` | `normalizeOdooUrl` shared by sync and pairing |
| `src/services/pairing/pairingHttp.ts` | `PairingHttp` interface, native (RawHttp) and fetch implementations |
| `src/services/pairing/pairingTypes.ts` | contract types and `PairingError` classes |
| `src/services/pairing/pairingUri.ts` | QR URI parser |
| `src/services/pairing/pairingClient.ts` | the five routes, database binding, error decoding |
| `src/services/pairing/keyStatus.ts` | pure status of a record's key |
| `src/services/pairing/promptService.ts` | promise-based password / code prompts |
| `src/components/pairing/prompt/pairing_prompt_component.ts` + `.scss` | the modal that answers `PromptService` |
| `src/services/pairing/keyRenewalService.ts` | renewal state machine, `KeyGuard` |
| `src/services/pairing/deviceFacts.ts` | phone model, app version, hardware id |
| `src/services/pairing/pairingService.ts` | claim/login/switch flows, storing a pairing, checked chat password, forget/show password, error texts |
| `src/services/pairing/webPasswordCheck.ts` | password (and 2FA code) checked through an Odoo web login, nothing kept |
| `src/plugins/qrScanPlugin.ts`, `android/.../QrScanPlugin.java` | QR scan through ML Kit code scanner |
| `src/components/applications/pair/applications_pair_component.ts` + `.scss` | scan / login screens, chat-password step |
| `src/components/applications/pairing/applications_pairing_section_component.ts` + `.scss` | pairing block of the record screen |
| `src/services/syncService.ts` | transport by auth mode, ping |
| `src/utils/biometryUtils.ts` | `unlockWithDeviceCredential` |

`android/...` stands for `android/app/src/main/java/ca/erplibre/home/`.

---

### Task 1: Application model, migration, storage

**Files:**
- Modify: `src/models/application.ts:1-15`
- Create: `src/services/migrations/addApplicationPairingColumns.ts`, `src/utils/odooUrl.ts`
- Modify: `src/components/applications/add/applications_add_component.ts:101-112` (form state)
- Modify: `src/services/databaseService.ts:312-432` (applications block)
- Modify: `src/services/appService.ts:100-124` (`edit`), add methods
- Modify: `src/js/app.ts:219-224` (migration list)
- Test: `src/__tests__/databaseService.test.ts`, `src/__tests__/migrations.test.ts`,
  `src/__tests__/appService.test.ts`

**Interfaces:**
- Produces in `src/models/application.ts`:
  ```ts
  export type AuthMode = "password" | "apikey";
  /** "" while the key is usable or renewable; otherwise why it is not. */
  export type KeyState = "" | "revoked" | "needs_code" | "needs_login";
  export interface ApplicationPairing {
    authMode: AuthMode; uid: number; apiKey: string; keyExpiry: string;
    reconfirmDeadline: string; deviceUuid: string; deviceName: string; keyState: KeyState;
  }
  export interface Application extends ApplicationPairing { /* existing fields */ }
  export const PASSWORD_MODE: ApplicationPairing; // "password", 0, "", "", "", "", "", ""
  ```
  `keyExpiry` and `reconfirmDeadline` hold the contract's UTC strings unchanged.
- Produces in `DatabaseService`: `addPairingColumnsToApplications(): Promise<void>`
  (columns `auth_mode TEXT NOT NULL DEFAULT 'password'`, `uid INTEGER NOT NULL DEFAULT 0`,
  `api_key TEXT NOT NULL DEFAULT ''`, `key_expiry`, `reconfirm_deadline`, `device_uuid`,
  `device_name`, `key_state` all `TEXT NOT NULL DEFAULT ''`; idempotent like
  `addSyncFieldsToApplications`), `setApplicationPairing(url, username, p: ApplicationPairing)`,
  `setApplicationPassword(url, username, password: string)`. `api_key` goes through
  `encryptCredential`/`decryptCredential` like `password`.
- Produces in `AppService`: `edit()` writes `{...stored, ...newApp}` (then
  `ignorePassword` as today); `setPairing(id: ApplicationID, p: ApplicationPairing)`;
  `setPassword(id: ApplicationID, password: string)`;
  `findByUrlAndUser(url: string, username: string): Promise<Application | null>`
  (compares `normalizeOdooUrl` of both URLs).
- Produces `src/utils/odooUrl.ts`: `export function normalizeOdooUrl(url: string): string`,
  the body of `SyncService.normalizeUrl` (`src/services/syncService.ts:679-683`:
  trim, drop trailing slashes, `https://` when no scheme). Task 3 makes
  `SyncService.normalizeUrl` delegate to it.

- [ ] **Step 1: Create the worktree**

```bash
git -C mobile/erplibre_home_mobile fetch TechnoLibre
git -C mobile/erplibre_home_mobile worktree add ../erplibre_home_mobile_pairing -b dev/mobile_pairing 5f2cf01
(cd $M && npm ci)
```
Expected: `Preparing worktree (new branch 'dev/mobile_pairing')`, then `npm ci` ends
without error; `(cd $M && npm test)` passes on the untouched tree.

- [ ] **Step 2: Write the failing tests**

`databaseService.test.ts`, new `describe("application pairing columns")`:
- `existing rows read back in password mode` - add an app through the pre-migration
  schema, run `addPairingColumnsToApplications()` twice, read: `authMode` `"password"`,
  `uid` 0, `apiKey` `""`, `keyState` `""`.
- `stores the api key encrypted and reads it back` - `setApplicationPairing` with the
  test key; raw row `api_key` starts with `enc:` and differs from the key;
  `getAllApplications()[0].apiKey` equals the key.
- `setApplicationPassword("")` leaves `password` empty and the pairing intact.

`migrations.test.ts`: add case
`{ name: "addApplicationPairingColumns", migration: addApplicationPairingColumns, method: "addPairingColumnsToApplications" }`.

`appService.test.ts`, `describe("pairing")`:
- `edit keeps the pairing fields the form does not carry` - stored app in key mode;
  `edit(id, { url, username, password: "", database, odooVersion, autoSync: true,
  pollIntervalMinutes: 15, ntfyUrl: "", ntfyTopic: "", ntfyToken: "" } as any,
  { ignorePassword: true })`; read back: `authMode` `"apikey"`, `apiKey` unchanged,
  `autoSync` true.
- `findByUrlAndUser matches a URL without scheme or with a trailing slash` -
  stored `https://odoo.example.org`, query `odoo.example.org/` finds it.

- [ ] **Step 3: Run, expect failure**

Run: `(cd $M && npx vitest run src/__tests__/databaseService.test.ts src/__tests__/migrations.test.ts src/__tests__/appService.test.ts)`
Expected: FAIL (`addPairingColumnsToApplications is not a function`, missing import).

- [ ] **Step 4: Implement** the interfaces above. `addApplication`/`updateApplication`
  write the eight new columns (`app.authMode ?? "password"` etc., so callers built
  before this change still insert). `rowToApplication` maps them back (`uid` number,
  `key_state` cast to `KeyState`). Migration file mirrors
  `addOdooVersionToApplications.ts`; `app.ts` appends
  `{ version: 2026120403, description: "Colonnes d'appariement par clé API sur les applications", run: addApplicationPairingColumns }`.
  The add form state (`applications_add_component.ts:101-112`) spreads `PASSWORD_MODE`.

- [ ] **Step 5: Run, expect pass** - same command, all green; then `(cd $M && npm test)`.

- [ ] **Step 6: Commit**

```bash
git -C $M add src/models/application.ts src/utils/odooUrl.ts \
  src/services/migrations/addApplicationPairingColumns.ts src/services/databaseService.ts \
  src/services/appService.ts src/js/app.ts src/components/applications/add/applications_add_component.ts \
  src/__tests__/databaseService.test.ts src/__tests__/migrations.test.ts src/__tests__/appService.test.ts
git -C $M commit -F- <<'EOF'
[ADD] applications: pairing fields, migration, merged edit

A record can now hold an API key instead of relying on the password:
auth mode, uid, encrypted key, expiry, re-confirmation deadline, device
uuid and name, key state. Existing records stay in password mode. Edit
merges the form over the stored record, so saving the form never drops
the key.

--- FR ---

[ADD] applications: champs d'appariement, migration, édition fusionnée

Une fiche peut désormais tenir une clé API au lieu du seul mot de passe :
mode d'authentification, uid, clé chiffrée, expiration, échéance de
re-confirmation, uuid et nom de l'appareil, état de la clé. Les fiches
existantes restent en mode mot de passe. L'édition fusionne le formulaire
sur la fiche stockée : l'enregistrer ne perd jamais la clé.

Assisted-by: {MODEL}
EOF
```

---

### Task 2: RawHttp `request()` and the pairing HTTP adapter

**Files:**
- Modify: `src/plugins/rawHttpPlugin.ts:10-30`
- Modify: `android/app/src/main/java/ca/erplibre/home/RawHttpPlugin.java:115-194`
- Create: `src/services/pairing/pairingHttp.ts`
- Test: `src/__tests__/rawHttpPlugin.test.ts`, `src/__tests__/pairingHttp.test.ts`

**Interfaces:**
- Produces on `RawHttpPlugin`:
  `request(options: { method: "GET" | "POST"; url: string; headers: Record<string, string>; body?: string; followRedirects?: boolean; certPin?: string }): Promise<{ status: number; headers: Record<string, string>; setCookies: string[]; data: string }>`.
  `followRedirects` defaults to `true`. `post()` keeps its signature and behaviour.
- Produces in `pairingHttp.ts`:
  ```ts
  export interface HttpRequest { method: "GET" | "POST"; url: string; headers: Record<string, string>; body?: string; followRedirects?: boolean }
  export interface HttpResponse { status: number; headers: Record<string, string>; setCookies: string[]; data: string }
  export interface PairingHttp { request(req: HttpRequest): Promise<HttpResponse> }
  export const nativePairingHttp: PairingHttp; // RawHttp.request on native, fetch on web
  export function sessionIdFrom(setCookies: string[]): string | null;
  ```
  `sessionIdFrom` returns the last `session_id=` value of a directive that is not a
  deletion (`Max-Age=0` or an `Expires` in 1970), as `syncService.ts:85-105` does.

- [ ] **Step 1: Write the failing tests**

`rawHttpPlugin.test.ts`: `request forwards method, body and followRedirects` (mock
`request` added to `mockApi`; args reach the plugin unchanged; `setCookies` array
returned as is).

`pairingHttp.test.ts`:
- `sessionIdFrom skips the deleted session` -
  `["session_id=old; Max-Age=0; Path=/", "session_id=new123; HttpOnly; Path=/"]` -> `"new123"`.
- `sessionIdFrom returns null without a live session_id` - `[]`, and
  `["session_id=x; Expires=Thu, 01 Jan 1970 00:00:00 GMT"]` -> `null`.
- `web fallback maps fetch to HttpResponse` - stub `fetch` (status 404, text
  `"<html>"`): `status` 404, `data` `"<html>"`, `setCookies` `[]`.

- [ ] **Step 2: Run, expect failure**

Run: `(cd $M && npx vitest run src/__tests__/rawHttpPlugin.test.ts src/__tests__/pairingHttp.test.ts)`
Expected: FAIL (module `pairingHttp` not found).

- [ ] **Step 3: Implement.** Java: move the body of `post` into
  `private void execute(PluginCall call, String method, boolean followRedirects)`;
  `post` calls it with `"POST", true`; new `@PluginMethod request` reads `method`
  (`GET` or `POST`, else reject `"method must be GET or POST"`) and `followRedirects`
  (default `true`), calls `conn.setInstanceFollowRedirects(followRedirects)`, writes a
  body only for POST, and returns `setCookies` = every value of the `Set-Cookie`
  header field (`conn.getHeaderFields()` keyed case-insensitively) as a `JSArray`.
  The cookie-handler swap stays around both. Web fallback: `fetch` with
  `redirect: followRedirects === false ? "manual" : "follow"`; `setCookies` is `[]`
  (a browser hides them; pairing is a native feature).

- [ ] **Step 4: Run, expect pass** - same vitest command; then the Java compile check
  from Global Constraints: `BUILD SUCCESSFUL`.

- [ ] **Step 5: Commit** `[ADD] rawhttp: GET, redirects not followed, every Set-Cookie`
  - body: the pairing routes need a GET and a database binding that reads the
  `session_id` of a `/web/login` answer without following its redirect; `post` is
  unchanged.

---

### Task 3: QR URI parser and pairing client

**Files:**
- Create: `src/services/pairing/pairingTypes.ts`, `src/services/pairing/pairingUri.ts`,
  `src/services/pairing/pairingClient.ts`
- Modify: `src/services/syncService.ts:679-683` (`normalizeUrl` delegates to `normalizeOdooUrl`)
- Test: `src/__tests__/pairingUri.test.ts`, `src/__tests__/pairingClient.test.ts`

**Interfaces:**
- Consumes: `PairingHttp`, `HttpResponse`, `sessionIdFrom` (Task 2), `normalizeOdooUrl` (Task 1).
- Produces in `pairingTypes.ts` (names follow the contract tables):
  ```ts
  export type PairingErrorCode = "bad_request" | "database_mismatch" | "code_invalid" | "credentials_invalid"
    | "totp_required" | "totp_invalid" | "mfa_unsupported" | "user_not_allowed" | "hardware_blocked"
    | "device_unknown" | "device_revoked" | "key_invalid" | "reconfirm_required" | "rate_limited" | "mail_unavailable";
  export class PairingError extends Error { constructor(readonly code: PairingErrorCode, readonly status: number, readonly extra: { field?: string; database?: string; mfaType?: string; reconfirmDeadline?: string; retryAfter?: number }) }
  export class ModuleAbsentError extends Error {}      // non-JSON 404 after the binding retry
  export class ServerUnavailableError extends Error {} // any other non-JSON answer, or no connection
  export interface PairInfo { database: string; features: { qr: boolean; login: boolean; totpMail: boolean }; keyLifetimeDays: number; reconfirmDays: number }
  export interface PairCredentials { uid: number; key: string; keyExpiry: string; reconfirmDeadline: string }
  export interface PairApplication { url: string; database: string; username: string; odooVersion: string; deviceUuid: string; deviceName: string; autoSync: boolean; pollIntervalMinutes: number; ntfyUrl: string; ntfyTopic: string; ntfyToken: string }
  export interface PairingResponse { application: PairApplication; credentials: PairCredentials }
  export interface DeviceFields { deviceName?: string; phoneModel?: string; appVersion?: string; hardwareId?: string; deviceUuid?: string }
  export interface PairingQr { url: string; db: string; code: string; exp: number }
  ```
  Error messages are built from `code` and `status` only (`pairing failed: code_invalid (401)`).
- Produces in `pairingUri.ts`: `parsePairingUri(text: string): PairingQr` - throws
  `InvalidPairingQrError` (exported) with `reason` one of `"scheme" | "version" | "url" |
  "db" | "code" | "exp"`.
- Produces `class PairingClient`:
  ```ts
  constructor(http: PairingHttp)
  info(url: string, db?: string): Promise<PairInfo>
  claim(url: string, req: { db: string; code: string } & DeviceFields): Promise<PairingResponse>
  login(url: string, req: { db: string; login: string; password: string; totpCode?: string } & DeviceFields): Promise<PairingResponse>
  renew(url: string, req: { db: string; deviceUuid: string; key: string } | { db: string; deviceUuid: string; login: string; password: string; totpCode?: string }, facts?: { phoneModel?: string; appVersion?: string }): Promise<PairCredentials>
  mailCode(url: string, req: { db: string; login: string; password: string }): Promise<void>
  ```
  camelCase in, snake_case on the wire (`totp_code`, `device_uuid`, `phone_model`,
  `app_version`, `hardware_id`, `device_name`). Every call: `normalizeOdooUrl(url)`,
  then the database binding of the contract with an in-memory jar
  `Map<baseUrl, sessionId>`: send with `Cookie: session_id=<jar>` when held; on a
  non-JSON 404 or `database_mismatch`, `GET {base}/web/login?db=<encodeURIComponent(db)>`
  with `followRedirects: false`, keep `sessionIdFrom(setCookies)`, retry once; still a
  non-JSON 404 -> `ModuleAbsentError`; still `database_mismatch` -> that `PairingError`.
  `info` sends `db` as query parameter.

- [ ] **Step 1: Write the failing tests**

`pairingUri.test.ts`:
- `parses the contract example` - the example URI of the contract ->
  `{ url: "https://odoo.example.org", db: "demo_db", code: "C"*32, exp: 1796385600 }`.
- `accepts parameters in any order`.
- `parsePairingUri refuses` (table, each asserts `reason`): `https://odoo.example.org`
  (`scheme`), `erplibre://pair?v=2&...` (`version`), missing `code` (`code`), code of
  31 chars (`code`), code with `!` (`code`), `url=ftp%3A%2F%2Fodoo.example.org`
  (`url`), `url=https%3A%2F%2Fuser%3Apw%40odoo.example.org` (`url`), empty `db`
  (`db`), `exp=abc` (`exp`).

`pairingClient.test.ts` with a scripted fake `PairingHttp` recording requests:
- `claim posts the contract body` - path `/erplibre_mobile/pair/claim`, JSON body
  `{db, code, device_name, phone_model, app_version, hardware_id}` (empty optional
  fields absent), response decoded to `PairingResponse` with camelCase fields.
- `binding retries once with the /web/login session` - first claim answer 404 HTML;
  `GET https://odoo.example.org/web/login?db=demo_db` with `followRedirects: false`
  answers 303 with `setCookies ["session_id=bind1; Path=/"]`; the retry carries
  `Cookie: session_id=bind1` and succeeds. Exactly 3 requests.
- `module absent after the retry` - 404 HTML twice -> `ModuleAbsentError`.
- `database_mismatch twice surfaces the error` - `PairingError` code
  `database_mismatch`, `extra.database` from the body.
- `decodes every error code with its extra fields` - `rate_limited` -> `retryAfter`
  120; `totp_required` -> `mfaType` `"totp_mail"`; `reconfirm_required` ->
  `reconfirmDeadline`; `bad_request` -> `field`.
- `a 500 HTML page is ServerUnavailableError`, and a rejected `request()` too.
- `renew key mode sends no password`, `renew password mode sends no key`.
- `errors never echo secrets` - for a `credentials_invalid` login and a
  `key_invalid` renew, `String(error)` and `error.message` contain neither the
  password, the key nor the TOTP code `123456`.

- [ ] **Step 2: Run, expect failure**

Run: `(cd $M && npx vitest run src/__tests__/pairingUri.test.ts src/__tests__/pairingClient.test.ts)`
Expected: FAIL (modules not found).

- [ ] **Step 3: Implement** `parsePairingUri` with `new URL()` after checking the
  `erplibre://pair?` prefix (protocol `erplibre:`, host `pair`), then `PairingClient`.
  A JSON answer is one whose body parses to an object with an `ok` key.

- [ ] **Step 4: Run, expect pass** - same command; `(cd $M && npm test)` (the
  `normalizeUrl` delegation keeps `syncService.test.ts` green).

- [ ] **Step 5: Commit** `[ADD] pairing: QR URI parser and client of the pairing routes`
  - body: the client speaks the module's contract (five routes, database binding with
  one retry, typed errors); a QR that is not a v1 pairing URI is refused before any
  request; no error text carries a secret.

---

### Task 4: Sync transport by auth mode, activity ping

**Files:**
- Modify: `src/services/syncService.ts` (`SyncCredentials` 16-21, `callWithAuth`
  207-239, `resolveTags` 276-304, `pushNote` 378-411, `pollForChanges` 419-435,
  `pullNotes` 447-500, `syncAll` 509-542, `getOdooExplorer` 566-581,
  `getOdooModelInfo` 586-612, `credentialsFrom` 768-770)
- Modify: `src/services/notificationService.ts:157-164`,
  `src/components/note/note_component.ts:512-523`,
  `src/components/applications/item/applications_item_component.ts:155-162`
- Test: `src/__tests__/syncService.test.ts`

**Interfaces:**
- Produces in `syncService.ts`:
  ```ts
  export interface KeyCredentials { uid: number; key: string; deviceUuid: string }
  export interface SyncCredentials { odooUrl; username; password; database; authMode?: AuthMode; key?: KeyCredentials }
  export type RpcCall = (model: string, method: string, args: any[], kwargs?: Record<string, any>) => Promise<any>;
  export interface PingResult { state: "active" | "unknown"; keyExpiry?: string; reconfirmDeadline?: string }
  export interface KeyGuard {
    /** Usable key creds for creds' record, renewed first when due; null when sync must stop. */
    fresh(creds: SyncCredentials, opts: { refused?: boolean }): Promise<SyncCredentials | null>;
    noteServerState(creds: SyncCredentials, ping: PingResult): Promise<void>;
  }
  export class KeyRefusedError extends Error {}     // AccessDenied on /jsonrpc
  export class KeyUnavailableError extends Error {} // key mode and the guard says stop
  SyncService.setKeyGuard(guard: KeyGuard | null): void
  SyncService.withRpc<T>(creds: SyncCredentials, fn: (rpc: RpcCall, odooVersion: number) => Promise<T>): Promise<T>
  static SyncService.credentialsFrom(app: Application, database: string): SyncCredentials
  ```
  `credentialsFrom` sets `authMode: app.authMode` and, in key mode,
  `key: { uid: app.uid, key: app.apiKey, deviceUuid: app.deviceUuid }`.
- Behaviour of `withRpc`: `authMode !== "apikey"` -> `callWithAuth` as today, `rpc`
  bound to `jsonRpc(sessionId, ...)`. `authMode === "apikey"` -> never the session:
  no guard or `guard.fresh(creds, {})` null -> `KeyUnavailableError`; otherwise `rpc`
  posts `execute_kw` to `{url}/jsonrpc` with `args [db, uid, key, model, method, args, kwargs]`,
  `odooVersion` 18; a `KeyRefusedError` asks `guard.fresh(creds, { refused: true })`
  and retries once with what it returns, else `KeyUnavailableError`.
- Every existing method takes `rpc` instead of `sessionId` (`resolveTags(rpc, names)`).
  `syncAll` in key mode ends with the ping
  (`rpc("erplibre.mobile.device", "mobile_ping", [deviceUuid], { app_version })`,
  `app_version` from a `SyncService.appVersion` string set at boot, `{}` kwargs when
  empty) and hands the result, decoded to `PingResult` (`key_expiry` -> `keyExpiry`,
  `reconfirm_deadline` -> `reconfirmDeadline`), to `guard.noteServerState`; a failed ping is a
  `console.warn` with the error class only, never a sync error.

- [ ] **Step 1: Write the failing tests** in `syncService.test.ts`,
  `describe("key transport")`, creds in key mode with the test key, a fake guard:
- `key mode posts execute_kw to /jsonrpc` - `pollForChanges`: one request to
  `https://odoo.example.org/jsonrpc`, `params.service` `"object"`, `params.method`
  `"execute_kw"`, `args[0..4]` = `["demo_db", 7, KEY, "project.task", "search_read"]`;
  no request to `/web/session/authenticate`.
- `AccessDenied renews once and retries` - first answer
  `{"error": {"data": {"name": "odoo.exceptions.AccessDenied"}}}`; guard called with
  `{ refused: true }`, returns creds with key `fedc...`; second request uses it.
- `revoked key-mode creds never use the session` - guard returns null; `pullNotes`
  rejects with `KeyUnavailableError`; `fetch` never called with a `/web/` path.
- `key RPC error never contains the key` - error answer with a message; thrown
  message does not contain `KEY`.
- `syncAll pings once in key mode` - last request is `mobile_ping` with
  `[UUID]`; `noteServerState` receives `{ state: "active", keyExpiry: "2027-01-03T12:00:00Z", ... }`.
- `password mode is unchanged` - existing `pushNote` tests pass untouched.
- `credentialsFrom carries the key only in key mode`.

- [ ] **Step 2: Run, expect failure**

Run: `(cd $M && npx vitest run src/__tests__/syncService.test.ts)`
Expected: FAIL on the new describe only.

- [ ] **Step 3: Implement** as specified. The three call sites listed in **Files** build
  creds with `SyncService.credentialsFrom(app, database)` instead of by hand
  (`note_component.ts:722`, the "open in app" browser login, stays on the password:
  it opens the web client, as the chat does).

- [ ] **Step 4: Run, expect pass** - same command, then `(cd $M && npm test)`.

- [ ] **Step 5: Commit** `[IMP] sync: API key transport for paired records, activity ping`
  - body: a paired record's RPC goes to `/jsonrpc` with its key and never falls back
  to the session; a refused key is renewed once through the guard; each sync ends
  with the ping; password records are unchanged.

---

### Task 5: Prompt service and device-credential unlock

**Files:**
- Create: `src/services/pairing/promptService.ts`,
  `src/components/pairing/prompt/pairing_prompt_component.ts`,
  `src/components/pairing/prompt/pairing_prompt_component.scss`
- Modify: `src/components/root/root_component.ts:17-50` (mount the prompt),
  `src/js/app.ts:242-252,352` (create, put `promptService` in `env`),
  `src/js/enhancedComponent.ts` (getter `promptService`),
  `src/utils/biometryUtils.ts`, `src/__mocks__/@aparajita/capacitor-biometric-auth.ts`,
  `src/i18n/fr.ts`, `src/i18n/en.ts`
- Test: `src/__tests__/promptService.test.ts`, `src/__tests__/biometryUtils.test.ts`

**Interfaces:**
- Produces:
  ```ts
  export interface PromptRequest {
    kind: "password" | "totp";
    title: string;            // already translated
    message?: string;
    /** Shown under a password field: the password will be stored encrypted. */
    storageWarning?: boolean;
    /** Offers "Send me a code"; resolves when the mail is sent, rejects with its error. */
    sendCode?: () => Promise<void>;
    /** Error text of the previous attempt (wrong code). */
    error?: string;
  }
  export class PromptService {
    ask(req: PromptRequest): Promise<string | null>;   // null = cancelled; one at a time, queued
    current(): PromptRequest | null;
    answer(value: string | null): void;
    onChange(listener: () => void): () => void;
  }
  BiometryUtils.unlockWithDeviceCredential(reason: string): Promise<"ok" | "no_lock" | "failed">
  ```
  `ask` with `kind: "totp"` resolves only to a value matching `^[0-9]{6}$` (the component
  keeps its submit disabled otherwise). `unlockWithDeviceCredential`:
  `checkBiometry().deviceIsSecure === false` -> `"no_lock"`; else
  `BiometricAuth.authenticate({ reason, allowDeviceCredential: true, androidTitle: reason })`
  -> `"ok"`, a throw -> `"failed"`. It never returns `"ok"` when no lock is set
  (unlike `authenticateIfAvailable`).
- i18n keys: `pairing.prompt.submit`, `pairing.prompt.cancel`,
  `pairing.prompt.send_code`, `pairing.prompt.code_sent`, `pairing.prompt.code_label`,
  `pairing.prompt.password_label`, `pairing.password_warning` (EN: "This password will
  be stored encrypted on this phone. You can forget it from the application record.").

- [ ] **Step 1: Write the failing tests**
- `promptService.test.ts`: `ask resolves with the answer`, `cancel resolves null`,
  `a second ask waits for the first` (second `current()` only after the first
  answer), `listeners hear each change`.
- `biometryUtils.test.ts`, `describe("unlockWithDeviceCredential")`: mock extended with
  `_setDeviceIsSecure(val)` and a record of the last `authenticate` options:
  `no lock -> "no_lock" and no authenticate call`, `success -> "ok" with
  allowDeviceCredential true`, `failure -> "failed"`.

- [ ] **Step 2: Run, expect failure**

Run: `(cd $M && npx vitest run src/__tests__/promptService.test.ts src/__tests__/biometryUtils.test.ts)`
Expected: FAIL.

- [ ] **Step 3: Implement** the service, the helper, the mock changes, then the
  component: a fixed overlay rendered when `promptService.current()` is set, an
  `input type="password"` or `inputmode="numeric" maxlength="6" autocomplete="one-time-code"`,
  the warning paragraph when `storageWarning`, the send-code button when `sendCode`
  (disabled while sending, shows `pairing.prompt.code_sent` after), Submit / Cancel.
  The field is cleared on every answer.

- [ ] **Step 4: Run, expect pass** - same command, then `(cd $M && npm test)` (i18n
  tests included) and `(cd $M && npx vite build)`.

- [ ] **Step 5: Commit** `[ADD] pairing: password and code prompt, device-credential unlock`
  - body: one modal answers prompts raised by services (renewal, chat); the unlock
  helper requires the phone's lock and refuses when none is set.

---

### Task 6: Key status and renewal state machine

**Files:**
- Create: `src/services/pairing/keyStatus.ts`, `src/services/pairing/keyRenewalService.ts`,
  `src/services/pairing/deviceFacts.ts`
- Modify: `src/js/app.ts` (create after `syncService`, `syncService.setKeyGuard(...)`,
  `syncService.appVersion`, `void keyRenewalService.checkAll({ interactive: true })`
  after `mount`, `keyRenewalService` and `pairingClient` in `env`),
  `src/js/enhancedComponent.ts`, `src/i18n/fr.ts`, `src/i18n/en.ts`
- Test: `src/__tests__/keyStatus.test.ts`, `src/__tests__/keyRenewalService.test.ts`

**Interfaces:**
- Consumes: `PairingClient`, `PairingError` (Task 3), `KeyGuard`, `PingResult`,
  `SyncCredentials` (Task 4), `PromptService` (Task 5), `AppService.setPairing`,
  `findByUrlAndUser` (Task 1).
- Produces:
  ```ts
  export const RENEW_THRESHOLD_MS = 5 * 24 * 60 * 60 * 1000;
  export type KeyStatus = "password_mode" | "valid" | "renew_due" | "expired" | "needs_code" | "needs_login" | "revoked";
  export function keyStatus(app: Application, now: Date): KeyStatus;
  export interface DeviceFacts { phoneModel: string; appVersion: string; hardwareId: string }
  export function getDeviceFacts(): Promise<DeviceFacts>; // "" for what the platform does not give
  export type RenewOutcome = "fresh" | "renewed" | "kept" | "needs_code" | "needs_login" | "revoked" | "rate_limited" | "unreachable";
  export class KeyRenewalService implements KeyGuard {
    constructor(client: PairingClient, apps: AppService, prompts: PromptService | null,
                facts: () => Promise<DeviceFacts>, now?: () => Date)
    renew(app: Application, opts: { interactive: boolean; force?: boolean }): Promise<RenewOutcome>;
    checkAll(opts: { interactive: boolean }): Promise<Map<string, RenewOutcome>>; // key "url|username"
  }
  ```
- `keyStatus` order: `authMode` password -> `password_mode`; `keyState` non-empty ->
  that state (`revoked`, `needs_code`, `needs_login`); expiry <= now -> `expired`;
  expiry - now < `RENEW_THRESHOLD_MS` -> `renew_due`; else `valid`. `needs_code` and
  `needs_login` say what the user must do; the key keeps serving while unexpired.
- `renew` (one in flight per record, `Map<configId, Promise>`; `rate_limited` blocks
  the record in memory until `now + retryAfter`):

  | Start | Action | Result |
  |---|---|---|
  | `password_mode`, `revoked` | none | `fresh` / `revoked` |
  | `valid` and not `force` | none | `fresh` |
  | `renew_due` (or `force` on an unexpired key) | `renew` key mode | success -> `renewed` |
  | key mode -> `reconfirm_required` or `key_invalid` | password path below | |
  | key mode -> `reconfirm_required`, no password | keep the key | `kept` |
  | `expired` | password path | |
  | `needs_code`, not interactive; `needs_login`, not interactive and forced | none: a refused password is never resent in the background | `needs_code` / `needs_login` |
  | `needs_code` interactive; `needs_login` interactive and forced (Renew now) | password path | |
  | password path, no stored password | `keyState` `needs_login` | `needs_login` |
  | password path -> `totp_required`, not interactive | `keyState` `needs_code` | `needs_code` |
  | password path -> `totp_required`, interactive | prompt (`sendCode` when `mfaType` `totp_mail` and `info().features.totpMail`), resend with `totpCode`; `totp_invalid` re-asks, 3 attempts; cancel | `renewed` / `needs_code` |
  | password path -> `credentials_invalid` or `mfa_unsupported` | `keyState` `needs_login` (key kept while unexpired) | `needs_login` |
  | any -> `device_revoked` or `device_unknown` | `keyState` `revoked` | `revoked` |
  | any -> `user_not_allowed` (user archived or no longer internal) | `keyState` `needs_login` | `needs_login` |
  | any -> `rate_limited` | block until `retryAfter` | `rate_limited` |
  | any -> `ServerUnavailableError`, `ModuleAbsentError` | none | `unreachable` |

  A success writes `apiKey`, `keyExpiry`, `reconfirmDeadline`, `keyState ""` through
  `AppService.setPairing`; `renew` sends `phone_model` and `app_version` from `facts`.
- `fresh(creds, { refused })`: loads the record; `refused` -> `renew({ interactive: false, force: true })`;
  otherwise `renew({ interactive: false })`; returns creds rebuilt from the stored
  record when it is then in key mode, not `revoked`, and its `keyExpiry` is after now
  (whatever `needs_*` says), else `null`.
  `noteServerState` with `state "active"` stores the returned dates; `"unknown"` logs.
- i18n keys: `pairing.status.password_mode`, `.valid`, `.renew_due`, `.expired`
  ("Key expired"), `.needs_code`, `.needs_login`, `.revoked`, `pairing.prompt.renew_title`.

- [ ] **Step 1: Write the failing tests**

`keyStatus.test.ts` (now = `2027-01-01T12:00:00Z`): expiry `2027-01-10T12:00:00Z`
-> `valid`; `2027-01-06T11:59:59Z` -> `renew_due`; `2027-01-01T12:00:00Z` -> `expired`;
`keyState "revoked"` with a valid expiry -> `revoked`; password mode -> `password_mode`.

`keyRenewalService.test.ts`, fake client and in-memory `AppService` double:
- `valid key does nothing`.
- `renew_due renews with the key and stores the new one`.
- `reconfirm_required falls back to the stored password silently` (no prompt).
- `reconfirm_required without a password keeps the key` -> `kept`, no write.
- `expired without a password marks needs_login`, no request.
- `2FA in the background marks needs_code`, no prompt.
- `2FA interactive asks the code and retries` - prompt answers `123456`; second
  `renew` request carries `totp_code`.
- `totp_invalid re-asks at most 3 times`.
- `email 2FA offers Send me a code` - `mfaType "totp_mail"`, `info` says
  `totpMail: true`: the prompt request has `sendCode`; calling it calls
  `client.mailCode` with login and password.
- `revoked is final without a new pairing` - `device_revoked` -> `keyState "revoked"`;
  a later `renew` and `fresh` send no request and return `revoked` / `null`.
- `rate_limited blocks until retry_after` - second call within 120 s sends nothing.
- `concurrent renew calls send one request`.
- `refused key forces a renewal` - `fresh(creds, { refused: true })` on a
  `valid` record sends a key-mode renew.

- [ ] **Step 2: Run, expect failure**

Run: `(cd $M && npx vitest run src/__tests__/keyStatus.test.ts src/__tests__/keyRenewalService.test.ts)`
Expected: FAIL.

- [ ] **Step 3: Implement** as specified. `getDeviceFacts`: `Device.getInfo()` ->
  `` `${manufacturer} ${model}`.trim() ``, `App.getInfo()` -> `version`,
  `Device.getId()` -> `identifier`; each call in its own `try` (web gives `""`).

- [ ] **Step 4: Run, expect pass** - same command, `(cd $M && npm test)`, `(cd $M && npx vite build)`.

- [ ] **Step 5: Commit** `[ADD] pairing: key renewal, re-confirmation, revoked records`
  - body: under 5 days left the key renews itself; past expiry or re-confirmation
  the stored password does it (the code is asked only when the app is in front); a
  revoked device stops syncing and never pairs again on its own; one renewal per
  record at a time.

---

### Task 7: Pairing flows and storing a pairing

**Files:**
- Create: `src/services/pairing/pairingService.ts`
- Modify: `src/js/app.ts` (create, `env.pairingService`, `onStored` ->
  `notificationService.reload()`), `src/js/enhancedComponent.ts`,
  `src/services/syncService.ts` (`forgetSession`), `src/i18n/fr.ts`, `src/i18n/en.ts`
- Test: `src/__tests__/pairingService.test.ts`

**Interfaces:**
- Consumes: `PairingClient`, `parsePairingUri`, error classes (Task 3), `AppService`
  (Task 1), `PromptService`, `BiometryUtils.unlockWithDeviceCredential` (Task 5),
  `getDeviceFacts` (Task 6), `SyncService.forgetSession` (added here:
  removes the stored session of creds, `SecureStoragePlugin.remove` on `sessionKey`).
- Produces `class PairingService`:
  ```ts
  constructor(client: PairingClient, apps: AppService, prompts: PromptService, sync: SyncService,
              facts: () => Promise<DeviceFacts>)
  claimQr(text: string, deviceName?: string): Promise<Application>;
  loginPair(input: { url: string; db: string; login: string; password: string; deviceName?: string }): Promise<Application>;
  switchToKey(app: Application): Promise<Application>;
  usePassword(app: Application): Promise<void>;
  useKeyAgain(app: Application): Promise<boolean>;     // false when the key is unusable
  storeChatPassword(id: ApplicationID, password: string): Promise<void>;
  forgetPassword(app: Application): Promise<void>;
  revealPassword(app: Application): Promise<{ password: string } | { refused: "no_lock" | "failed" }>;
  supportsPairing(app: Pick<Application, "url" | "database">): Promise<boolean>; // info() answered, cached per url|db for the app's life
  storePairing(res: PairingResponse, opts: { reachedUrl: string; password: string | null }): Promise<Application>;
  ```
  plus `export function pairingErrorText(e: unknown): string` mapping each
  `PairingErrorCode` to `t("pairing.error.<code>")` (`rate_limited` with
  `{minutes}` = `ceil(retryAfter / 60)`), `ModuleAbsentError` -> `pairing.error.module_absent`,
  `ServerUnavailableError` -> `pairing.error.unreachable`, `InvalidPairingQrError` ->
  `pairing.error.qr_<reason>`, anything else -> `pairing.error.unexpected`.
- `storePairing`: record matched by `findByUrlAndUser(reachedUrl, application.username)`.
  New record: every field from the payload, `url` = `reachedUrl`, `authMode "apikey"`,
  `keyState ""`, password = `opts.password ?? ""`. Existing record: credentials,
  device fields and the three ntfy fields replaced (the topic belongs to this device),
  `database` and `odooVersion` from the payload, `autoSync` and
  `pollIntervalMinutes` kept, password replaced only when `opts.password` is not null.
  Then calls `this.onStored?.()` (a `(() => void) | null` property that `app.ts` sets).
- `claimQr` sends `device_uuid` of the single key-mode record with the same normalized
  URL and database, none when zero or several. `loginPair` and `switchToKey` send the
  record's own `deviceUuid` when it has one; both answer `totp_required` by prompting
  as the renewal does (Task 6 table, same `sendCode` rule) and send `hardware_id`.
- `forgetPassword` refuses in password mode (throws: the password is the only
  credential) and calls `sync.forgetSession`. `usePassword` requires a stored password.
  `useKeyAgain` sets `authMode "apikey"` only when `keyStatus` is `valid` or `renew_due`.
- i18n keys: `pairing.error.*` for the 15 codes plus `module_absent`, `unreachable`,
  `unexpected`, `qr_scheme`, `qr_version`, `qr_url`, `qr_db`, `qr_code`, `qr_exp`.

- [ ] **Step 1: Write the failing tests** (`pairingService.test.ts`, fakes for client,
  prompts, facts; real `AppService` over the SQLite mock):
- `claim stores a key-mode record without a password` - fields from the contract
  example payload; `password ""`; `ntfyTopic "erplibre-q8Zt0bWc3Jm1xYr5Lp2N4a"`.
- `login stores the password it was given`.
- `pairing an existing record keeps its sync settings and replaces ntfy` -
  stored `autoSync true`, `pollIntervalMinutes 15`, topic `old-topic`; after claim:
  `autoSync true`, `15`, topic from payload, `authMode "apikey"`.
- `claim sends the device uuid of the single matching record`; none with two.
- `login sends hardware_id, phone_model, app_version, device_name` (`hw-example-1`,
  truncation of a 70-char device name to 64).
- `forgetPassword empties the password and drops the session`; `refuses in password mode`.
- `revealPassword refuses without a phone lock` - unlock `"no_lock"` -> no password returned.
- `useKeyAgain refuses an expired key`.
- `every error code has a text in both languages` - loops the 15 codes plus the extra
  keys over `fr` and `en` dictionaries.

- [ ] **Step 2: Run, expect failure**

Run: `(cd $M && npx vitest run src/__tests__/pairingService.test.ts)`
Expected: FAIL.

- [ ] **Step 3: Implement** as specified.

- [ ] **Step 4: Run, expect pass** - same command and `(cd $M && npm test)`.

- [ ] **Step 5: Commit** `[ADD] pairing: claim, login, switch, forget and show password`
  - body: a pairing becomes a key-mode record, or updates the matching one without
  touching its sync settings; login keeps the password it was given, a QR keeps none;
  the password is shown only behind the phone's own lock.

---

### Task 8: QR scanner plugin

**Files:**
- Create: `android/app/src/main/java/ca/erplibre/home/QrScanPlugin.java`,
  `src/plugins/qrScanPlugin.ts`
- Modify: `android/app/build.gradle:142-145` (add
  `implementation "com.google.android.gms:play-services-code-scanner:16.1.0"`),
  `android/app/src/main/java/ca/erplibre/home/MainActivity.java:27-51`
  (`registerPlugin(QrScanPlugin.class)`)
- Test: `src/__tests__/qrScanPlugin.test.ts`

**Choice:** the app has a camera only through `@capacitor/camera`,
`@capacitor-community/video-recorder` and `OcrPlugin` (ML Kit text recognition on a
`PixelCopy` of the window): none decodes a QR code. ML Kit's code scanner
(`GmsBarcodeScanning`) brings its own camera screen through Google Play services and
needs no `CAMERA` permission, so the manifest and `permissionsAudit.test.ts` stay as
they are. A device without Play services gets an error and the scan screen keeps a
"Paste the pairing link" field.

**Interfaces:**
- Produces: `QrScan.scan(): Promise<{ value: string }>` rejecting with code
  `"CANCELLED"` or `"UNAVAILABLE"`; wrapper
  `export async function scanQrCode(): Promise<string | null>` (null on `CANCELLED`,
  throws `QrScanUnavailableError` otherwise).
- Java: options `setBarcodeFormats(Barcode.FORMAT_QR_CODE)`,
  `GmsBarcodeScanning.getClient(getActivity(), options).startScan()`; success ->
  `value` = `getRawValue()`; cancel -> `call.reject("cancelled", "CANCELLED")`; failure ->
  `call.reject(e.getMessage(), "UNAVAILABLE", e)`. No `Log` of the value.

- [ ] **Step 1: Write the failing test** `qrScanPlugin.test.ts` (plugin mocked through
  `__setPluginMock("QrScan", ...)`): `returns the scanned text`, `cancel gives null`,
  `unavailable throws QrScanUnavailableError`.
- [ ] **Step 2: Run, expect failure** - `(cd $M && npx vitest run src/__tests__/qrScanPlugin.test.ts)`.
- [ ] **Step 3: Implement** the bridge and the Java plugin.
- [ ] **Step 4: Run, expect pass**; Java compile check `BUILD SUCCESSFUL`.
- [ ] **Step 5: Commit** `[ADD] qrscan: native QR scan through the ML Kit code scanner`
  - body: the scan screen is Google's, so the app asks no camera permission; the
  scanned text is never logged.

---

### Task 9: Add screen, scan and login pairing screens

**Files:**
- Create: `src/components/applications/pair/applications_pair_component.ts`,
  `src/components/applications/pair/applications_pair_component.scss`,
  `src/services/pairing/webPasswordCheck.ts`
- Modify: `src/components/applications/add/applications_add_component.ts:12-96`,
  `src/components/applications/edit/applications_edit_component.ts:35-39` (warning
  under the password field), `src/js/routes.ts:34-63`,
  `src/services/pairing/pairingService.ts`, `src/i18n/fr.ts`, `src/i18n/en.ts`
- Test: `src/__tests__/router.test.ts`, `src/__tests__/webPasswordCheck.test.ts`,
  `src/__tests__/pairingService.test.ts`

**Interfaces:**
- Consumes: `PairingService` (Task 7), `scanQrCode` (Task 8), `PromptService` (Task 5),
  `getDeviceFacts` (Task 6), `PairingHttp`, `nativePairingHttp`, `sessionIdFrom`
  (Task 2), `ServerUnavailableError` (Task 3).
- Produces in `webPasswordCheck.ts`:
  ```ts
  export type WebLoginResult = { kind: "ok" } | { kind: "refused" } | { kind: "totp"; preSessionId: string };
  export class WebPasswordCheck {
    constructor(http: PairingHttp)
    login(url: string, db: string, login: string, password: string): Promise<WebLoginResult>;
    completeTotp(url: string, preSessionId: string, code: string): Promise<"ok" | "refused" | "expired">;
  }
  ```
  `login`: `POST {base}/web/session/authenticate`, JSON-RPC params `{db, login,
  password}`; `result.uid` set -> `ok`; `error.data.name` AccessDenied -> `refused`;
  `uid` null or false -> `totp` with `sessionIdFrom(setCookies)` (none -> `Error("no
  pre-session")`). `completeTotp`: `GET {base}/web/login/totp` with `Cookie:
  session_id=<pre>`, `followRedirects: false`, 3xx -> `expired`; token from the
  `name="csrf_token" value="..."` input (either attribute order), none -> `Error("no
  csrf token")`; `POST` same URL, form body `csrf_token=<t>&totp_token=<code>`, same
  cookie, no redirect: 3xx -> `ok`, 200 -> `refused`. Any other status, a non-JSON
  answer or a rejected `request()` -> `ServerUnavailableError`. Nothing is stored: the
  session it opens is dropped (the chat opens its own). Messages hold no password,
  code or session id. These are the requests of the chat plan's
  `OdooRpcClient.authenticate`/`completeTotp` (chat plan Task 2), which exist only on
  the chat branch; there, `completeTotp` can delegate to this class.
- Produces on `PairingService` (constructor gains a last parameter
  `webCheck: WebPasswordCheck = new WebPasswordCheck(nativePairingHttp)`, so Task 7's
  calls stand): `checkAndStoreChatPassword(app: Application, password: string):
  Promise<"stored" | "refused" | "cancelled">`. `webCheck.login(app.url, app.database,
  app.username, password)`: `ok` -> `storeChatPassword(app, password)` (an
  `Application` is its own `ApplicationID`), `stored`;
  `refused` -> `refused`, nothing stored; `totp` -> prompt `kind "totp"`, title
  `pairing.chat_password.code_title`, message `pairing.chat_password.code_message`;
  `completeTotp` `refused` re-asks with `error` `pairing.chat_password.code_refused`
  (3 attempts in all, then `cancelled`), `expired` restarts `login` once, `ok` ->
  stored; prompt cancelled -> `cancelled`. `ServerUnavailableError` propagates; the
  password is stored only after `ok`.
- Routes, before `/applications/add`:
  `{ pathname: "/applications/pair/:mode/:url/:username", component: ApplicationsPairComponent }`,
  `{ pathname: "/applications/pair/:mode", component: ApplicationsPairComponent }`;
  `mode` is `scan` or `login`; the long form pre-fills the login form (re-pairing from
  the record screen), values `encodeURIComponent`-ed as in the edit route.
- Add screen: two buttons on top, `pairing.add.scan` ("Scan a QR code") and
  `pairing.add.login` ("Log in"), then the existing form inside a `<details>` titled
  `pairing.add.manual`; `pairing.password_warning` under its password field.
- Pair component steps (`state.step`): `scan` (button scan, paste field, error text) ->
  `claiming` -> `chat_password` (password input + `pairing.password_warning`,
  `pairing.chat_password.save`, `pairing.chat_password.skip`; explains the chat needs
  it). Save runs `checkAndStoreChatPassword` (button disabled,
  `pairing.chat_password.checking` shown): `stored` -> back to `/applications`;
  `refused` -> `pairing.chat_password.refused` ("Odoo refused this password. It was
  not saved."), field cleared, step kept; `cancelled` -> step kept; a thrown error ->
  `pairingErrorText`, step kept. Skip is enabled at every moment but the check in
  flight, stores nothing and goes back to `/applications`. `login`: URL, database
  (with the existing autocomplete button), username, password (+ warning), device
  name pre-filled with `facts.phoneModel` -> `pairingService.loginPair` -> back to `/applications`. Errors
  shown with `pairingErrorText`. The component holds no secret after it leaves a step
  (fields reset).

- [ ] **Step 1: Write the failing test** - in `router.test.ts` (`describe("getComponent")`),
  add `pair routes resolve mode and prefill`:
  `router.getComponent("/applications/pair/login/https%3A%2F%2Fodoo.example.org/pair_a%40example.org")`
  is `ApplicationsPairComponent`, and `getRouteParams(<same>, "/applications/pair/:mode/:url/:username")`
  gives `mode "login"`, `url "https://odoo.example.org"`, `username "pair_a@example.org"`;
  `/applications/pair/scan` is the same component.

  `webPasswordCheck.test.ts` (scripted fake `PairingHttp`):
  - `accepted password is ok` - one POST to
    `https://odoo.example.org/web/session/authenticate`, params
    `{db: "demo_db", login: "pair_a@example.org", password: "Pair-A-example-1"}`,
    answer `{result: {uid: 7}}`.
  - `AccessDenied is refused`.
  - `uid null is totp with the pre-session` - `setCookies
    ["session_id=pre-example-1; Path=/"]` -> `preSessionId "pre-example-1"`.
  - `completeTotp posts the csrf token and the code` - GET 200 with
    `<input type="hidden" name="csrf_token" value="csrf-example-3"/>`; POST body
    `csrf_token=csrf-example-3&totp_token=123456`, `Cookie: session_id=pre-example-1`,
    303 -> `ok`; the form again (200) -> `refused`; a 303 on GET -> `expired`.
  - `an HTML 500 is ServerUnavailableError`.
  - `errors never echo secrets` - `String(err)` holds neither the password, `123456`
    nor `pre-example-1`.

  `pairingService.test.ts`, `describe("chat password after a scan")` (fake
  `WebPasswordCheck`, record from the claim test, no password):
  - `accepted chat password is stored` - record password `Pair-A-example-1`.
  - `refused chat password is never stored` - outcome `refused`, password `""`.
  - `2FA: code asked, then stored` - `login` answers `totp`, prompt (kind `totp`)
    answers `123456`, `completeTotp(url, "pre-example-1", "123456")` -> `ok`; password
    stored, after `completeTotp` resolved.
  - `wrong code re-asked at most 3 times, nothing stored` - `cancelled`.
  - `expired pre-session restarts the login once` - `login` called twice, `stored`.
  - `cancelled code prompt stores nothing`.
  - `unreachable server stores nothing` - rejects with `ServerUnavailableError`.
- [ ] **Step 2: Run, expect failure** -
  `(cd $M && npx vitest run src/__tests__/router.test.ts src/__tests__/webPasswordCheck.test.ts src/__tests__/pairingService.test.ts)`.
  The component's `t()` keys are then held by `i18nKeyUsage.test.ts`, which fails
  until both dictionaries have them.
- [ ] **Step 3: Implement** the component, the add screen changes, routes, keys.
- [ ] **Step 4: Run, expect pass**; `(cd $M && npm test)`; `(cd $M && npx vite build)`.
- [ ] **Step 5: Verify on a phone** against an Odoo 18 test base with the module
  (`./mobile/compile_and_run.sh` from the ERPLibre root): scan the QR of My profile ›
  Security, type a wrong chat password (refused, record still without password), then
  skip, see the record listed; scan again with a 2FA user, type the right chat
  password, enter the code: the record reads "Password: stored encrypted on this
  device"; log in with a 2FA user, enter the code; both records sync a note.
- [ ] **Step 6: Commit** `[ADD] applications: pair by QR scan or login`
  - body: the add screen offers a QR scan and a login next to the manual form; after a
  scan the chat password is offered and can be skipped, and is stored only once Odoo
  accepts it (with the 6-digit code for a 2FA user), so a typo never becomes the
  stored password; every password field says it will be stored encrypted.

---

### Task 10: Record screen pairing section

**Files:**
- Create: `src/components/applications/pairing/applications_pairing_section_component.ts`,
  `src/components/applications/pairing/applications_pairing_section_component.scss`
- Modify: `src/components/applications/edit/applications_edit_component.ts`
  (mount the section above the form; URL, username and database `readonly` in key
  mode), `src/i18n/fr.ts`, `src/i18n/en.ts`

**Interfaces:**
- Consumes: `PairingService` (Task 7), `KeyRenewalService.renew`, `keyStatus` (Task 6).
- Props: `{ appId: ApplicationID }`; reloads the record from `appService` on mount and
  after each action.
- Content:
  - auth mode (`pairing.record.mode_password` / `pairing.record.mode_key`), device name,
    key expiry as a local date, `pairing.status.<status>`; when the expiry is past and
    the status is not `revoked`, `pairing.status.expired` ("Key expired") is shown
    whatever `keyState` says (spec: an expired record without password reads "Key
    expired");
  - when a password is stored: `pairing.record.password_stored` ("Password: stored
    encrypted on this device"), **Show** (`revealPassword`; the clear text stays for
    30 s or until the screen is left; `no_lock` -> `pairing.record.show_needs_lock`),
    **Forget** (key mode only, `Dialog.confirm` with `pairing.record.forget_confirm`);
    when none: `pairing.record.no_password`;
  - password mode and `supportsPairing` true: **Switch to an API key**;
  - key mode: **Use the password** toggle (disabled without a stored password;
    back to the key through `useKeyAgain`, else `switchToKey`);
  - `renew_due` / `needs_code`, or `expired` with a stored password: **Renew now**
    (`renew({ interactive: true, force: true })`);
  - `expired`, `needs_login`, `revoked`: **Scan a new QR code** and **Log in**
    (`/applications/pair/login/<url>/<username>`); `revoked` adds
    `pairing.record.revoked_hint` (pair again; the app never does it alone).

- [ ] **Step 1: Write the failing test** - the new keys through
  `(cd $M && npx vitest run src/__tests__/i18nKeyUsage.test.ts src/__tests__/i18n.test.ts)`.
- [ ] **Step 2: Run, expect failure.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect pass**; `(cd $M && npm test)`; `(cd $M && npx vite build)`.
- [ ] **Step 5: Verify on a phone**: Show asks the phone's unlock and hides after 30 s;
  Forget empties the notice; revoke the device in Odoo, start a sync: the record shows
  "Revoked" and offers to pair again; with a stored password and no 2FA, set the
  re-confirmation period to 1 day in Odoo and wait it out: the next renewal is silent.
- [ ] **Step 6: Commit** `[ADD] applications: pairing block, stored password shown`
  - body: the record says whether a password is stored, with Forget and a Show behind
  the phone's lock, the key's expiry and state, and the way back to a working key.

---

### Task 11: Feature catalogue, changelog, full check

**Files:**
- Modify: `src/data/featureCatalog.ts` (after `deployment.applications`, ~line 2664),
  `CHANGELOG.base.md` (then `CHANGELOG.md`, `CHANGELOG.fr.md` regenerated)

**Interfaces:**
- Catalogue node `deployment.pairing`, `label { en: "Pairing by API key", fr: "Appariement par clé API" }`,
  `status: "experimental"` (allowed values: `stable`, `experimental`),
  `dependsOn: ["deployment.applications"]`, `demo: { kind: "route", url: "/applications/add" }`,
  `tests`: the nine new test files of Tasks 2-9 (`pairingHttp`, `pairingUri`,
  `pairingClient`, `promptService`, `keyStatus`, `keyRenewalService`, `pairingService`,
  `qrScanPlugin`, `webPasswordCheck`), `files`: `src/services/pairing/pairingClient.ts`,
  `keyRenewalService.ts`, `pairingService.ts`, `webPasswordCheck.ts`,
  `src/components/applications/pair/applications_pair_component.ts`,
  `src/components/applications/pairing/applications_pairing_section_component.ts`,
  `src/plugins/qrScanPlugin.ts`, `src/models/application.ts`,
  `src/services/migrations/addApplicationPairingColumns.ts`; a `howItWorks` in both
  languages (transport by mode, renewal table, prompt).

- [ ] **Step 1: Add the node; run** `(cd $M && npx vitest run src/__tests__/featureCatalog.test.ts)` - PASS.
- [ ] **Step 2: Changelog** - an `### Added` entry under `[Unreleased]` in both language
  blocks of `CHANGELOG.base.md`, then
  `(cd $M && source ../../.venv.erplibre/bin/activate && mmg --verbose --yes CHANGELOG.base.md)`.
- [ ] **Step 3: Full check** - `(cd $M && npm test)` all green, `(cd $M && npx vite build)`
  succeeds, Java compile check `BUILD SUCCESSFUL`;
  `python3 script/analyse/check_comment_hygiene.py $(git -C $M diff --name-only 5f2cf01 | sed "s|^|$M/|")`
  reports no `identifiant`.
- [ ] **Step 4: Commit** `[UPD] changelog: pairing by API key` (catalogue + changelog files).

---

### Task 12: NFC partner search through the transport (when `dev/mobile_nfc` is in the base)

`searchPartners` exists only on `dev/mobile_nfc` (commit `481e4e2`), not on
`TechnoLibre/main`. This task runs once that branch is merged into
`TechnoLibre/main` and `dev/mobile_pairing` is rebased onto it (or the reverse
rebase); until then it is deferred and the branch is mergeable without it.

**Files:**
- Modify: `src/services/syncService.ts` (`searchPartners`),
  `src/components/options/nfc/nfc_write_component.ts:515-530` (no change if it already
  builds creds with `SyncService.credentialsFrom`, which it does on `dev/mobile_nfc`)
- Test: `src/__tests__/syncService.test.ts`

- [ ] **Step 1: Check the precondition** - `git -C $M merge-base --is-ancestor 481e4e2 HEAD && echo ready`.
  Expected: `ready`; otherwise stop here.
- [ ] **Step 2: Failing test** `searchPartners uses the key in key mode` - key-mode creds:
  two `/jsonrpc` requests, `fields_get` then `search_read` on `res.partner`, domain
  `["|", ["name", "ilike", "q"], ["email", "ilike", "q"]]`; no `/web/` request.
- [ ] **Step 3: Implement** - `searchPartners` body goes through
  `withRpc(creds, (rpc) => ...)` instead of `callWithAuth`/`jsonRpc`.
- [ ] **Step 4: Run** `(cd $M && npx vitest run src/__tests__/syncService.test.ts src/__tests__/nfcVcard.test.ts)` - PASS.
- [ ] **Step 5: Commit** `[IMP] nfc: Odoo partner search through the API key`.

---

## Left out on purpose

- One ntfy connection for the first configured record, as today
  (`notificationService.ts:85-94`): the record stores its own per-device topic, and
  subscribing every record at once is a separate change.
- The "open in app" web login (`note_component.ts:722`) and the chat keep the
  password: Odoo 18 keys do not open web sessions. The chat prompts are the chat plan
  (`2026-12-04-erplibre-mobile-pairing-chat.md`).
- Deleting a record does not revoke its device on the server; revocation is in Odoo.

## Self-review notes

- Spec coverage: model and migration (T1), transport for sync (T4) and NFC search
  (T12), QR + login + manual add (T8, T9), record notice/Forget/Show/expiry/switches
  (T7, T10), chat password after a scan checked with Odoo (2FA code included)
  before it is stored (T9), renewal with 5-day threshold, re-confirmation, expired
  without password, revoked (T6), email 2FA "Send me a code" (T6, T7), per-device
  ntfy topic stored (T7), hardware id at login and claim (T7), catalogue and i18n (T5-T11). Chat prompts:
  chat plan.
- Choices the spec left open, fixed here: ML Kit code scanner (no camera permission),
  in-memory binding cookie jar, existing-record merge rule of `storePairing`, renewal
  never prompts in the background (`needs_code` instead), Show visible 30 s.
