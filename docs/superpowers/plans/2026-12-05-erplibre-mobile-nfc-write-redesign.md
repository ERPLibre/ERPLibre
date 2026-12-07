# ERPLibre mobile NFC write redesign and geographic points — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the NFC write form with a three-step guided flow (Choose → Verify → Approach) built from a registry of content "writers", add the Note and Geographic point writers, and let a card holding a `geo:` point open the phone's map app when read.

**Architecture:** Each writer is a pure logic object (`src/services/nfc/writers/<id>.ts`: draft factory, `compose`, parts, recognition of its own records) joined to an Owl editor component (`src/components/options/nfc/writers/<id>_editor.ts`) and registered in one list (`writerRegistry.ts`). The write screen (`nfc_write_component.ts`, same class name) renders only from that list: step 1 tiles, step 2 = the writer's editor plus a generic parts preview, gauge and actions. Step 3 is a dark overlay owned by the tool screen, driven by a new `writeProgress` plugin event. A new native `openGeo` method opens `geo:` URIs with `ACTION_VIEW`.

**Tech Stack:** Owl 2 (inline `xml`, AOT-precompiled by the Vite plugin, nothing to register), `EnhancedComponent`, Capacitor 8 (`@capacitor/geolocation`, `@capacitor/dialog`), Android `NfcAdapter` reader mode, vitest (environment `node`, Owl mock: components are instantiated with `new`, `env`/`props` set by hand, `setup()` called, never mounted), JUnit 4 for pure Java.

**Spec:** `docs/superpowers/specs/2026-12-05-erplibre-mobile-nfc-write-redesign-design.md` (binding), extending `docs/superpowers/specs/2026-12-04-erplibre-mobile-nfc-design.md`. Mockups (layout, copy, colours; design-canvas files, read as mockups, not code): the design canvas «Écriture NFC conviviale et notes vers carte», files `project/{Main,Contact,Note,Approcher}.dc.html`. Read the spec first.

**Repository:** code paths are relative to `mobile/erplibre_home_mobile/`, its own git repo, branch `dev/mobile_nfc` (already checked out; the contact fixes `fef2c6c` and `d0dc9ab` are on it). The plan and spec live in the ERPLibre repo and are not committed by implementers.

**Run tests:** `npx vitest run src/__tests__/<file>` from `mobile/erplibre_home_mobile/`; Java: `cd android && ./gradlew testDebugUnitTest --tests '<class>'`. Device checks are not run by implementers: Task 17 writes the checklist.

## Global Constraints

- Android only; no new npm or Gradle dependency; no new Android permission (location is already declared for notes; `READ_CONTACTS` stays absent).
- Writers at launch, tile order: Contact (10), Note (20), Texte (30), Lien web (40), Données ERPLibre (50), Point géographique (60), Copier une carte (70). The write screen code names no writer: it reads the registry only.
- Writer availability: Contact always (its Odoo source only when `settings.odooSource` and ≥1 application); Note, Texte, Lien web, Données ERPLibre, Point géographique always; Copier une carte only when `settings.copy`.
- Geo record: NDEF URI record (`uriRecord`, prefix code 0) `geo:<lat>,<lon>?q=<lat>,<lon>(<label>)`, both numbers with exactly 6 decimals (`-0.000000` written `0.000000`), label percent-encoded (`encodeURIComponent`, then `(`→`%28`, `)`→`%29`); without a label `geo:<lat>,<lon>?q=<lat>,<lon>`. Latitude in [-90, 90], longitude in [-180, 180], finite.
- Note envelope: MIME `application/vnd.erplibre+json`, `{ "type": "note", "version": 1, "data": CardNote }`, compact JSON. Importing always creates a NEW local note (new ids), never overwrites.
- Odoo note link: `<odooUrl without trailing "/">/web#id=<odooId>&model=project.task&view_type=form`, from `NoteSyncInfo.odooUrl` / `odooId`; offered only when both are set.
- Chip reference capacities (spec values): NTAG213 144, NTAG215 504, NTAG216 888 bytes. The card actually read (`lastTag.maxSize`) stays authoritative for blocking a write.
- NFC setting `options.nfc.geoOpen` = `"button"` (default, also for any unknown stored value) | `"auto"`. Auto-open happens only in the NFC tool on a `tag` event, never on the "card received" screen nor in the history.
- `openGeo` accepts only a `geo:` URI (case-insensitive scheme, ≤ 2048 chars, no control or whitespace characters); ERPLibre never declares an intent filter for `geo:`.
- Secret warning on every writer, serial copy included: `recordSecrets()` scans every record kind that carries text (JSON keys as today, plus words in text, vCard and URI records) and the existing confirm dialog runs before arming and before saving a template.
- Visual language: ground `#f4f6f9`, ink `#141a23`, muted `#4b5565`, accent `#1d4fc4`, white cards radius 16 px, success `#1f6b47` on `#e6f4ee`, approach screen `#10213f`; headings `"Space Grotesk", var(--app-font-family)`, body `Inter, var(--app-font-family)` — no font file is bundled (offline app), the stack falls back to the app font. Touch targets ≥ 44 px; real `<button>`, `<label>`, `role="radiogroup"`/`aria-pressed` as in the mockups.
- Every UI string in `src/i18n/fr.ts` and `src/i18n/en.ts` (flat `nfc.*` keys); `i18nKeyUsage.test.ts` requires each literal `t("key")` to exist in both. Pure modules that need labels take a `t: Translate` parameter named `t` so the key-usage scan sees them.
- Drafts are plain JSON data (no class instances, no functions): the shell clones them with `JSON.parse(JSON.stringify(draft))` to measure parts.
- Feature catalogue `src/data/featureCatalog.ts` updated in the same commit as each feature (rule `.claude/rules/01-feature-catalog.md`); `featureCatalog.test.ts` checks the files exist.
- Commits: `[ADD|IMP|FIX|REF] nfc: <subject>` in English, imperative, ≤ 72 chars; body EN, then `--- FR ---`, the subject translated under the same tag, the body translated; ≤ 8 lines per language; only trailer `Assisted-by: <model>` (no AI `Co-authored-by:`, no session trailer). Stage files by name, never `git add -A`.
- Comments say how the code works, present tense; nothing identifying; test values invented (`Alix Exemple`, `example.org`, coordinates `45.501700, -73.567300` are fine).

## Review Focus

1. **A Google Maps place link carrying both the viewport `@lat,lon` and the pin `!3d<lat>!4d<lon>`** → the pin wins; a `maps.app.goo.gl` or `osm.org/go/` short link → error `short_link` saying to open it and copy the full link. Test in Task 1.
2. **A label with parentheses, `&`, `#` or accents, and coordinates that round to zero** → the URI stays parseable, `parseGeoUri(geoUri(p))` returns the same label and `0.000000`, never `-0.000000`. Test in Task 1.
3. **A note card from outside the app (crafted intent on the received screen) with odd data** — `entries` not an array, a photo entry with a path, a latitude of 200, a 100 000-character text, an `id` field → import keeps only text/date/geolocation entries with valid values (text capped at 10 000 chars), reads no path, creates a new note with fresh ids every time. Test in Task 15.
4. **A blank NDEF-formatable card** (no `Ndef` tech, the plugin formats it and cannot re-read) → the approach screen ends on "written, not verified", not stuck on "Vérification". Test in Task 6.
5. **French decimal comma in manual entry** — `45,5017` in the latitude field, `45,5017, -73,5673` or `45.5017,-73.5673` pasted → parsed; `45,5,-73` → `unrecognised`. Test in Task 1.

---

## File map

Pure (`src/services/nfc/`): `geo.ts` (point codec, link parsing), `writer.ts` (writer contract types), `writerRegistry.ts`, `gauge.ts`, `noteCard.ts` (note ↔ card), `geoFix.ts` (GPS fix wrapper), `approach.ts` (step-3 model), `writers/{contact,text,link,json,note,geo,copy}.ts`; modified `erplibreJson.ts` (secret words), `composer.ts` (`recordSecrets`), `tagSummary.ts` (geo view), `nfcSettings.ts` (geo open mode).

UI (`src/components/options/nfc/`): `nfc_parts_preview_component.ts`, `nfc_gauge_component.ts`, `nfc_fill_banner_component.ts`, `nfc_note_picker_component.ts`, `nfc_approach_component.ts`, `writers/{contact,text,link,json,note,geo,copy}_editor.ts`, `writers/builtin.ts` (`registerBuiltinWriters()`), `nfc_wizard.scss` (`@use`d from `src/css/components.scss` next to `options_nfc_component.scss`); rewritten `nfc_write_component.ts`; modified `options_nfc_component.ts`, `nfc_records_view_component.ts`, `options_nfc_settings_component.ts`.

Native: `android/.../nfc/NfcPlugin.java` (progress event, `verified`, `openGeo`), new `NfcGeo.java` + `android/app/src/test/java/ca/erplibre/home/nfc/NfcGeoTest.java`; bridge `src/plugins/nfcPlugin.ts`.

`composer.ts` keeps `compose`, `draftsFromRecords`, `presentKeys` as the record codec of vCard/text/JSON: the Contact, Texte and Données ERPLibre writers call them for one draft, so `nfcComposer.test.ts` and `nfcVcard.test.ts` stay as they are.

---

### Task 1: Geographic point codec (pure)

**Files:**
- Create: `src/services/nfc/geo.ts`
- Test: `src/__tests__/nfcGeo.test.ts`

**Interfaces:**
- Produces:
  - `interface GeoPoint { lat: number; lon: number; label?: string }`
  - `GEO_DECIMALS = 6`
  - `inRange(lat: number, lon: number): boolean`
  - `formatCoord(n: number): string` — `toFixed(6)`, negative zero → `"0.000000"`
  - `formatLatLon(lat: number, lon: number): string` → `"45.501700, -73.567300"`
  - `geoUri(p: GeoPoint): string` — see Global Constraints; throws `RangeError` out of range
  - `parseGeoUri(uri: string): GeoPoint | null` — `geo:lat,lon[,alt][;params][?q=…]`; when `q` holds `lat,lon` (optionally `(label)`) those coordinates win; label percent-decoded (raw on a decode error); `q` holding an address only → base coordinates; base `0,0` with an address-only `q` → `null`; out of range → `null`
  - `parseCoordinate(text: string): number | null` — trims, accepts one `,` as decimal separator
  - `type GeoInputError = "unrecognised" | "short_link" | "out_of_range"`
  - `parseGeoInput(text: string): { ok: true; point: GeoPoint } | { ok: false; error: GeoInputError }` — in order: `geo:` URI; Google Maps (`google.<tld>/maps…`, `maps.google.<tld>`): `!3d…!4d…`, then `@lat,lon`, then query `q`/`query`/`ll`/`center`/`destination` holding a pair, label from `/place/<name>/` (`+` → space, decoded); OpenStreetMap (`openstreetmap.org`, `osm.org`): `mlat`/`mlon`, then `#map=<z>/<lat>/<lon>`; short links `maps.app.goo.gl`, `goo.gl/maps`, `osm.org/go/` → `short_link`; then a bare pair: dot decimals separated by `,`/`;`/whitespace (`^(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)$`), or comma decimals separated by `;`, `, ` or whitespace (`^(-?\d+(?:,\d+)?)(?:\s*;\s*|,\s+|\s+)(-?\d+(?:,\d+)?)$`)
  - `firstGeoUri(records: WireRecord[]): string | null` — first URI record whose `parseGeoUri` is non-null

