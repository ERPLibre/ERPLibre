# ERPLibre mobile pairing (chat prompts) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On the chat branch, the chat asks for the Odoo password at its first opening
on a paired (key-mode) record that stores none, and asks for the 6-digit code when the
chat session of a 2FA user has expired, then reopens the session with the stored
password.

**Architecture:** `OdooRpcClient.authenticate` tells apart a missing password, a
refused password and a 2FA pre-session; a new `completeTotp` finishes the pre-session
through Odoo's own `/web/login/totp` form. A `ChatAuthGate` runs before the chat list
reads a server: it asks, through the pairing plan's `PromptService`, only what is
missing. Background chat work (bus, push, lifecycle) never prompts.

**Tech Stack:** as the app plan: Capacitor 8, Owl 2.8, TypeScript, Vitest 4.

**Spec:** `docs/superpowers/specs/2026-12-04-erplibre-mobile-pairing-design.md`,
section "Chat password". App plan this depends on:
`docs/superpowers/plans/2026-12-04-erplibre-mobile-pairing-app.md`.

**Dependency:** this plan runs on `dev/mobile_chat` AFTER the app plan's branch
`dev/mobile_pairing` is merged into `TechnoLibre/main` (then `dev/mobile_chat` is
rebased onto it), or with `dev/mobile_chat` rebased directly onto `dev/mobile_pairing`.
It uses `PromptService`, `PairingService.storeChatPassword`, `sessionIdFrom`,
`RawHttp.request` and the `Application` pairing fields from that plan. Task 1 is the
rebase; nothing else starts before its gate passes.

## Global Constraints

- Repository `mobile/erplibre_home_mobile`, branch `dev/mobile_chat` from remote
  `TechnoLibre` (tip `9a4f00b` when this plan was written; merge base with
  `TechnoLibre/main` `748c0ae`). Worktree `mobile/erplibre_home_mobile_chat`;
  commands run from the ERPLibre root with `C=mobile/erplibre_home_mobile_chat`.
- The chat always uses the web session (`/web/session/authenticate`, cookie), never the
  API key: Odoo 18 keys do not open web sessions. Chat credentials never carry
  `authMode` or `key`.
- Session reuse unchanged: `SESSION_MAX_AGE_MS = 24 * 60 * 60 * 1000`
  (`src/services/odoo/odooRpcClient.ts:81`).
- TOTP code `^[0-9]{6}$`, at most 3 attempts per prompt; at most 3 password attempts.
- A password typed for the chat is stored (encrypted) only after Odoo accepted it, with
  `pairing.password_warning` shown under the field (app plan, Task 5).
- Prompts only from a screen the user opened (chat list, thread); the bus, push and
  lifecycle code paths never prompt and never log a password, a code or a session id.
- Test values: `https://odoo.example.org`, `demo_db`, `pair_a@example.org`,
  `Pair-A-example-1`, code `123456`, session ids `pre-example-1`, `sess-example-2`,
  CSRF token `csrf-example-3`.
- Comments, i18n, catalogue and commit rules: as in the app plan's Global Constraints
  (`[TAG] scope: subject`, bilingual EN then `--- FR ---`, `Assisted-by: {MODEL}`
  only, files staged by name).
- Test command `(cd $C && npx vitest run <files>)`; suite `(cd $C && npm test)`.

## Review Focus

1. **A chat password typed wrong** - it must never be stored, and the prompt says why
   it is asked again. Test: `password typed but rejected is never stored` (Task 3).
2. **The stored password changed in Odoo** - the gate asks a new one once, replaces the
   stored one only after Odoo accepts it. Test: `stored password refused asks a new
   one` (Task 3).
3. **The 2FA pre-session expired between the password and the code** (the user waited
   on the prompt) - `/web/login/totp` redirects; the gate logs in again with the
   password and asks the code again, it does not report a wrong code. Test:
   `expired pre-session restarts the login` (Task 3).
4. **The bus reconnecting at night for a 2FA user** - `reauth` meets the pre-session
   and must not prompt nor loop; the source goes idle until the user opens the chat.
   Test: `bus reauth on a 2FA user never prompts` (Task 4).
5. **Two servers missing their password** - prompts come one after the other, each
   naming its server label, and cancelling one still loads the other. Test:
   `refreshOnline gates sources one at a time` (Task 4).

