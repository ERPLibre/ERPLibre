# ERPLibre mobile: NFC card tool

**Status:** design, awaiting approval.
**Builds on:** `erplibre_home_mobile` (Owl + Capacitor 8, Android, minSdk 24),
its in-house native plugins (`android/app/src/main/java/ca/erplibre/home/`,
declared in `src/plugins/`), the Options screen (`src/components/options/`),
the SQLite migrations (`src/services/migrations/`), the feature catalogue
(`src/data/featureCatalog.ts`, rule `.claude/rules/01-feature-catalog.md`)
and, for one vCard source, the Odoo connection of an Application
(`src/services/syncService.ts`).

## Intent

An NFC card becomes a way to hand information over: someone touches it with
a phone and gets what was written on it. The first uses are a business card
(vCard), free text, and JSON that applications we write will exchange. The
tool lives in the app's Configuration: it reads a card and shows everything
it carries, and it writes, copies, erases and locks cards.

## Success

- The user's own card, touched to the phone, is identified (chip type, UID,
  capacity, writable, lockable) and its content decoded on screen.
- A vCard written by the tool opens as a contact on any Android or iPhone
  that touches it, without ERPLibre installed (when the AAR is unchecked,
  see below).
- A JSON written by the tool is read back identically by the tool.
- The tool never writes something that does not fit, and never locks a card
  without the double confirmation.

## Goals

- **Read** any NFC Forum card the phone sees: chip type, UID, technologies,
  NDEF capacity and used size, writable, can be made read-only, and every
  NDEF record decoded (vCard as a contact sheet, text, our JSON
  pretty-printed, AAR, URI, any other record shown as type + hex/text).
- **Write** one content by default: vCard, text or JSON.
  - vCard from three sources: a form typed in the tool, a contact of the
    phone, a contact (res.partner) of an Odoo Application.
  - JSON edited either as a key/value form or as a validated text area,
    with a switch between the two.
- **Multi-content mode:** compose several records on one card, ordered.
- **AAR option** ("Open ERPLibre on touch"), per card at write time.
- **Live size**: used bytes against the card's capacity while editing; a
  content that does not fit is refused, never truncated.
- **Serial copy**: after a read, write the same content to card after card,
  with a counter.
- **Templates**: name a content ("My business card") and rewrite it later.
- **Read history**: every read kept (date, UID, chip, records), newest 500.
- **Erase** a card (empty NDEF message; format first if the card is
  NDEF-formatable but not yet formatted).
- **Lock** a card read-only, behind the double confirmation.
- **Settings panel** "NFC settings" with one switch per function.
- **Receiving side**: a card whose first record is our JSON
  (`application/vnd.erplibre+json`) opens ERPLibre on a "card received"
  screen showing its content (display only). Any other card opens ERPLibre
  only if it carries the AAR, and then on its home screen, without content.

## Non-goals

- iOS. Android only for now.
- Raw MIFARE Classic sectors and keys, raw block access of any chip:
  NDEF only.
- 125 kHz cards (EM4100, HID Prox): a phone cannot read them.
- Acting on received content (creating a note, a contact, etc.): the
  receiving side displays only; actions by JSON type come later.
- Project 1 (Application record created from an Odoo module, API keys):
  separate, later.

## Anti-goals

- **A secret on a card.** Any phone reads a card. The JSON editor warns
  when a key looks like a secret (`password`, `passwd`, `api_key`,
  `apikey`, `token`, `secret`, case-insensitive) and asks for a
  confirmation; templates and history make no exception.
- **A card wasted by mistake.** Locking is irreversible: never one tap,
  never without the typed confirmation.
- **The app opening by itself on a card that is not ours.** The manifest
  declares one NFC intent filter, on our own MIME type only: a vCard, a
  text, a URL or any foreign card never opens ERPLibre unless it carries
  the AAR.

## Constraints

- **Android NFC APIs.** Reading and writing while the tool is open use
  foreground reader mode (`NfcAdapter.enableReaderMode`), so the system
  does not dispatch the card elsewhere while the user is in the tool.
- **Capacity**: NTAG213 holds 144 bytes of NDEF, NTAG215 504, NTAG216
  888; a complete vCard does not fit on an NTAG213. Capacity comes from
  `Ndef.getMaxSize()` of the card actually presented.
