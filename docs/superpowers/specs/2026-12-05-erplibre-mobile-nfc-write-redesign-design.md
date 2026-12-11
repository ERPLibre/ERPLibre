# NFC write redesign, extensible writers and geographic points — design

Status: approved 2026-12-05 (mockup canvas + answers). Extends
`2026-12-04-erplibre-mobile-nfc-design.md`; everything there still holds
unless this document changes it.

## Intent

The NFC write screen is a single long form with segmented buttons. Users do
not see what a choice did (a picked Odoo contact gave no feedback), and every
new kind of content means editing that form. Goals: a guided, friendlier
write flow; content kinds ("writers") that other parts of the app register;
two new writers, a **note** and a **geographic point**; and a card holding a
point opens the phone's default map app when read.

The approved mockup is the Design canvas "Écriture NFC conviviale et notes
vers carte" (four phone screens: choose, contact, note, approach).

## The flow (three steps)

1. **Choose** — "Que voulez-vous écrire ?": a 2-column grid of large tiles,
   one per registered writer, each with icon, label and one-line hint; then
   "Récents" (templates and the last read card); a bottom bar with a summary
   line and "Continuer" (disabled until a tile is picked). A step bar shows
   1 Contenu · 2 Vérifier · 3 Approcher. "Modèles" in the header.
2. **Verify** — the writer's own editor, then always: a preview of what goes
   on the card with per-part checkboxes (a part off is shown struck through),
   the size gauge "N / max octets" with which chips it fits, "Ouvrir ERPLibre
   au toucher" where it applies, "Enregistrer" (template) and "Écrire sur la
   carte".
3. **Approach** — full screen, dark: an illustration, "Approchez la carte",
   the instruction, a three-phase progress list (card detected with chip and
   capacity → writing → verifying by read-back), a summary of what is being
   written, Annuler. Ends on success or on the error with what to do.

Any fill from an external source (phone contact, Odoo partner, note, GPS)
shows a status banner: "Rempli depuis <source> : <name> · N champs" with
"Changer". Failures say what to do next, never only "could not".

The multi-content mode (several records on one card) and serial copy stay;
multi-content becomes "Ajouter un contenu" at step 2 (each extra content
picked through the same tiles).

## Writers (extensible)

A writer is registered in one list and declares: `id`, label and hint i18n
keys, icon path, order, `available()` (e.g. Odoo only with an application),
its step-2 editor component, a draft factory, `compose(draft) → records`
(NDEF wire records) and its parts for the preview. The write screen renders
only from this list; adding a writer touches no write-screen code.
Writers at launch: Contact, Note, Texte, Lien web, Données ERPLibre, Point
géographique, Copier une carte (Copier starts the existing serial copy).

### Contact (existing vCard, reworked)

Sources Téléphone / Odoo / À la main in a segmented control; the preview card
replaces the raw form (fields editable inline). The two current defects are
fixed separately before this work (phone picker read denied without
READ_CONTACTS; Odoo pick not visible).

### Note

Pick a note (search by title). Format, one of:
- **Note ERPLibre** (default): ERPLibre JSON envelope `type: "note"` with the
  chosen parts; reading it in the app shows the note and offers "Importer
  dans mes notes" (creates a new local note; never overwrites).
- **Texte simple**: the chosen parts as one text record.
- **Lien vers la note dans Odoo**: a URI record to the synced task on its
  application's server; offered only when the note is synced (has its Odoo
  id); the whole note, photos included, stays on the server.
Parts: title, text entries, date entries, geolocation entries — each with its
size; photo, audio and video are listed disabled with the reason (too large;
use the Odoo link).

### Point géographique

Sources:
- **Ma position actuelle**: GPS fix with its accuracy shown before writing.
- **Position d'une note**: a geolocation entry of a note.
- **Saisie**: latitude/longitude, or a pasted `geo:` URI or Google Maps /
  OpenStreetMap link, parsed to coordinates.
- **Choisir sur la carte**: deferred until the maps branch (`dev/mobile_map`)
  is merged; the writer's source list is ready for it.
Optional label. Record: NDEF URI record
`geo:<lat>,<lon>?q=<lat>,<lon>(<label>)`, 6 decimals, label percent-encoded,
latitude in [-90, 90], longitude in [-180, 180]. Android dispatches a `geo:`
URI to the default map app (Google Maps, OsmAnd, Organic Maps…) when a phone
touches the card outside ERPLibre; an iPhone does not open `geo:`.

### Lien web

An `https://` (or `http://`, with a warning) URL as a URI record; opens the
browser on touch.

## Reading a card with a point

The read view recognises a `geo:` URI record and shows the point (latitude,
longitude, label). NFC setting **"Ouvrir les points dans l'app de carte"**:
`button` (default) shows "Ouvrir dans l'app de carte"; `auto` opens it as
soon as the card is read in the tool. Opening uses an Android `ACTION_VIEW`
intent on the `geo:` URI (native, not WebView navigation); no map app →
message. ERPLibre never registers for `geo:` itself.

## Constraints

- Same rules as the NFC design: no secrets on cards (secret-key warning
  applies to every writer, serial copy included), i18n fr/en, feature
  catalogue nodes per writer, touch targets ≥ 44 px, real buttons/labels.
- Visual language of the mockup: Inter / Space Grotesk headings, ground
  #f4f6f9, ink #141a23, accent #1d4fc4, white cards radius 16, success
  #1f6b47 on #e6f4ee; the approach screen dark #10213f.
- Branch `dev/mobile_nfc` of the mobile repo, after the contact fixes land.

## Left to the builder

- Component split and file names, the registry's exact type, how the note
  picker searches, the illustration's SVG, animation details.
- Whether the Odoo note link uses `/odoo/action-…` or `/web#id=…&model=…`
  (whichever the target Odoo 18 serves for `project.task`).