---

### Task 1: Rebase `dev/mobile_chat` onto the pairing work and port the transport

**Files:** every conflicting file; the port touches `src/services/odoo/odooRpcClient.ts`,
`src/services/syncService.ts`, `src/models/application.ts`,
`src/services/databaseService.ts`, `src/js/app.ts`, `src/i18n/fr.ts`, `src/i18n/en.ts`,
`src/data/featureCatalog.ts`, `CHANGELOG.base.md`.

**Rules:**

| File | Resolution |
|---|---|
| `src/models/application.ts`, `databaseService.ts` (applications block), `appService.ts`, `src/services/migrations/*`, `src/services/pairing/*`, `src/components/pairing/*`, `src/components/applications/pair*/*` | pairing side, plus what the chat branch added there |
| `src/js/app.ts` migrations | both lists; versions stay unique and increasing (`2026120403` pairing) |
| `src/services/syncService.ts` vs `src/services/odoo/odooRpcClient.ts` | chat side's split. The pairing transport moves into `OdooRpcClient`: `KeyCredentials`, `authMode`/`key` on its `SyncCredentials`, `RpcCall`, `KeyGuard`, `KeyRefusedError`, `KeyUnavailableError`, `setKeyGuard`, `withRpc`, the `/jsonrpc` call, `forgetSession`; `syncService.ts` re-exports them as it re-exports `SyncCredentials` (line 46) |
| note sync (`pushNote`, `pollForChanges`, `pullNotes`, `syncAll` + ping), explorer, NFC search, `callKw`-family helpers of `OdooRpcClient` (`callKw`, `searchRead`, `nameSearch`, `fieldsGet`, `defaultGet`, `checkAccess`) | through `withRpc`: they follow the record's auth mode |
| `jsonRoute`, upload/download routes, everything under `src/services/chat/` | session only (`callWithAuth`); chat creds keep being built by `credsOf` (`chatService.ts:57-62`) without `authMode` |
| `src/i18n/*.ts`, `featureCatalog.ts`, `CHANGELOG.base.md` | union of both sides |

- [ ] **Step 1: Worktree and rebase**

```bash
git -C mobile/erplibre_home_mobile fetch TechnoLibre dev/mobile_chat:dev/mobile_chat
git -C mobile/erplibre_home_mobile worktree add ../erplibre_home_mobile_chat dev/mobile_chat
(cd $C && npm ci && git rebase TechnoLibre/main)   # or: git rebase dev/mobile_pairing
```
Resolve each stop with the table above, `git add <file>` by name, `git rebase --continue`.

- [ ] **Step 2: Gate**

Run: `(cd $C && npm test && npx vite build)` - all green.
Run: `grep -rn "withRpc\|keyRpc\|credentialsFrom" $C/src/services/chat` - no output
(the chat never takes the key path).
Run: `(cd $C && npx vitest run src/__tests__/syncService.test.ts src/__tests__/keyRenewalService.test.ts src/__tests__/odooRpcClient.test.ts)` - PASS, including the
app plan's `key transport` describe moved next to `OdooRpcClient` if the port moved it.

- [ ] **Step 3: Commit** only what the port added beyond conflict resolution, if
  anything: `[REF] odoo rpc: key transport beside the session client` - body: the
  pairing transport lives in the shared RPC client so the note sync and the typed
  helpers follow the record's auth mode while the chat keeps the session.

---

### Task 2: Distinguish missing, refused and 2FA logins; finish a 2FA login

**Files:**
- Modify: `src/services/odoo/odooRpcClient.ts` (`authenticate`, 150-283; new
  `completeTotp`), `src/services/chat/chatCsrf.ts` (export the token finder)
- Test: `src/__tests__/odooRpcClient.test.ts`, `src/__tests__/chatCsrf.test.ts`