- **AAR**: an NDEF record of TNF external type `android.com:pkg`, payload
  `ca.erplibre.home`, about 20 bytes. On Android it opens that app whatever
  else the card carries, and the Play Store page when the app is missing.
  iOS ignores it. On a vCard it therefore opens ERPLibre instead of
  Contacts on Android: the write screen says so next to the checkbox when
  the content is a vCard. The app is not distributed through Google Play:
  a phone without ERPLibre lands on a missing Play Store page, which the
  checkbox's hint says too.
- **AAR launch carries no card**: when the app declares no NFC intent
  filter, Android starts it through its ordinary launcher intent, without
  the tag or its NDEF message.
- **No NFC / NFC off**: the tool says which, with a button to the system
  NFC settings; nothing else is shown.
- **Phone contact** through the system contact picker
  (`Intent.ACTION_PICK` on `ContactsContract.Contacts.CONTENT_URI`): access
  to the chosen contact only, no `READ_CONTACTS` permission.
- **Odoo contact** through an existing Application's session (the sync
  client's `call_kw`), reading `res.partner` fields: name, function,
  parent company name, phone, mobile, email, website, street, street2,
  city, zip, state, country.
- **Feature catalogue**: the tool gets its node in
  `src/data/featureCatalog.ts` in the same commit (rule of the mobile repo).
- **Bilingual UI**: every string in `src/i18n/fr.ts` and `src/i18n/en.ts`.

## Approaches

Three ways to talk to the chip were weighed.

- **In-house native plugin** (`NfcPlugin.java` + `src/plugins/nfcPlugin.ts`),
  like the app's 11 existing plugins. NDEF read/write, chip identification,
  format, lock, AAR launch intent. No third-party dependency, full control
  of reader mode and of the launch intent; more Java to write. **Chosen.**
