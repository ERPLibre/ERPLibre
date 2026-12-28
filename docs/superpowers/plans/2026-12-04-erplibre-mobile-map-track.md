# ERPLibre mobile maps and GPS tracks (3a) — App Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Maps screen and a `track` note entry: record a journey with the screen off through a native location service, draw it live on a MapLibre map, keep its statistics, choose vector or raster map sources, and download offline zones within each source's terms.

**Architecture:** Pure TypeScript modules under `src/services/map/` hold all math and rules (statistics, tiles, sources, styles, zone splitting) and are unit-tested. Two native plugins do what the WebView cannot: `TrackRecorder` (foreground location service + encrypted journal) and `MapTiles` (binary tile downloads to app files with the app's User-Agent). Owl components assemble them around one `MapViewComponent` wrapping MapLibre GL JS, which reads stored tiles through a custom protocol before the network.

**Tech Stack:** Owl 2 (inline `xml`, `EnhancedComponent`, AOT templates), Capacitor 8, MapLibre GL JS 5, Android `LocationManager` + foreground service, Android Keystore AES-GCM, `@capacitor-community/sqlite`, vitest (environment `node`, components instantiated without mounting), JUnit 4.

**Spec:** `docs/superpowers/specs/2026-12-04-erplibre-mobile-map-track-design.md` (ERPLibre repo, branch `dev/mobile_map`). Read it first. The server installer has its own plan: `docs/superpowers/plans/2026-12-04-erplibre-map-server-installer.md`.

**Repository:** code paths are relative to the mobile app repo `mobile/erplibre_home_mobile/` (its own git repo, remote `TechnoLibre`, upstream `main`). Work on branch `dev/mobile_map` created from `TechnoLibre/main`, in a separate worktree if `dev/mobile_nfc` is still checked out.

**Device checks:** deferred like the NFC plan: implementers skip "Device check" steps; Task 11 gathers them into one checklist.

## Global Constraints

- Android only, minSdk 24, compile/target 36. No Google Play services.
- Only new dependency: `maplibre-gl` (major 5), loaded lazily (dynamic `import()`), kept out of the `vendor` chunk in `vite.config.ts` `manualChunks` like `isomorphic-git`.
- CSP in `src/index.html`: add `worker-src blob:; child-src blob:`; nothing else is loosened (no `unsafe-eval`).
- Map sources are `https://` only (CSP `connect-src https:`, Android cleartext off).
- Default source: OpenFreeMap vector style `https://tiles.openfreemap.org/styles/liberty`. Preset raster: OpenStreetMap `https://tile.openstreetmap.org/{z}/{x}/{y}.png`, attribution `© OpenStreetMap contributors`, download not allowed.
- Download limits: OpenFreeMap `{ maxTiles: 3000, maxBytes: 50_000_000, maxParallel: 4 }`; a user-added source defaults to `{ maxTiles: 20000, maxBytes: 500_000_000, maxParallel: 8 }`; OSM `null`. An area over the limit is split into parts, each started by the user.
- Download User-Agent: `ERPLibre-mobile/<app version>`; the WebView's User-Agent is not changed.
- Point filtering: drop a fix with accuracy > 30 m; drop a fix < 5 m from the last kept point; GPS request interval 1 s.
- Stops: a gap > 30 s between two consecutive kept points of a segment is not moving time. Elapsed time excludes user pauses only. Speed and pace use moving time.
- Recording: foreground service type `location`, notification channel `erplibre_track`, notification id `9201`, ongoing, Stop action, text refreshed every 10 s. Permissions `FOREGROUND_SERVICE_LOCATION` added; no `ACCESS_BACKGROUND_LOCATION`.
- Native journal encrypted with AES-GCM (key alias `erplibre_track_journal` in the Android Keystore), deleted once the app acknowledges the points.
- Nothing leaves the phone except tile/style requests to the active source.
- Migration version `2026120402` (after NFC's `2026120401`, so both branches merge in order).
- i18n: every string in `src/i18n/fr.ts` and `en.ts` (keys `map.*`, `track.*`); catalogue `src/data/featureCatalog.ts` updated in the same commit as each feature (root node `map`).
- Commits: ERPLibre convention (bilingual, ≤8 lines per language, `Assisted-by:` only, no AI co-author, no `Claude-Session:`), files staged by name. Comments: how the code works, present tense, nothing identifying; invented test values.

## Review Focus

1. **App killed by the system mid-recording** → on next launch the points recorded meanwhile are in the track and the entry is either still recording (service alive) or `done` at its last point; never empty. Test in Task 9 (pure reconciliation).
2. **A track crossing a pause** → the line is drawn as separate pieces, no straight jump between the pause and resume points; distance ignores that gap. Test in Task 1.
3. **A zone crossing the antimeridian or a pole-ward bbox** → tile enumeration stays finite and correct (west > east handled, latitude clamped to ±85.0511). Test in Task 2.
4. **Live points arriving twice** (event while visible, then the journal drained on resume) → each point stored once (by `seq`). Test in Task 8.
5. **Deleting a zone that overlaps another zone of the same source** → tiles still used by the other zone stay on disk. Test in Task 10.

---

### Task 1: Track statistics (pure)

**Files:** Create `src/services/map/trackStats.ts`; Test `src/__tests__/mapTrackStats.test.ts`

**Interfaces — Produces:**
- `interface TrackPoint { seq: number; t: number /* epoch ms */; lat: number; lon: number; alt: number | null; acc: number; speed: number | null; segment: number }`
- `const STOP_GAP_MS = 30_000`; `const EARTH_RADIUS_M = 6_371_008.8`
- `haversineM(a: { lat: number; lon: number }, b: { lat: number; lon: number }): number`
- `type Bbox = [w: number, s: number, e: number, n: number]`
- `interface TrackStats { distanceM: number; elapsedS: number; movingS: number; avgSpeedMps: number | null; paceSPerKm: number | null; bbox: Bbox | null; startedAt: number | null; endedAt: number | null }`
- `computeStats(points: TrackPoint[]): TrackStats` — points sorted by `seq`; distance and times summed within a segment only; `avgSpeedMps` and `paceSPerKm` `null` when `movingS === 0` or distance 0
- `toMultiLineString(points: TrackPoint[]): { type: "MultiLineString"; coordinates: [number, number][][] }` — one line per segment, `[lon, lat]`, segments with one point dropped

- [ ] **Step 0: Branch** — in `mobile/erplibre_home_mobile`: `git worktree add ../erplibre_home_mobile_map -b dev/mobile_map TechnoLibre/main` when `dev/mobile_nfc` is checked out, else `git switch -c dev/mobile_map TechnoLibre/main`; all later tasks work there.
- [ ] **Step 1: Failing tests**
  - `haversineM({lat:0,lon:0},{lat:0.001,lon:0})` ≈ `111.19` (±0.01).
  - three points of segment 0 at t = 0, 10 s, 20 s, each 0.001° lat apart → `distanceM` ≈ 222.39, `elapsedS 20`, `movingS 20`, `paceSPerKm` ≈ 89.93.
  - same but third point at t = 60 s → `elapsedS 60`, `movingS 10` (the 50 s gap is a stop and its distance still counts), `distanceM` ≈ 222.39, `avgSpeedMps` ≈ 22.239.
  - pause: points seg 0 (t 0, 10 s) then seg 1 (t 100 s, 110 s), 1 km away from seg 0 → distance counts only the two in-segment steps, `elapsedS 20`, `toMultiLineString` has 2 lines.
  - empty input → all zeros/nulls; one point → `distanceM 0`, `bbox` = that point.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/mapTrackStats.test.ts` — FAIL.
- [ ] **Step 3: Implement** per Interfaces.
- [ ] **Step 4: Run** — PASS.
- [ ] **Step 5: Commit** — `[ADD] map: track statistics, moving time, segments`. Create the catalogue root `map` (`label { en: "Maps", fr: "Cartes" }`, `status: "experimental"`, demo `{ kind: "none", reason }` until Task 8) with this file, as `featureCatalog.test.ts` flags orphan files.

### Task 2: Tile math and zone splitting (pure)

**Files:** Create `src/services/map/tiles.ts`; Test `src/__tests__/mapTiles.test.ts`

**Interfaces — Consumes:** `Bbox` (Task 1). **Produces:**
- `interface TileId { z: number; x: number; y: number }`
- `const MAX_LAT = 85.0511287798`
- `lonLatToTile(lon: number, lat: number, z: number): { x: number; y: number }` (lat clamped, x wrapped)
- `tileRange(bbox: Bbox, z: number): Array<{ xMin: number; xMax: number; yMin: number; yMax: number }>` — two ranges when `w > e` (antimeridian)
- `countTiles(bbox: Bbox, minZ: number, maxZ: number): number`; `enumerateTiles(bbox: Bbox, minZ: number, maxZ: number): TileId[]`
- `const AVG_TILE_BYTES = { vector: 30_000, raster: 20_000 }`
- `interface ZonePart { bbox: Bbox; minZ: number; maxZ: number; tiles: number; bytes: number }`
- `splitZone(bbox: Bbox, minZ: number, maxZ: number, limits: { maxTiles: number; maxBytes: number }, avgBytes: number): ZonePart[]` — groups consecutive zooms while within limits; a single zoom over the limit is split into tile-aligned quadrants recursively; parts never overlap and together cover every tile once
- `tileKey(t: TileId): string` (`"z/x/y"`)

- [ ] **Step 1: Failing tests** — `lonLatToTile(0, 0, 1)` → `{x:1,y:1}`; `lonLatToTile(-180, 85.0511, 0)` → `{x:0,y:0}`; lat 89 clamps to y 0; `countTiles([-1,-1,1,1], 0, 2)` equals `enumerateTiles(...).length`; antimeridian bbox `[179,-1,-179,1]` at z 4 counts the same as `[179,-1,180,1]` + `[-180,-1,-179,1]`; `splitZone` of a bbox giving ~10,000 tiles at z 14 with `{maxTiles:3000,maxBytes:50_000_000}` → every part ≤ 3000 tiles and ≤ 50 MB, the union of `enumerateTiles` of the parts equals the zone's set with no duplicate key; a zone within limits → one part.
- [ ] **Step 2: Run** `npx vitest run src/__tests__/mapTiles.test.ts` — FAIL.
- [ ] **Step 3: Implement**; Step 4: PASS; **Step 5: Commit** (add the file to the `map` catalogue node) — `[ADD] map: tile math and zone splitting by source limits`.

### Task 3: Map sources and styles (pure)

**Files:** Create `src/services/map/mapSources.ts`, `src/services/map/mapStyle.ts`; Test `src/__tests__/mapSources.test.ts`

**Interfaces — Produces:**
- `interface DownloadLimits { maxTiles: number; maxBytes: number; maxParallel: number }`
- `interface MapSource { id: string; name: string; kind: "vector" | "raster"; url: string; attribution: string; maxZoom: number; download: DownloadLimits | null; preset: boolean }`
- `const PRESET_SOURCES: MapSource[]` — `openfreemap` (vector, Global-Constraints URL and limits, `maxZoom 14`, attribution `© OpenFreeMap © OpenMapTiles © OpenStreetMap contributors`) and `osm` (raster, `maxZoom 19`, `download: null`); `DEFAULT_SOURCE_ID = "openfreemap"`; `DEFAULT_CUSTOM_LIMITS`
- `validateSource(s: MapSource): { ok: true } | { ok: false; error: "name" | "url_https" | "url_template" | "max_zoom" | "limits" }` — raster needs `{z}`,`{x}`,`{y}`; `maxZoom` 0..22; limits positive integers
- `const OFFLINE_SCHEME = "erplibre-tiles"`
- `rasterStyle(s: MapSource): object` — MapLibre style v8 with one raster source (`tiles: [url]`, `tileSize 256`, `maxzoom`, `attribution`) and one raster layer
- `resolveVectorStyle(styleUrl: string, fetchJson: (url: string) => Promise<any>): Promise<object>` — fetches the style, replaces each vector source `url` (TileJSON) by its `tiles`, `minzoom`, `maxzoom`, `attribution`
- `offlineStyle(style: object, sourceId: string): { style: object; templates: Record<string, string> }` — rewrites tile, glyph and sprite URLs to `erplibre-tiles://<sourceId>/<kind>/...` and returns the originals keyed by rewritten prefix, so the protocol can fall back to the network

- [ ] **Step 1: Failing tests** — presets validate; `http://` → `url_https`; raster without `{y}` → `url_template`; `rasterStyle(osm)` has `sources.*.tiles[0]` = the OSM template; `resolveVectorStyle` with a fake `fetchJson` (style with `sources.openmaptiles.url = "https://example.org/planet"`, TileJSON with `tiles: ["https://example.org/t/{z}/{x}/{y}.pbf"]`, `maxzoom 14`) inlines `tiles` and drops `url`; `offlineStyle` rewrites tiles, `glyphs` (`.../{fontstack}/{range}.pbf`) and `sprite`, and `templates` maps back to the originals.
- [ ] **Step 2–4:** `npx vitest run src/__tests__/mapSources.test.ts` FAIL → implement → PASS.
- [ ] **Step 5: Commit** — `[ADD] map: map sources, presets, raster and offline styles`.

### Task 4: Storage and the `track` entry type

**Files:**
- Modify: `src/models/note.ts` (`NoteEntryTrackParams`, `"track"` in `NoteEntryType` and `NoteEntryParams`)
- Modify: `src/services/note/noteEntrySubservice.ts` (`getNewTrackEntry`)
- Modify: `src/services/databaseService.ts` (`createMapTables()`)
- Create: `src/services/migrations/addMapTables.ts`; Modify `src/js/app.ts` (migration entry `{ version: 2026120402, description: "Tables track_points, map_sources, map_zones des cartes", run: addMapTables }`; env `trackStore`, `mapStore`), `src/js/enhancedComponent.ts` (getters)
- Create: `src/services/map/trackStore.ts`, `src/services/map/mapStore.ts`
- Modify: `src/services/syncService.ts` `buildHtml` (case `"track"`)
- Test: `src/__tests__/mapStores.test.ts`, `src/__tests__/migrations.test.ts`, `src/__tests__/syncService.test.ts`

**Interfaces — Consumes:** `TrackPoint`, `TrackStats`, `computeStats`, `Bbox` (T1); `ZonePart` (T2); `MapSource`, `PRESET_SOURCES`, `DEFAULT_SOURCE_ID` (T3). **Produces:**
- `interface NoteEntryTrackParams { name: string; state: "recording" | "paused" | "done"; startedAt: number; endedAt: number | null; distanceM: number; elapsedS: number; movingS: number; pointCount: number; bbox: Bbox | null }`
- `noteService.entry.getNewTrackEntry(name: string): NoteEntry` (state `recording`, `startedAt = Date.now()`, zeros)
- tables: `track_points (entry_id TEXT NOT NULL, seq INTEGER NOT NULL, t INTEGER NOT NULL, lat REAL NOT NULL, lon REAL NOT NULL, alt REAL, acc REAL NOT NULL, speed REAL, segment INTEGER NOT NULL, PRIMARY KEY (entry_id, seq))`; `map_sources (id TEXT PRIMARY KEY, json TEXT NOT NULL)`; `map_zones (id TEXT PRIMARY KEY, source_id TEXT NOT NULL, json TEXT NOT NULL, created_at TEXT NOT NULL)`
- `class TrackStore { appendPoints(entryId: string, points: TrackPoint[]): Promise<number /* inserted */>; listPoints(entryId: string): Promise<TrackPoint[]>; lastSeq(entryId: string): Promise<number /* -1 if none */>; deletePoints(entryId: string): Promise<void>; deletePointsNotIn(entryIds: string[]): Promise<number> }` — `INSERT OR IGNORE`
- `summarize(params: NoteEntryTrackParams, stats: TrackStats, pointCount: number): NoteEntryTrackParams` (pure, in `trackStore.ts`)
- `interface MapZone { id: string; sourceId: string; name: string; bbox: Bbox; minZ: number; maxZ: number; parts: Array<ZonePart & { state: "pending" | "done" | "partial"; done: number; failed: number }>; createdAt: string }`
- `class MapStore { listSources(): Promise<MapSource[]> /* presets first, then custom */; saveSource(s: MapSource): Promise<void> /* custom only */; deleteSource(id: string): Promise<void>; getActiveSourceId(): Promise<string> /* pref "map.active_source", default DEFAULT_SOURCE_ID */; setActiveSourceId(id: string): Promise<void>; listZones(sourceId?: string): Promise<MapZone[]>; saveZone(z: MapZone): Promise<void>; deleteZone(id: string): Promise<void> }` — prefs via `db.get/setUserGraphicPref`

- [ ] **Step 1: Failing tests** — `appendPoints` twice with overlapping seqs inserts each seq once and returns the new count; `listPoints` sorted by seq; `deletePointsNotIn(["a"])` removes points of `"b"` only; `summarize` copies stats and count; `MapStore` lists presets plus a saved custom source, refuses to save a preset id, persists the active id; migration creates the three tables; `buildHtml` renders a track entry as one `<p>` with its name, distance in km (2 decimals) and elapsed `h:mm:ss`.
- [ ] **Step 2–4:** `npx vitest run src/__tests__/mapStores.test.ts src/__tests__/migrations.test.ts src/__tests__/syncService.test.ts` FAIL → implement → PASS; full `npx vitest run` PASS.
- [ ] **Step 5: Commit** — `[ADD] map: track entry type, track points, sources and zones storage`.

### Task 5: Native track recorder

**Files:** Create in `android/app/src/main/java/ca/erplibre/home/track/`: `TrackFilter.java`, `JournalCipher.java`, `KeystoreJournalCipher.java`, `TrackJournal.java`, `TrackRecorderService.java`, `TrackRecorderPlugin.java`; tests `android/app/src/test/java/ca/erplibre/home/track/TrackFilterTest.java`, `TrackJournalTest.java`; Modify `MainActivity.java` (register), `AndroidManifest.xml` (`FOREGROUND_SERVICE_LOCATION`, `<service android:name=".track.TrackRecorderService" android:foregroundServiceType="location" android:exported="false" />`); Create `src/plugins/trackRecorderPlugin.ts`.

**Interfaces — Produces:**
- Java: `TrackFilter(float maxAccuracyM, float minDistanceM)`, `boolean accept(double lat, double lon, float accuracyM)`, `void reset()` — keeps the last accepted fix; `JournalCipher { byte[] encrypt(byte[] plain); byte[] decrypt(byte[] sealed); }` (12-byte IV prefix + GCM tag); `TrackJournal(File dir, JournalCipher cipher)` with `append(String entryId, JSONObject point)`, `List<JSONObject> read(String entryId)`, `void ackUpTo(String entryId, long seq)` (rewrites keeping `seq > ack`, deletes the file when empty), `void delete(String entryId)` — one base64 sealed line per point in `filesDir/tracks/<entryId>.journal`.
- Service: actions `START` (extra `entryId`), `PAUSE`, `RESUME`, `STOP`; state in SharedPreferences `erplibre_track` (`entryId`, `state`, `seq`, `segment`, `distanceM`, `startedAt`); `START_STICKY`, a null-intent restart resumes from prefs; `RESUME` increments `segment` and calls `filter.reset()`; points: `{ seq, t, lat, lon, alt|null, acc, speed|null, segment }`.
- TS `TrackRecorder` (`registerPlugin<TrackRecorderApi>("TrackRecorder")`): `start({ entryId }): Promise<void>` (rejects `no_location_permission`, `already_recording`), `pause()`, `resume()`, `stop()`, `status(): Promise<{ state: "idle" | "recording" | "paused"; entryId: string | null; seq: number; distanceM: number }>`, `readJournal({ entryId }): Promise<{ points: TrackPoint[] }>`, `ackJournal({ entryId, upToSeq }): Promise<void>`, event `point` (`TrackPoint & { entryId: string }`), event `stateChanged` (`{ state, entryId }`).

- [ ] **Step 1: Failing JUnit** — `TrackFilterTest`: accuracy 31 rejected, 30 accepted; second fix 4 m away rejected, 6 m accepted; after `reset()` the next fix is accepted. `TrackJournalTest` with a software AES-GCM `JournalCipher` (`KeyGenerator.getInstance("AES")`): append 3 → read 3 equal; file content contains no plain `"lat"`; `ackUpTo(seq 2)` leaves 1; ack all deletes the file; decrypt of a tampered line throws and `read` skips it (logged).
- [ ] **Step 2:** `cd android && ./gradlew testDebugUnitTest --tests 'ca.erplibre.home.track.*'` — FAIL.
- [ ] **Step 3: Implement.** `LocationManager.requestLocationUpdates(GPS_PROVIDER, 1000, 0f, listener, Looper.getMainLooper())`; notification per Global Constraints (`startForeground(9201, n, FOREGROUND_SERVICE_TYPE_LOCATION)` on API 29+), text `"<km, 2 decimals> km · <h:mm:ss>"`; Stop action → `STOP`; points appended to the journal before `notifyListeners("point", …)`. Pattern: `SmsGatewayService.java` (start helpers l.133-152, channel l.292-305, notification l.317-344). Permission check in `start` via `ContextCompat.checkSelfPermission(ACCESS_FINE_LOCATION)`.
- [ ] **Step 4:** JUnit PASS; `npm run build && npx cap sync android && (cd android && ./gradlew assembleDebug)` — `BUILD SUCCESSFUL`.
- [ ] **Step 5: Commit** (catalogue: `map.recorder` with the Java and TS files) — `[ADD] map: native track recorder, encrypted point journal`.

### Task 6: Native tile downloader

**Files:** Create `android/app/src/main/java/ca/erplibre/home/map/MapTilesPlugin.java`, `TileUrl.java`; test `android/app/src/test/java/ca/erplibre/home/map/TileUrlTest.java`; Modify `MainActivity.java`; Create `src/plugins/mapTilesPlugin.ts`.

**Interfaces — Produces:** TS `MapTiles` (`registerPlugin("MapTiles")`):
- `getRoot(): Promise<{ path: string }>` — absolute `filesDir/map_tiles` (for `Capacitor.convertFileSrc`)
- `download({ downloadId: string; dir: string; urlTemplate: string; tiles: TileId[]; userAgent: string; maxParallel: number }): Promise<void>` — returns at once; writes `<root>/<dir>/<z>/<x>/<y>`; a tile already on disk is skipped (resume); HTTP 204/404 writes an empty file (no tile there); other errors count as failed
- `downloadFile({ url: string; path: string; userAgent: string }): Promise<{ status: number }>` — one asset (style, TileJSON, glyph range, sprite) to `<root>/<path>`
- `cancel({ downloadId })`, `deleteTiles({ dir: string; tiles: TileId[] })`, `deleteDir({ dir: string })`
- events `progress` and `finished`: `{ downloadId: string; done: number; failed: number; bytes: number }`
- Java `TileUrl.fill(String template, int z, int x, int y)` and `TileUrl.isSafeRelative(String path)` (refuses `..`, absolute paths)

- [ ] **Step 1: Failing JUnit** `TileUrlTest`: fill replaces `{z}{x}{y}`; `isSafeRelative("openfreemap/14/1/2")` true, `"../x"` and `"/etc"` false.
- [ ] **Step 2–4:** gradle test FAIL → implement (fixed thread pool of `maxParallel`, `HttpURLConnection` GET with `User-Agent`, 30 s timeouts, every `dir`/`path` checked by `isSafeRelative`) → PASS; `assembleDebug` SUCCESS.
- [ ] **Step 5: Commit** (catalogue `map.zones` gets the plugin files) — `[ADD] map: native tile downloader with the app's User-Agent`.

### Task 7: Map view component

**Files:** `package.json` (`maplibre-gl` ^5), `vite.config.ts` (`manualChunks`: `maplibre-gl` → `undefined`), `src/index.html` (CSP), Create `src/components/map/map_view/map_view_component.ts` + `.scss` (registered in `src/css/components.scss`), `src/services/map/offlineProtocol.ts`; Test `src/__tests__/mapOfflineProtocol.test.ts`

**Interfaces — Consumes:** T3 styles, T6 `MapTiles.getRoot`. **Produces:**
- `createOfflineHandler(deps: { root: string; toUrl: (path: string) => string; fetchFn: typeof fetch; templates: Record<string, string> }): (req: { url: string }) => Promise<{ data: ArrayBuffer | null }>` — maps `erplibre-tiles://<sourceId>/<kind>/<rest>` to `<root>/<sourceId>/<kind>/<rest>` through `toUrl` (`Capacitor.convertFileSrc`); a stored empty file → `{ data: null }`; missing → network fetch of the original URL rebuilt from `templates`
- `MapViewComponent` props `{ source: MapSource; style: object; lines: Array<{ id: string; geojson: object; live?: boolean }>; position: { lat: number; lon: number; acc: number } | null; follow: boolean; onUserPan?: () => void; interactive?: boolean }`; registers the protocol once; shows `map.no_webgl` when WebGL is unavailable; renders the attribution control always

- [ ] **Step 1: Failing tests** — stored tile → data from local URL; stored empty → `null`; missing local (404) → fetch of the original template URL with `{z}/{x}/{y}` filled; glyph and sprite kinds map likewise.
- [ ] **Step 2–4:** `npx vitest run src/__tests__/mapOfflineProtocol.test.ts` FAIL → implement → PASS; `npm run build` succeeds and `maplibre-gl` lands in its own lazy chunk (check `dist/assets`).
- [ ] **Step 5: Commit** — `[ADD] map: MapLibre view with offline-first tile protocol`.

### Task 8: Maps screen, home card, live recording

**Files:** Create `src/components/map/map_component.ts` + `.scss` (route `/map`, `/map/track/:entryId`), `src/services/map/trackSession.ts`; Modify `src/js/routes.ts`, `src/components/home/home_component.ts` (card 🗺️ `map.title`, handler like `onPhoneClick`), i18n, catalogue (`demo: { kind: "route", url: "/map" }`); Test `src/__tests__/mapTrackSession.test.ts`

**Interfaces — Consumes:** T1, T4 stores, T5 `TrackRecorder`, T7 view. **Produces:**
- `class TrackSession { constructor(entryId: string, initial: TrackPoint[]); ingest(points: TrackPoint[]): TrackPoint[] /* only seqs not seen */; get points(): TrackPoint[]; get stats(): TrackStats }`
- `startRecording(deps): Promise<string /* entryId */>` in `map_component.ts` flow: request `Geolocation.requestPermissions()` and notification permission (`LocalNotifications.requestPermissions()`); on refusal show `map.permission_denied`; create a note titled `t("track.default_title", { date })` with one `getNewTrackEntry`, then `TrackRecorder.start({ entryId })`

- [ ] **Step 1: Failing tests** — `TrackSession.ingest` of `[0,1,2]` then `[1,2,3]` returns `[3]` the second time, `points` has 4, `stats.distanceM` updates.
- [ ] **Step 2–4:** FAIL → implement. Screen: active source from `mapStore`, style (`rasterStyle`, or `resolveVectorStyle` then `offlineStyle`, kept in memory for the session), position via `Geolocation.watchPosition` while visible, follow toggle and re-centre button, Record / Pause / Resume / Stop bar bound to `TrackRecorder.status()`, live line from `point` events through `TrackSession` + `trackStore.appendPoints` + `ackJournal`, entry summary saved every 10 points and on stop; tracks list (notes with `track` entries, newest first) draws the selected one; links to Zones and Sources (Task 10). → PASS; full vitest PASS; `npm run build` OK.
- [ ] **Step 5: Commit** — `[ADD] map: Maps screen, live track recording and drawing`.

### Task 9: Track entry in notes, journal reconciliation

**Files:** Create `src/components/note_entry/track/note_entry_track_component.ts` + `.scss`, `src/services/map/trackReconcile.ts`; Modify `note_entry_component.ts` (import, `static components`, `getComponent` case), `note/bottom_controls/note_bottom_controls_component.ts` (expanded button `track.add`), `note/note_component.ts` (`addTrack`, prop wiring, delete entry → `trackStore.deletePoints`), `src/js/app.ts` (reconcile at boot and on `App` `resume`; `deletePointsNotIn` at boot), i18n, catalogue (`notes.entries.track`); Test `src/__tests__/mapTrackReconcile.test.ts`

**Interfaces — Consumes:** T4, T5, T7, T8. **Produces:**
- `reconcile(input: { entry: NoteEntryTrackParams & { id: string }; journal: TrackPoint[]; stored: TrackPoint[]; recorder: { state: "idle" | "recording" | "paused"; entryId: string | null } }): { toAppend: TrackPoint[]; params: NoteEntryTrackParams; ackUpTo: number | null }` — pure; an entry not `done` whose recorder is idle or busy with another entry becomes `done` with `endedAt` = last point time (or `startedAt` when no point)
- Entry view: static `MapViewComponent` preview (`interactive: false`) of the track bbox, stats line (distance, elapsed, moving, pace), Pause/Resume/Stop while not `done`; tap → `/map/track/<entryId>`

- [ ] **Step 1: Failing tests** — journal `[5,6]` + stored `[0..5]` → `toAppend [6]`, `ackUpTo 6`; recorder idle and entry `recording` → `state "done"`, `endedAt` = point 6's `t`; recorder recording this entry → state unchanged; no points at all and idle → `done`, `endedAt = startedAt`.
- [ ] **Step 2–4:** FAIL → implement → PASS; full vitest PASS; build OK.
- [ ] **Step 5: Commit** — `[ADD] map: track entry in notes, recovery after the app is killed`.

### Task 10: Offline zones and sources screens

**Files:** Create `src/components/map/zones/map_zones_component.ts`, `src/components/map/sources/map_sources_component.ts` (+ `.scss`), `src/services/map/zoneFiles.ts`; Modify routes (`/map/zones`, `/map/sources`), i18n, catalogue (`map.zones`, `map.sources`); Test `src/__tests__/mapZoneFiles.test.ts`

**Interfaces — Consumes:** T2 `splitZone`, `enumerateTiles`; T3; T4 `MapStore`; T6 `MapTiles`; T7. **Produces:**
- `exclusiveTiles(zone: MapZone, others: MapZone[]): TileId[]` — tiles of `zone` in no other zone of the same source
- `vectorAssets(style: object): Array<{ url: string; path: string }>` — the TileJSON-free style itself, sprite `.json`/`.png` and `@2x`, glyph ranges `0-255` and `256-511` for every font stack used by the style's layers; paths under `<sourceId>/glyphs|sprite|style`
- Zones screen: frame = current map view bbox; min/max zoom pickers (default `max(0, current-2)`..`source.maxZoom`); estimate (`countTiles`, `AVG_TILE_BYTES[kind]`); `source.download === null` → `map.zone.not_allowed`; parts from `splitZone(..., source.download, ...)` listed with tiles and MB; each part has its own Start button (user-started); progress per part from `MapTiles` events; for vector sources, `vectorAssets` downloaded with the first part; user agent `ERPLibre-mobile/${(await App.getInfo()).version}`; delete zone → `MapTiles.deleteTiles` of `exclusiveTiles`, then `mapStore.deleteZone`.
- Sources screen: presets (read-only) and custom sources (add/edit with `validateSource`, delete with its tiles via `deleteDir`), activate one.

- [ ] **Step 1: Failing tests** — `exclusiveTiles` of two overlapping zones keeps the shared tiles out; zones of another source ignored; `vectorAssets` on a style with two font stacks returns 4 glyph assets, 4 sprite assets, 1 style.
- [ ] **Step 2–4:** FAIL → implement → PASS; full vitest PASS; build OK.
- [ ] **Step 5: Commit** — `[ADD] map: offline zones within source terms, map sources screen`.

### Task 11: Documentation, final verification, device checklist

**Files:** `doc/NATIVE_PLUGINS.base.md` (sections `TrackRecorderPlugin`, `MapTilesPlugin`, EN and FR), `CHANGELOG.base.md`, regenerated `.md`/`.fr.md`; workspace `device-checklist.md` (not committed).

- [ ] **Step 1:** Write the plugin sections (methods, events, permissions, journal encryption, User-Agent, limits) and the changelog entry "Maps and GPS tracks".
- [ ] **Step 2:** Regenerate from the ERPLibre root: `source .venv.erplibre/bin/activate && mmg --verbose --yes <mobile path>/doc/NATIVE_PLUGINS.base.md && mmg --verbose --yes <mobile path>/CHANGELOG.base.md`.
- [ ] **Step 3:** `npx vitest run` all PASS; `cd android && ./gradlew testDebugUnitTest assembleDebug` SUCCESS; report the APK path.
- [ ] **Step 4:** Checklist (French, checkboxes): 30-min walk screen off; app killed mid-recording (Review Focus 1); pause/resume drawn as two pieces; zone download in airplane mode (vector and a custom raster source); OpenFreeMap zone over 3,000 tiles split into parts; OSM source refuses download; switching source; notification Stop; permission refused.
- [ ] **Step 5: Commit** the doc files — `[ADD] doc: track recorder and tile downloader reference, changelog`.