- [ ] **Step 1: Write the failing tests** (`describe("geo")`):
  - `"writes 6 decimals, the label percent-encoded"`: `geoUri({lat:45.5017,lon:-73.5673,label:"Salle (B) & co"})` === `"geo:45.501700,-73.567300?q=45.501700,-73.567300(Salle%20%28B%29%20%26%20co)"`; without label === `"geo:45.501700,-73.567300?q=45.501700,-73.567300"`.
  - `"never writes negative zero"`: `geoUri({lat:-0.0000001,lon:0})` starts with `"geo:0.000000,0.000000"`.
  - `"refuses a point out of range"`: `geoUri({lat:91,lon:0})` throws `RangeError`; `inRange(-90,180)` true; `inRange(0,-180.0001)` false; `inRange(NaN,0)` false.
  - `"round-trips label and coordinates"`: for labels `"Café #2"`, `"(x)"`, `""` → `parseGeoUri(geoUri(p))` equals `p` (label omitted when empty).
  - `"reads foreign geo URIs"`: `"geo:45.5,-73.5"` → `{lat:45.5,lon:-73.5}`; `"geo:45.5,-73.5;u=35"` → same; `"geo:0,0?q=45.5,-73.5(Bureau)"` → `{lat:45.5,lon:-73.5,label:"Bureau"}`; `"geo:0,0?q=1+rue+Exemple"` → `null`; `"geo:95,0"` → `null`; `"https://example.org"` → `null`.
  - `"takes the pin of a Google place link"`: `"https://www.google.com/maps/place/Parc+Exemple/@45.50,-73.56,17z/data=!3d45.5017!4d-73.5673"` → `{lat:45.5017,lon:-73.5673,label:"Parc Exemple"}`; `"https://www.google.com/maps/@45.5,-73.5,15z"` → `{lat:45.5,lon:-73.5}`; `"https://maps.google.com/?q=45.5,-73.5"` and `"https://www.google.com/maps/search/?api=1&query=45.5%2C-73.5"` → `{lat:45.5,lon:-73.5}`.
  - `"reads OpenStreetMap links"`: `"https://www.openstreetmap.org/?mlat=45.5&mlon=-73.5#map=15/45.4/-73.4"` → mlat/mlon win; `"https://www.openstreetmap.org/#map=15/45.5017/-73.5673"` → `{lat:45.5017,lon:-73.5673}`.
  - `"sends short links back to the full link"`: `"https://maps.app.goo.gl/AbCd"` and `"https://osm.org/go/ZZ"` → `{ok:false,error:"short_link"}`.
  - `"reads bare pairs, dot or comma decimals"`: `"45.5017,-73.5673"`, `"45.5017 -73.5673"`, `"45,5017, -73,5673"`, `"45,5017;-73,5673"` → `{lat:45.5017,lon:-73.5673}`; `"45,5,-73"` → `unrecognised`; `"95, 10"` → `out_of_range`; `parseCoordinate("45,5017")` === `45.5017`; `parseCoordinate("abc")` null.
  - `"finds the first geo record"`: `firstGeoUri([toWire(textRecord("x","fr")), toWire(uriRecord("https://example.org")), toWire(uriRecord("geo:1,2"))])` === `"geo:1,2"`; none → `null`.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/nfcGeo.test.ts` — Expected: FAIL, module not found.
- [ ] **Step 3: Implement** `src/services/nfc/geo.ts` per the interfaces (URL parsing with `new URL()` inside try/catch; regexes above for bare pairs).
- [ ] **Step 4: Run** the same command — Expected: PASS.
- [ ] **Step 5: Commit** both files — `[ADD] nfc: geographic point codec and map link parsing`.

### Task 2: Writer contract, registry, gauge, secret words (pure)

**Files:**
- Create: `src/services/nfc/writer.ts`, `src/services/nfc/writerRegistry.ts`, `src/services/nfc/gauge.ts`
- Modify: `src/services/nfc/erplibreJson.ts` (add `findSecretWords`), `src/services/nfc/composer.ts` (`recordSecrets` scans text, vCard and URI records too), `src/i18n/fr.ts`, `src/i18n/en.ts` (`nfc.secret_warning` reworded)
- Test: `src/__tests__/nfcWriterRegistry.test.ts`, `src/__tests__/nfcGauge.test.ts`; extend `src/__tests__/nfcErplibreJson.test.ts`, `src/__tests__/nfcComposer.test.ts`

**Interfaces:**
- Produces (`writer.ts`, types only):
  - `type Translate = (key: string, params?: Record<string, unknown>) => string`
  - `interface WriterContext { settings: NfcSettings; apps: Application[]; lastTag: NfcWireTag | null; locale: "fr" | "en" }`
  - `interface WriterPart { key: string; label: string; detail?: string; on: boolean; fixed?: boolean; disabledReason?: string; value?: string; editable?: boolean }` — `fixed`: always on, no checkbox; `disabledReason`: never on, checkbox disabled, reason shown as detail; `editable`: `value` edited inline
  - `type WriterError = ComposeError | "invalid_rows" | "bad_url" | "missing_point" | "out_of_range" | "no_note" | "not_synced" | "no_records"` (shown through `nfc.write.error.<code>` with `{ n }`)
  - `type WriterCompose = { ok: true; records: NdefRecord[] } | { ok: false; error: WriterError }`
  - `interface WriterLogic<D> { id: string; labelKey: string; hintKey: string; icon: string /* 24×24 stroke path d */; tint: string; ink: string; order: number; mode?: "write" | "copy"; available(ctx: WriterContext): boolean; newDraft(ctx: WriterContext): D; compose(draft: D): WriterCompose; parts(draft: D, t: Translate): WriterPart[]; setPart(draft: D, key: string, on: boolean): void; setPartValue?(draft: D, key: string, value: string): void; title(draft: D, t: Translate): string; offersOpenApp(draft: D): boolean; wantsFirst?(draft: D): boolean; recognize?(record: WireRecord): D | null }`
  - `interface NfcWriter<D = any> extends WriterLogic<D> { editor: unknown /* Owl component class, or null */ }`
- Produces (`writerRegistry.ts`):
  - `registerWriter(w: NfcWriter): void` (same id replaces), `unregisterWriter(id: string): void`, `getWriter(id: string): NfcWriter | undefined`
  - `listWriters(ctx: WriterContext): NfcWriter[]` — available ones, by `order` then `id`
  - `itemsFromRecords(records: WireRecord[]): { items: { writerId: string; draft: unknown }[]; openApp: boolean }` — each record goes to the first registered writer, by `order`, whose `recognize` returns a draft; our AAR (`AAR_PACKAGE`) sets `openApp`; other records are skipped
  - `measurePart(w: WriterLogic<any>, draft: unknown, key: string): number | null` — bytes of `compose` with the part on minus with it off, on JSON clones; `null` when either does not compose
- Produces (`gauge.ts`):
  - `CHIP_CAPACITY: { chip: "NTAG213" | "NTAG215" | "NTAG216"; capacity: number }[]` = 144, 504, 888
  - `interface Gauge { size: number; maxSize: number; known: boolean; fits: boolean; chips: { chip: string; capacity: number; fits: boolean }[] }`
  - `gaugeOf(records: NdefRecord[], lastTag: NfcWireTag | null): Gauge` — `known` when `lastTag?.maxSize > 0`; `maxSize` = that, else 504 (bar reference only); `fits` = `!known || size <= maxSize`
- Produces (`erplibreJson.ts`): `findSecretWords(text: string): string[]` — lower-cased distinct matches of `/password|passwd|api_?key|apikey|token|secret|mot de passe|mdp/gi`, in order of appearance
- Modifies: `recordSecrets(records)` — also `findSecretWords` over text records' text, vCard text, URI string; keys and words merged, each once

- [ ] **Step 1: Write the failing tests.**
  - `nfcWriterRegistry.test.ts` with two fake writers (`fakeA` order 20 recognizing text records, `fakeB` order 10 recognizing every record, `available: ctx => ctx.settings.copy`) and `afterEach` unregistering them:
    - `"lists available writers by order"`: with `copy` on → `["b","a"]`; with `copy` off → `["a"]`.
    - `"replaces a writer registered twice under one id"`: register `fakeA` then `{...fakeA, order: 5}` → `getWriter("a").order === 5`.
    - `"turns records back into items, AAR as openApp"`: `itemsFromRecords([text, aarRecord(), aarRecord("other.pkg")])` (wire) → one item `writerId "b"` and `openApp: true`.
    - `"measures what a part adds"`: fake writer whose compose emits `textRecord` of the `on` parts' strings joined → `measurePart(w, draft, "x")` equals the byte difference; a draft whose compose fails → `null`; the draft passed in is unchanged.
  - `nfcGauge.test.ts`:
    - `"fits chips by reference capacity before any card"`: 200-byte message → `known:false, fits:true, maxSize:504`, chips `[NTAG213 false, NTAG215 true, NTAG216 true]`.
    - `"blocks against the card read"`: same message, `lastTag.maxSize 137` → `known:true, fits:false, maxSize:137`.
  - `nfcErplibreJson.test.ts` `"finds secret words in free text"`: `findSecretWords("Wifi: mot de passe Secret, token=1")` → `["mot de passe","secret","token"]`; `"Salle 12"` → `[]`.
  - `nfcComposer.test.ts` `"finds secret words in text, vCard and URI records"`: `recordSecrets` of a text record `"code: password"`, a URI `https://example.org/?token=x` → `["password","token"]`; existing two tests unchanged.
- [ ] **Step 2: Run** the four files — Expected: FAIL (missing modules/functions).
- [ ] **Step 3: Implement** the interfaces. Reword `nfc.secret_warning`: fr `"Ce contenu semble contenir des secrets : {keys}. Quiconque approche la carte peut les lire. Continuer ?"`, en `"This content seems to hold secrets: {keys}. Anyone who touches the card can read them. Continue?"`.
- [ ] **Step 4: Run** the four files plus `nfcWriteComponent.test.ts nfcSerialCopy.test.ts` — Expected: PASS.
- [ ] **Step 5: Commit** — `[ADD] nfc: writer contract, registry, chip gauge, secret words`.

### Task 3: Contact, Texte, Lien web, Données ERPLibre writer logic (pure)

**Files:**
- Create: `src/services/nfc/writers/contact.ts`, `text.ts`, `link.ts`, `json.ts`
- Modify: `src/i18n/fr.ts`, `src/i18n/en.ts`
- Test: `src/__tests__/nfcWritersBasic.test.ts`

**Interfaces:**
- Consumes: `WriterLogic`, `Translate` (Task 2); `compose`, `draftsFromRecords`, `presentKeys` (`composer.ts`); `uriRecord`, `decodeRecord`, `fromWire` (`ndef.ts`); `dataFromRows`, `rowsFromData` (`erplibreJson.ts`).
- Produces (each module exports its logic object, without `editor`):
  - `contactWriter: WriterLogic<ContactDraft>`, `ContactDraft = { fields: VCardFields; include: VCardFieldKey[] }`; id `contact`, order 10; parts = one per `VCARD_FIELD_ORDER` key, `fn` fixed, all `editable` with `value`; `setPart` keeps `VCARD_FIELD_ORDER`; `setPartValue` writes `fields[key]`; compose via `compose([{kind:"vcard",...}], false)`; `title` = `fields.fn`; `offersOpenApp` true; recognizes vCard records.
  - `textWriter: WriterLogic<TextDraft>`, `TextDraft = { text: string; lang: string }` (lang = `ctx.locale`); order 30; one fixed part `text` with detail = first 40 chars; `title` = same; recognizes text records.
  - `linkWriter: WriterLogic<LinkDraft>`, `LinkDraft = { url: string }`; order 40; compose: trimmed, must parse with `new URL` and use `https:` or `http:` else `bad_url`, then `uriRecord(url)`; `isPlainHttp(draft): boolean` exported for the editor warning; `offersOpenApp` false; `title` = URL host; recognizes URI records starting `http://` or `https://`.
  - `jsonWriter: WriterLogic<JsonDraft>`, `JsonDraft = { type: string; dataText: string; mode: "form" | "text"; rows: JsonRow[]; rowError: { error: string; key: string } | null }`; order 50; compose: `rowError` → `invalid_rows`, else `compose([{kind:"json",type,dataText}], false)`; `wantsFirst` true; one fixed part `data` with detail = type; `title` = type; recognizes JSON records whose envelope type is not `note`.
