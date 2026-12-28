# ERPLibre mobile NFC card tool — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** An NFC tool under Options in the mobile app that reads any NDEF card and writes, copies, erases and locks vCard, text and ERPLibre-JSON cards, with templates, read history, per-function settings and a "card received" screen for our JSON cards.

**Architecture:** A thin in-house Capacitor plugin (`NfcPlugin.java`) moves raw NDEF records (base64) and reports chip facts; all encoding, decoding, sizing and validation live in pure TypeScript modules under `src/services/nfc/`, unit-tested with vitest. Owl components under `src/components/options/nfc/` assemble them; templates and history go to SQLite through one migration; settings go to `localStorage`.

**Tech Stack:** Owl 2 (inline `xml` templates, `EnhancedComponent`), Capacitor 8, Android `NfcAdapter` reader mode, `@capacitor-community/sqlite`, vitest (environment `node`), JUnit 4 for the pure Java part.

**Spec:** `docs/superpowers/specs/2026-12-04-erplibre-mobile-nfc-design.md` (ERPLibre repo). Read it first.

**Repository:** all code paths below are relative to the mobile app repo `mobile/erplibre_home_mobile/` — its OWN git repo (remote `TechnoLibre`, upstream branch `main`, HEAD detached at start). The plan and spec live in the ERPLibre repo.

**Device checks:** every "Device check" step is deferred: implementers skip it and the final step of Task 11 hands the user one APK and the combined checklist. The on-card lock test is skipped (no spare card); lock is covered by code tests only.

## Global Constraints