**Interfaces:**
- Consumes: `PairingHttp`/`nativePairingHttp`, `sessionIdFrom` (app plan Task 2).
- Produces in `odooRpcClient.ts`:
  ```ts
  export class PasswordMissingError extends Error {}      // creds.password === "": no request sent
  export class CredentialsRejectedError extends Error {}  // error.data.name "odoo.exceptions.AccessDenied"
  export class MfaRequiredError extends Error { constructor(readonly preSessionId: string) }
  export class TotpRejectedError extends Error {}
  OdooRpcClient.http: PairingHttp   // defaults to nativePairingHttp; tests replace it
  OdooRpcClient.completeTotp(creds: SyncCredentials, preSessionId: string, code: string): Promise<StoredSession>
  ```
  `authenticate`: empty password -> `PasswordMissingError`; an `error` whose
  `data.name` is AccessDenied -> `CredentialsRejectedError`; `result.uid` null or false
  with no `error` -> `MfaRequiredError` carrying the session id found as for a normal
  login (the existing three tries); none found -> plain `Error("no pre-session")`.
  Messages hold no password, code or session id. `callWithAuth` (`324-358`) rethrows
  these three classes unwrapped when its re-authentication fails, instead of the
  plain `"session expirée ... re-auth échouée"` error, so a caller can still test them.
- `completeTotp`: (1) `GET {base}/web/login/totp`, `Cookie: session_id=<pre>`,
  `followRedirects: false`; a 3xx -> `SessionExpiredError` (pre-session gone);
  token = `csrfTokenIn(html)`, none -> `Error("no csrf token")`. (2) `POST` same URL,
  `Content-Type: application/x-www-form-urlencoded`, body
  `csrf_token=<t>&totp_token=<code>`, same cookie, `followRedirects: false`.
  (3) 3xx -> session id = `sessionIdFrom(setCookies) ?? preSessionId` (Odoo rotates the
  session on `finalize`), store `{ sessionId, odooMajorVersion: 18, createdAt: now }`
  under `syncSessionKey(creds)`, call `onSessionStored`, return it; 200 ->
  `TotpRejectedError` (the form came back with its error); anything else -> `Error`
  with the status only.
- Reuse: the app plan's `WebPasswordCheck` (app plan Task 9) already sends these two
  requests; once the branches are combined, `completeTotp` calls
  `WebPasswordCheck.completeTotp` for them and keeps only the session storage here.
- Produces in `chatCsrf.ts`: `export function csrfTokenIn(html: string): string | null`
  (the three existing regexes, in their order); `ChatCsrf.fetch` uses it.

- [ ] **Step 1: Write the failing tests** (`odooRpcClient.test.ts`, fetch stubbed as the
  file already does; `rpc.http` replaced by a scripted fake for `completeTotp`):
- `empty password sends nothing` - `PasswordMissingError`, fetch not called.
- `AccessDenied is CredentialsRejectedError`.
- `uid null raises MfaRequiredError with the pre-session` - answer
  `{ result: { uid: null } }` with `set-cookie: session_id=pre-example-1; Path=/`;
  `preSessionId` `"pre-example-1"`; no session stored.
- `completeTotp posts csrf and code and stores the rotated session` - GET answers 200
  with `<input type="hidden" name="csrf_token" value="csrf-example-3"/>`; POST body
  `csrf_token=csrf-example-3&totp_token=123456`, cookie `session_id=pre-example-1`;
  answers 303 with `setCookies ["session_id=sess-example-2; HttpOnly"]`;
  `storedSession(creds)` returns `sessionId "sess-example-2"`.
- `a re-rendered form is TotpRejectedError`.
- `a redirect on GET is SessionExpiredError`.
- `callWithAuth passes MfaRequiredError through unwrapped` - first call answers
  code 100, re-authentication answers `uid: null`: the rejection is a `MfaRequiredError`.
- `neither password nor code appears in an error` - for each failure above,
  `String(err)` contains neither `Pair-A-example-1`, `123456` nor `pre-example-1`.
- `chatCsrf.test.ts`: `csrfTokenIn finds the token in either attribute order and in the layout`.

- [ ] **Step 2: Run, expect failure** -
  `(cd $C && npx vitest run src/__tests__/odooRpcClient.test.ts src/__tests__/chatCsrf.test.ts)`.
- [ ] **Step 3: Implement** as specified.
- [ ] **Step 4: Run, expect pass**; `(cd $C && npm test)` (callers that matched the old
  `"Odoo auth error"` text are updated to the error classes).
- [ ] **Step 5: Commit** `[ADD] odoo rpc: 2FA login through /web/login/totp`
  - body: a login now says whether the password is missing, refused, or waiting for
  a 2FA code; `completeTotp` finishes the pre-session with Odoo's own form and keeps
  the rotated session, reused 24 hours as before.

