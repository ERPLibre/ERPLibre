# ERPLibre mobile: maps and GPS tracks in notes (project 3a)

**Status:** design, awaiting approval.
**Part of:** project 3 — 3a tracks (this document), 3b destinations and
turn-by-turn guidance through the user's OSRM server, 3c sending tracks to
Odoo and sharing them with other phones when sync is on. 3b and 3c get
their own designs; 3a lays the ground they build on.
**Builds on:** `erplibre_home_mobile` (Owl + Capacitor 8, Android, minSdk
24), its notes and note entries (`src/models/note.ts`), the existing
`@capacitor/geolocation` and location permissions, the SMS gateway's
foreground service (pattern for a service that outlives the screen), the
SQLite migrations, and ERPLibre's `todo.py` installers
(`script/install/install_ntfy.sh` pattern).

## Intent

A note can record a journey. Someone going for a walk or a run starts
recording; the phone follows where they go, and they watch the track draw
itself on a map, live, inside the app. Afterwards the note keeps the track
and shows it on the map with its distance and duration. The app gains a
Maps screen of its own, whose map source is the user's choice: public to
begin with, the user's own server later, and zones downloadable ahead of
time for places without network.

Today the app has no map: a "Geolocation" note entry stores one position
and opens Google Maps outside the app.

## Success

- A 30-minute walk recorded with the screen off and the phone in a pocket
  comes back as one continuous track, drawn on the map, with a plausible
  distance.
- The track draws itself live while the app is open.
- With a downloaded zone and no network, the map of that zone still shows
  and the track keeps drawing.
- Switching the map source to the user's server is a setting, not a code
  change.

## Goals