- i18n (fr / en): `nfc.writer.contact.label` "Contact"/"Contact", `.hint` "Du téléphone, d'Odoo ou à la main"/"From the phone, Odoo or by hand"; `nfc.writer.text.label` "Texte"/"Text", `.hint` "Lisible par tout téléphone"/"Readable by any phone"; `nfc.writer.link.label` "Lien web"/"Web link", `.hint` "Ouvre une page au toucher"/"Opens a page on touch"; `nfc.writer.json.label` "Données ERPLibre"/"ERPLibre data", `.hint` "Ouvre l'app sur ce contenu"/"Opens the app on this content"; `nfc.write.error.invalid_rows` "Contenu {n} : une ligne JSON est invalide."/"Content {n}: a JSON row is invalid."; `nfc.write.error.bad_url` "Contenu {n} : le lien doit commencer par https://."/"Content {n}: the link must start with https://."; `nfc.link.http_warning` "Lien non chiffré (http) : préférez https si le site le permet."/"Unencrypted link (http): prefer https if the site allows it."; `nfc.part.text` "Texte"/"Text", `nfc.part.data` "Données"/"Data", `nfc.part.link` "Lien"/"Link".
- Icons, tints and inks: copy the six `defs` of `Main.dc.html` (`contact`, `text`, `link`, `json` here).

- [ ] **Step 1: Write the failing tests** (`describe("basic writers")`):
  - `"contact composes the same vCard as before and checks the name"`: draft `{fields:{fn:"Alix Exemple",cell:"555-0100"},include:["cell"]}` → `contactWriter.compose(d)` equals `compose([{kind:"vcard",...d}], false)`; with `fn:""` → `{ok:false,error:"missing_fn"}`.
  - `"contact parts follow the field order and edit inline"`: parts keys equal `VCARD_FIELD_ORDER`, `fn` fixed; `setPart(d,"cell",false)` → `include` `[]`; `setPartValue(d,"email","a@example.org")` → `fields.email`.
  - `"text and json writers reuse the record codec"`: compose equals `compose([...])` of the matching legacy draft; json with `rowError` → `invalid_rows`.
  - `"link accepts http and https only"`: `"https://example.org/a"` → one URI record decoding to the same URL; `"http://example.org"` ok and `isPlainHttp` true; `"example.org"`, `"ftp://x"`, `""` → `bad_url`; `offersOpenApp` false.
  - `"each writer recognizes only its records"`: contact ← vCard, text ← text, link ← `https://` URI but not `geo:`, json ← envelope type `demo` but not type `note`.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/nfcWritersBasic.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** the four modules and keys.
- [ ] **Step 4: Run** the test file and `i18nKeyUsage.test.ts` — Expected: PASS.
- [ ] **Step 5: Commit** — `[ADD] nfc: contact, text, web link and ERPLibre data writer logic`.

### Task 4: Note card and Note writer logic (pure)

**Files:**
- Create: `src/services/nfc/noteCard.ts`, `src/services/nfc/writers/note.ts`
- Modify: `src/i18n/fr.ts`, `src/i18n/en.ts`
- Test: `src/__tests__/nfcNoteCard.test.ts`

**Interfaces:**
- Produces (`noteCard.ts`):
  - `NOTE_TYPE = "note"`
  - `type CardNoteEntry = { type: "text"; text: string } | { type: "date"; date: string } | { type: "geolocation"; text: string; latitude: number; longitude: number }`
  - `interface CardNote { title: string; entries: CardNoteEntry[] }`
  - `type NotePartKey = "title" | "text" | "date" | "geolocation"`; `type NoteMediaKey = "photo" | "audio" | "video"`
  - `snapshotNote(note: Note): { card: CardNote; media: Record<NoteMediaKey, number> }` — text entries with non-blank `text`, date, geolocation; media counted; timestamps dropped
  - `selectParts(card: CardNote, off: NotePartKey[]): CardNote`
  - `noteEnvelopeRecord(card: CardNote): NdefRecord` — MIME record of compact `wrapEnvelope("note", card)`
  - `noteToPlainText(card: CardNote): string` — lines joined by `"\n"`: title, each text, each date as `date.slice(0, 10)`, each point as `formatLatLon`
  - `odooTaskUrl(odooUrl: string, odooId: number): string` — see Global Constraints
  - `cardNoteFrom(data: unknown): CardNote | null` — sanitizer used for templates and import: object with optional string `title` and array `entries`; keeps text (string, capped 10 000 chars), date (string parsing with `Date.parse`), geolocation (finite numbers `inRange`, text string capped 200); drops anything else; `null` when no title and no entry left; title capped 200
- Produces (`writers/note.ts`):
  - `type NoteFormat = "erplibre" | "text" | "odoo_link"`
  - `NoteDraft = { noteId: string | null; card: CardNote | null; media: Record<NoteMediaKey, number>; odoo: { id: number; url: string } | null; format: NoteFormat; off: NotePartKey[]; lang: string }` — `newDraft` = no note, `format "erplibre"`, `lang = ctx.locale`
  - `noteWriter: WriterLogic<NoteDraft>`, id `note`, order 20. compose: no `card` → `no_note`; `odoo_link` without `odoo` → `not_synced`; `odoo_link` → `uriRecord(odooTaskUrl(...))`; selected card with no title and no entry → `empty`; `erplibre` → `noteEnvelopeRecord(selectParts(card, off))`; `text` → `textRecord(noteToPlainText(selectParts(card, off)), lang)`. Parts (formats `erplibre`/`text`): `title`, `text` (detail `nfc.note.paragraphs` `{count}`), `date` (detail first date), `geolocation` (detail `nfc.note.points` `{count}`), only those present; then each media present with `disabledReason` `nfc.note.media_reason_odoo` when `odoo` is set, else `nfc.note.media_reason`, detail count. Format `odoo_link`: one fixed part `link` with detail the URL. `wantsFirst` = format `erplibre`; `offersOpenApp` = format ≠ `odoo_link`; `title` = card title or `nfc.note.untitled`; recognizes a JSON envelope of type `note` whose data passes `cardNoteFrom` (draft with `noteId null`, `odoo null`).
  - `fillNoteDraft(draft: NoteDraft, note: Note, sync: { odooId: number | null; odooUrl: string | null }): void` — sets `noteId`, `card`, `media`, `odoo` (both set, else `null`), resets `off`; a draft in `odoo_link` without `odoo` falls back to `erplibre`
- i18n: `nfc.writer.note.label` "Note"/"Note", `.hint` "Une note ERPLibre, en entier ou en partie"/"An ERPLibre note, whole or in part"; `nfc.note.format.erplibre` "Note ERPLibre"/"ERPLibre note" + `_hint` "S'ouvre dans l'app, prête à importer"/"Opens in the app, ready to import"; `nfc.note.format.text` "Texte simple"/"Plain text" + `_hint` "Lisible par n'importe quel téléphone"/"Readable by any phone"; `nfc.note.format.odoo_link` "Lien vers la note dans Odoo"/"Link to the note in Odoo" + `_hint` "La note entière, même avec photos ; demande la synchro"/"The whole note, photos included; needs sync"; `nfc.note.not_synced` "Synchronisez d'abord la note avec Odoo."/"Sync the note with Odoo first."; `nfc.part.title` "Titre"/"Title", `nfc.part.date` "Date"/"Date", `nfc.part.geolocation` "Position"/"Position", `nfc.part.photo` "Photo"/"Photo", `nfc.part.audio` "Audio"/"Audio", `nfc.part.video` "Vidéo"/"Video"; `nfc.note.paragraphs` "{count} paragraphe(s)"/"{count} paragraph(s)"; `nfc.note.points` "{count} position(s)"/"{count} position(s)"; `nfc.note.media_reason` "Trop gros pour une carte"/"Too large for a card"; `nfc.note.media_reason_odoo` "Trop gros pour une carte : prenez le lien Odoo"/"Too large for a card: use the Odoo link"; `nfc.note.untitled` "Note sans titre"/"Untitled note"; `nfc.write.error.no_note` "Contenu {n} : choisissez une note."/"Content {n}: pick a note."; `nfc.write.error.not_synced` "Contenu {n} : la note n'est pas synchronisée avec Odoo."/"Content {n}: the note is not synced with Odoo.".

- [ ] **Step 1: Write the failing tests** (`describe("note card")`, a `Note` fixture with title, two text entries, one blank text, one date, one geolocation, two photos, one audio):
  - `"snapshots text, dates and points, counts media"`: `card.entries` has 4 entries (blank text dropped, no timestamp); `media` `{photo:2,audio:1,video:0}`.
  - `"writes the note envelope compact"`: payload text === `JSON.stringify({type:"note",version:1,data:card})`; MIME `application/vnd.erplibre+json`.
  - `"renders plain text line by line"`: `noteToPlainText` === `"Titre\nUn\nDeux\n2026-12-01\n45.501700, -73.567300"` for the fixture values.
  - `"builds the Odoo task URL"`: `odooTaskUrl("https://odoo.example.org/", 42)` === `"https://odoo.example.org/web#id=42&model=project.task&view_type=form"`.
  - `"composes the three formats"`: erplibre → MIME record; text → text record; odoo_link with `odoo` → URI record of that URL; odoo_link without → `not_synced`; no card → `no_note`; every part off and title off → `empty`.
  - `"lists parts with media disabled and why"`: keys `["title","text","date","geolocation","photo","audio"]`; photo `disabledReason` "Too large for a card" without odoo, "…use the Odoo link" with; `setPart(d,"text",false)` → `off` `["text"]` and the envelope has no text entry.
  - `"recognizes a note card and nothing else"`: envelope type `note` → draft with the card; type `demo` → `null`; `"falls back from the Odoo link when the picked note is not synced"`: `fillNoteDraft` on a draft in `odoo_link` with `{odooId:null,odooUrl:null}` → `format "erplibre"`, `odoo null`.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/nfcNoteCard.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** both modules and keys.
- [ ] **Step 4: Run** the file and `i18nKeyUsage.test.ts` — Expected: PASS.
- [ ] **Step 5: Commit** — `[ADD] nfc: note card envelope, plain text and Odoo link formats`.

### Task 5: Geographic point writer logic and GPS fix (pure + Capacitor wrapper)

**Files:**
- Create: `src/services/nfc/writers/geo.ts`, `src/services/nfc/geoFix.ts`
- Modify: `src/i18n/fr.ts`, `src/i18n/en.ts`
- Test: `src/__tests__/nfcGeoWriter.test.ts` (mocks `@capacitor/geolocation` with `vi.mock`)

**Interfaces:**
- Consumes: `geoUri`, `parseGeoUri`, `inRange`, `formatLatLon` (Task 1).
- Produces:
  - `type GeoSource = "current" | "note" | "manual" | "map"`; `GEO_SOURCES: { id: GeoSource; available: boolean }[]` — `map` `available: false` (enabled when the map picker exists); the editor shows available ones only
  - `GeoDraft = { source: GeoSource; lat: number | null; lon: number | null; label: string; labelOn: boolean; accuracy: number | null }` — `newDraft`: `source "current"`, nulls, `labelOn true`
  - `geoWriter: WriterLogic<GeoDraft>`, id `geo`, order 60; compose: missing lat/lon → `missing_point`; `!inRange` → `out_of_range`; else `uriRecord(geoUri({lat, lon, label: labelOn ? label.trim() : ""}))`. Parts: `point` fixed (detail `formatLatLon`, plus `nfc.geo.accuracy` when `accuracy` set), `label` (detail the label) only when the label is non-blank. `offersOpenApp` false; `title` = label or `formatLatLon`; recognizes URI records with `parseGeoUri` non-null (source `manual`).
  - `POOR_ACCURACY_M = 100`
  - `type FixResult = { ok: true; lat: number; lon: number; accuracy: number } | { ok: false; error: "denied" | "unavailable" | "timeout" }`
  - `getCurrentFix(): Promise<FixResult>` — `Geolocation.checkPermissions()`; `location` not `granted` → `requestPermissions()`; still not granted → `denied`; then `getCurrentPosition({ enableHighAccuracy: true, timeout: 20000, maximumAge: 0 })`; an error whose message contains `timeout` (case-insensitive) → `timeout`, any other → `unavailable`