---

### Task 3: Chat sign-in gate

**Files:**
- Create: `src/services/chat/chatAuthGate.ts`
- Modify: `src/i18n/fr.ts`, `src/i18n/en.ts`
- Test: `src/__tests__/chatAuthGate.test.ts`

**Interfaces:**
- Consumes: `OdooRpcClient` errors and `completeTotp` (Task 2), `storedSession`;
  `PromptService` (app plan Task 5); `PairingService.storeChatPassword` (app plan Task 7);
  `ChatSource` (`chatSources.ts:14-19`).
- Produces:
  ```ts
  export type GateResult = "ready" | "cancelled" | "unavailable";
  export class ChatAuthGate {
    constructor(rpc: OdooRpcClient, prompts: PromptService,
                storePassword: (id: ApplicationID, password: string) => Promise<void>)
    ensureSession(src: ChatSource, opts?: { force?: boolean }): Promise<GateResult>;
  }
  ```
- Flow of `ensureSession`:
  1. `rpc.storedSession(src.creds)` -> `ready`, no prompt. `force` (the server
     dropped a session the phone still holds) removes the stored session and skips
     this step.
  2. `password = src.creds.password`; empty -> prompt `kind "password"`, title
     `chat.auth.password_title` (`{label}` = `src.label`), message
     `chat.auth.password_first`, `storageWarning: true`; `null` -> `cancelled`.
  3. `authenticate({ ...src.creds, password })`:
     - success -> typed password stored through `storePassword`; `ready`;
     - `CredentialsRejectedError` -> prompt again with `error` =
       `chat.auth.password_stored_refused` (stored one) or `chat.auth.password_refused`
       (typed one); 3 attempts in all, then `cancelled`;
     - `MfaRequiredError` -> prompt `kind "totp"`, title `chat.auth.code_title`,
       message `chat.auth.code_message`; `completeTotp`; `TotpRejectedError` re-asks
       with `chat.auth.code_refused` (3 attempts); `SessionExpiredError` from
       `completeTotp` goes back to step 3 once; success -> typed password stored; `ready`;
     - any other error -> `unavailable` (no prompt).
- i18n keys: `chat.auth.password_title`, `chat.auth.password_first`,
  `chat.auth.password_refused`, `chat.auth.password_stored_refused`,
  `chat.auth.code_title`, `chat.auth.code_message`, `chat.auth.code_refused`,
  `chat.auth.sign_in`.

- [ ] **Step 1: Write the failing tests** (`chatAuthGate.test.ts`, fake rpc and prompts):
- `a live session asks nothing`; `force ignores the stored session`.
- `key-mode record without password asks it and stores it after success` -
  `storePassword` called once with `Pair-A-example-1`, after `authenticate` resolved.
- `cancel leaves nothing stored`.
- `password typed but rejected is never stored` - first answer rejected, second
  accepted: `storePassword` called once, with the second.
- `stored password refused asks a new one`.
- `2FA user: code asked, session completed` - `MfaRequiredError("pre-example-1")`,
  prompt answers `123456`, `completeTotp(creds, "pre-example-1", "123456")`; `ready`.
- `wrong code re-asked at most 3 times` - then `cancelled`.
- `expired pre-session restarts the login` - `completeTotp` throws
  `SessionExpiredError` once: `authenticate` called twice, code asked twice, `ready`.
- `network failure is unavailable without a prompt`.

- [ ] **Step 2: Run, expect failure** - `(cd $C && npx vitest run src/__tests__/chatAuthGate.test.ts)`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect pass**; `(cd $C && npm test)` (i18n tests).
- [ ] **Step 5: Commit** `[ADD] chat: sign-in gate asks a missing password or the 2FA code`
  - body: at the chat's opening, a paired record without a password asks for it and
  keeps it only once Odoo accepts it; an expired session of a 2FA user asks the
  6-digit code and reopens the session with the stored password.

---

### Task 4: Run the gate where the user opens the chat