- **phonegap-nfc** (Cordova, through Capacitor's Cordova layer). Mature,
  less code, but a third-party dependency with an ageing API and no control
  over reader mode details.
- **Capawesome NFC**. Modern and complete, but under a paid licence.

The user picked the in-house plugin.

## Design

### Native plugin `NfcPlugin` (Java)

Thin: it moves bytes and reports facts; encoding and decoding live in
TypeScript, where they are unit-tested.

- `getStatus()` → `{ supported, enabled }`.
- `openSettings()` → the system NFC settings.
- `startSession()` / `stopSession()`: enable / disable reader mode while
  the tool screen is visible (also stopped on app pause).
- Event `tag`: `{ uid, techs[], chip, maxSize, usedSize, writable,
  canMakeReadOnly, ndefFormatable, records[] }`, `chip` being the best
  guess from the technologies and the NXP version/ATQA-SAK data
  ("NTAG213", "NTAG215", "NTAG216", "MIFARE Ultralight", "MIFARE Classic",
  "ISO 15693", "unknown"); `records[]` as `{ tnf, type, id, payload }`,
  binary fields in base64.
- `armWrite({ records })`: the next card presented in the session
  receives the message; result event `written` or `writeError` with a
  reason (`too_large`, `read_only`, `not_ndef`, `io`, `lost`).
- `armLock({ expectedUid })`: locks the next card presented only if its
  UID is `expectedUid`, refused (`wrong_card`) otherwise. Lock is a
  separate action on the card last read, never combined with a write or a
  serial copy (builder check, settled by the designer).
- `armErase()`: format if needed, then write an empty NDEF message.
- `pickContact()` → the picked contact's vCard text
  (`Contacts.CONTENT_VCARD_URI`), or cancelled.
- `getLaunchTag()` and event `launchTag`: the NDEF message delivered with
  an `ACTION_NDEF_DISCOVERED` intent, at launch or through `onNewIntent`
  (`MainActivity` is `singleTask`), so the app can show it.

### TypeScript

- `src/services/nfc/ndef.ts` (pure): build and parse records (Text RTD
  with language code, MIME `text/vcard`, MIME
  `application/vnd.erplibre+json`, AAR, URI), compute the NDEF message
  size including the TLV overhead, compare with capacity.
- `src/services/nfc/vcard.ts` (pure): build vCard 3.0 from a form object;
  parse a vCard into the same object (for display, templates, and the
  phone/Odoo sources); escape per RFC 2426.
- `src/services/nfc/erplibreJson.ts` (pure): the envelope
  `{ "type": string, "version": number, "data": any }`; validate, wrap,
  unwrap; flat object ↔ key/value rows; secret-key detection.
- `src/services/nfc/nfcStore.ts`: templates and history in SQLite.
- `src/components/options/nfc/`: the tool screen (status, last card read,
  actions Read / Write / Copy / Erase / Lock, Templates, History) and the
  NFC settings panel; reached from Options like the other tools.

### Receiving side

`MainActivity` gains one intent filter: `android.nfc.action.NDEF_DISCOVERED`,
category `DEFAULT`, data `mimeType="application/vnd.erplibre+json"` (the
user's choice). Consequences, stated in the tool's help:

- a card whose FIRST record is our JSON opens ERPLibre with its content,
  AAR or not; the app routes to the "card received" screen, which decodes
  every record like the read view; the read is added to the history when
  history is on;
- Android matches the first record only: in multi-content mode, the write
  screen says that our JSON must come first for the card to open with its
  content;
- a card with the AAR but without our JSON first opens ERPLibre on its
  home screen, with no content (Android passes none);
- while the NFC tool is open, reader mode takes precedence and the card is
  read in the tool instead.

### Storage

Migration adding:

- `nfc_templates (id TEXT PK, name TEXT, records_json TEXT, created_at,
  updated_at)`;
- `nfc_reads (id TEXT PK, read_at, uid TEXT, chip TEXT, records_json TEXT)`,
  pruned to the newest 500 rows after each insert.

`records_json` holds the decoded records with their raw payload, so a
history entry can be copied or turned into a template.

### Settings and defaults

One switch per function, persisted like the app's other tool settings.
On by default (the user's choice): NFC tool, serial copy, templates,
read history, multi-content mode, lock, vCard source Odoo (shown only
when at least one Application exists). "Open ERPLibre on touch" is an
optional checkbox on the write screen, **unchecked by default**: the user
checks it card by card. A function switched off disappears
from the tool screen. The settings panel is its own entry in Options
(Options › NFC settings), reachable even when the tool is switched off
(designer's call). Lock stays behind the double confirmation when on: a
warning naming the UID of the card last read, then typing a word
(`VERROUILLER` / `LOCK`); the plugin refuses any other card.

### vCard size

Every vCard field has a checkbox (designer's call): on a small chip such
as an NTAG213 (144 bytes) the user drops fields until the gauge fits,
rather than the tool truncating.

### Secrets

Saving a template runs the same secret-key warning as writing. The read
history stores what was read as is: the card was readable by anyone
already (designer's call).

### Screens (sketch)

```
┌ NFC ─────────────────────────────┐
│ ◉ Approchez une carte…           │
│ [Lire] [Écrire] [Copier] [Effacer]│
│ Modèles ▸   Historique ▸   ⚙     │
├──────────────────────────────────┤
│ NTAG215 · 04:A2:…:80 · 504 o     │
│ vCard  Jean Tremblay, Techno…    │
│ AAR    ca.erplibre.home          │
│ 212 / 504 octets                 │
└──────────────────────────────────┘
```

Write: content type (vCard / Text / JSON), the editor for that type
(vCard source: Form / Phone contact / Odoo contact; JSON: Form ⇄ Text),
"Open ERPLibre on touch", the size gauge, "Save as template", then
"Write — approach a card".

## Tests

- Vitest for the pure modules: NDEF build/parse round trips per record
  type, size and TLV overhead against known chip capacities, vCard build
  and parse (accents, escaping, missing fields), JSON envelope and
  key/value conversion, secret detection, history pruning.
- Manual checks on a device with the user's card: identify, write each
  content type, read back, a JSON card opening the closed app on its
  content, a vCard with AAR opening the app's home, a vCard without AAR
  opening Contacts, serial copy on two cards, erase, lock on a spare card.

## Left to the builder

- The chip-identification heuristics beyond the NXP family.
- Exact layout and styling, following the existing option tools.
- Where the settings are persisted, following what the other tools do.
- The order of the work (plugin first, then pure modules, then screens).