- i18n: `nfc.writer.geo.label` "Point géographique"/"Geographic point", `.hint` "Ouvre l'app de carte au toucher"/"Opens the map app on touch"; `nfc.geo.source.current` "Ma position actuelle"/"My current position", `.note` "Position d'une note"/"A note's position", `.manual` "Saisie"/"Typed in", `.map` "Choisir sur la carte"/"Pick on the map"; `nfc.geo.accuracy` "Précision : ± {m} m"/"Accuracy: ± {m} m"; `nfc.geo.poor_accuracy` "Précision faible (± {m} m) : attendez à découvert puis relancez, ou saisissez le point."/"Poor accuracy (± {m} m): wait in the open and try again, or type the point in."; `nfc.geo.fix.denied` "Localisation refusée : autorisez-la dans les réglages de l'app, ou saisissez le point."/"Location denied: allow it in the app settings, or type the point in."; `nfc.geo.fix.timeout` "Aucune position obtenue à temps : sortez à découvert et relancez, ou saisissez le point."/"No position in time: step outside and try again, or type the point in."; `nfc.geo.fix.unavailable` "Position indisponible : activez la localisation du téléphone, ou saisissez le point."/"Position unavailable: turn on the phone's location, or type the point in."; `nfc.geo.error.unrecognised` "Ni des coordonnées ni un lien de carte reconnu : collez un lien geo:, Google Maps ou OpenStreetMap, ou saisissez latitude et longitude."/"Neither coordinates nor a known map link: paste a geo:, Google Maps or OpenStreetMap link, or type latitude and longitude."; `nfc.geo.error.short_link` "Lien raccourci : ouvrez-le, puis copiez le lien complet de la page ou les coordonnées."/"Short link: open it, then copy the page's full link or the coordinates."; `nfc.geo.error.out_of_range` "Latitude entre -90 et 90, longitude entre -180 et 180."/"Latitude between -90 and 90, longitude between -180 and 180."; `nfc.write.error.missing_point` "Contenu {n} : indiquez un point."/"Content {n}: give a point."; `nfc.write.error.out_of_range` "Contenu {n} : coordonnées hors limites."/"Content {n}: coordinates out of range."; `nfc.part.point` "Point"/"Point", `nfc.part.label` "Nom du lieu"/"Place name".

- [ ] **Step 1: Write the failing tests:**
  - `"composes a geo URI record with or without its label"`: `{lat:45.5017,lon:-73.5673,label:"Bureau",labelOn:true}` → one record decoding to `"geo:45.501700,-73.567300?q=45.501700,-73.567300(Bureau)"`; `labelOn:false` → no `(…)`.
  - `"refuses a missing or out-of-range point"`: `lat:null` → `missing_point`; `lat:91` → `out_of_range`.
  - `"keeps the map source ready but hidden"`: `GEO_SOURCES.find(s=>s.id==="map").available` false.
  - `"recognizes a geo record and nothing else"`: geo URI → draft `{lat,lon,label}`; `https://example.org` → `null`.
  - `"gets a fix with its accuracy"`: mocked `checkPermissions` → granted, `getCurrentPosition` → coords `{latitude:45.5,longitude:-73.5,accuracy:12.4}` → `{ok:true,lat:45.5,lon:-73.5,accuracy:12.4}` and options `{enableHighAccuracy:true,timeout:20000,maximumAge:0}`.
  - `"asks once, then says denied"`: `checkPermissions` prompt, `requestPermissions` denied → `{ok:false,error:"denied"}`, `getCurrentPosition` not called.
  - `"tells a timeout from an unavailable position"`: rejects `new Error("Timeout expired")` → `timeout`; `new Error("location disabled")` → `unavailable`.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/nfcGeoWriter.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** both modules and keys.
- [ ] **Step 4: Run** it and `i18nKeyUsage.test.ts` — Expected: PASS.
- [ ] **Step 5: Commit** — `[ADD] nfc: geographic point writer logic and GPS fix`.

### Task 6: Approach progress model (pure)

**Files:**
- Create: `src/services/nfc/approach.ts`
- Test: `src/__tests__/nfcApproach.test.ts`

**Interfaces:**
- Consumes: `NfcFailure`, `NfcChip` types (`nfcPlugin.ts`; Task 7 adds the event type, this task only needs the existing types).
- Produces:
  - `type ApproachPhase = "detected" | "writing" | "verifying"`; `type PhaseStatus = "pending" | "active" | "done" | "failed" | "skipped"`
  - `interface ApproachSummary { label: string; size: number }`
  - `interface ApproachState { mode: "write" | "copy"; summary: ApproachSummary; phases: Record<ApproachPhase, PhaseStatus>; chip: string | null; maxSize: number | null; result: null | { ok: true; verified: boolean } | { ok: false; reason: NfcFailure }; copyCount: number; copyAlready: boolean }`
  - `approachStart(mode: "write" | "copy", summary: ApproachSummary): ApproachState` — `detected` active, others pending
  - `approachProgress(s, ev: { phase: ApproachPhase; chip?: string; maxSize?: number }): ApproachState` — phases before `ev.phase` done, `ev.phase` active; `detected` records chip and maxSize (0 → `null`)
  - `approachWritten(s, verified: boolean): ApproachState` — every phase done, except `verifying` `skipped` when `!verified`; `result {ok:true, verified}`
  - `approachFailed(s, reason: NfcFailure): ApproachState` — the active phase failed
  - `approachRearm(s, counted: "counted" | "already" | null): ApproachState` — copy run: phases back to start, result kept for one line, `copyCount` +1 when `counted`, `copyAlready` when `already`
  - pure, returns new objects

- [ ] **Step 1: Write the failing tests:**
  - `"walks the three phases to a verified write"`: start → progress detected(`NTAG215`, 504) → writing → verifying → written(true): phases all `done`, `chip "NTAG215"`, `maxSize 504`, `result {ok:true,verified:true}`.
  - `"ends a formatted blank card as written, not verified"`: start → detected(maxSize 0) → writing → written(false): `verifying "skipped"`, `maxSize null`, `result {ok:true,verified:false}`.
  - `"fails the phase in progress"`: … writing → failed(`lost`) → `writing "failed"`, `verifying "pending"`, `result {ok:false,reason:"lost"}`.
  - `"counts a copy run and flags a card seen twice"`: copy mode, rearm(`counted`) twice then rearm(`already`) → `copyCount 2`, `copyAlready true`, `detected "active"`.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/nfcApproach.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** `approach.ts`.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** — `[ADD] nfc: three-phase approach progress model`.

### Task 7: Native plugin — write progress, verified flag, openGeo

**Files:**
- Create: `android/app/src/main/java/ca/erplibre/home/nfc/NfcGeo.java`, `android/app/src/test/java/ca/erplibre/home/nfc/NfcGeoTest.java`
- Modify: `android/app/src/main/java/ca/erplibre/home/nfc/NfcPlugin.java`, `src/plugins/nfcPlugin.ts`

**Interfaces:**
- Produces (Java):
  - `final class NfcGeo { static final int MAX_LENGTH = 2048; static boolean isGeoUri(String uri) }` — non-null, length 5..2048, starts with `geo:` ignoring case, no char `<= 0x20` nor `0x7F`
  - `NfcPlugin`: private `String chipOf(Tag tag)` extracted from `readAndEmit` (GET_VERSION through NfcA for MifareUltralight techs, closed before any other tech connects; `readAndEmit` calls it); `write(...)` emits `writeProgress` `{ action, phase, uid, chip, maxSize }`: `detected` after `ndef.connect()` (maxSize `ndef.getMaxSize()`) or after `formatable.connect()` (maxSize 0), `writing` before `writeNdefMessage`/`format`, `verifying` before the read-back; `write` returns whether it verified (Ndef path true, format path false); `written` gains `verified` (boolean) for write and erase
  - `@PluginMethod openGeo(PluginCall call)` — `uri` not `NfcGeo.isGeoUri` → reject `bad_uri`; `new Intent(Intent.ACTION_VIEW, Uri.parse(uri))` with `FLAG_ACTIVITY_NEW_TASK`, `getActivity().startActivity`; `ActivityNotFoundException` → reject `no_map_app`; no `resolveActivity` (no `<queries>` needed), no chooser
- Produces (TS bridge):
  - `type NfcWritePhase = "detected" | "writing" | "verifying"`
  - `openGeo(o: { uri: string }): Promise<void>` — doc: rejects `bad_uri` or `no_map_app`
  - `addListener("writeProgress", (ev: { action: NfcAction; phase: NfcWritePhase; uid: string | null; chip: NfcChip; maxSize: number }) => void)`
  - `written` listener type gains `verified?: boolean`

- [ ] **Step 1: Write the failing JVM test** `NfcGeoTest`: accepts `"geo:45.5,-73.5"`, `"GEO:0,0?q=1,2(x)"`; refuses `null`, `""`, `"geo:"`, `"https://example.org"`, `"intent:#Intent;end"`, `"javascript:alert(1)"`, `"geo:1,2\n"`, `"geo:1, 2"`, `"geo:" + "1".repeat(2045)`.
- [ ] **Step 2: Run** `cd android && ./gradlew testDebugUnitTest --tests 'ca.erplibre.home.nfc.NfcGeoTest'` — Expected: FAIL (class missing).
- [ ] **Step 3: Implement** `NfcGeo`, the plugin changes and the TS bridge (JSDoc on each new member like the existing ones).
- [ ] **Step 4: Run** `./gradlew testDebugUnitTest assembleDebug` — Expected: `BUILD SUCCESSFUL`; `npx vitest run` — all PASS (bridge is types only).
- [ ] **Step 5: Commit** the four files — `[ADD] nfc: write progress events and opening geo points in a map app`.

### Task 8: Shared step-2 UI — parts preview, gauge, fill banner

**Files:**
- Create: `src/components/options/nfc/nfc_parts_preview_component.ts`, `nfc_gauge_component.ts`, `nfc_fill_banner_component.ts`, `src/components/options/nfc/nfc_wizard.scss`
- Modify: `src/css/components.scss` (`@use` the new scss), `src/i18n/fr.ts`, `src/i18n/en.ts`
- Test: `src/__tests__/nfcWizardParts.test.ts`

**Interfaces:**
- Consumes: `WriterPart`, `Gauge`, `CHIP_CAPACITY` (Task 2).
- Produces:
  - `NfcPartsPreviewComponent` props `{ parts: WriterPart[]; sizes: Record<string, number | null>; heading?: { initials: string; name: string; hint: string }; onToggle: (key: string, on: boolean) => void; onValue?: (key: string, value: string) => void }` — a `<section aria-label>` white card; per part a `<label>` row ≥ 44 px: checkbox (absent when `fixed`, `disabled` with `disabledReason`), label, detail or inline `<input>` when `editable`, size `"{size} o"` when known; off parts get class `nfc-part--off` (value struck through, dashed border as in `Contact.dc.html`). Method `sizeText(key): string`.
  - `NfcGaugeComponent` props `{ gauge: Gauge; largest?: string }` — "Place utilisée" + `nfc.gauge.size_of` / `nfc.gauge.size`, a bar (`width = min(100, size*100/maxSize)%`, accent colour, red `#b42318` when `!fits`), and `fitLine` getter: all chips fit → `nfc.gauge.fits_all`; some → `nfc.gauge.fits_from` `{chip, smaller, capacity}` (smallest that fits, largest that does not); none → `nfc.gauge.fits_none`; when known and not fitting → `nfc.write.too_large`; plus `nfc.gauge.largest` `{part}` when `largest` is given and NTAG213 does not fit.
  - `NfcFillBannerComponent` props `{ source: string; name: string; detail: string; onChange: () => void }` — `role="status"`, success colours, title `nfc.fill.title` `{source}`, line `name · detail`, button `nfc.fill.change`.
  - `nfc_wizard.scss`: custom properties on `.nfc-wizard` (`--nfc-ground`, `--nfc-ink`, `--nfc-muted`, `--nfc-accent`, `--nfc-success`, `--nfc-success-bg`, `--nfc-night`) with the Global Constraints values; classes `.nfc-card` (white, radius 16), `.nfc-part`, `.nfc-part--off`, `.nfc-gauge`, `.nfc-fill`, `.nfc-steps`, `.nfc-tiles`, `.nfc-tile`, `.nfc-footer`, `.nfc-approach` (used by later tasks); min-height 44 px on every control.