**Files:**
- Modify: `src/services/chat/chatService.ts` (property `auth: ChatAuthGate | null`),
  `src/js/app.ts` (create the gate after `pairingService`:
  `new ChatAuthGate(syncService.rpc, promptService, (id, pw) => pairingService.storeChatPassword(id, pw))`),
  `src/components/chat/chat_list_component.ts` (`refreshOnline` 578-590, a "Sign in"
  chip per gated source), `src/data/featureCatalog.ts` (`chat.sources` files +
  `chatAuthGate.ts`, `howItWorks` sentence), `CHANGELOG.base.md` (+ regenerated
  `CHANGELOG.md`, `CHANGELOG.fr.md`), `src/i18n/fr.ts`, `src/i18n/en.ts`
- Test: `src/__tests__/chatListComponent.test.ts`, `src/__tests__/chatService.test.ts`

**Interfaces:**
- `refreshOnline`: `for (const s of sources)`, in order,
  `const r = await this.chatService.auth?.ensureSession(s) ?? "ready"`; `ready` ->
  `load(s)` (as today, `Promise.allSettled` over the ready ones); otherwise the source
  keeps its cache and joins `state.signIn: string[]` (config ids). A `load` that
  rejects with `MfaRequiredError`, `PasswordMissingError` or `CredentialsRejectedError`
  (the server ended the session before its 24 hours) runs
  `ensureSession(s, { force: true })` and, when `ready`, `load(s)` once more. The chip
  `chat.auth.sign_in` (`{label}`) runs `ensureSession` then `load` for that source.
- Background paths keep their current catch-and-warn: `ChatBus` `reauth`
  (`chatService.ts:2052-2054`), `ChatPush`, `ChatLifecycle`. The warn writes the error
  class name only (`e.constructor.name`), so a `MfaRequiredError` never prints its
  pre-session.

- [ ] **Step 1: Write the failing tests**
- `chatListComponent.test.ts`: `refreshOnline gates sources one at a time` - two
  sources, gate fake resolves `cancelled` for the first and `ready` for the second:
  `ensureSession` calls in order, `load` called for the second only, `state.signIn`
  holds the first config id; `sign in chip loads after a ready gate`;
  `a session ended on the server asks the code then reloads` - first `load` rejects
  with `MfaRequiredError`: `ensureSession` called with `{ force: true }`, `load` twice.
- `chatService.test.ts`: `bus reauth on a 2FA user never prompts` - rpc whose
  `authenticate` throws `MfaRequiredError`; drive the bus `reauth` dep; the prompt fake
  records no call and the warning text does not contain `pre-example-1`.
- [ ] **Step 2: Run, expect failure** -
  `(cd $C && npx vitest run src/__tests__/chatListComponent.test.ts src/__tests__/chatService.test.ts)`.
- [ ] **Step 3: Implement**; catalogue; changelog entry under `[Unreleased]` `### Added`
  in both blocks, then
  `(cd $C && source ../../.venv.erplibre/bin/activate && mmg --verbose --yes CHANGELOG.base.md)`.
- [ ] **Step 4: Run, expect pass**; `(cd $C && npm test && npx vite build)`;
  `python3 script/analyse/check_comment_hygiene.py` on the changed files: no `identifiant`.
- [ ] **Step 5: Verify on a phone** against an Odoo 18 test base with the pairing
  module: pair by QR and skip the chat password; open the chat: the password is asked
  with the storage warning, the record then shows "Password: stored encrypted on this
  device". With a 2FA user, end the sessions in Odoo (My profile › Account Security ›
  Log out from all devices) and open the chat: the code is asked, the conversations
  load, and reopening asks nothing.
- [ ] **Step 6: Commit** `[ADD] chat: password and 2FA prompts at the chat's opening`
  - body: the chat list runs the sign-in gate per server before reading it; a
  cancelled server keeps its cache behind a Sign in chip; background reconnections
  never prompt.

---

## Self-review notes

- Spec coverage: password asked at the first chat opening for a key-mode record and
  stored encrypted with the warning (Tasks 3-4); 2FA code asked when the chat session
  expired, session reopened with the stored password and reused 24 h (Tasks 2-4); the
  chat never uses the key (Task 1 rules and grep gate). The post-scan chat password
  step is in the app plan (Task 9).
- Dependency stated in the header: the app plan's branch is merged or rebased under
  `dev/mobile_chat` before Task 2; Task 1 is that rebase and carries the transport
  port, the largest risk of this plan.