- **Maps screen** (`/map`, entry in the app's main menu next to Notes): the
  map, the current position, the list of recorded tracks, a Record button,
  offline zones, map sources.
- **Track note entry** (new entry type `track`): added to a note like the
  other entry types; recording from the Maps screen creates a new note
  holding one track entry.
- **Recording**: start, pause, resume, stop; continues with the screen off
  and the app in background, with a permanent notification showing
  distance and duration and a Stop action.
- **Live drawing**: the line grows with each point; the map follows the
  position unless the user pans away (a button re-centres).
- **Statistics** per track: distance, elapsed duration (user pauses
  excluded), moving duration (also excluding stops: a gap of more than
  30 s between two kept points counts as stopped), average speed and pace
  (min/km) computed on moving duration, start and end time. Both durations
  are kept for 3c (designer's call).
- **Map sources**, configurable, two kinds (the user asked for both):
  - vector: a MapLibre style URL;
  - raster: a tile URL template `{z}/{x}/{y}`, with attribution and max
    zoom.
  Presets: OpenFreeMap vector (default) and OpenStreetMap raster; the user
  adds their own server.
- **Offline zones**: the user frames an area, picks a zoom range, sees the
  estimated tile count and size, downloads; the map uses stored tiles first
  and the network second. Zones are listed with their size and can be
  deleted.
- **Server installer** in ERPLibre's `todo.py`: "Deploy - Install map
  server": a tile server for a chosen region, with OSRM as an option.

## Non-goals (this project)

- Destinations, routes and turn-by-turn guidance: 3b.
- Sending tracks to Odoo, seeing other people's tracks: 3c.
- Snapping a track to roads (OSRM `match`): later, optional.
- GPX import/export.
- iOS.

## Anti-goals

- **Positions leaving the phone without the user's say.** In 3a nothing is
  sent anywhere: tile requests reveal the area viewed to the map source,
  nothing else. Sending tracks is 3c, behind the existing sync switch.
- **Recording that the user cannot see.** Recording always shows its
  notification; it never starts by itself.
- **A track lost because the app was killed.** Points are kept natively as
  they arrive; a recording interrupted by the system is resumed or closed
  cleanly, never silently emptied.
- **Bulk downloading from a source that forbids it.** OpenStreetMap's public
  tile servers forbid it, so download is disabled there; OpenFreeMap
  allows it within its limits, which the app enforces (see Constraints).

## Constraints

- **Recording outlives the WebView.** A native Android foreground service
  of type `location` records; `@capacitor/geolocation` alone stops when the
  screen locks. Points come from `LocationManager` (GPS provider), no
  Google Play services dependency. Permissions: `ACCESS_FINE_LOCATION`
  (present), `FOREGROUND_SERVICE_LOCATION` (Android 14+), notifications
  (present). The service starts while the app is visible, so no
  `ACCESS_BACKGROUND_LOCATION` is needed.
- **Point filtering**: a fix less precise than 30 m is dropped; a fix
  closer than 5 m to the last kept one is dropped (no zigzag while
  standing still). Request interval 1 s.
- **Map library**: MapLibre GL JS, which renders vector and raster sources
  alike, rotates and tilts (needed by 3b). WebGL is required; the Maps
  screen says so on a device without it.
- **Content Security Policy** (`src/index.html`): MapLibre runs its workers
  from `blob:` URLs: the policy needs `worker-src blob:` (and `child-src
  blob:` for older WebViews). Tile and style requests already pass
  `connect-src https:`.
- **Default source**: OpenFreeMap vector style
  `https://tiles.openfreemap.org/styles/liberty` (free, no key, based on
  OSM data). Attribution always shown as the source requires.
- **Download terms per source.** OpenFreeMap allows offline downloads of
  at most 3,000 tiles and 50 MB per download, at most 4 parallel requests,
  with a User-Agent identifying the app, a larger area being split into
  separate downloads each started by the user. OpenStreetMap's public
  servers allow none. A source therefore carries its own limits; the
  user's own server defaults to 20,000 tiles and 8 parallel requests
  (designer's call).
- **Storage of points**: a track can hold tens of thousands of points;
  they go in their own table, not in the note's JSON entries.
- **Feature catalogue** node and bilingual strings, as for every feature.

## Approaches

**Map rendering.** Two were weighed:

- **A. Leaflet + raster PNG tiles.** Starts on OSM public tiles, light;
  heavy offline zones, poor map rotation for 3b, a rendering server on the
  server side.
- **B. MapLibre + vector tiles.** Starts on OpenFreeMap, zones 5–10× lighter
  and downloadable, rotation and tilt for 3b, a single PMTiles file served
  by nginx on the server side; ~800 KB of library, WebGL needed.

The user asked to support both and to start with B. MapLibre displays
raster sources too, so one library covers both: B is built first, the
raster kind is a source setting.

**Recording**: native foreground service (chosen, see Constraints) versus
the JavaScript geolocation watch (stops with the screen) versus a
third-party background-geolocation plugin (dependency, often paid).

## Design

### Data

- Note entry `track`: params `{ name: string; state: "recording" |
  "paused" | "done"; startedAt: number; endedAt: number | null;
  distanceM: number; movingS: number; pointCount: number; bbox: [w, s, e,
  n] | null }` — a summary, kept up to date while recording.
- Table `track_points (entry_id TEXT, seq INTEGER, t INTEGER, lat REAL,
  lon REAL, alt REAL NULL, acc REAL, speed REAL NULL, segment INTEGER,
  PRIMARY KEY (entry_id, seq))`. `segment` increases at each resume, so a
  pause is not drawn as a straight jump.
- Map sources: `{ id, name, kind: "vector" | "raster", url, attribution,
  maxZoom, download: null | { maxTiles, maxBytes, maxParallel } }`
  (`null`: no download allowed), presets plus user entries; the active
  source
  persisted like other tool settings.
- Offline zones: `{ id, sourceId, name, bbox, minZoom, maxZoom, tileCount,
  bytes, createdAt }` and the stored tiles (plus, for a vector source, its
  style, glyphs and sprites).

### Native recorder (Java)

`TrackRecorderService` (foreground, type `location`) with a small plugin
`TrackRecorderPlugin`: `start({ entryId })`, `pause()`, `resume()`,
`stop()`, `status()`, event `point`. The service filters fixes, appends
kept points to a native journal per entry (survives the WebView),
encrypted at rest with an AES-GCM key held in the Android Keystore, since
the app's own database is encrypted and a location history is as
sensitive (designer's call); the journal is deleted once drained. It updates
its notification each 10 s, and emits `point` while the app listens. On
return to the foreground, the app drains the journal into `track_points`.
A recording found active after the process restarted is resumed (service
still running) or marked `done` at its last point.

### Maps screen and entry view

- Maps screen: MapLibre map, position dot with accuracy circle, follow
  toggle, Record button (→ new note "Trajet <date>" with one track entry),
  tracks list (from all notes, newest first) that draws the chosen one,
  Zones and Sources sub-screens.
- Track entry inside a note: a small map preview of the track plus the
  statistics; tapping opens the Maps screen on that track; while recording,
  Pause / Resume / Stop.

### Offline zones

Download enumerates the tiles of the bbox for each zoom of the range,
fetches them with the source's concurrency limit, stores them, and resumes
after an interruption. The estimate is shown before download. An area over
the source's per-download limit is split into parts (by zoom, then by
area), listed with their size; the user starts each part (designer's call,
respecting OpenFreeMap's terms). Downloads go through the native HTTP
plugin (`RawHttpPlugin`) so they carry the app's own User-Agent
(`ERPLibre-mobile/<version>`) without changing the WebView's, which also
talks to Odoo. MapLibre reads stored tiles through a custom protocol that
serves them first and the network second.

### Server installer (ERPLibre repo)

`todo.py` menu "Deploy - Install map server" (bilingual, next to the NTFY
installer), script `script/install/install_map_server.sh`: asks for a
region (bbox or a named extract), produces one PMTiles file for it,
serves it through nginx with CORS and HTTP range requests, publishes a
MapLibre style pointing at it, and prints the URL to paste into the app.
OSRM is an option of the same menu (the user already runs one): region
extract, foot and car profiles, served behind the same nginx. The
installer is a separate subsystem from the app and gets its own plan.

## Tests

- Vitest: track statistics (haversine distance, moving time with pauses,
  pace), segmenting at resume, point filtering rules, bbox, tile
  enumeration and size estimate for a bbox and zoom range, source
  validation (URL template, kind), splitting an area by a source's limits
  (3,000 tiles / 50 MB for OpenFreeMap), refusal for a source with no
  download allowed, elapsed versus moving duration around a 30 s stop.
- JUnit: the native filter (accuracy and distance thresholds), journal
  append, encryption round trip and drain.
- Device: a walk with the screen off; app killed during a recording; a
  downloaded zone in airplane mode; switching source to a raster preset.

## Left to the builder

- Where stored tiles live (SQLite blobs or files through
  `@capacitor/filesystem`), provided the map reads them through one
  protocol handler.
- The native journal format.
- Map styling of the track line and position dot.
- Exact layout, following the existing screens.