- i18n: `nfc.gauge.title` "Place utilisée"/"Space used"; `nfc.gauge.size_of` "{size} / {max} octets"/"{size} / {max} bytes"; `nfc.gauge.size` "{size} octets"/"{size} bytes"; `nfc.gauge.fits_all` "Tient sur une NTAG213, NTAG215 ou NTAG216."/"Fits an NTAG213, NTAG215 or NTAG216."; `nfc.gauge.fits_from` "Tient sur une {chip}. Trop gros pour une {smaller} ({capacity} octets)."/"Fits an {chip}. Too large for an {smaller} ({capacity} bytes)."; `nfc.gauge.fits_none` "Trop gros même pour une NTAG216 (888 octets) : ôtez des parties."/"Too large even for an NTAG216 (888 bytes): remove parts."; `nfc.gauge.largest` "{part} prend le plus de place."/"{part} takes the most space."; `nfc.fill.title` "Rempli depuis {source}"/"Filled from {source}"; `nfc.fill.change` "Changer"/"Change"; `nfc.fill.source.phone` "le téléphone"/"the phone", `.odoo` "Odoo"/"Odoo", `.note` "la note"/"the note", `.gps` "le GPS"/"GPS"; `nfc.fill.fields` "{count} champ(s)"/"{count} field(s)"; `nfc.fill.items` "{count} élément(s)"/"{count} item(s)"; `nfc.preview.title` "Aperçu de la carte"/"Card preview"; `nfc.preview.hint` "Décochez un champ pour l'ôter de la carte"/"Untick a field to leave it off the card".

- [ ] **Step 1: Write the failing tests:**
  - `"reports a toggle and an inline edit"`: instantiate preview with props, call `toggle("cell", false)` → `onToggle("cell", false)`; `edit("email","a@example.org")` → `onValue`; `sizeText("cell")` === `"14 o"`, unknown → `""`.
  - `"says which chips the content fits"`: gauge size 200 unknown → `fitLine` "Fits an NTAG215. Too large for an NTAG213 (144 bytes)."; 100 → fits_all; 900 → fits_none; known card 137 with size 200 → "Too large for this card…" (existing `nfc.write.too_large` text).
  - `"names the largest part when the smallest chip is too small"`: size 200, `largest "Text"` → `largestLine` "Text takes the most space."
  - `"banner changes on request"`: `change()` calls `onChange`.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/nfcWizardParts.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** the three components, the scss and the keys (templates follow the mockup markup and colours).
- [ ] **Step 4: Run** it, `i18nKeyUsage.test.ts`, `npx vite build` — Expected: PASS, build OK.
- [ ] **Step 5: Commit** — `[ADD] nfc: card preview with part toggles, chip gauge, fill banner`.

### Task 9: Editors — Contact, Texte, Lien web, Données ERPLibre

**Files:**
- Create: `src/components/options/nfc/writers/contact_editor.ts`, `text_editor.ts`, `link_editor.ts`, `json_editor.ts`
- Modify: `src/i18n/fr.ts`, `src/i18n/en.ts`
- Test: `src/__tests__/nfcContactEditor.test.ts`, `src/__tests__/nfcEditors.test.ts`

**Interfaces:**
- Consumes: Task 3 drafts and logic, Task 8 banner; `NfcPlugin.pickContact`, `vCardFromPhonePick`, `vCardFromPartner`, `partnerLabel`, `presentKeys`, `SyncService.credentialsFrom`, `this.syncService.searchPartners` (as in the current `NfcWriteComponent.pickContact`/`searchOdoo`/`usePartner`).
- Editor props contract (all editors): `{ draft: D; ctx: WriterContext }`; editors mutate `props.draft` in place and own only UI state.
- Produces:
  - `ContactWriterEditor` state `{ source: "phone" | "odoo" | "manual" (default "phone"), odooApp: number, odooQuery: string, partners: OdooPartner[], odooMessage: string | null, fill: { source: "phone" | "odoo"; name: string; count: number } | null, sourceError: string | null }`; getters `odooAvailable` (`ctx.settings.odooSource && ctx.apps.length > 0`), `bannerSource`, `bannerDetail` (`nfc.fill.fields`); methods `setSource(s)` (clears `fill` and `sourceError` on a change, no-op on the same), `pickContact()`, `setOdooApp(v)`, `setOdooQuery(v)`, `searchOdoo()`, `usePartner(p)`, `changeSource()` (banner "Changer": clears `fill`, re-runs `pickContact()` for phone, empties `partners` and keeps the query for Odoo). Behaviour kept from `fef2c6c`/`d0dc9ab`: a cancel changes nothing; a failure logs `console.warn("[nfc] pickContact failed:", error)` and sets `sourceError` = `nfc.write.contact_failed`; a search clears `sourceError` and `fill`; a pick closes the list. Fill count = `presentKeys(fields).length + (fields.fn ? 1 : 0)`. Under the phone banner, hint `nfc.write.filled_phone_hint`.
  - `TextWriterEditor` (textarea + lang input, as today), `LinkWriterEditor` (`<input type="url" inputmode="url">`, http warning via `isPlainHttp`), `JsonWriterEditor` — the current JSON editing methods move here unchanged in behaviour: `setJsonType`, `setJsonText`, `setJsonMode`, `addRow`, `removeRow`, `setRow`, `jsonFormState()`, rows/rowError now on the draft (`rowError` stored as `{error,key}`, shown via `nfc.json.row_error.<error>`).
- i18n: `nfc.contact.source.phone` "Téléphone"/"Phone", `.odoo` "Odoo"/"Odoo", `.manual` "À la main"/"By hand"; `nfc.write.filled_phone_hint` "Le téléphone ne donne que le nom et le numéro : complétez le reste au besoin."/"The phone gives only the name and number: fill in the rest as needed."; `nfc.write.contact_failed` text becomes "Le contact n'a pas pu être lu. Saisissez-le à la main."/"The contact could not be read. Type it in by hand."; `nfc.link.url` "Adresse de la page"/"Page address". Remove `nfc.write.filled_phone`, `nfc.write.filled_odoo`, `nfc.write.source.*` once Task 10 no longer uses them (that task deletes them).