- Android only, NDEF only; minSdk 24. No raw MIFARE Classic sectors, no 125 kHz.
- No new npm or Gradle dependency.
- MIME of our JSON: `application/vnd.erplibre+json`; envelope `{ "type": string, "version": number, "data": any }`.
- AAR: TNF external, type `android.com:pkg`, payload `ca.erplibre.home`. The "Open ERPLibre on touch" checkbox is **unchecked by default**.
- Contact picker through `Intent.ACTION_PICK` on `ContactsContract.Contacts.CONTENT_URI`; **no `READ_CONTACTS` permission**.
- Manifest: exactly one NFC intent filter, `NDEF_DISCOVERED` + `DEFAULT` + `mimeType="application/vnd.erplibre+json"`. No `TECH_DISCOVERED`/`TAG_DISCOVERED` filter.
- Secret-looking JSON keys (case-insensitive, contained in the key): `password`, `passwd`, `api_key`, `apikey`, `token`, `secret` → warning + confirmation before writing AND before saving a template. History stores reads as is.
- Lock: only the card last read (`expectedUid`), separate action, never combined with write or serial copy; warning naming the UID, then typing `VERROUILLER` (fr) / `LOCK` (en).
- History keeps the newest **500** reads.
- Settings, all default **on**: `tool`, `copy`, `templates`, `history`, `multiContent`, `lock`, `odooSource` (Odoo source shown only when ≥1 Application exists). A function off disappears from the tool screen. Settings screen is its own Options entry, reachable when `tool` is off. `tool` off also suppresses the "card received" screen (designer's call: off means NFC is off in the app).
- Every UI string in both `src/i18n/fr.ts` and `src/i18n/en.ts` (flat dotted keys, `nfc.*`); `i18n.test.ts` and `i18nKeyUsage.test.ts` enforce it.
- Feature catalogue `src/data/featureCatalog.ts` updated in the same commit as the feature (rule `.claude/rules/01-feature-catalog.md`); `featureCatalog.test.ts` enforces files exist.
- Commits: ERPLibre convention (`conf/template_claude_commands_commit.md` in the ERPLibre repo): `[TYPE] scope: subject` English ≤72 chars, bilingual body EN then `--- FR ---`, ≤8 lines per language, trailer `Assisted-by: <model>` only — never AI in `Co-authored-by:`, never `Claude-Session:`. Stage files by name, never `git add -A`.
- Comments say how the code works, present tense, nothing identifying (`.claude/rules/04-code-conventions.md` of ERPLibre). Test values are invented.

## Review Focus

1. **A contact exported by the phone is vCard 2.1 with `QUOTED-PRINTABLE` and `CHARSET=UTF-8`** (accents, folded `=` soft breaks) → the parsed form shows the right accented name, not `=C3=A9`. Test in Task 2.
2. **`Ndef.getMaxSize()` already excludes the TLV header** → a message of exactly `maxSize` bytes is accepted, `maxSize + 1` refused; size checks compare the raw NDEF message length with `maxSize`, no extra TLV bytes (this replaces the spec's "including the TLV overhead"). Test in Task 3; boundary write checked on device in Task 11.
3. **Serial copy with a card left on, or re-presented** → a UID already written in this run is not counted twice and the screen says "already copied". Test in Task 9.
4. **An Odoo server whose `res.partner` lacks a field (e.g. no `mobile`)** → the partner search still works, with that field empty. Test in Task 6.
5. **JSON form with duplicate or empty keys, or a nested object** → duplicate/empty keys refuse with a message; nested data cannot enter form mode and stays in text mode. Test in Task 1.

---

### Task 1: ERPLibre JSON envelope (pure)

**Files:**
- Create: `src/services/nfc/erplibreJson.ts`
- Test: `src/__tests__/nfcErplibreJson.test.ts`

**Interfaces:**
- Produces:
  - `interface ErplibreEnvelope { type: string; version: number; data: unknown }`
  - `wrapEnvelope(type: string, data: unknown, version = 1): ErplibreEnvelope`
  - `parseEnvelope(text: string): { ok: true; envelope: ErplibreEnvelope } | { ok: false; error: "invalid_json" | "not_envelope" }`
  - `type JsonRowKind = "string" | "number" | "boolean" | "null"`; `interface JsonRow { key: string; value: string; kind: JsonRowKind }`
  - `rowsFromData(data: unknown): JsonRow[] | null` — `null` unless `data` is a plain object whose values are all scalars/null
  - `dataFromRows(rows: JsonRow[]): { ok: true; data: Record<string, string | number | boolean | null> } | { ok: false; error: "empty_key" | "duplicate_key" | "bad_number" | "bad_boolean"; key: string }`
  - `findSecretKeys(data: unknown): string[]` — every key, at any depth, matching `/password|passwd|api_?key|apikey|token|secret/i`; returns dotted paths (`"auth.access_token"`)

- [ ] **Step 0: Branch** — in `mobile/erplibre_home_mobile`: `git switch -c dev/mobile_nfc` (from the detached `5f2cf01`, which is `TechnoLibre/main`).

- [ ] **Step 1: Write the failing tests**

```ts
import { describe, expect, it } from "vitest";
import { wrapEnvelope, parseEnvelope, rowsFromData, dataFromRows, findSecretKeys } from "../services/nfc/erplibreJson";

describe("erplibreJson", () => {
  it("round-trips an envelope", () => {
    const env = wrapEnvelope("demo.item", { a: 1 });
    expect(env).toEqual({ type: "demo.item", version: 1, data: { a: 1 } });
    expect(parseEnvelope(JSON.stringify(env))).toEqual({ ok: true, envelope: env });
  });
  it("rejects invalid JSON and non-envelopes", () => {
    expect(parseEnvelope("{")).toEqual({ ok: false, error: "invalid_json" });
    expect(parseEnvelope('{"a":1}')).toEqual({ ok: false, error: "not_envelope" });
    expect(parseEnvelope('{"type":"x","version":"1","data":1}')).toEqual({ ok: false, error: "not_envelope" });
  });
  it("converts flat data to typed rows and back", () => {
    const data = { name: "Zed", qty: 3, ok: true, none: null, code: "007" };
    const rows = rowsFromData(data)!;
    expect(rows.find(r => r.key === "code")).toEqual({ key: "code", value: "007", kind: "string" });
    expect(dataFromRows(rows)).toEqual({ ok: true, data });
  });
  it("refuses nested data in form mode", () => {
    expect(rowsFromData({ a: { b: 1 } })).toBeNull();
    expect(rowsFromData([1, 2])).toBeNull();
  });
  it("refuses empty, duplicate keys and bad scalars", () => {
    expect(dataFromRows([{ key: "", value: "x", kind: "string" }])).toMatchObject({ ok: false, error: "empty_key" });
    expect(dataFromRows([{ key: "a", value: "1", kind: "string" }, { key: "a", value: "2", kind: "string" }]))
      .toMatchObject({ ok: false, error: "duplicate_key", key: "a" });
    expect(dataFromRows([{ key: "n", value: "abc", kind: "number" }])).toMatchObject({ ok: false, error: "bad_number" });
    expect(dataFromRows([{ key: "b", value: "yes", kind: "boolean" }])).toMatchObject({ ok: false, error: "bad_boolean" });
  });
  it("finds secret-looking keys at any depth", () => {
    expect(findSecretKeys({ user: "u", Password: "p", auth: { access_token: "t" }, list: [{ apiKey: 1 }] }))
      .toEqual(["Password", "auth.access_token", "list.0.apiKey"]);
    expect(findSecretKeys({ name: "x" })).toEqual([]);
  });
});
```

- [ ] **Step 2: Run** `npx vitest run src/__tests__/nfcErplibreJson.test.ts` — Expected: FAIL, module not found.
- [ ] **Step 3: Implement** the interfaces above in `src/services/nfc/erplibreJson.ts`. Envelope validity: object with string `type` (non-empty), finite number `version`, own key `data`. `boolean` rows accept only `"true"`/`"false"`.
- [ ] **Step 4: Run** the same command — Expected: PASS.
- [ ] **Step 5: Commit** `src/services/nfc/erplibreJson.ts src/__tests__/nfcErplibreJson.test.ts` — subject `[ADD] nfc: ERPLibre JSON envelope, key/value rows, secret keys`.

### Task 2: vCard build and parse (pure)

**Files:**
- Create: `src/services/nfc/vcard.ts`
- Test: `src/__tests__/nfcVcard.test.ts`

**Interfaces:**
- Produces:
  - `interface VCardFields { fn: string; org?: string; title?: string; tel?: string; cell?: string; email?: string; url?: string; street?: string; city?: string; region?: string; zip?: string; country?: string }`
  - `type VCardFieldKey = keyof VCardFields`; `const VCARD_FIELD_ORDER: VCardFieldKey[]` (the order above)
  - `buildVCard(fields: VCardFields, include?: ReadonlySet<VCardFieldKey>): string` — vCard 3.0, CRLF line ends; `include` omitted = all non-empty fields; `fn` always written; `N` derived from `fn` (last word = family name)
  - `parseVCard(text: string): VCardFields` — accepts 2.1, 3.0, 4.0; unfolds lines; decodes `ENCODING=QUOTED-PRINTABLE` (with `CHARSET`, default UTF-8) and 3.0 escapes; `TEL` with `TYPE=CELL`/`CELL` → `cell`, other `TEL` → `tel` (first one wins); `ADR` components 3..6 → street, city, region, zip, country; `FN` missing → built from `N`

- [ ] **Step 1: Write the failing tests**

```ts
import { describe, expect, it } from "vitest";
import { buildVCard, parseVCard } from "../services/nfc/vcard";

const F = { fn: "Élise Zébu", org: "Atelier; Nord", title: "Gérante", tel: "+1 555 0100",
  cell: "+1 555 0199", email: "elise@example.org", url: "https://example.org",
  street: "1 rue X", city: "Ville", region: "QC", zip: "A1A 1A1", country: "Canada" };

describe("vcard", () => {
  it("builds vCard 3.0 with CRLF, N derived and escaping", () => {
    const v = buildVCard(F);
    expect(v.startsWith("BEGIN:VCARD\r\nVERSION:3.0\r\n")).toBe(true);
    expect(v).toContain("N:Zébu;Élise;;;\r\n");
    expect(v).toContain("ORG:Atelier\\; Nord\r\n");
    expect(v.endsWith("END:VCARD\r\n")).toBe(true);
  });
  it("round-trips every field", () => {
    expect(parseVCard(buildVCard(F))).toEqual(F);
  });
  it("writes only included fields, FN always", () => {
    const v = buildVCard(F, new Set(["email"]));
    expect(v).toContain("FN:Élise Zébu");
    expect(v).toContain("EMAIL");
    expect(v).not.toContain("TEL");
    expect(v).not.toContain("ADR");
  });
  it("parses an Android 2.1 export with quoted-printable accents and soft breaks", () => {
    const v = "BEGIN:VCARD\r\nVERSION:2.1\r\nN;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:Z=C3=A9bu;=C3=89lise;;;\r\n"
      + "FN;CHARSET=UTF-8;ENCODING=QUOTED-PRINTABLE:=C3=89lise Z=\r\n=C3=A9bu\r\nTEL;CELL:+1 555 0199\r\nEND:VCARD\r\n";
    expect(parseVCard(v)).toEqual({ fn: "Élise Zébu", cell: "+1 555 0199" });
  });
  it("parses folded 3.0 lines and builds FN from N when missing", () => {
    expect(parseVCard("BEGIN:VCARD\r\nVERSION:3.0\r\nN:Zébu;Élise;;;\r\nEMAIL:e@ex\r\n ample.org\r\nEND:VCARD").email).toBe("e@example.org");
    expect(parseVCard("BEGIN:VCARD\r\nVERSION:3.0\r\nN:Zébu;Élise;;;\r\nEND:VCARD").fn).toBe("Élise Zébu");
  });
});
```

- [ ] **Step 2: Run** `npx vitest run src/__tests__/nfcVcard.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** `src/services/nfc/vcard.ts` per Interfaces. Escape `\ ; , newline` per RFC 2426 on build; QP decoding produces bytes then `TextDecoder("utf-8")`.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** both files — `[ADD] nfc: vCard 3.0 builder and 2.1/3.0/4.0 parser`.

### Task 3: NDEF records, decoding and size (pure)

**Files:**
- Create: `src/services/nfc/ndef.ts`
- Test: `src/__tests__/nfcNdef.test.ts`

**Interfaces:**
- Consumes: nothing (no import of Tasks 1–2; the UI combines them).
- Produces:
  - `const TNF = { EMPTY: 0, WELL_KNOWN: 1, MIME: 2, ABSOLUTE_URI: 3, EXTERNAL: 4, UNKNOWN: 5 } as const`
  - `const MIME_VCARD = "text/vcard"`, `MIME_ERPLIBRE_JSON = "application/vnd.erplibre+json"`, `AAR_PACKAGE = "ca.erplibre.home"`
  - `interface WireRecord { tnf: number; type: string; id: string; payload: string }` (type/id/payload base64 — the plugin's wire format)
  - `interface NdefRecord { tnf: number; type: Uint8Array; id: Uint8Array; payload: Uint8Array }`
  - `toWire(r: NdefRecord): WireRecord`, `fromWire(w: WireRecord): NdefRecord`
  - `textRecord(text: string, lang: string): NdefRecord` (RTD `T`, UTF-8, status byte = lang length)
  - `mimeRecord(mime: string, text: string): NdefRecord` (UTF-8 payload)
  - `uriRecord(uri: string): NdefRecord` (RTD `U`, NFC Forum prefix table; `https://www.` → code 2, `https://` → 4)
  - `aarRecord(pkg: string = AAR_PACKAGE): NdefRecord`
  - `type DecodedRecord = { kind: "text"; text: string; lang: string } | { kind: "vcard"; text: string } | { kind: "json"; text: string } | { kind: "aar"; pkg: string } | { kind: "uri"; uri: string } | { kind: "empty" } | { kind: "other"; tnf: number; type: string; hex: string; text: string | null }` — `json` for our MIME, `vcard` for `text/vcard`/`text/x-vcard`; `text` of `other` is the payload when it decodes as UTF-8 without U+FFFD
  - `decodeRecord(r: NdefRecord): DecodedRecord`
  - `messageSize(records: NdefRecord[]): number` — bytes of the NDEF message (short-record header when payload < 256, 4-byte length otherwise, ID-length byte only when `id` non-empty); `[]` counts as the 3-byte empty record
  - `fitCheck(records: NdefRecord[], maxSize: number): { size: number; maxSize: number; fits: boolean }` — `fits = size <= maxSize` (Android's `maxSize` already excludes the TLV)

- [ ] **Step 1: Write the failing tests**

```ts
import { describe, expect, it } from "vitest";
import { textRecord, mimeRecord, uriRecord, aarRecord, decodeRecord, toWire, fromWire,
  messageSize, fitCheck, MIME_ERPLIBRE_JSON, MIME_VCARD } from "../services/nfc/ndef";

describe("ndef", () => {
  it("encodes a text record with its language", () => {
    const r = textRecord("Allô", "fr");
    expect(Array.from(r.payload.slice(0, 3))).toEqual([2, 0x66, 0x72]);
    expect(decodeRecord(r)).toEqual({ kind: "text", text: "Allô", lang: "fr" });
  });
  it("decodes vCard, JSON, AAR and URI", () => {
    expect(decodeRecord(mimeRecord(MIME_VCARD, "BEGIN:VCARD"))).toEqual({ kind: "vcard", text: "BEGIN:VCARD" });
    expect(decodeRecord(mimeRecord(MIME_ERPLIBRE_JSON, "{}"))).toEqual({ kind: "json", text: "{}" });
    expect(decodeRecord(aarRecord())).toEqual({ kind: "aar", pkg: "ca.erplibre.home" });
    const u = uriRecord("https://example.org/a");
    expect(u.payload[0]).toBe(4);
    expect(decodeRecord(u)).toEqual({ kind: "uri", uri: "https://example.org/a" });
  });
  it("shows unknown records as hex and text", () => {
    const d = decodeRecord({ tnf: 4, type: new TextEncoder().encode("example.com:x"), id: new Uint8Array(), payload: new Uint8Array([0x68, 0x69]) });
    expect(d).toEqual({ kind: "other", tnf: 4, type: "example.com:x", hex: "68 69", text: "hi" });
  });
  it("round-trips the wire format", () => {
    const r = aarRecord();
    expect(fromWire(toWire(r))).toEqual(r);
  });
  it("sizes short and long records", () => {
    const short = textRecord("a", "en");               // payload 4 → 1+1+1+1+4 = 8
    expect(messageSize([short])).toBe(8);
    const long = mimeRecord("x/y", "z".repeat(300));   // 1+1+4+3+300 = 309
    expect(messageSize([long])).toBe(309);
    expect(messageSize([short, long])).toBe(317);
    expect(messageSize([])).toBe(3);
  });
  it("accepts exactly maxSize and refuses one more", () => {
    const r = mimeRecord("x/y", "z".repeat(100));      // 1+1+1+3+100 = 106
    expect(fitCheck([r], 106)).toEqual({ size: 106, maxSize: 106, fits: true });
    expect(fitCheck([r], 105).fits).toBe(false);
  });
});
```

- [ ] **Step 2: Run** `npx vitest run src/__tests__/nfcNdef.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** `src/services/nfc/ndef.ts` per Interfaces. Base64 via `btoa`/`atob` over byte strings (available in Node 18+).
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** both files — `[ADD] nfc: NDEF record codec and message size check`.

### Task 4: Storage — templates, history, settings

**Files:**
- Modify: `src/services/databaseService.ts` (add `createNfcTables()` next to `createTagsTable()` ~l.911)
- Create: `src/services/migrations/addNfcTables.ts`
- Modify: `src/js/app.ts` (import ~l.13-31; migration list entry after `2026042601` ~l.226)
- Create: `src/services/nfc/nfcStore.ts`, `src/services/nfc/nfcSettings.ts`
- Test: `src/__tests__/nfcStore.test.ts`, `src/__tests__/nfcSettings.test.ts`

**Interfaces:**
- Consumes: `WireRecord` (Task 3).
- Produces:
  - `DatabaseService.createNfcTables(): Promise<void>` — `nfc_templates (id TEXT PRIMARY KEY NOT NULL, name TEXT NOT NULL, records_json TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL)` and `nfc_reads (id TEXT PRIMARY KEY NOT NULL, read_at TEXT NOT NULL, uid TEXT NOT NULL, chip TEXT NOT NULL, records_json TEXT NOT NULL)`, `IF NOT EXISTS`, ISO-8601 timestamps
  - migration `addNfcTables(db): Promise<MigrationResult>` registered as `{ version: 2026120401, description: "Tables nfc_templates et nfc_reads de l'outil NFC", run: addNfcTables }`
  - `const NFC_HISTORY_LIMIT = 500`
  - `interface NfcTemplate { id: string; name: string; records: WireRecord[]; createdAt: string; updatedAt: string }`
  - `interface NfcRead { id: string; readAt: string; uid: string; chip: string; records: WireRecord[] }`
  - `class NfcStore { constructor(db: DatabaseService); listTemplates(): Promise<NfcTemplate[]> /* by name */; saveTemplate(name: string, records: WireRecord[], id?: string): Promise<NfcTemplate>; deleteTemplate(id: string): Promise<void>; addRead(r: { uid: string; chip: string; records: WireRecord[] }): Promise<NfcRead>; listReads(): Promise<NfcRead[]> /* newest first */; deleteRead(id: string): Promise<void>; clearReads(): Promise<void> }` — uses `db.rawQuery`/`db.rawRun`, ids `uuidv4()`; `addRead` prunes to the newest `NFC_HISTORY_LIMIT`
  - `type NfcSettingKey = "tool" | "copy" | "templates" | "history" | "multiContent" | "lock" | "odooSource"`; `type NfcSettings = Record<NfcSettingKey, boolean>`
  - `getNfcSettings(): NfcSettings` (missing key → `true`), `setNfcSetting(key: NfcSettingKey, on: boolean): void` — `localStorage` key `options.nfc.<key>`, values `"true"`/`"false"`

- [ ] **Step 1: Write the failing tests**

`nfcStore.test.ts` — real `DatabaseService` on the SQLite mock (pattern of `src/__tests__/tagService.test.ts`: `db = new DatabaseService(); await db.initialize(); await db.createNfcTables(); store = new NfcStore(db);`):
- `it("saves, lists by name, updates and deletes templates")` — save "Zeta" then "Alpha" → names `["Alpha","Zeta"]`; `saveTemplate("Alpha2", recs, alpha.id)` renames that row in place (same id, same `createdAt`, count unchanged); delete → one left; `records` round-trip `toEqual` the input.
- `it("keeps only the newest 500 reads")` — 502 `addRead` with increasing `readAt` (fake timers or injected clock) → `listReads()` length 500, first is the 502nd, the two oldest gone.
- `it("clears the history")` → `[]`.

`nfcSettings.test.ts` — `vi.stubGlobal("localStorage", <Map-backed getItem/setItem>)`:
- `it("defaults every function on")` → all seven `true`.
- `it("persists a switch")` → `setNfcSetting("lock", false)` → `getNfcSettings().lock === false`, storage key `"options.nfc.lock"` equals `"false"`.

Plus in `src/__tests__/migrations.test.ts`, following its existing cases: `addNfcTables` creates both tables (`PRAGMA table_info` lists `records_json`).

- [ ] **Step 2: Run** `npx vitest run src/__tests__/nfcStore.test.ts src/__tests__/nfcSettings.test.ts src/__tests__/migrations.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** the Interfaces; register the migration in `src/js/app.ts`.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** the seven files — `[ADD] nfc: templates and read history tables, tool settings`.

### Task 5: Native plugin `NfcPlugin`

**Files:**
- Create: `android/app/src/main/java/ca/erplibre/home/nfc/NfcChipGuess.java` (pure)
- Create: `android/app/src/main/java/ca/erplibre/home/nfc/NfcPlugin.java`
- Create: `android/app/src/test/java/ca/erplibre/home/nfc/NfcChipGuessTest.java`
- Modify: `android/app/src/main/java/ca/erplibre/home/MainActivity.java` (`registerPlugin(NfcPlugin.class);` after `SmsGatewayPlugin`, l.51)
- Modify: `android/app/src/main/AndroidManifest.xml` (`<uses-permission android:name="android.permission.NFC" />`, `<uses-feature android:name="android.hardware.nfc" android:required="false" />` near l.182-198)
- Create: `src/plugins/nfcPlugin.ts`

**Interfaces:**
- Consumes: `WireRecord` (Task 3) for the TS types.
- Produces (`src/plugins/nfcPlugin.ts`, `registerPlugin<NfcPluginApi>("NfcPlugin")`, exported as `NfcPlugin`):
  - `type NfcChip = "NTAG213" | "NTAG215" | "NTAG216" | "MIFARE Ultralight" | "MIFARE Classic" | "ISO 15693" | "unknown"`
  - `interface NfcWireTag { uid: string /* "04:A2:…" upper hex */; techs: string[] /* simple class names */; chip: NfcChip; ndef: boolean; maxSize: number; usedSize: number; writable: boolean; canMakeReadOnly: boolean; ndefFormatable: boolean; records: WireRecord[] }`
  - `type NfcAction = "write" | "erase" | "lock"`; `type NfcFailure = "too_large" | "read_only" | "not_ndef" | "io" | "lost" | "verify_failed" | "wrong_card" | "cannot_lock"`
  - methods: `getStatus(): Promise<{ supported: boolean; enabled: boolean }>`, `openSettings(): Promise<void>` (`Settings.ACTION_NFC_SETTINGS`), `startSession(): Promise<void>`, `stopSession(): Promise<void>`, `armWrite(o: { records: WireRecord[] }): Promise<void>`, `armErase(): Promise<void>`, `armLock(o: { expectedUid: string }): Promise<void>`, `disarm(): Promise<void>`, `pickContact(): Promise<{ cancelled: boolean; vcard?: string }>`, `getLaunchTag(): Promise<{ records: WireRecord[] | null }>` (returns and clears)
  - events: `tag` (`NfcWireTag`, emitted only when nothing is armed), `written` (`{ action: NfcAction; uid: string }`), `writeError` (`{ action: NfcAction; reason: NfcFailure; uid: string | null }`), `launchTag` (`{ records: WireRecord[] }`, `notifyListeners(..., true)` so it is retained until a listener exists)
  - Java: `NfcChipGuess.guess(String[] techs, byte[] getVersionResponse /* nullable */, short sak): String` — NTAG21x from the `GET_VERSION` (0x60) storage-size byte (index 6: `0x0F`→213, `0x11`→215, `0x13`→216); `MifareUltralight` without that → "MIFARE Ultralight"; `MifareClassic` → "MIFARE Classic"; `NfcV` → "ISO 15693"; else "unknown"

- [ ] **Step 1: Write the failing JUnit test** `NfcChipGuessTest`: `guess({"NfcA","MifareUltralight","Ndef"}, {0x00,0x04,0x04,0x02,0x01,0x00,0x11,0x03}, (short)0)` → `"NTAG215"`; same with `0x0F` → `"NTAG213"`, `0x13` → `"NTAG216"`; null version + `MifareUltralight` → `"MIFARE Ultralight"`; `{"NfcA","MifareClassic"}` → `"MIFARE Classic"`; `{"NfcV"}` → `"ISO 15693"`; `{"IsoDep"}` → `"unknown"`.
- [ ] **Step 2: Run** `cd android && ./gradlew testDebugUnitTest --tests 'ca.erplibre.home.nfc.NfcChipGuessTest'` — Expected: FAIL (class missing).
- [ ] **Step 3: Implement** `NfcChipGuess.java`, then `NfcPlugin.java` (`@CapacitorPlugin(name = "NfcPlugin")`):
  - Reader mode: `enableReaderMode(activity, callback, FLAG_READER_NFC_A | NFC_B | NFC_F | NFC_V, null)`; `handleOnPause` disables it, `handleOnResume` re-enables when the session is active.
  - In the tag callback (binder thread): if armed → perform the action, then `disarm`; else read and emit `tag`. `GET_VERSION` through `NfcA.transceive({0x60})` inside try/catch, only when techs include `MifareUltralight`.
  - Write: refuse `too_large` when `message.getByteArrayLength() > ndef.getMaxSize()`; `read_only` when not writable; format through `NdefFormatable` when the card is not NDEF yet; after `writeNdefMessage`, re-read and compare `toByteArray()` → `verify_failed` on mismatch. `TagLostException` → `lost`, other `IOException`/`FormatException` → `io`.
  - Erase: Ndef → write a message of one `TNF_EMPTY` record; `NdefFormatable` → `format` with it; neither → `not_ndef`.
  - Lock: UID ≠ `expectedUid` → `wrong_card` (nothing done); `!canMakeReadOnly()` → `cannot_lock`; else `makeReadOnly()`.
  - Contact: `startActivityForResult(call, new Intent(Intent.ACTION_PICK, ContactsContract.Contacts.CONTENT_URI), "contactPicked")`; `@ActivityCallback contactPicked` reads the lookup key, opens `Uri.withAppendedPath(Contacts.CONTENT_VCARD_URI, lookupKey)` via `ContentResolver.openAssetFileDescriptor` and returns the text (pattern: `SmsGatewayPlugin.requestDialerRole`, l.427-439).
  - Launch: in `load()` and `handleOnNewIntent`, an `ACTION_NDEF_DISCOVERED` intent's `EXTRA_NDEF_MESSAGES[0]` is kept as pending and emitted as `launchTag` (retained).
- [ ] **Step 4: Run** the JUnit command — Expected: PASS. Then `npm run build && npx cap sync android && (cd android && ./gradlew assembleDebug)` — Expected: `BUILD SUCCESSFUL`.
- [ ] **Step 5: Write `src/plugins/nfcPlugin.ts`** with the Interfaces above (doc comment per method, like `keepAwakePlugin.ts`). `npx tsc --noEmit` — Expected: no new error.
- [ ] **Step 6: Commit** the six files — `[ADD] nfc: native plugin, reader mode, NDEF write, erase, lock`.

### Task 6: Odoo partner source

**Files:**
- Modify: `src/services/syncService.ts` (public method near `getOdooExplorer`, l.566)
- Modify: `src/services/nfc/vcard.ts` (mapping)
- Test: `src/__tests__/syncService.test.ts` (new `describe`), `src/__tests__/nfcVcard.test.ts`

**Interfaces:**
- Consumes: `VCardFields` (Task 2), private `callWithAuth`/`jsonRpc`.
- Produces:
  - `interface OdooPartner { id: number; name: string; function?: string; parent_id?: [number, string] | false; phone?: string | false; mobile?: string | false; email?: string | false; website?: string | false; street?: string | false; street2?: string | false; city?: string | false; zip?: string | false; state_id?: [number, string] | false; country_id?: [number, string] | false }` (exported from `syncService.ts`)
  - `SyncService.searchPartners(creds: SyncCredentials, query: string, limit = 20): Promise<OdooPartner[]>` — first `fields_get` on `res.partner` (`attributes: ["type"]`) once per call, requests only the wanted fields that exist; domain `["|", ["name", "ilike", query], ["email", "ilike", query]]`, order `"name asc"`
  - `vCardFromPartner(p: OdooPartner): VCardFields` in `vcard.ts` — `org` = `parent_id[1]`, `street` = street + `", "` + street2 when both, `region` = `state_id[1]`, `country` = `country_id[1]`, `false` → field absent

- [ ] **Step 1: Write the failing tests** — in `syncService.test.ts`, with the session setup of the `pushNote` describe block and a `fetch` mock that answers `fields_get` then `search_read` in order:
  - `it("searchPartners asks only for fields the server has")` — `fields_get` result lacks `mobile` → the `search_read` body's `kwargs.fields` excludes `"mobile"` and includes `"email"`; the result is the mocked rows.
  - `it("searchPartners searches name or email")` — `kwargs.domain` equals the domain above, `kwargs.limit` 20.
  - In `nfcVcard.test.ts`: `it("maps an Odoo partner")` — `{ id: 7, name: "Élise Zébu", parent_id: [3, "Atelier Nord"], phone: false, email: "e@example.org", street: "1 rue X", street2: "app. 2", state_id: [1, "QC"], country_id: [2, "Canada"] }` → `{ fn: "Élise Zébu", org: "Atelier Nord", email: "e@example.org", street: "1 rue X, app. 2", region: "QC", country: "Canada" }`.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/syncService.test.ts src/__tests__/nfcVcard.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** both.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** — `[ADD] nfc: Odoo partner search as a vCard source`.

### Task 7: Tool screen — status, read view, settings, entries

**Files:**
- Create: `src/components/options/nfc/options_nfc_component.ts` + `.scss` (route `/options/nfc`)
- Create: `src/components/options/nfc/nfc_records_view_component.ts` (shared decoded-records view, reused by Tasks 9–10)
- Create: `src/components/options/nfc/options_nfc_settings_component.ts` (route `/options/nfc_settings`)
- Create: `src/services/nfc/tagSummary.ts`; Test: `src/__tests__/nfcTagSummary.test.ts`
- Modify: `src/js/routes.ts` (two imports + two entries next to `/options/sms_gateway`, l.52), `src/components/options/options_component.ts` (two `<li>` links like l.84-88 with handlers like l.138), `src/css/components.scss` (`@use` like l.66), `src/i18n/fr.ts`, `src/i18n/en.ts`, `src/data/featureCatalog.ts`

**Interfaces:**
- Consumes: `NfcPlugin`, `NfcWireTag` (Task 5); `fromWire`, `decodeRecord`, `DecodedRecord` (Task 3); `parseEnvelope` (Task 1); `parseVCard` (Task 2); `NfcStore`, `getNfcSettings`, `setNfcSetting` (Task 4).
- Produces:
  - `summarizeTag(tag: NfcWireTag): { title: string /* "NTAG215 · 04:A2:…:80" */; capacity: string /* "212 / 504" */; flags: { writable: boolean; lockable: boolean }; records: DecodedRecord[] }` — UID shortened to first two and last byte when longer than 4 bytes
  - `NfcRecordsViewComponent` props `{ records: WireRecord[] }`: vCard → contact sheet (`parseVCard`), JSON → `type`/`version` + pretty `data` (or the raw text and the parse error), text, URI, AAR, other → type + hex + text
  - `OptionsNfcComponent` state shared by Tasks 8–9: `{ native, status: { supported, enabled }, settings: NfcSettings, lastTag: NfcWireTag | null, mode: "idle" | "write" | "copy" | "erase" | "lock", message: string | null }`
  - catalogue root `{ id: "nfc", label: { en: "NFC cards", fr: "Cartes NFC" }, demo: { kind: "route", url: "/options/nfc" }, status: "experimental", permissions: ["nfc"] }` with children `nfc.read`, `nfc.settings` (later tasks add theirs)

- [ ] **Step 1: Write the failing test** `nfcTagSummary.test.ts`: a tag `{ uid: "04:A2:11:22:33:44:80", chip: "NTAG215", maxSize: 504, usedSize: 212, writable: true, canMakeReadOnly: true, records: [toWire(aarRecord())], … }` → `title === "NTAG215 · 04:A2:…:80"`, `capacity === "212 / 504"`, `records[0].kind === "aar"`.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/nfcTagSummary.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** `tagSummary.ts`, then the components. Tool screen: not native → `nfc.android_only`; `!supported` → `nfc.unsupported`; `!enabled` → `nfc.disabled` + button `openSettings()`, re-check status on resume. `settings.tool === false` → `nfc.tool_off` + link to `/options/nfc_settings`. Otherwise `startSession()` in `onMounted`, `stopSession()` + `removeAllListeners` in `onWillUnmount`; on `tag` → `lastTag`, and `NfcStore.addRead` when `settings.history`. Settings screen: one switch per `NfcSettingKey`, labels `nfc.setting.<key>`. A ⚙ link on the tool screen opens it. Catalogue node lists the new files.
- [ ] **Step 4: Run** `npx vitest run` (whole suite: i18n, i18nKeyUsage, featureCatalog included) — Expected: PASS. `npm run build` — Expected: success.
- [ ] **Step 5: Device check:** `./build-android.sh` then `./install-android.sh`; Options › NFC; touch the test card → chip, UID, capacity, records shown; it appears in no other app meanwhile.
- [ ] **Step 6: Commit** the files listed — `[ADD] nfc: tool screen reads cards, settings screen`.

### Task 8: Write editor, templates

**Files:**
- Create: `src/components/options/nfc/nfc_write_component.ts` (+ styles in the tool's `.scss`)
- Create: `src/services/nfc/composer.ts`; Test: `src/__tests__/nfcComposer.test.ts`
- Modify: `options_nfc_component.ts`, `src/i18n/fr.ts`, `src/i18n/en.ts`, `src/data/featureCatalog.ts` (children `nfc.write`, `nfc.templates`)

**Interfaces:**
- Consumes: Tasks 1–6.
- Produces:
  - `type ContentDraft = { kind: "vcard"; fields: VCardFields; include: VCardFieldKey[] } | { kind: "text"; text: string; lang: string } | { kind: "json"; type: string; dataText: string }`
  - `compose(drafts: ContentDraft[], openApp: boolean): { ok: true; records: NdefRecord[]; secrets: string[] } | { ok: false; error: "empty" | "invalid_json" | "missing_type" | "missing_fn"; index: number }` — order kept; AAR appended LAST when `openApp`; `secrets` = `findSecretKeys` over every JSON draft's data
  - `draftsFromRecords(records: WireRecord[]): { drafts: ContentDraft[]; openApp: boolean }` — inverse, for templates and history; the AAR becomes `openApp`; a record with no draft kind (URI, other) is skipped
  - Template save: `NfcStore.saveTemplate(name, compose(...).records.map(toWire))`

- [ ] **Step 1: Write the failing tests** `nfcComposer.test.ts`:
  - `it("puts the AAR last and only when asked")` — one vCard draft, `openApp` true → kinds `["vcard","aar"]`; false → `["vcard"]`.
  - `it("keeps multi-content order")` — json then text → decoded kinds `["json","text"]`.
  - `it("reports secrets from JSON drafts")` → `secrets` `["token"]` for `dataText: '{"token":"x"}'`.
  - `it("refuses invalid drafts")` — `[]` → `empty`; bad JSON → `invalid_json` index 0; json with `type: ""` → `missing_type`; vCard `fn: ""` → `missing_fn`.
  - `it("rebuilds drafts from records")` — `draftsFromRecords(compose(d, true).records.map(toWire))` → `{ drafts: d, openApp: true }`.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/nfcComposer.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** `composer.ts`, then `NfcWriteComponent`:
  - type picker vCard / Text / JSON; with `settings.multiContent` an "Add content" list with up/down/remove and the hint `nfc.write.json_first` when a JSON draft is not first.
  - vCard source Form / Phone (`pickContact` → `parseVCard`) / Odoo (`settings.odooSource` and `appService.getApps()` non-empty; app picker, search box → `searchPartners` → `vCardFromPartner`); a checkbox per field (`include`).
  - JSON: type field + Form ⇄ Text switch; Form uses `rowsFromData`/`dataFromRows` and is disabled with `nfc.json.nested` when `rowsFromData` is `null`.
  - Checkbox `nfc.write.open_app`, unchecked; when checked and a vCard draft exists, hint `nfc.write.open_app_vcard` (Android opens ERPLibre instead of Contacts; a phone without ERPLibre reaches a missing Play Store page).
  - Gauge: `fitCheck(records, lastTag?.maxSize ?? 0)`; without a card read yet, show the size alone and the three NTAG references (144/504/888) as text. The write button is disabled when `fits` is false.
  - Secrets: non-empty `secrets` → `Dialog.confirm` with `nfc.secret_warning` (keys listed) before write and before template save.
  - Write → `armWrite({ records: records.map(toWire) })`, mode `write`, wait for `written`/`writeError`, message `nfc.result.<reason>`.
  - Templates (`settings.templates`): list, load (→ `draftsFromRecords`), rename via save with id, delete with confirm.
- [ ] **Step 4: Run** `npx vitest run` — Expected: PASS; `npm run build` — success.
- [ ] **Step 5: Device check:** write a vCard (form) and read it back with the tool; a second phone/Contacts opens it as a contact; write JSON and text; save, reload, delete a template.
- [ ] **Step 6: Commit** — `[ADD] nfc: write vCard, text and JSON, multi-content, templates`.

### Task 9: Serial copy, erase, lock, history

**Files:**
- Create: `src/services/nfc/serialCopy.ts`, `src/services/nfc/lockConfirm.ts`; Test: `src/__tests__/nfcSerialCopy.test.ts`
- Create: `src/components/options/nfc/nfc_history_component.ts`
- Modify: `options_nfc_component.ts`, i18n files, `src/data/featureCatalog.ts` (children `nfc.copy`, `nfc.erase`, `nfc.lock`, `nfc.history`)

**Interfaces:**
- Consumes: Tasks 3–8.
- Produces:
  - `class SerialCopy { constructor(records: WireRecord[]); readonly records: WireRecord[]; record(uid: string): "counted" | "already"; get count(): number }`
  - `const LOCK_WORD = { fr: "VERROUILLER", en: "LOCK" }`; `lockWordMatches(input: string, lang: "fr" | "en"): boolean` — trims, case-sensitive

- [ ] **Step 1: Write the failing tests** `nfcSerialCopy.test.ts`:
  - `it("counts distinct cards only")` — `record("A")` → `counted`, `record("A")` → `already`, `record("B")` → `counted`, `count === 2`.
  - `it("matches the lock word exactly")` — `("VERROUILLER","fr")` true, `(" VERROUILLER ","fr")` true, `("verrouiller","fr")` false, `("LOCK","fr")` false, `("LOCK","en")` true.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/nfcSerialCopy.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** both modules, then in the tool screen:
  - Copy (`settings.copy`, after a read): `new SerialCopy(lastTag.records)`; arm `armWrite`, on `written` call `record(uid)` and re-arm; counter on screen; `already` shows `nfc.copy.already`; a Stop button calls `disarm()`.
  - Erase: `Dialog.confirm` (`nfc.erase.confirm`) → `armErase()`.
  - Lock (`settings.lock`, only with a `lastTag` whose `canMakeReadOnly`): first dialog `nfc.lock.warning` naming `lastTag.uid`; second `Dialog.prompt` asking for `LOCK_WORD[lang]`; only on `lockWordMatches` → `armLock({ expectedUid: lastTag.uid })`. `wrong_card` → `nfc.result.wrong_card`.
  - History (`settings.history`): list newest first (date, chip, UID, first record summary); open an entry → `NfcRecordsViewComponent`; actions "Copy to cards" (→ serial copy with its records), "Save as template" (secret warning), delete, clear all with confirm.
- [ ] **Step 4: Run** `npx vitest run` — PASS; `npm run build` — success.
- [ ] **Step 5: Device check:** copy one read to two cards (counter 2, re-presenting the first says already copied); erase a card (read back empty); lock a SPARE card only: wrong card refused, then the right card becomes read-only.
- [ ] **Step 6: Commit** — `[ADD] nfc: serial copy, erase, lock behind a typed word, history`.

### Task 10: Receiving side

**Files:**
- Modify: `android/app/src/main/AndroidManifest.xml` (intent filter on `MainActivity`, next to the `SEND` filter ~l.49)
- Create: `src/components/options/nfc/nfc_received_component.ts` (route `/nfc/received`)
- Create: `src/services/nfc/received.ts`; Test: `src/__tests__/nfcReceived.test.ts`
- Modify: `src/js/routes.ts`, `src/js/app.ts` (after the router is ready), i18n files, `src/data/featureCatalog.ts` (child `nfc.receive`, `howItWorks` explaining first-record matching)

**Interfaces:**
- Consumes: `NfcPlugin.getLaunchTag`, `launchTag` (Task 5); `NfcRecordsViewComponent` (Task 7); `NfcStore.addRead`, `getNfcSettings` (Task 4).
- Produces:
  - `setPendingReceived(records: WireRecord[]): void`, `takePendingReceived(): WireRecord[] | null`
  - `shouldShowReceived(settings: NfcSettings, records: WireRecord[] | null): boolean` — true only when `settings.tool` and `records` non-empty

```xml
<intent-filter>
    <action android:name="android.nfc.action.NDEF_DISCOVERED" />
    <category android:name="android.intent.category.DEFAULT" />
    <data android:mimeType="application/vnd.erplibre+json" />
</intent-filter>
```

- [ ] **Step 1: Write the failing test** `nfcReceived.test.ts`: `shouldShowReceived` false when `tool` off, false for `null` and `[]`, true otherwise; `takePendingReceived()` returns the set records once, then `null`.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/nfcReceived.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** `received.ts`; in `app.ts` (native only): `getLaunchTag()` at boot and a `launchTag` listener → when `shouldShowReceived` → `setPendingReceived`, add to history when `settings.history` (uid `""`, chip `"unknown"`: Android passes no tag object here), navigate `/nfc/received`. The screen shows `NfcRecordsViewComponent` of `takePendingReceived()`, or `nfc.received.none`. Add the intent filter.
- [ ] **Step 4: Run** `npx vitest run` — PASS; `npm run build && npx cap sync android && (cd android && ./gradlew assembleDebug)` — `BUILD SUCCESSFUL`.
- [ ] **Step 5: Device check:** app closed, touch a JSON card (no AAR) → app opens on its content; app in background → same; vCard with AAR → app home, nothing shown; vCard without AAR → Contacts, never ERPLibre; `tool` off → JSON card opens the app home only.
- [ ] **Step 6: Commit** — `[ADD] nfc: ERPLibre JSON cards open the app on their content`.

### Task 11: Documentation and final verification

**Files:**
- Modify: `doc/NATIVE_PLUGINS.base.md` (new `## NfcPlugin` section, EN and FR parts, like `SmsGatewayPlugin` l.1019/1120)
- Modify: `CHANGELOG.base.md` (Unreleased entry "NFC cards (Options › NFC)")
- Regenerated: `doc/NATIVE_PLUGINS.md`, `doc/NATIVE_PLUGINS.fr.md`, `CHANGELOG.md`, `CHANGELOG.fr.md` — never edited by hand

- [ ] **Step 1: Write** the plugin section (methods, events, failure reasons, the single intent filter and why, reader mode lifecycle, no `READ_CONTACTS`) and the changelog entry.
- [ ] **Step 2: Regenerate** from the ERPLibre root: `source .venv.erplibre/bin/activate && mmg --verbose --yes mobile/erplibre_home_mobile/doc/NATIVE_PLUGINS.base.md && mmg --verbose --yes mobile/erplibre_home_mobile/CHANGELOG.base.md` (`make doc_markdown` skips `mobile/`). Expected: the four generated files change, nothing else.
- [ ] **Step 3: Full verification:** `npx vitest run` — all PASS; `cd android && ./gradlew testDebugUnitTest assembleDebug` — `BUILD SUCCESSFUL`; Review Focus 2 on device: write a message of exactly `maxSize` bytes (JSON padded) → succeeds; one byte more → refused before arming.
- [ ] **Step 4: Commit** the six doc files — `[ADD] doc: NFC plugin reference and changelog entry`.