- [ ] **Step 1: Write the failing tests** — `nfcContactEditor.test.ts` migrates the six contact tests of `nfcWriteComponent.test.ts` (same mocks: `__setPluginMock("NfcPlugin", { pickContact })`, `env.syncService.searchPartners`, `ctx.apps = [APP]`), same names, assertions on the editor:
  - `"fills the form from a phone contact's number and confirms it"`: `draft.fields` `{fn:"Alix Exemple",cell:"555-0100"}`, `include ["cell"]`, `state.fill` `{source:"phone",name:"Alix Exemple",count:2}`.
  - `"leaves the form as it is when the picker is cancelled"`: fields `{fn:"Déjà saisi"}`, `fill null`.
  - `"says next to the picker what to do when the contact cannot be read, and logs why"`: `sourceError` "The contact could not be read. Type it in by hand.", warn called with `stringContaining("pickContact")`, `any(Error)`.
  - `"searches an Odoo application and fills the form from a partner"`: `searchPartners` called with `{ odooUrl, username, password, database }`, `"alix"`; after `usePartner`: fields, `partners []`, `fill {source:"odoo",name:"Alix Exemple",count:2}`.
  - `"labels a nameless Odoo address and fills it with an empty name, not a crash"`: label "Exemple Inc.", `fn ""`, `fill.name "Exemple Inc."`, `contactWriter.compose(draft)` → `missing_fn`.
  - `"hides the Odoo source when the setting is off"`: `odooAvailable` false.
  - plus `"Changer reopens the phone picker"`: after a fill, `changeSource()` → `pickContact` called a second time.
  - `nfcEditors.test.ts`: `"edits flat JSON as rows and keeps nested JSON in text mode"` (the existing test's assertions, on `JsonWriterEditor` and its draft, plus `jsonWriter.compose(draft)` → `invalid_rows` while the duplicate key stands); `"warns about a plain http link"`; `"text editor trims the language"` (`setLang(" en ")` → `"en"`).
- [ ] **Step 2: Run** both files — Expected: FAIL.
- [ ] **Step 3: Implement** the four editors (templates from `Contact.dc.html`: segmented `role="group"` with `aria-pressed`, banner, Odoo app `<select>` + search).
- [ ] **Step 4: Run** both files and `i18nKeyUsage.test.ts` — Expected: PASS.
- [ ] **Step 5: Commit** — `[ADD] nfc: contact, text, web link and ERPLibre data editors`.

### Task 10: Write wizard — screen 1, step-2 shell, multi-content, templates

**Files:**
- Create: `src/components/options/nfc/writers/builtin.ts`
- Rewrite: `src/components/options/nfc/nfc_write_component.ts` (class `NfcWriteComponent`, props keep `lastTag`, `settings`, `busy`, `onWrite`, `templatesRevision`; add optional `onCopy`)
- Modify: `src/components/options/nfc/options_nfc_component.ts` (pass `onCopy.bind="startCopy"`), `src/data/featureCatalog.ts`, `src/i18n/fr.ts`, `src/i18n/en.ts`
- Test: rewrite `src/__tests__/nfcWriteComponent.test.ts` (the `"NFC tool screen › write"` describe stays as is)

**Interfaces:**
- Consumes: registry (Task 2), writers (Task 3), editors (Task 9), preview/gauge/banner (Task 8), `NfcStore` templates, `recordSecrets`, `toWire`, `messageSize`, `aarRecord`.
- Produces:
  - `registerBuiltinWriters(): void` (idempotent) — joins each logic with its editor; this task registers contact, text, link, json; Tasks 11–13 add note, geo, copy
  - `interface WizardItem { writerId: string; draft: any }`
  - `NfcWriteState { step: "choose" | "verify" | "templates"; picked: string | null; adding: boolean; items: WizardItem[]; openApp: boolean; apps: Application[]; templates: NfcTemplate[]; message: string | null }`
  - getters: `ctx: WriterContext`, `writers` (`listWriters(ctx)`, `mode !== "copy"` ones only while `adding`), `recents: { kind: "template" | "last"; template?: NfcTemplate; title: string; detail: string }[]` (3 most recently updated templates when `settings.templates`, then the last card read when `settings.copy` and it has records), `summaryLine`, `stepNumber` (1, 2, or 3 while `busy`), `composed: { ok: true; records: NdefRecord[] } | { ok: false; error: WriterError; index: number }` (items in order, AAR last when `openApp && openAppOffered`), `gauge`, `composeError` (`nfc.write.error.<code>` with `n = index + 1`), `canSave`, `canWrite` (as today: composes, not busy, not known-too-small), `openAppOffered` (every item's `offersOpenApp`), `jsonNotFirst` (an item with `wantsFirst` at index > 0), `partsOf(i)`, `sizesOf(i)` (`measurePart` per non-fixed part), `largestPart`, `isCopy` (single item whose writer `mode` is `copy`)
  - methods: `pick(id)` (step 1 selection; Continuer enables), `continue()` (keeps items when the single item has the picked writer, else `[{writerId, draft: newDraft(ctx)}]`; step `verify`), `back()` (to `choose`, items kept), `openTemplates()`, `addContent()` / `pickAdded(id)` / `cancelAdd()`, `moveItem(i, d)`, `removeItem(i)` (the last stays), `togglePart(i, key, on)`, `setPartValue(i, key, v)`, `write()`, `saveTemplate()`, `loadTemplate(tpl)` (`itemsFromRecords`; none → contact; step `verify`), `renameTemplate`, `deleteTemplate`, `useRecent(r)`, `load()`, `loadTemplates()`, `onTemplatesRevision(next)` (unchanged)
  - `write()`: copy → `props.onCopy(wire, summary)` (the tool runs the secret check); else `recordSecrets(wire)` → `Dialog.confirm` (`nfc.secret_title`/`nfc.secret_warning`) → `props.onWrite(wire, summary)`; `summary = { label: "<writer label> · <title>" (+ " + {n}" for extra items via nfc.write.more), size: messageSize(records) }`
  - Template: step 1 header (`Retour` is the app heading; title `nfc.wizard.title`, link-button `nfc.template.title` when `settings.templates`), step bar `<ol aria-label>` of `nfc.step.1..3`, tiles grid (2 columns, `aria-pressed`, icon badge `tint`/`ink`), Récents card, footer with `summaryLine` and Continuer (disabled until `picked`). Step 2: per item a header (writer label; up/down/remove when several items), `<t t-component="writerOf(item).editor" draft="item.draft" ctx="ctx"/>`, `NfcPartsPreviewComponent` (contact gets `heading` initials/name/`nfc.preview.hint`), then "Ajouter un contenu" (`settings.multiContent` and not `isCopy`), `jsonNotFirst` hint, gauge, open-on-touch checkbox when `openAppOffered` (+ existing `nfc.write.open_app_vcard` hint when an item is contact), compose error, footer `Enregistrer` (`settings.templates`) and `Écrire sur la carte` (copy: `nfc.copy.start`). Templates view: the current list with Charger/Renommer/Supprimer and a back button.
- i18n: `nfc.wizard.title` "Écrire une carte"/"Write a card"; `nfc.step.1` "1 · Contenu"/"1 · Content", `nfc.step.2` "2 · Vérifier"/"2 · Check", `nfc.step.3` "3 · Approcher"/"3 · Approach"; `nfc.wizard.steps` "Étapes"/"Steps"; `nfc.wizard.question` "Que voulez-vous écrire ?"/"What do you want to write?"; `nfc.wizard.recents` "Récents"/"Recent"; `nfc.wizard.recent_template` "Modèle · {name}"/"Template · {name}"; `nfc.wizard.recent_detail` "{writer} · {size} octets"/"{writer} · {size} bytes"; `nfc.wizard.last_card` "Dernière carte lue"/"Last card read"; `nfc.wizard.last_card_hint` "Copier sur d'autres cartes"/"Copy onto other cards"; `nfc.wizard.summary_none` "Choisissez un contenu. Aucune carte lue : une NTAG215 offre 504 octets."/"Pick a content. No card read: an NTAG215 offers 504 bytes."; `nfc.wizard.summary_card` "Choisissez un contenu. Dernière carte lue : {chip}, {max} octets."/"Pick a content. Last card read: {chip}, {max} bytes."; `nfc.wizard.summary_picked` "Choisi : {label}. Ensuite, vous vérifiez ce qui sera écrit et la place qu'il prend."/"Picked: {label}. Next, you check what will be written and the space it takes."; `nfc.wizard.continue` "Continuer"/"Continue"; `nfc.wizard.back` "Retour"/"Back"; `nfc.template.save` becomes "Enregistrer"/"Save"; `nfc.write.submit` becomes "Écrire sur la carte"/"Write to the card"; `nfc.write.more` "{label} + {n}"/"{label} + {n}"; `nfc.wizard.add_cancel` "Annuler l'ajout"/"Cancel adding". Delete keys no longer used: `nfc.write.source.*`, `nfc.write.filled_phone`, `nfc.write.filled_odoo`, `nfc.write.include`, `nfc.write.content`.
- Feature catalogue: `nfc.write` files/howItWorks updated (registry, wizard, preview, gauge); new children `nfc.write.contact`, `nfc.write.text`, `nfc.write.link`, `nfc.write.json` (label, description, files = logic + editor, tests, demo inherited).

- [ ] **Step 1: Rewrite the failing tests** (`editor()` factory as today, plus `onCopy`; `registerBuiltinWriters()` in `beforeAll`):
  - `"shows one tile per available writer"`: `writers.map(w => w.id)` equals `["contact","text","link","json"]` (Tasks 11–13 extend this list as they register note, geo and copy).
  - `"enables Continue only once a tile is picked, and keeps the draft when the same tile is picked again"`.
  - `"writes the composed records, AAR last when checked"`: contact, fn set, `openApp` true → `onWrite` called with `[...contactWriter.compose(d).records, aarRecord()].map(toWire)` and a summary `{label:"Contact · Alix Exemple", size}`.
  - `"refuses to write a vCard without a name"`: `canWrite` false, `composeError` "Content 1: the name is required.".
  - `"asks before writing secret-looking content, and stops on cancel"`: JSON `{"api_key":"x"}` → confirm message contains `api_key`; and a Texte item `"code: password"` → confirm message contains `password`.
  - `"blocks the write when the last card read is too small, not before any read"` (as today, `gauge.known`).
  - `"orders contents and flags a JSON that is not first"`: `addContent()`, `pickAdded("json")`, `jsonNotFirst` true, `moveItem(1,-1)` → order `["json","contact"]`, removes down to one.
  - `"hides open-on-touch when a content would be hijacked by it"`: add a link item → `openAppOffered` false and the AAR is absent from `composed.records` even with `openApp` true.
  - `"toggles a part off and shows its size"`: contact with cell → `sizesOf(0).cell > 0`; `togglePart(0,"cell",false)` → `composed` vCard has no TEL.
  - `"saves, loads, renames and deletes templates"`: as today; `loadTemplate` → `step "verify"`, item `writerId "contact"`, `fn "Alix Exemple"`.
  - `"asks about secrets before saving a template"`: as today.
  - `"lists recent templates and the last card read"`: two templates (different `updatedAt`) + `lastTag` with records → recents titles `["Template · B","Template · A","Last card read"]`.
  - `"summary line names the last card read"`: `lastTag` NTAG213/137 → "Pick a content. Last card read: NTAG213, 137 bytes.".
- [ ] **Step 2: Run** `npx vitest run src/__tests__/nfcWriteComponent.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** `builtin.ts`, the rewritten component (mockup `Main.dc.html` / `Contact.dc.html` markup and the scss classes of Task 8), the tool-screen prop, keys, catalogue.
- [ ] **Step 4: Run** `npx vitest run` (whole suite: catalogue, i18n, serial copy, tool screen) and `npx vite build` — Expected: all PASS, build OK.
- [ ] **Step 5: Commit** — `[IMP] nfc: guided write flow built from a writer registry`.

### Task 11: Note editor and note picker

**Files:**
- Create: `src/components/options/nfc/nfc_note_picker_component.ts`, `src/components/options/nfc/writers/note_editor.ts`
- Modify: `src/components/options/nfc/writers/builtin.ts` (register note), `src/data/featureCatalog.ts` (`nfc.write.note`), `src/i18n/fr.ts`, `src/i18n/en.ts`
- Test: `src/__tests__/nfcNoteEditor.test.ts`

**Interfaces:**
- Consumes: Task 4 (`noteWriter`, `fillNoteDraft`, `NoteFormat`), Task 8 banner; `this.noteService.getNotes()`, `this.databaseService.getNoteSyncInfo(noteId)`.
- Produces:
  - `NfcNotePickerComponent` props `{ filter?: (n: Note) => boolean; onPick: (n: Note) => void; onCancel: () => void }`; state `{ notes: Note[]; query: string; failed: boolean }`; `load()` (getNotes, `failed` on error); getter `shown` — filter, then title contains the query ignoring case and accents (`normalize("NFD").replace(/\p{Diacritic}/gu, "")`), sorted by `date` descending then title, at most 50; `detailOf(n)` = `nfc.fill.items` count + date (`date.slice(0,10)`).
  - `NoteWriterEditor` state `{ picking: boolean (true while no note), syncFailed: boolean }`; `pick(note)` → `getNoteSyncInfo` (error → treated as not synced) → `fillNoteDraft`, `picking false`; `setFormat(f)` (ignores `odoo_link` without `draft.odoo`); `changeNote()` → `picking true`; getters `formats` (three, `odoo_link` with `disabled` and `nfc.note.not_synced` when `!draft.odoo`), banner (`source` `nfc.fill.source.note`, name = card title, detail = `nfc.fill.items` entries + media count). Template from `Note.dc.html` (radio group of three formats with hints).
- i18n: `nfc.note.pick` "Choisir une note"/"Pick a note"; `nfc.note.search` "Titre de la note"/"Note title"; `nfc.note.none` "Aucune note ne correspond."/"No note matches."; `nfc.note.load_failed` "Les notes n'ont pas pu être lues : réessayez."/"The notes could not be read: try again."; `nfc.note.format_title` "Comment la carte la rend"/"How the card renders it"; `nfc.note.parts_title` "Ce qui va sur la carte"/"What goes on the card".

- [ ] **Step 1: Write the failing tests** (env `noteService.getNotes`, `databaseService.getNoteSyncInfo` mocks):
  - `"finds notes by title, accents and case ignored"`: notes "Réunion équipe", "Liste" → query "reunion" → one.
  - `"fills the draft from the picked note and offers the Odoo link only when synced"`: sync `{odooId:42,odooUrl:"https://odoo.example.org"}` → `draft.odoo {id:42,url:…}`, format `odoo_link` enabled; `{odooId:null,odooUrl:null}` → disabled with "Sync the note with Odoo first.", `setFormat("odoo_link")` keeps `erplibre`.
  - `"treats an unreadable sync state as not synced"`: `getNoteSyncInfo` rejects → `draft.odoo null`.
  - `"shows the note banner with its item count"`: detail "4 item(s)" style text from the fixture.
  - `"lists a picked note's parts with media disabled"`: `noteWriter.parts(draft, t)` keys through the shell helper include `photo` with a `disabledReason`.
  - write-component test extended: `"shows one tile per available writer…"` now includes `note` after `contact`.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/nfcNoteEditor.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** picker, editor, registration, keys, catalogue node.
- [ ] **Step 4: Run** `npx vitest run` — Expected: all PASS.
- [ ] **Step 5: Commit** — `[ADD] nfc: note writer with three card formats`.

### Task 12: Geographic point editor

**Files:**
- Create: `src/components/options/nfc/writers/geo_editor.ts`
- Modify: `src/components/options/nfc/writers/builtin.ts` (register geo), `src/data/featureCatalog.ts` (`nfc.write.geo`), `src/i18n/fr.ts`, `src/i18n/en.ts`
- Test: `src/__tests__/nfcGeoEditor.test.ts` (mocks `../services/nfc/geoFix`)

**Interfaces:**
- Consumes: Task 5 (`GEO_SOURCES`, `getCurrentFix`, `POOR_ACCURACY_M`), Task 1 (`parseGeoInput`, `parseCoordinate`, `formatLatLon`), Task 11 picker (with `filter` = has a geolocation entry), Task 8 banner.
- Produces: `GeoWriterEditor` state `{ locating: boolean; fixError: string | null; fill: { source: "gps" | "note"; name: string; detail: string } | null; paste: string; pasteError: string | null; notePoints: { text: string; latitude: number; longitude: number }[]; noteTitle: string; picking: boolean }`; methods `setSource(s)` (unavailable ids refused), `locate()` (`getCurrentFix`; ok → draft lat/lon/accuracy, `fill` `{source:"gps", name: formatLatLon, detail: nfc.geo.accuracy}`; error → `fixError` `nfc.geo.fix.<error>`; `locating` false in all cases), `pickNote(note)` (geolocation entries → `notePoints`; exactly one → `usePoint` at once), `usePoint(p)` (lat/lon, `accuracy null`, label = note title when the label is blank, `fill {source:"note", name: title, detail: formatLatLon}`), `setLat(text)`/`setLon(text)` (`parseCoordinate`; invalid → `null`), `readPaste()` (`parseGeoInput`; ok → lat/lon and label when the draft label is blank; error → `pasteError` `nfc.geo.error.<error>`), `setLabel(v)`, `changeSource()` (banner Changer: `current` re-locates, `note` reopens the picker); getter `poorAccuracy` (`accuracy > POOR_ACCURACY_M` → `nfc.geo.poor_accuracy`). Inputs `inputmode="decimal"` for lat/lon.
- i18n: `nfc.geo.locate` "Obtenir ma position"/"Get my position"; `nfc.geo.locating` "Recherche de la position…"/"Getting the position…"; `nfc.geo.lat` "Latitude"/"Latitude"; `nfc.geo.lon` "Longitude"/"Longitude"; `nfc.geo.paste` "Coller un lien geo:, Google Maps ou OpenStreetMap"/"Paste a geo:, Google Maps or OpenStreetMap link"; `nfc.geo.read_paste` "Lire le lien"/"Read the link"; `nfc.geo.label` "Nom du lieu (facultatif)"/"Place name (optional)"; `nfc.geo.note_points` "Choisissez une position de la note"/"Pick one of the note's positions"; `nfc.geo.android_only` "Android ouvre l'app de carte par défaut ; un iPhone n'ouvre pas les liens geo:."/"Android opens the default map app; an iPhone does not open geo: links.".

- [ ] **Step 1: Write the failing tests:**
  - `"fills the point from GPS with its accuracy"`: fix `{ok:true,lat:45.5017,lon:-73.5673,accuracy:12.4}` → draft lat/lon, `accuracy 12.4`, `fill.detail` "Accuracy: ± 12 m", `poorAccuracy` null; accuracy 250 → poor-accuracy text.
  - `"says what to do when no fix comes"`: `{ok:false,error:"denied"}` → `fixError` = the denied text; `locating` false.
  - `"takes a note's only point and its title"`: note with one geolocation entry → lat/lon set, `label` = title, `fill.source "note"`.
  - `"reads a pasted link and keeps a typed label"`: label "Bureau" typed, paste Google place link → lat/lon from `!3d!4d`, label stays "Bureau"; short link → `pasteError` short-link text.
  - `"accepts a decimal comma in the fields"`: `setLat("45,5017")` → 45.5017; `setLon("x")` → `null` and `geoWriter.compose` → `missing_point`.
  - `"refuses the map source until it exists"`: `setSource("map")` leaves the source unchanged.
  - write-component tile test now includes `geo`.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/nfcGeoEditor.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** editor, registration, keys, catalogue node.
- [ ] **Step 4: Run** `npx vitest run` — Expected: all PASS.
- [ ] **Step 5: Commit** — `[ADD] nfc: geographic point writer from GPS, a note or a link`.

### Task 13: Approach screen and the copy writer

**Files:**
- Create: `src/components/options/nfc/nfc_approach_component.ts`, `src/services/nfc/writers/copy.ts`, `src/components/options/nfc/writers/copy_editor.ts`
- Modify: `src/components/options/nfc/options_nfc_component.ts`, `src/components/options/nfc/writers/builtin.ts` (register copy), `src/data/featureCatalog.ts` (`nfc.write.copy`, `nfc.write.approach`), `src/i18n/fr.ts`, `src/i18n/en.ts`
- Test: `src/__tests__/nfcApproachScreen.test.ts`; extend `src/__tests__/nfcWriteComponent.test.ts` (tile list)

**Interfaces:**
- Consumes: Task 6 model, Task 7 events, `recordViews` (parts of the copy writer), `SerialCopy`.
- Produces:
  - `copyWriter: WriterLogic<CopyDraft>`, `CopyDraft = { records: WireRecord[] | null; uid: string | null }`, id `copy`, order 70, `mode "copy"`, `available` = `settings.copy`; `newDraft(ctx)` takes `ctx.lastTag` records when it has some; compose: none → `no_records`, else `fromWire` each; parts: one fixed part per record, label `nfc.kind.<kind>` of `recordViews`; `offersOpenApp` false; `title` = `nfc.copy.records` `{count}`; no `recognize`.
  - `CopyWriterEditor`: shows the source card (`NfcRecordsViewComponent`) or `nfc.copy.touch_source`; `onWillUpdateProps` takes the new `ctx.lastTag` records while `draft.records` is null; `readAnother()` clears `draft.records`/`uid`.
  - `NfcApproachComponent` props `{ approach: ApproachState; onCancel: () => void; onClose: () => void; onRetry: () => void }`; full-screen fixed overlay `.nfc-approach` (`#10213f`), the mockup SVG and ripple, `<h1>` `nfc.approach.title`, instruction, `<ol aria-label>` three phases (labels below), summary box (`nfc.approach.on_card`, `summary.label`, `"{size} o"`), result block: success `nfc.result.written` or `nfc.approach.unverified`, failure `nfc.result.<reason>` + `nfc.approach.next.<reason>`; buttons: armed → Annuler (`onCancel`); copy → count `nfc.copy.count`, `nfc.copy.already` when `copyAlready`, Arrêter; ended ok → `nfc.approach.done` (`onClose`) and `nfc.approach.again` (`onRetry`); ended failed → `nfc.approach.retry` (`onRetry`) and `nfc.wizard.back` (`onClose`). Getter `phaseLabel(phase)`.
  - `OptionsNfcComponent`: state gains `approach: ApproachState | null` and `lastRecords: WireRecord[] | null`; `armWrite(records, summary?)` and `startCopy(records, summary?)` open the approach when a summary is given (history copies pass none: unchanged inline behaviour); listener `writeProgress` → `onWriteProgress(ev)` → `approachProgress` (ignored when `approach` is null); `onWritten` → `approachWritten(ev.verified !== false)` or, in a copy run, `approachRearm(result)`; `onWriteError` → `approachFailed` (copy: rearm keeps the failure line); `cancelArm()` also closes the approach; `closeApproach()`; `retryApproach()` re-arms `lastRecords` in the same mode. Template: `<NfcApproachComponent t-if="state.approach" …/>`; the inline armed block shows only when `!state.approach`.
- i18n: `nfc.writer.copy.label` "Copier une carte"/"Copy a card", `.hint` "Lire une carte, écrire sur d'autres"/"Read a card, write it onto others"; `nfc.copy.records` "{count} enregistrement(s)"/"{count} record(s)"; `nfc.copy.touch_source` "Approchez la carte à copier : elle s'affiche ici."/"Touch the card to copy: it shows here."; `nfc.copy.read_another` "Lire une autre carte"/"Read another card"; `nfc.write.error.no_records` "Contenu {n} : aucune carte à copier."/"Content {n}: no card to copy."; `nfc.approach.title` "Approchez la carte"/"Bring the card close"; `nfc.approach.instruction` "Posez-la au dos du téléphone, vers le haut, et gardez-la immobile jusqu'à la fin de l'écriture."/"Lay it on the back of the phone, near the top, and hold it still until writing ends."; `nfc.approach.progress` "Progression"/"Progress"; `nfc.approach.waiting` "En attente de la carte"/"Waiting for the card"; `nfc.approach.detected` "Carte détectée · {chip}, {max} octets"/"Card detected · {chip}, {max} bytes"; `nfc.approach.detected_blank` "Carte détectée · {chip}, carte neuve"/"Card detected · {chip}, blank card"; `nfc.approach.writing` "Écriture sur la carte…"/"Writing to the card…"; `nfc.approach.verifying` "Vérification par relecture"/"Checking by reading back"; `nfc.approach.unverified` "Carte écrite. Une carte neuve formatée à l'écriture ne peut pas être relue : touchez-la dans l'outil pour la vérifier."/"Card written. A blank card formatted while writing cannot be read back: touch it in the tool to check it."; `nfc.approach.on_card` "Sur la carte"/"On the card"; `nfc.approach.done` "Terminé"/"Done"; `nfc.approach.again` "Écrire une autre carte"/"Write another card"; `nfc.approach.retry` "Réessayer"/"Try again"; `nfc.approach.next.too_large` "Prenez une carte plus grande (NTAG215 ou NTAG216), ou ôtez des parties à l'étape Vérifier."/"Use a larger card (NTAG215 or NTAG216), or remove parts at the Check step."; `.read_only` "Cette carte est verrouillée : prenez-en une autre."/"This card is locked: use another one."; `.not_ndef` "Prenez une carte NFC Forum, une NTAG21x par exemple."/"Use an NFC Forum card, an NTAG21x for example."; `.io` "Tenez la carte immobile au dos du téléphone et réessayez."/"Hold the card still on the back of the phone and try again."; `.lost` "Gardez la carte en place jusqu'à la fin, puis réessayez."/"Keep the card in place until the end, then try again."; `.verify_failed` "Réécrivez la carte ; si l'écart revient, elle est peut-être défaillante."/"Write the card again; if the mismatch returns, the card may be faulty."; `.wrong_card` and `.cannot_lock` "Revenez à l'outil et recommencez."/"Go back to the tool and start again.".

- [ ] **Step 1: Write the failing tests** (`screen()` factory of `nfcWriteComponent.test.ts`, plugin mock with `armWrite`, `disarm`):
  - `"opens the approach screen and walks it to a verified write"`: `armWrite(RECORDS, {label:"Contact · Alix Exemple",size:212})` → `approach.phases.detected "active"`; `onWriteProgress({phase:"detected",chip:"NTAG215",maxSize:504,…})`, `writing`, `verifying`, `onWritten({action:"write",uid:"04:0B",verified:true})` → `result {ok:true,verified:true}`, `mode "idle"`.
  - `"says what to do after a failed write and retries the same records"`: `onWriteError({reason:"lost"})` → `approach.result.reason "lost"`; `retryApproach()` → `armWrite` called again with RECORDS.
  - `"closes the approach on cancel and disarms"`.
  - `"keeps the inline armed line for writes without a summary"`: `armWrite(RECORDS)` → `approach null` (the existing three tool-screen tests stay green).
  - `"counts a serial copy on the approach screen"`: `startCopy(RECORDS, summary)`, two `onWritten` with different UIDs and one repeated → `approach.copyCount 2`, `copyAlready true`, still armed.
  - `"copy writer takes the last card read, or the next one"`: `newDraft` with `lastTag` records → records set; null → `no_records`; `CopyWriterEditor` with `draft.records null` gets the records on the next props.
  - `"phase labels name the chip and capacity"`: component `phaseLabel("detected")` → "Card detected · NTAG215, 504 bytes"; maxSize null → "…, blank card".
  - write-component: tile list now `["contact","note","text","link","json","geo","copy"]`; with `options.nfc.copy` "false" → no `copy`; `"a copy item writes through onCopy"` → `onCopy` called, `onWrite` not, no dialog.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/nfcApproachScreen.test.ts src/__tests__/nfcWriteComponent.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** copy logic and editor, approach component (`Approcher.dc.html`), tool-screen wiring, keys, catalogue nodes.
- [ ] **Step 4: Run** `npx vitest run` and `npx vite build` — Expected: all PASS, build OK.
- [ ] **Step 5: Commit** — `[ADD] nfc: approach screen with write progress, copy writer`.

### Task 14: Reading a point — geo view, open in the map app, setting

**Files:**
- Modify: `src/services/nfc/tagSummary.ts`, `src/services/nfc/nfcSettings.ts`, `src/components/options/nfc/nfc_records_view_component.ts`, `src/components/options/nfc/options_nfc_settings_component.ts`, `src/components/options/nfc/options_nfc_component.ts`, `src/components/options/nfc/nfc_received_component.ts` (doc comment: a geo record opens only on a tap), `src/data/featureCatalog.ts` (`nfc.read.geo`), `src/i18n/fr.ts`, `src/i18n/en.ts`
- Test: `src/__tests__/nfcReadGeo.test.ts`; extend `src/__tests__/nfcSettings.test.ts`, `src/__tests__/nfcTagSummary.test.ts`

**Interfaces:**
- Consumes: `parseGeoUri`, `firstGeoUri`, `formatCoord` (Task 1), `NfcPlugin.openGeo` (Task 7).
- Produces:
  - `RecordView` gains `{ kind: "geo"; uri: string; lat: number; lon: number; label: string | null }` — a URI record whose `parseGeoUri` is non-null; an invalid `geo:` stays a `uri` view
  - `type GeoOpenMode = "button" | "auto"`; `getGeoOpenMode(): GeoOpenMode` (key `options.nfc.geoOpen`, anything but `"auto"` → `"button"`); `setGeoOpenMode(m: GeoOpenMode): void`
  - `openGeoUri(uri: string): Promise<"opened" | "no_map_app" | "failed">`, exported from `nfc_records_view_component.ts` (it needs the plugin, so not from the pure `geo.ts`) and reused by the tool screen: calls `NfcPlugin.openGeo({ uri })`, maps a rejection whose message starts with `no_map_app` → `"no_map_app"`, others → `"failed"`
  - `NfcRecordsViewComponent` gains state `{ notes: Record<number, string> }` and `openGeo(index, view)`; geo view: facts latitude, longitude, label (`nfc.geo.lat`/`lon`/`label` keys of Task 12 reused) and a button `nfc.geo.open`; outcome message under it (`nfc.geo.no_map_app` or `nfc.geo.open_failed`)
  - `OptionsNfcSettingsComponent`: `keys` unchanged (boolean switches), plus a `role="radiogroup"` `nfc.setting.geoOpen` with options `button`/`auto`, `onGeoOpen(mode)` stores and updates state
  - `OptionsNfcComponent`: state `geoOpen` read at setup; `onTag` → when `geoOpen === "auto"` and `firstGeoUri(tag.records)` → `openGeoUri`; `no_map_app`/`failed` → `state.message`
- i18n: `nfc.kind.geo` "Point géographique"/"Geographic point"; `nfc.geo.open` "Ouvrir dans l'app de carte"/"Open in the map app"; `nfc.geo.no_map_app` "Aucune app de carte installée : installez-en une (OsmAnd, Organic Maps…) ou notez les coordonnées."/"No map app installed: install one (OsmAnd, Organic Maps…) or note the coordinates."; `nfc.geo.open_failed` "L'app de carte n'a pas pu s'ouvrir : réessayez ou notez les coordonnées."/"The map app could not open: try again or note the coordinates."; `nfc.setting.geoOpen` "Ouvrir les points dans l'app de carte"/"Open points in the map app"; `nfc.setting.geoOpen.button` "Avec un bouton"/"With a button"; `nfc.setting.geoOpen.auto` "Dès la lecture"/"As soon as read".

- [ ] **Step 1: Write the failing tests:**
  - `nfcTagSummary.test.ts` `"shows a geo record as a point, a broken one as a link"`: `uriRecord("geo:45.5,-73.5?q=45.5,-73.5(Bureau)")` → `{kind:"geo",lat:45.5,lon:-73.5,label:"Bureau"}`; `"geo:abc"` → `{kind:"uri"}`.
  - `nfcSettings.test.ts` `"defaults the geo open mode to a button and persists auto"`: default `"button"`; stored `"weird"` → `"button"`; `setGeoOpenMode("auto")` → `store.get("options.nfc.geoOpen") === "auto"`; `getNfcSettings()` keys unchanged (existing test stays exact).
  - `nfcReadGeo.test.ts`:
    - `"opens the point in the map app on a tap"`: plugin mock `openGeo` resolves → called with `{uri}`; no message.
    - `"says what to do without a map app"`: rejects `new Error("no_map_app")` → message = no-map-app text.
    - `"opens a point read in the tool when the setting is auto"`: `localStorage options.nfc.geoOpen "auto"`, `onTag` with a geo record → `openGeo` called once; with `"button"` → not called.
    - `"never opens a point by itself on the received screen"`: `NfcReceivedComponent` setup with pending geo records and setting auto → `openGeo` not called.
    - `"stores the mode from the settings screen"`: `onGeoOpen("auto")` → `getGeoOpenMode() === "auto"`.
- [ ] **Step 2: Run** the three files — Expected: FAIL.
- [ ] **Step 3: Implement** the changes, keys, catalogue node `nfc.read.geo`.
- [ ] **Step 4: Run** `npx vitest run` — Expected: all PASS.
- [ ] **Step 5: Commit** — `[ADD] nfc: geo points read from a card open in the map app`.

### Task 15: Reading a note card — "Importer dans mes notes"

**Files:**
- Modify: `src/services/nfc/noteCard.ts` (add `noteFromCard`), `src/components/options/nfc/nfc_records_view_component.ts`, `src/data/featureCatalog.ts` (`nfc.read.note-import`), `src/i18n/fr.ts`, `src/i18n/en.ts`
- Test: `src/__tests__/nfcNoteImport.test.ts`

**Interfaces:**
- Consumes: `cardNoteFrom` (Task 4), `this.noteService.getNewNote(id)`, `getNewId()`, `entry.getNew{Text,Date,Geolocation}Entry()`, `crud.add(note)`, `eventBus.trigger(Events.RELOAD_NOTES)` (as `NoteIntentSubservice.newNoteWithText` does).
- Produces:
  - `noteFromCard(card: CardNote, make: { note: () => Note; text: () => NoteEntry; date: () => NoteEntry; geolocation: () => NoteEntry }, now: string): Note` — title = card title or `""`, `date = now`, entries built from the factories (fresh ids), text `readonly false`, geolocation `timestamp = Date.parse(now)`; nothing from the card picks an id
  - `NfcRecordsViewComponent.importNote(index, view)`: parses `view.data` → `cardNoteFrom` (null → `nfc.note.import_invalid`), builds with `noteFromCard`, `noteService.crud.add(note)`, triggers `RELOAD_NOTES`, state `imported[index] = noteId`, message `nfc.note.imported` `{title}`, then a link-button `nfc.note.open` navigating to `/note/<id>`; button `nfc.note.import` shown for a JSON view with `ok && type === "note"`, disabled once `imported[index]` is set; failure → `nfc.note.import_failed`
- i18n: `nfc.note.import` "Importer dans mes notes"/"Import into my notes"; `nfc.note.imported` "Note « {title} » ajoutée à vos notes."/"Note “{title}” added to your notes."; `nfc.note.open` "Ouvrir la note"/"Open the note"; `nfc.note.import_invalid` "Cette carte ne contient pas une note lisible."/"This card holds no readable note."; `nfc.note.import_failed` "La note n'a pas pu être ajoutée : réessayez."/"The note could not be added: try again.".

- [ ] **Step 1: Write the failing tests:**
  - `"imports a note card as a new note"`: view of a note envelope (title, text, date, point) → `crud.add` called once with a note whose id is the mocked new id, 3 entries of types text/date/geolocation, `RELOAD_NOTES` triggered, message names the title.
  - `"never reuses an id from the card and never overwrites"`: card data with `"id":"existing"` and entry ids → stored note id and entry ids come from the factories; importing twice in two views → two `crud.add` calls, two ids.
  - `"keeps only safe entries from a foreign card"` (Review Focus 3): data `{title:"x", entries:[{type:"photo",path:"/data/x.jpg"},{type:"geolocation",latitude:200,longitude:0,text:""},{type:"text",text:"a".repeat(100000)}]}` → one text entry of 10 000 chars, no photo, no point; `entries:"nope"` with a title → note with no entries; no title and no valid entry → `import_invalid`, `crud.add` not called.
  - `"offers the import once per card shown"`: after import, `imported[index]` set (button disabled).
- [ ] **Step 2: Run** `npx vitest run src/__tests__/nfcNoteImport.test.ts` — Expected: FAIL.
- [ ] **Step 3: Implement** `noteFromCard`, the records-view action, keys, catalogue node.
- [ ] **Step 4: Run** `npx vitest run` — Expected: all PASS.
- [ ] **Step 5: Commit** — `[ADD] nfc: import a note card into the local notes`.

### Task 16: Documentation

**Files:**
- Modify: `doc/NATIVE_PLUGINS.base.md` (`## NfcPlugin`, EN and FR parts: `openGeo`, `writeProgress`, `written.verified`, no `geo:` intent filter), `CHANGELOG.base.md` (Unreleased › Added: guided NFC write flow, writers, note and geographic point writers, map opening, note import)
- Regenerated, never hand-edited: `doc/NATIVE_PLUGINS.md`, `doc/NATIVE_PLUGINS.fr.md`, `CHANGELOG.md`, `CHANGELOG.fr.md`

- [ ] **Step 1: Write** both `.base.md` sections (method/event tables in the existing style; the CHANGELOG entry says what the user can now do, no investigation narrative).
- [ ] **Step 2: Regenerate** from the ERPLibre root: `source .venv.erplibre/bin/activate && mmg --verbose --yes mobile/erplibre_home_mobile/doc/NATIVE_PLUGINS.base.md && mmg --verbose --yes mobile/erplibre_home_mobile/CHANGELOG.base.md` (`make doc_markdown` skips `mobile/`). Expected: exactly the four generated files change.
- [ ] **Step 3: Full verification:** `npx vitest run` — all PASS; `npx vite build` — OK; `cd android && ./gradlew testDebugUnitTest assembleDebug` — `BUILD SUCCESSFUL`; `python3 ../../script/analyse/check_comment_hygiene.py --staged` from the mobile repo after staging (or on each touched file) — no 🔴.
- [ ] **Step 4: Commit** the six doc files — `[ADD] doc: NFC writers, geo points and write progress`.

### Task 17: Device checklist (French, not committed)

**Files:**
- Create: `tasks/nfc_write_redesign_checklist.fr.md` (`tasks/` is not versioned; do not stage it)

- [ ] **Step 1: Write** a French checklist, one checkbox line per check with the expected result, grouped: Étape 1 (tuiles selon les réglages, Récents, barre de résumé, Continuer désactivé, Modèles); Contact (Téléphone sans permission de contacts, Odoo avec bandeau « Rempli depuis Odoo », À la main, champ décoché barré, jauge NTAG213/215); Note (trois formats, médias grisés avec la raison, lien Odoo absent si non synchronisée, lien Odoo ouvrant la tâche sur un Odoo 18 — vérifier que `/web#id=…&model=project.task` est servi, sinon passer à `/odoo/project.task/<id>` dans `odooTaskUrl`); Point géographique (position actuelle avec précision, refus de localisation, position d'une note, collage geo:/Google Maps/OSM/lien court, virgule décimale, nom avec accents et parenthèses); carte geo lue hors ERPLibre ouvrant Google Maps puis OsmAnd ou Organic Maps comme app par défaut; Lien web https et http; Données ERPLibre; Texte; Copier une carte (compteur, carte déjà copiée); plusieurs contenus avec « Ajouter un contenu » et l'avertissement JSON en premier; écran Approcher (trois phases, NTAG215 504 octets, carte retirée trop tôt → message et Réessayer, carte neuve formatée → « non vérifiée »); lecture d'une carte geo dans l'outil en mode bouton puis automatique, aucune ouverture automatique depuis l'écran « Carte reçue »; téléphone sans app de carte → message; « Importer dans mes notes » depuis l'outil et depuis une carte qui ouvre l'app fermée (deux imports = deux notes); avertissement de secret pour un texte contenant « mot de passe » et pour une copie; capacités réelles rapportées par `Ndef.getMaxSize()` d'une NTAG213/215/216 vierge comparées à 144/504/888 (corriger `CHIP_CAPACITY` si elles diffèrent).
- [ ] **Step 2: Hand off** the path to the controller with the APK command (`./mobile/compile_and_run.sh` from the ERPLibre root). Nothing to commit.
