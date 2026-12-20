# ERPLibre mobile destinations and turn-by-turn guidance (3b) — App Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The user picks a place (map long-press, note point, address search, link, later an Odoo contact or an NFC card), previews the route from their own OSRM server, and a native foreground service guides them there by car, bike or on foot, on screen and by voice, screen off included, rerouting off the route, keeping the last route offline and estimating progress when the GPS fix is lost.

**Architecture:** All guidance logic is plain Java in `ca.erplibre.home.navigation` (no Android types, JUnit-tested): polyline6, OSRM request/response, snapping, announcements, fr/en texts, off-route, reroute backoff, dead reckoning, a `GuidanceEngine` that combines them, and a sealed state file. `NavigationService` (foreground, type `location`, `START_STICKY`) feeds it GPS fixes, sensors and a 1 Hz tick, speaks through `TextToSpeech`, reroutes through `OsrmClient`, and emits events through the `Navigator` plugin. TypeScript chooses the destination (geocoding through `RawHttp.get`, Nominatim only), stores settings, routes and caches in SQLCipher, and draws the sheet, preview, panel and route layers around 3a's `MapViewComponent`.

**Tech Stack:** Owl 2 (inline `xml`, `EnhancedComponent`), Capacitor 8, MapLibre GL JS 5, Android `LocationManager`, `SensorManager`, `TextToSpeech`, `ConnectivityManager`, `NetworkSecurityPolicy`, `HttpURLConnection`, 3a's `KeystoreJournalCipher`, `org.json`, `@capacitor-community/sqlite`, vitest (environment `node`, components not mounted), JUnit 4.

**Spec:** `docs/superpowers/specs/2026-12-05-erplibre-mobile-navigation-design.md` (ERPLibre repo). Read it first; it is binding. The server side (geocoder installer, OSRM profiles prompt) has its own plan: `docs/superpowers/plans/2026-12-05-erplibre-mobile-navigation-installer.md`.

**Repository:** code paths are relative to the mobile app repo (its own git repo; ERPLibre path `mobile/erplibre_home_mobile`, remote `TechnoLibre`). Work on a new branch `dev/mobile_nav` created from `dev/mobile_map`, in a new worktree `mobile/erplibre_home_mobile_nav` (Task 1, Step 0). `dev/mobile_nfc` is checked out in `mobile/erplibre_home_mobile` and is still in progress: Tasks 16 and 17 are marked **after `dev/mobile_nfc` is merged** and start only once both `dev/mobile_nfc` and `dev/mobile_map` are in the base; everything else needs `dev/mobile_map` only.

**Device checks:** implementers skip "Device check" steps; Task 15 gathers them into one checklist.

## Global Constraints

- Android only, minSdk 24, compile/target 36. No Google Play services; no new npm or Gradle dependency (`org.json` is already a `testImplementation`).
- Metric units only. App language: `getCurrentLocale()` (`fr` | `en`, `localStorage` key `app_lang`); the service cannot read it: JS passes `lang` at start, on route requests, and at boot (a language change reloads the page).
- No default OSRM server anywhere. The only default server is public Nominatim `https://nominatim.openstreetmap.org/`, announced once before its first query.
- Every request this feature makes natively carries `User-Agent: ERPLibre-mobile/<BuildConfig.VERSION_NAME>` (the same string 3a's zones build from `App.getInfo().version`); no user or organisation in it.
- OSRM request, exactly: `GET <url>route/v1/<driving|cycling|walking>/<lon>,<lat>;<lon>,<lat>?overview=full&geometries=polyline6&steps=true&annotations=distance,duration,speed`, coordinates `%.6f` in `Locale.ROOT`; a reroute appends `&bearings=<course 0..359>,45;`. Connect timeout 5 s, whole request 10 s. Profile ids `car`, `bike`, `foot` map to `driving`, `cycling`, `walking`; the URL, not that segment, selects the data. Every stored URL ends with `/`.
- https for every server URL, except an OSRM URL marked as local network: `http://` accepted only for RFC 1918 and loopback hosts (`SmsGatewayUtils.isPrivateLanUrl` plus `127.0.0.0/8` and `localhost`), and only when `NetworkSecurityPolicy.isCleartextTrafficPermitted(host)` is true (the default APK refuses it; the `-PlanCleartext` build allows it). No raw-socket bypass.
- Optional header per OSRM URL and for the geocoder: refused on an `http://` URL (TS and Java both check), name must match `^[!#$%&'*+.^_\`|~0-9A-Za-z-]+$`, value without CR/LF. Stored with `encryptCredential` (`enc:` prefix) in the SQLCipher database, shown masked, kept when the field is left empty. A header value never appears in a log, an error message, a URL or `toString()`.
- Service: `NavigationService`, foreground type `location`, channel `erplibre_navigation`, notification id `9202` (3a's recorder uses `9201`), actions Mute/Unmute and Stop, `START_STICKY`. State sealed in `filesDir/navigation_state.bin` with `KeystoreJournalCipher.open(new File(filesDir, "navigation_state.key"))`; deleted on stop.
- Sensors: GPS provider at 1 s; `TYPE_LINEAR_ACCELERATION` at `SENSOR_DELAY_NORMAL` while guiding; `TYPE_STEP_DETECTOR` only on foot with permission; `TYPE_ROTATION_VECTOR` only while JS says the guidance screen is visible. `ACTIVITY_RECOGNITION` declared, asked once at the first foot guidance on Android 10+ (API 29), never below.
- Guidance values from the spec, verbatim: announcements car 2 km (only above 90 km/h), 500 m, ~8 s before; bike 300 m, 50 m; foot 100 m, 20 m; chained when the next maneuver is < 100 m after. Off-route > max(car 50 / bike 30 / foot 25 m, 1.5 × accuracy) on 3 consecutive fixes, or course opposite over 5 s. Reroute at most once per 10 s; on failure retry after 15 s, 30 s, 60 s. Arrival within 30 m (car) or 15 m (bike, foot), or past the `arrive` maneuver; stop 2 min later or on Stop. Dead reckoning: entry after 3 s without a fix ≤ 30 m; speed = mean of the last 5 s of good fixes capped at the segment's OSRM `speed`, zero when still for 3 s; foot = steps × stride (default 0.7 m); radius = last accuracy + 15 % of estimated distance + 2 m per 10 s; "Position inconnue" beyond 300 m or 3 min; resync on the first fix ≤ 30 m. Route origin fix accuracy ≤ 100 m (`POOR_ACCURACY_M`). Long-press 600 ms, cancelled by a move over 10 px.
- Public Nominatim policy, in code: one request in flight and 1 s between request starts (one queue per provider, shared by search and reverse), search on submit only, query ≥ 3 characters, cache 30 days / 500 rows, "© OpenStreetMap contributors (ODbL)" under results, a one-time notice. Self-hosted: search as you type, 300 ms debounce.
- Anti-goals in code: no query leaves the phone without a user action (bias = visible map area, never the GPS fix; Odoo contacts geocoded one at a time when picked); an estimated position is labelled, never triggers a reroute, never reaches the 3a recorder; contact coordinates are never written to Odoo.
- Migration `{ version: 2026120501, description: "Tables nav_route, nav_destination, nav_endpoint, geocode_cache, partner_geocode du guidage", run: addNavigationTables }` (after NFC's `2026120401` and 3a's `2026120402`).
- The vitest SQLite mock (`src/__mocks__/@capacitor-community/sqlite.ts`) handles only `col = ?`, `IN`, `NOT IN`, `AND`, `ORDER BY`, `LIMIT`, `INSERT OR REPLACE`: TTLs and trims are computed in TS, then applied with `DELETE ... WHERE key IN (...)`.
- i18n: every string in `src/i18n/fr.ts` and `en.ts` under `guidance.*` and `geocode.*` (`nav.*` already names the app's navigation bar). Spoken and notification texts live in Java (`Instructions`), fr and en.
- Catalogue: `src/data/featureCatalog.ts` updated in the same commit as each file (the orphan test fails otherwise), under root `map`: `map.navigation-engine`, `map.navigation-service`, `map.navigation-settings`, `map.geocoding`, `map.navigation`.
- MapLibre data (route GeoJSON, style) stays outside Owl reactive state, as in `MapComponent`.
- Tests: `npx vitest run <file>`; JUnit `cd android && BUNDLE_SKIP_WHISPER=1 ./gradlew testDebugUnitTest --tests 'ca.erplibre.home.navigation.<Class>Test'`; build `npm run build && npx cap sync android && (cd android && BUNDLE_SKIP_WHISPER=1 ./gradlew assembleDebug)`.
- Test values invented: hosts on `example.org`, LAN `192.168.1.20`, street names like "Rue des Érables", coordinates around (10.0, 20.0) as 3a's tests.
- Commits: `[TAG] navigation: subject` in English ≤ 72 chars; body ≤ 8 lines per language saying what the code now does or refuses; `--- FR ---`, the French subject under the same tag, the French body; trailer `Assisted-by: <model>` only — no `Co-authored-by:` for an AI, no `Claude-Session:`. Files named in `git add`, never `-A`. Before each commit, from the ERPLibre root: `python3 script/analyse/check_comment_hygiene.py <changed files>`. Comments say how the code works, present tense, nothing identifying.

## Designer calls (beyond the spec, flagged for review)

- Java package `ca.erplibre.home.navigation`; TS `src/services/navigation/`, components `src/components/map/navigation/`.
- NEAR announcement at `max(8 s × speed, 30 m)` for car (a stopped car would otherwise never hear it); NEAR speaks the instruction alone, FAR/MID prefix the distance.
- "Course opposite": GPS course more than 135° from the route bearing, at ≥ 1 m/s, for 5 s.
- Snap window ahead: `max(300 m, 30 s × speed)` from the last matched segment, plus the confidence radius on resync.
- Stillness: variance of linear-acceleration magnitude < 0.05 (m/s²)² over 3 s. Stride calibrated after ≥ 20 steps and ≥ 10 m of good fixes, clamped to 0.3–1.5 m.
- Spoken distances: < 100 m to 10 m, < 1 km to 50 m, then 0.1 km. Remaining time = route duration × remaining fraction of distance.
- Arrival is decided on a good fix only, never on an estimate. The end stretch is drawn dashed when OSRM's snapped end is > 10 m from the destination.
- Geocode cache shared by self-hosted and public providers (provider = base URL in the key); reverse queries keyed on 5 decimals.
- Keep-screen-on is a per-profile setting (defaults car on, bike on, foot off); the previous `KeepAwakePlugin` state is restored on leaving the guidance screen.
- `nav_route` holds two slots, `active` (mirrors the service) and `last` (the active one once guidance ends; "Reprendre le dernier trajet" uses it).

## Review Focus

1. **The system kills the service after a screen-off reroute** → it restarts from the sealed file with the rerouted route, the header and the step it was on, and does not repeat an announcement already spoken. Tests in Task 6 (`restore_keeps_the_step_and_the_spoken_thresholds`, `NavStateStoreTest`).
2. **Poor fixes (accuracy 80 m, 200 m away) while estimating, or a long estimate** → never a reroute, never "off route". Test in Task 6 (`an_estimate_never_asks_for_a_reroute`).
3. **A destination at the origin, or OSRM geometry with two identical consecutive points** → no NaN, arrival on the first fix, spoken once. Tests in Tasks 3 and 6.
4. **An unreachable OSRM or geocoder behind a secret header** → the error shown is a code; neither the header value nor the queried address appears in it or in a log. Tests in Tasks 7 and 10.
5. **A search, a long-press reverse and a second search in quick succession on public Nominatim** → they start 1 s apart through one shared queue. Test in Task 10.

---

### Task 1: Polyline6, geometry, OSRM request and response (pure Java)

**Files:**
- Create in `android/app/src/main/java/ca/erplibre/home/navigation/`: `LatLon.java`, `Polyline6.java`, `Geo.java`, `Profile.java`, `Step.java`, `Route.java`, `RouteError.java`, `OsrmRequest.java`, `OsrmResponse.java`, `RouteJson.java`
- Test in `android/app/src/test/java/ca/erplibre/home/navigation/`: `Polyline6Test.java`, `OsrmRequestTest.java`, `OsrmResponseTest.java`, `RouteJsonTest.java`
- Modify: `src/data/featureCatalog.ts` (node `map.navigation-engine`, `status: "experimental"`, `demo: NONE_BG`, these files and tests)

**Interfaces — Produces:**
- `public final class LatLon { public final double lat, lon; }`
- `Polyline6.decode(String encoded): List<LatLon>` (1e6, lat first; `IllegalArgumentException` on a truncated string); `Polyline6.encode(List<LatLon>): String` (tests only need it)
- `Geo.distanceM(LatLon, LatLon)` (haversine, R = 6 371 008.8 m), `Geo.bearingDeg(LatLon from, LatLon to)` (0–360), `Geo.angleDiffDeg(double, double)` (0–180), `Geo.project(LatLon p, LatLon a, LatLon b): Projection { double t /*0..1*/; LatLon point; double distanceM }` — a zero-length segment gives `t = 0`
- `enum Profile { CAR("car","driving",50,30), BIKE("bike","cycling",30,15), FOOT("foot","walking",25,15); String id, osrm; double offRouteM, arrivalM; static Profile of(String id) }`
- `final class Step { String type; String modifier /*null*/; Integer exit /*null*/; String name; String ref /*null*/; LatLon location; double distanceM, durationS; int pointIndex }`
- `final class Route { Profile profile; List<LatLon> points; double[] cumM; double[] speeds /*per segment, NaN when absent*/; List<Step> steps; double distanceM, durationS; LatLon origin; JSONObject destination /*{lat, lon, label, source}*/; LatLon snappedEnd; double lengthM(); LatLon pointAt(double alongM); int segmentAt(double alongM); double speedAt(double alongM); double alongOf(Step s) }`
- `public final class RouteError extends Exception { public final String code; }` — `getMessage()` returns `code` only. Codes: `no_route`, `no_segment`, `server`, `auth`, `network`, `timeout`, `bad_response`, `bad_url`, `cleartext_refused`, `header_on_http`
- `OsrmRequest.url(String baseUrl, Profile p, LatLon from, LatLon to, Double bearingDeg): String` (throws `bad_url` unless http(s) and ending in `/`); `OsrmRequest.checkHeader(String baseUrl, String headerName)` throws `header_on_http` when a name is given on `http://`
- `OsrmResponse.parse(int status, String body, Profile p, LatLon origin, JSONObject destination): Route` — `code` `NoRoute` → `no_route`; `NoSegment` → `no_segment`; HTTP 401/403 → `auth`; other non-`Ok` or 5xx → `server`; unparsable → `bad_response`. `pointIndex` = nearest geometry vertex to `maneuver.location`, searched forward from the previous step's index. `snappedEnd` = `waypoints[1].location`.
- `RouteJson.toJs(Route r, String lang): JSONObject` and `RouteJson.fromJs(JSONObject): Route` — the `NavRoute` shape of Task 7 (`geometry` GeoJSON LineString `[lon, lat]`, `speeds`, `steps[]` with `text` from `Instructions.text` (Task 2; until then `""`), `snappedEnd` `[lon, lat]`, `origin`, `destination`, `profile`)

- [ ] **Step 0: Branch and worktree** — from the ERPLibre root: `git -C mobile/erplibre_home_mobile worktree add ../erplibre_home_mobile_nav -b dev/mobile_nav dev/mobile_map`; then in `mobile/erplibre_home_mobile_nav`: `npm ci`. All later tasks work there.
- [ ] **Step 1: Failing tests**

```java
// Polyline6Test
assertPoints(Polyline6.decode("_gjaR_ouce@o}@_|Bv|A~{B"), 10.0, 20.0, 10.001, 20.002, 9.9995, 20.0); // ±1e-6
roundTrip: decode(encode(pts)) equals pts for a 50-point random walk (seed 7)
truncated "_gjaR_ou" → IllegalArgumentException

// OsrmRequestTest
assertEquals("https://osrm.example.org/car/route/v1/driving/20.000000,10.000000;20.010000,10.010000"
    + "?overview=full&geometries=polyline6&steps=true&annotations=distance,duration,speed",
    OsrmRequest.url("https://osrm.example.org/car/", Profile.CAR, new LatLon(10, 20), new LatLon(10.01, 20.01), null));
bearing 92.6 on FOOT → ".../walking/...&bearings=93,45;"
"https://osrm.example.org/car" (no slash) → RouteError "bad_url"; "ftp://..." → "bad_url"
checkHeader("http://192.168.1.20:5000/", "X-Key") → "header_on_http"; ("https://...", "X-Key") passes; (http, null) passes

// OsrmResponseTest — fixtures are JSON strings in the test
ok fixture (2 steps depart + arrive, geometry of 3 points, annotation.speed [10, 12]) → 3 points, speeds [10,12],
    steps.get(1).pointIndex == 2, distanceM/durationS copied, snappedEnd from waypoints[1]
{"code":"NoRoute"} status 400 → "no_route"; {"code":"NoSegment"} → "no_segment"; status 401 → "auth";
status 502 "<html>" → "server"; status 200 "not json" → "bad_response"
two identical consecutive points → cumM has no NaN, lengthM() == 0 for a route of only those (Review Focus 3)

// RouteJsonTest
fromJs(toJs(r, "fr")) keeps points (±1e-6), speeds, step fields, snappedEnd, destination label
toJs geometry.coordinates[0] == [20.0, 10.0] (lon first)
```

- [ ] **Step 2: Run** `cd android && BUNDLE_SKIP_WHISPER=1 ./gradlew testDebugUnitTest --tests 'ca.erplibre.home.navigation.*'` — FAIL (classes missing).
- [ ] **Step 3: Implement** per Interfaces. `Geo.project` uses a local equirectangular frame centred on `p`.
- [ ] **Step 4: Run** — PASS; `npx vitest run src/__tests__/featureCatalog.test.ts` PASS.
- [ ] **Step 5: Commit** — `[ADD] navigation: polyline6, OSRM request and response parsing`.

### Task 2: Instruction texts fr/en (pure Java)

**Files:** Create `navigation/Instructions.java`; Test `navigation/InstructionsTest.java`; Modify `RouteJson.java` (step `text`), catalogue (`map.navigation-engine`).

**Interfaces — Consumes:** `Step` (T1). **Produces:**
- `Instructions.text(Step s, String lang): String`
- `Instructions.then(Step next, String lang): String` — short form for chaining
- `Instructions.announce(Step s, Step next /*null unless < CHAIN_M after s*/, double distanceM, String lang, boolean withDistance): String`
- `Instructions.spokenDistance(double m, String lang): String`
- `enum Instructions.Phrase { ESTIMATED, UNKNOWN, REROUTING, REROUTE_IMPOSSIBLE, ARRIVED, CHANNEL, GUIDING, STOP, MUTE, UNMUTE }`; `Instructions.phrase(Phrase, String lang)`
- `static final double CHAIN_M = 100`
- Any `lang` other than `en` is French.

- [ ] **Step 1: Failing tests** (`step(type, modifier, exit, name, ref)` helper)

| call | fr | en |
|---|---|---|
| turn left "Rue des Érables" | `Tournez à gauche sur Rue des Érables` | `Turn left onto Rue des Érables` |
| turn slight right, name "", ref "A-99" | `Tournez légèrement à droite sur A-99` | `Turn slightly right onto A-99` |
| turn sharp left, no name | `Tournez fortement à gauche` | `Turn sharp left` |
| turn uturn | `Faites demi-tour` | `Make a U-turn` |
| continue straight "Rue des Érables" | `Continuez tout droit sur Rue des Érables` | `Continue straight on Rue des Érables` |
| new name "Avenue du Lac" | `Continuez sur Avenue du Lac` | `Continue onto Avenue du Lac` |
| roundabout exit 1 / exit 2 | `Au rond-point, prenez la 1re sortie` / `… la 2e sortie` | `At the roundabout, take the 1st exit` / `… the 2nd exit` |
| fork left | `À l'embranchement, gardez la gauche` | `At the fork, keep left` |
| end of road right | `Au bout de la route, tournez à droite` | `At the end of the road, turn right` |
| depart "Rue des Érables" / no name | `Partez sur Rue des Érables` / `Partez` | `Head out on Rue des Érables` / `Head out` |
| arrive | `Vous êtes arrivé à destination` | `You have arrived at your destination` |
| unknown type "foo", modifier left | `Tournez à gauche` | `Turn left` |

`announce(turnRight("Rue des Érables"), turnLeft(""), 480, "fr", true)` → `Dans 500 mètres, tournez à droite sur Rue des Érables, puis à gauche`; en → `In 500 metres, turn right onto Rue des Érables, then left`; `withDistance=false` → `Tournez à droite sur Rue des Érables, puis à gauche`. `spokenDistance`: fr 47 → `50 mètres`, 1500 → `1,5 kilomètre`, 2000 → `2 kilomètres`; en 1000 → `1 kilometre`, 1500 → `1.5 kilometres`. `phrase(REROUTE_IMPOSSIBLE, "fr")` → `Hors trajet — recalcul impossible sans réseau`; en → `Off route — cannot recalculate without network`; `ESTIMATED` → `Position estimée` / `Estimated position`; `UNKNOWN` → `Position inconnue` / `Position unknown`.
- [ ] **Step 2–4:** JUnit FAIL → implement (merge, on/off ramp: `Insérez-vous`/`Merge`, `Prenez la bretelle`/`Take the ramp`, `Prenez la sortie`/`Take the exit`; rotary as roundabout) → PASS.
- [ ] **Step 5: Commit** — `[ADD] navigation: maneuver instructions in French and English`.

### Task 3: Snapping and announcement schedule (pure Java)

**Files:** Create `navigation/Snapper.java`, `navigation/Announcer.java`; Test `SnapperTest.java`, `AnnouncerTest.java`; catalogue.

**Interfaces — Consumes:** `Route`, `Geo` (T1). **Produces:**
- `final class Match { int segment; LatLon point; double alongM; double distanceM; double bearingDeg /*route bearing at the match*/; }`
- `Snapper(Route r)`; `Match snap(LatLon p, double windowM)` — segments from `max(0, last − 1)` while their start `cumM` ≤ `cumM[last] + windowM`; updates `last`; `Match nearest(LatLon p)` — whole route, `last` unchanged; `int lastSegment()`; `void setLastSegment(int)`; `static double windowM(double speedMps)` = `max(300, 30 × speed)`
- `Announcer(Profile p)`; `enum Kind { FAR, MID, NEAR }`; `Kind due(int stepIndex, double distanceM, double speedMps)` — each kind once per step; when several thresholds are crossed at once only the nearest is returned and the farther ones are marked; `int firedMask(int stepIndex)`; `void restore(int stepIndex, int mask)`
- Constants: `CAR_FAR_M = 2000`, `CAR_FAR_MIN_SPEED_MPS = 25.0`, `CAR_MID_M = 500`, `CAR_NEAR_S = 8`, `NEAR_MIN_M = 30`, `BIKE_MID_M = 300`, `BIKE_NEAR_M = 50`, `FOOT_MID_M = 100`, `FOOT_NEAR_M = 20`

- [ ] **Step 1: Failing tests**
  - Snapper on a loop (points every 0.001° around a 0.004° square starting and ending at (10.0, 20.0)): at start, a fix 5 m east of (10.0, 20.0) → `segment 0`, not the last; after snapping successive fixes along the loop up to the last side, the same fix → last segment, `alongM` ≈ `lengthM()` − 5 (±2).
  - fix 40 m off a straight route → `distanceM` ≈ 40 (±0.5), `bearingDeg` ≈ 0 for a northbound route.
  - a route whose two points are identical → `snap` returns `distanceM` finite, `alongM 0` (Review Focus 3).
  - Announcer car, `v = 30`: 2100 → null; 1990 → FAR; 1500 → null; 499 → MID; 241 → null; 239 → NEAR; 100 → null. Car `v = 20`: 1990 → null; 499 → MID. Car start at 400 m, `v = 10` → MID once, then NEAR at 80. Bike: 301 null, 299 MID, 49 NEAR. Foot: 99 MID, 19 NEAR. New step index fires again; `restore(i, firedMask(i))` on a fresh Announcer suppresses the fired kinds.
- [ ] **Step 2–4:** JUnit FAIL → implement → PASS.
- [ ] **Step 5: Commit** — `[ADD] navigation: route snapping and announcement schedule`.

### Task 4: Off-route detection and reroute backoff (pure Java)

**Files:** Create `navigation/OffRouteDetector.java`, `navigation/RerouteGate.java`; Test `OffRouteDetectorTest.java`, `RerouteGateTest.java`; catalogue.

**Interfaces — Consumes:** `Profile`, `Geo.angleDiffDeg`. **Produces:**
- `OffRouteDetector(Profile p)`; `boolean onFix(long t, double distanceToRouteM, double accuracyM, double courseDeg /*NaN*/, double speedMps /*NaN*/, double routeBearingDeg)`; `void reset()`; constants `FIXES = 3`, `ACCURACY_FACTOR = 1.5`, `OPPOSITE_DEG = 135`, `OPPOSITE_MS = 5000`, `MIN_COURSE_SPEED_MPS = 1.0`
- `RerouteGate`; `boolean mayRequest(long now)`; `void requested(long now)`; `void failed(long now)`; `void succeeded()`; `MIN_INTERVAL_MS = 10_000`, `RETRY_MS = {15_000, 30_000, 60_000}` (the last repeats)

- [ ] **Step 1: Failing tests**
  - car: distances 60, 60 → false, false; third 60 → true; 60, 40, 60, 60 → true only on the 4th (a fix back under resets the count).
  - car, accuracy 40: three fixes at 55 m → false (threshold 60) — GPS jitter in a city.
  - foot threshold 25: three fixes at 26 m, accuracy 5 → true.
  - opposite course: on route (5 m), course 180°, route bearing 0°, 10 m/s, fixes at t = 0..4 s → false; t = 5 s → true; same at 0.5 m/s → false.
  - gate: `requested(0)` → `mayRequest(9_999)` false, `(10_000)` true; `failed(10_000)` → `(24_999)` false, `(25_000)` true; then `failed(25_000)` → next at 55_000; `failed(55_000)` → 115_000; `failed(115_000)` → 175_000; `succeeded()` → back to the 10 s rule only.
- [ ] **Step 2–4:** JUnit FAIL → implement → PASS.
- [ ] **Step 5: Commit** — `[ADD] navigation: off-route detection and reroute backoff`.

### Task 5: Dead reckoning and stillness (pure Java)

**Files:** Create `navigation/MotionStill.java`, `navigation/DeadReckoner.java`; Test `MotionStillTest.java`, `DeadReckonerTest.java`; catalogue.

**Interfaces — Consumes:** `Route.speedAt`, `Profile`. **Produces:**
- `MotionStill`; `void onSample(long t, double x, double y, double z)`; `boolean still(long now)` — true when the samples cover ≥ `WINDOW_MS = 3000` and the variance of the magnitude is < `STILL_VARIANCE = 0.05`
- `DeadReckoner(Profile p, boolean useSteps)`; `enum Mode { GPS, ESTIMATED, UNKNOWN }`
  - `void onGoodFix(long t, double alongM, double accuracyM, double speedMps)` — resets the estimate; feeds the 5 s speed window and stride calibration (steps counted since the previous good fix)
  - `void onStep(long t)`; `void setStill(boolean still, long t)`
  - `Mode tick(long now, Route r)` — car/bike: adds `min(mean speed, r.speedAt(along)) × dt` unless still (NaN segment speed → no cap); foot with steps: estimate = steps since last good fix × stride; foot without steps: speed model
  - `double alongM()` — last good along + estimate, frozen once `UNKNOWN`; `double radiusM(long now)`; `double strideM()`; `void restoreStride(double)`
  - Constants: `ENTRY_MS = 3000`, `GOOD_ACCURACY_M = 30`, `SPEED_WINDOW_MS = 5000`, `RADIUS_DISTANCE_FACTOR = 0.15`, `RADIUS_M_PER_S = 0.2`, `UNKNOWN_RADIUS_M = 300`, `UNKNOWN_MS = 180_000`, `DEFAULT_STRIDE_M = 0.7`, `STRIDE_MIN_STEPS = 20`, `STRIDE_MIN_M = 10`, `STRIDE_MIN = 0.3`, `STRIDE_MAX = 1.5`

- [ ] **Step 1: Failing tests** (route with `speeds` 25 m/s unless stated; ticks every 1000 ms)
  - car: good fixes at 20 m/s, accuracy 5, t = 0..5 s; ticks without fix: at t = 7 s `GPS`, at t = 8 s `ESTIMATED`; at t = 15 s `alongM()` = last + 200 (±1), `radiusM` = 5 + 30 + 2 = 37 (±0.5).
  - cap: mean GPS 30 m/s on a 20 m/s segment → 10 s adds 200 m.
  - still: `setStill(true)` from the loss onward → `alongM()` stays at the last good along.
  - foot with steps: 100 steps → +70 m; after calibration (good fixes 30 m apart with 40 steps between) → stride 0.75, 100 steps → +75 m; calibration of 5 steps is ignored.
  - unknown: radius past 300 m (car 30 m/s) → `UNKNOWN` and `alongM()` no longer grows; 181 s at 0.5 m/s → `UNKNOWN`.
  - resync: `onGoodFix` after `UNKNOWN` → `tick` returns `GPS`, `radiusM` = that fix's accuracy.
  - `MotionStill`: 3 s of constant samples → still; one sample of magnitude 2 inside → not still; 2 s of samples → not still.
- [ ] **Step 2–4:** JUnit FAIL → implement → PASS.
- [ ] **Step 5: Commit** — `[ADD] navigation: dead reckoning from speed, steps and stillness`.

### Task 6: Guidance engine and sealed state (pure Java)

**Files:** Create `navigation/GuidanceEngine.java`, `navigation/NavStateStore.java`, `navigation/Endpoint.java`; Test `GuidanceEngineTest.java`, `NavStateStoreTest.java`; catalogue.

**Interfaces — Consumes:** T1–T5; `ca.erplibre.home.track.JournalCipher`, `KeystoreJournalCipher` (3a). **Produces:**
- `GuidanceEngine(Route route, String lang, boolean useSteps, long now)`
  - `Output onFix(long t, LatLon p, double accuracyM, double speedMps, double courseDeg)` — fixes with accuracy > 30 m are only counted by the dead reckoner; the first good fix farther than `profile.offRouteM` from the route asks for a reroute at once; off-route is evaluated only in `GPS` mode
  - `Output onTick(long now)`; `void onStep(long t)`; `void setStill(boolean, long t)`; `void setLanguage(String)`
  - `Output replaceRoute(Route r, long now)` (gate `succeeded`, snapper/announcer/detector reset); `Output rerouteFailed(boolean offline, long now)` (gate `failed`; offline → `offRoute.rerouteImpossible`, phrase spoken once per off-route episode)
  - `JSONObject snapshot()`; `static GuidanceEngine restore(JSONObject snapshot, long now)`; `Route route()`
- `final class Output { JSONObject progress; List<String> speech; boolean rerouteWanted; boolean arrived; boolean stepChanged; }` — `progress` has exactly the `NavProgress` fields of Task 7; `rerouteWanted` is set only when `RerouteGate.mayRequest` (the engine owns the gate and calls `requested`)
- Rules: current step = first step whose `alongOf` > along; announcement text via `Announcer` + `Instructions.announce` (FAR/MID with distance, NEAR without), chained when the next step is < 100 m after; in `ESTIMATED` announcements continue while `radius < distanceToStep`; mode changes speak `ESTIMATED` / `UNKNOWN` once; `UNKNOWN` → `distanceToStepM` null, progress frozen; arrival only on a good fix within `arrivalM` of the route end or with along ≥ `alongOf(arrive)` → `arrived`, `ARRIVED` spoken once; the first output after start speaks the depart instruction
- `final class Endpoint { String url; String headerName; String headerValue; static Endpoint fromJs(JSONObject); JSONObject toSealedJson(); String toString() /* url and "<header set>" only */ }`
- `NavStateStore(File file, JournalCipher cipher)`; `void save(JSONObject state)` (temp file + rename); `JSONObject load()` — null when absent; an unreadable or tampered file is deleted and null returned; `void clear()`
- State JSON: `{ "version": 1, "endpoint": {...}, "lang", "muted", "startedAt", "arrivedAt" /*0 until arrival*/, "engine": <snapshot> }`; snapshot: route (`RouteJson.toJs`), last segment, step index, fired masks, stride, gate state

- [ ] **Step 1: Failing tests** — fixture: northbound straight route from (10.0, 20.0), points every 0.001° (≈ 111 m) to index 8; steps depart@0, turn left@5, arrive@8; car speeds 25; helper `fixAt(alongM, eastM)`.
  - `a_turn_is_announced_once_per_threshold`: fixes every 15 m at 15 m/s → speech contains `Dans 500 mètres, tournez à gauche` once and `Tournez à gauche` once (at ≤ 120 m).
  - `the_first_fix_far_from_the_start_reroutes_at_once`: first fix 200 m east → `rerouteWanted`.
  - `three_fixes_off_route_ask_for_a_reroute_then_wait_10_s`: 3 fixes at 60 m → true on the 3rd; 3 more within 10 s → false.
  - `a_gps_loss_switches_to_estimated_after_3_s_and_speaks_once`: ticks without fix → `progress.mode` `estimated` from +3 s, speech `Position estimée` once.
  - `an_estimate_never_asks_for_a_reroute` (Review Focus 2): during estimation, fixes accuracy 80 m 200 m east and 3 min of ticks → `rerouteWanted` always false, `offRoute` null.
  - `position_unknown_freezes_progress_and_drops_the_countdown`.
  - `the_first_good_fix_ends_the_estimate`: → `mode` `gps`, `position.radius` null.
  - `arrival_within_30_m_by_car_is_announced_once`; foot route arrives within 15 m, not at 20 m.
  - `a_zero_length_route_arrives_on_the_first_fix` (Review Focus 3): geometry two identical points, steps depart + arrive, fix 5 m away → `arrived`, `Vous êtes arrivé à destination` once, no NaN in `progress`.
  - `an_offline_reroute_failure_keeps_the_route_and_points_back_to_it`: off route then `rerouteFailed(true)` → `offRoute.rerouteImpossible` true, `bearingDeg` ≈ 270 for a fix 60 m east, `distanceM` ≈ 60, route unchanged; next `mayRequest` only after 15 s.
  - `restore_keeps_the_step_and_the_spoken_thresholds` (Review Focus 1): MID spoken for step 1, `restore(snapshot())`, same fix → no speech.
  - `NavStateStoreTest` (software AES key as `TrackJournalTest`): round trip equal; file bytes contain neither `osrm.example.org` nor the header value `example-secret-123`; one flipped byte → `load()` null and file gone; `Endpoint.toString()` lacks the value.
- [ ] **Step 2–4:** JUnit FAIL → implement → PASS.
- [ ] **Step 5: Commit** — `[ADD] navigation: guidance engine and sealed guidance state`.

### Task 7: OSRM client, Navigator route method, RawHttp GET

**Files:**
- Create: `navigation/HttpGet.java` (interface), `navigation/UrlConnectionHttpGet.java`, `navigation/OsrmClient.java`, `navigation/NavigatorPlugin.java` (route, cleartext, network methods only); Test `OsrmClientTest.java`, `HttpGetTest.java`, `NoSecretInLogsTest.java`
- Modify: `android/app/src/main/java/ca/erplibre/home/RawHttpPlugin.java` (method `get`), `MainActivity.java` (`registerPlugin(NavigatorPlugin.class)`)
- Create: `src/services/navigation/types.ts`, `src/plugins/navigatorPlugin.ts`; Modify `src/plugins/rawHttpPlugin.ts`
- Test: `src/__tests__/navigatorPlugin.test.ts`, `src/__tests__/rawHttpPlugin.test.ts`
- Catalogue: new node `map.navigation-service` (plugin files), `map.navigation-engine` (client files)

**Interfaces — Consumes:** T1, T2, T6 `Endpoint`. **Produces (Java):**
- `interface HttpGet { Response get(String url, Map<String, String> headers, int connectMs, int totalMs) throws IOException; final class Response { int status; String body; } static Map<String, String> headers(String url, Map<String, String> caller, String userAgent) }`; `UrlConnectionHttpGet` runs the request on an executor and disconnects at `totalMs`. `headers` drops any caller `User-Agent` (case-insensitive), sets `userAgent`, and throws `IllegalArgumentException("header_on_http")` when `url` is `http://` and the caller sends any header — used by both `OsrmClient` and `RawHttpPlugin.get`
- `OsrmClient(HttpGet http, String userAgent, java.util.function.Predicate<String> cleartextPermitted /*host*/)`; `Route route(Endpoint e, Profile p, LatLon from, JSONObject destination, Double bearingDeg) throws RouteError` — `checkHeader` first, then an `http://` URL whose host the predicate refuses → `cleartext_refused` (the plugin and the service pass `host -> NetworkSecurityPolicy.getInstance().isCleartextTrafficPermitted(host)`, so a reroute obeys the same rule); `SocketTimeoutException`/total timeout → `timeout`, other `IOException` → `network`; never puts the URL, the exception text or the header in the error or a log; `CONNECT_MS = 5000`, `TOTAL_MS = 10_000`; `static String userAgent()` = `"ERPLibre-mobile/" + BuildConfig.VERSION_NAME`
- `NavigatorPlugin` (`@CapacitorPlugin(name = "Navigator")`): `route` (background thread; checks `NetworkSecurityPolicy.getInstance().isCleartextTrafficPermitted(host)` for `http://` → `cleartext_refused`; rejects with the `RouteError.code`), `cleartextPermitted`, `network` (`ConnectivityManager` active network has `NET_CAPABILITY_INTERNET`)
- `RawHttpPlugin.get({ url, headers })` → `{ status, headers, data }`; connect 5 s, read 10 s; headers from `HttpGet.headers(url, caller, OsrmClient.userAgent())`; rejects with `network`, `timeout` or `header_on_http` only

**Produces (TS) — `src/services/navigation/types.ts`:**

```ts
export type NavProfile = "car" | "bike" | "foot";
export const NAV_PROFILES: NavProfile[] = ["car", "bike", "foot"];
export type NavSource = "map" | "note" | "nfc" | "search" | "contact" | "recent" | "link";
export interface NavPlace { lat: number; lon: number; label: string; source: NavSource }
export interface NavStep { type: string; modifier: string | null; exit: number | null; name: string; ref: string | null;
  location: [number, number]; distanceM: number; durationS: number; pointIndex: number; text: string }
export interface NavRoute { profile: NavProfile; origin: { lat: number; lon: number }; destination: NavPlace;
  distanceM: number; durationS: number; geometry: { type: "LineString"; coordinates: [number, number][] };
  speeds: number[]; steps: NavStep[]; snappedEnd: [number, number] }
export interface NavEndpoint { url: string; header: { name: string; value: string } | null }
export type GuidanceMode = "gps" | "estimated" | "unknown";
export interface NavProgress { mode: GuidanceMode;
  position: { lat: number; lon: number; acc: number; radius: number | null };
  course: number | null; speed: number | null; compass: number | null; segment: number;
  stepIndex: number; distanceToStepM: number | null; text: string; thenText: string | null;
  remainingM: number; remainingS: number; etaMs: number;
  offRoute: { rerouteImpossible: boolean; bearingDeg: number; distanceM: number } | null;
  arrived: boolean; muted: boolean }
export interface NavStatus { state: "idle" | "guiding"; route: NavRoute | null; progress: NavProgress | null; muted: boolean }
export type RouteErrorCode = "no_route" | "no_segment" | "server" | "auth" | "network" | "timeout"
  | "bad_response" | "bad_url" | "cleartext_refused" | "header_on_http";
```

`src/plugins/navigatorPlugin.ts`: `NavigatorApi` with `route(o: { endpoint: NavEndpoint; profile: NavProfile; from: { lat: number; lon: number }; to: NavPlace; lang: Locale }): Promise<NavRoute>`, `cleartextPermitted(o: { url: string }): Promise<{ permitted: boolean }>`, `network(): Promise<{ online: boolean }>` (Task 8 adds the rest); `export const Navigator = registerPlugin<NavigatorApi>("Navigator")`; `routeErrorCode(e: unknown): RouteErrorCode` (reads `e.code`, else `"network"`). `RawHttpPlugin.get(o: { url: string; headers: Record<string, string> }): Promise<{ status: number; headers: Record<string, string>; data: string }>`.

- [ ] **Step 1: Failing tests**
  - `OsrmClientTest` with a fake `HttpGet`: the request URL is `OsrmRequest.url(...)`; headers carry `User-Agent` and `X-Key: example-secret-123`; ok fixture → Route; fake throwing `IOException("failed https://osrm.example.org/... example-secret-123")` → `RouteError` whose message is `network` and contains neither `example.org` nor the secret (Review Focus 4); `SocketTimeoutException` → `timeout`; header on `http://192.168.1.20:5000/` → `header_on_http` and the fake is never called; `http://192.168.1.20:5000/` without header, predicate false → `cleartext_refused` and the fake is never called, predicate true → requested.
  - `HttpGetTest`: caller `{"user-agent": "x", "X-Geocoder-Key": "k"}` on https → exactly one `User-Agent`, equal to `ERPLibre-mobile/<version>`, and the key kept; any caller header on `http://` → `header_on_http`; no header on `http://` → User-Agent only.
  - `NoSecretInLogsTest`: reads every `.java` under `src/main/java/ca/erplibre/home/navigation/` and `RawHttpPlugin.java`; no `printStackTrace`, and no line with `Log.` also naming `header`, `Header`, `endpoint` or `url` (re-run by Task 8, whose files it also scans).
  - `navigatorPlugin.test.ts` (mock `@capacitor/core` as `rawHttpPlugin.test.ts` does): `route` forwards its options; `routeErrorCode({ code: "no_route" })` → `"no_route"`, `routeErrorCode(new Error("x"))` → `"network"`.
  - `rawHttpPlugin.test.ts`: `get` forwards url and headers and returns the typed response.
- [ ] **Step 2–4:** FAIL → implement → JUnit and vitest PASS; build (`assembleDebug`) SUCCESS.
- [ ] **Step 5: Commit** — `[ADD] navigation: OSRM client, Navigator route method, RawHttp GET`.

### Task 8: Navigation service, voice, sensors, plugin lifecycle

**Files:**
- Create: `navigation/NavigationService.java`, `navigation/NavVoice.java`, `navigation/NavSensors.java`; Test `NavVoiceTest.java`, `NavigationServiceTest.java`
- Modify: `navigation/NavigatorPlugin.java` (start, stop, status, setMuted, setLanguage, setCompass, activityPermission, openTtsSettings; listener), `AndroidManifest.xml`, `src/plugins/navigatorPlugin.ts`, `src/__tests__/navigatorPlugin.test.ts`, catalogue `map.navigation-service`

**Interfaces — Consumes:** T6 engine and store, T7 client. **Produces:**
- Manifest: `<service android:name=".navigation.NavigationService" android:foregroundServiceType="location" android:exported="false" />`, `<uses-permission android:name="android.permission.ACTIVITY_RECOGNITION" />`, `<queries><intent><action android:name="android.intent.action.TTS_SERVICE" /></intent></queries>`
- `NavigationService` statics, as `TrackRecorderService` does: `static String start(Context, JSONObject state)` (writes the sealed state, `startForegroundService(ACTION_SYNC)`; replaces a running guidance), `stop(Context)`, `setMuted`, `setLanguage`, `setCompass(Context, boolean)`, `JSONObject status()`, `static volatile Listener listener` with `onProgress(JSONObject)`, `onRouteChanged(JSONObject route)`, `onStateChanged(String state, String reason)`, `onVoice(boolean available, String lang)`, `static volatile boolean running`; `static boolean mustEnterForeground(boolean hasIntent, boolean hasState)` (same rule as 3a)
- Service behaviour: `onStartCommand` with a null intent restores from `NavStateStore` (absent → `START_NOT_STICKY` and stop); location permission missing → stop with reason `permission`; engine calls on the main looper, a 1 Hz tick, `NavSensors` callbacks, reroutes on a single-thread executor through `OsrmClient` with `bearing` = last course (posted back; `RouteError` `network` or `timeout`, or no active network before the request → `rerouteFailed(true)`, any other code → `rerouteFailed(false)`); the service fills `progress.compass` and `progress.muted`, which the engine leaves null/false; the state file is saved on start, on route change, on step change, on mute and language change; `arrived` schedules a stop at 120 s; notification (texts from `Instructions`) refreshed when its text changes, at most once per second; actions `ACTION_MUTE`, `ACTION_STOP`; content intent opens `MainActivity`
- `NavVoice(Context)`: `static List<String> localeTags(String lang)` → fr `["fr-CA", "fr"]`, en `["en"]`; `boolean setLanguage(String lang)` (first available tag, false when none → `onVoice(false, lang)`); `void speak(String text)` — skipped when muted or when `AudioManager.getMode()` is `MODE_IN_CALL` or `MODE_IN_COMMUNICATION`; `AudioAttributes.USAGE_ASSISTANCE_NAVIGATION_GUIDANCE`, `CONTENT_TYPE_SPEECH`, focus `AUDIOFOCUS_GAIN_TRANSIENT_MAY_DUCK` (`AudioFocusRequest` from API 26, the deprecated call below), focus abandoned when the utterance ends; `shutdown()`
- `NavSensors(Context, Callback)`: `start(Profile p, boolean steps)`, `setCompass(boolean)`, `stop()`; `Callback { onLinear(long t, float x, float y, float z); onStep(long t); onAzimuth(double deg); }` — azimuth from `SensorManager.getRotationMatrixFromVector` + `getOrientation`, sent in `progress.compass`
- Plugin methods (TS additions): `start(o: { route: NavRoute; endpoint: NavEndpoint; lang: Locale; muted: boolean }): Promise<void>` (rejects `no_location_permission`, `keystore_unavailable`), `stop()`, `status(): Promise<NavStatus>`, `setMuted({ muted })`, `setLanguage({ lang })`, `setCompass({ active })`, `activityPermission(o: { request: boolean }): Promise<{ granted: boolean }>` (API < 29 → granted, no prompt), `openTtsSettings()` (intent `com.android.settings.TTS_SETTINGS`); events `progress` (`NavProgress`), `routeChanged` (`{ route: NavRoute }`), `stateChanged` (`{ state: "idle" | "guiding"; reason: "started" | "arrived" | "stopped" | "permission" | "foreground_refused" }`), `voice` (`{ available: boolean; lang: Locale }`)

- [ ] **Step 1: Failing tests** — `NavVoiceTest`: `localeTags("fr")` = `["fr-CA","fr"]`, `localeTags("en")` = `["en"]`, `localeTags("xx")` = `["fr-CA","fr"]`. `NavigationServiceTest`: `mustEnterForeground` truth table as `TrackRecorderServiceTest`. `navigatorPlugin.test.ts`: `start` forwards route, endpoint, lang, muted unchanged. `NoSecretInLogsTest` (Task 7) still PASS over the new service files.
- [ ] **Step 2–4:** FAIL → implement → JUnit and vitest PASS; build SUCCESS.
- [ ] **Device check:** guidance with the screen off speaks; a phone call silences it; music ducks; the notification Mute and Stop work; `adb shell am kill` while guiding → the service restarts and keeps guiding.
- [ ] **Step 5: Commit** — `[ADD] navigation: foreground guidance service with voice and sensors`.

### Task 9: Storage, endpoints and their rules

**Files:**
- Create: `src/services/migrations/addNavigationTables.ts`, `src/services/navigation/endpoints.ts`, `src/services/navigation/navigationStore.ts`
- Modify: `src/services/databaseService.ts` (`createNavigationTables()`), `src/js/app.ts` (migration entry, env `navigationStore`), `src/js/enhancedComponent.ts` (getter `navigationStore`)
- Test: `src/__tests__/navigationEndpoints.test.ts`, `src/__tests__/navigationStore.test.ts`, `src/__tests__/migrations.test.ts`
- Catalogue: new node `map.navigation-settings`

**Interfaces — Consumes:** `types.ts` (T7), `encryptCredential`/`decryptCredential`, `SmsGatewayUtils.isPrivateLanUrl`, `MapSource`. **Produces:**
- Tables (`CREATE TABLE IF NOT EXISTS`): `nav_route (slot TEXT PRIMARY KEY, profile TEXT NOT NULL, origin TEXT NOT NULL, destination TEXT NOT NULL, distance_m REAL NOT NULL, duration_s REAL NOT NULL, geometry TEXT NOT NULL, speeds TEXT NOT NULL, snapped_end TEXT NOT NULL, steps TEXT NOT NULL, created_at INTEGER NOT NULL)`; `nav_destination (key TEXT PRIMARY KEY, json TEXT NOT NULL, used_at INTEGER NOT NULL)`; `nav_endpoint (id TEXT PRIMARY KEY, json TEXT NOT NULL)`; `geocode_cache (key TEXT PRIMARY KEY, provider TEXT NOT NULL, json TEXT NOT NULL, created_at INTEGER NOT NULL)`; `partner_geocode (key TEXT PRIMARY KEY, address_hash TEXT NOT NULL, json TEXT NOT NULL, created_at INTEGER NOT NULL)` (used by Task 16)
- `endpoints.ts`: `interface RoutingEndpoint { url: string; lan: boolean; header: { name: string; value: string } | null }`; `type EndpointError = "url" | "url_https" | "lan_address" | "cleartext_build" | "header_on_http" | "header_name" | "header_value"`; `normalizeEndpointUrl(url: string): string` (trim, trailing `/`); `isLanHttpUrl(url: string): boolean`; `validateEndpoint(e: RoutingEndpoint, opts?: { cleartextPermitted?: boolean }): EndpointError | null`; `MAP_SERVER_PATHS: Record<NavProfile, string> = { car: "route/car/", bike: "route/bicycle/", foot: "route/foot/" }`; `mapServerUrls(base: string): Record<NavProfile, string>`; `mapServerBase(sources: MapSource[]): string | null` (first non-preset source whose `url` contains `/styles/`, cut before it); `toNavEndpoint(e: RoutingEndpoint): NavEndpoint`
- `navigationStore.ts`: `interface GeocoderSettings { mode: "public" | "self"; url: string; header: { name: string; value: string } | null; countryCodes: string }` (default `{ mode: "public", url: PUBLIC_NOMINATIM_URL, header: null, countryCodes: "" }`, the constant defined here and re-exported by Task 10); `class NavigationStore { constructor(db: DatabaseService, now?: () => number) }` with `getEndpoint(p): Promise<RoutingEndpoint | null>` (header decrypted), `saveEndpoint(p, e: RoutingEndpoint | null): Promise<void>` (an empty header value keeps the stored one; `header: null` removes it; value stored via `encryptCredential`), `configuredProfiles(): Promise<NavProfile[]>`, `getGeocoderSettings()`, `saveGeocoderSettings(s)` (same header rules, id `geocoder`), `saveRoute(slot: "active" | "last", r: NavRoute)`, `getRoute(slot)`, `deleteRoute(slot)`, `retireActive()` (active → last), `addRecent(p: NavPlace)` (key `lat.toFixed(5),lon.toFixed(5)`, keeps the 20 most recent), `listRecents(): Promise<NavPlace[]>` (newest first), prefs through `getUserGraphicPref`: `getLastProfile()/setLastProfile`, `isMuted()/setMuted`, `keepAwake(p)/setKeepAwake(p, on)` (defaults car true, bike true, foot false), `flag(name)/setFlag(name)` for `geocode.public_notice`, `navigation.activity_asked`; `getLastApp(): Promise<string | null>/setLastApp(id: string)` (pref `navigation.last_app`, used by Task 16)

- [ ] **Step 1: Failing tests**
  - endpoints: `normalizeEndpointUrl("https://osrm.example.org/car")` → `…/car/`; `http://osrm.example.org/` with `lan:true` → `lan_address`; `http://192.168.1.20:5000/` `lan:false` → `url_https`, `lan:true` → null, `lan:true` + `cleartextPermitted:false` → `cleartext_build`; `http://127.0.0.1:5000/` `lan:true` → null; `http://172.32.0.1/` → `lan_address`; header on `http://192.168.1.20:5000/` → `header_on_http`; name `"X Key"` → `header_name`; value `"a\nb"` → `header_value`; `mapServerUrls("https://maps.example.org/carte")` → `https://maps.example.org/carte/route/car/`, `…/route/bicycle/`, `…/route/foot/`; `mapServerBase([preset…, { url: "https://maps.example.org/carte/styles/basic/style.json", preset: false, kind: "vector" }])` → `https://maps.example.org/carte`; none → null.
  - store: header at rest — the raw `nav_endpoint` row contains `enc:` and not `example-secret-123`, for a profile endpoint and for `saveGeocoderSettings` (id `geocoder`) alike; `getEndpoint` returns it decrypted; save with empty value keeps it; `header: null` drops it; `configuredProfiles` lists only profiles with a URL; 21 `addRecent` → 20 kept, the oldest gone, same point twice → one row newest; `retireActive` moves the route and empties `active`; `keepAwake("foot")` false by default.
  - migrations: `2026120501` registered after `2026120402`; tables exist after it.
- [ ] **Step 2–4:** FAIL → implement → PASS (full `npx vitest run`).
- [ ] **Step 5: Commit** — `[ADD] navigation: routing endpoints, encrypted headers, route storage`.

### Task 10: Geocoder (Nominatim), request queue, cache

**Files:** Create `src/services/navigation/geocoder.ts`, `src/services/navigation/requestQueue.ts`, `src/services/navigation/geocodeCache.ts`; Test `src/__tests__/geocoder.test.ts`, `src/__tests__/geocodeQueueCache.test.ts`; catalogue new node `map.geocoding`.

**Interfaces — Consumes:** T9 `GeocoderSettings`, `NavigationStore` flags; T7 `RawHttp.get`; `Bbox`. **Produces:**
- `interface Place { lat: number; lon: number; label: string; detail: string; provider: string; osmType: string | null; osmId: number | null }`
- `interface StructuredAddress { street?: string; city?: string; postalcode?: string; state?: string; country?: string }`
- `interface Geocoder { readonly provider: string; readonly live: boolean; search(q: string, o?: { lang?: Locale; bias?: Bbox; limit?: number }): Promise<Place[]>; structured(a: StructuredAddress): Promise<Place[]>; reverse(lat: number, lon: number): Promise<Place | null> }`
- `class GeocodeError extends Error { code: "network" | "rate_limited" | "forbidden" | "server" | "bad_response" | "declined" | "too_short" }` — message = code
- `PUBLIC_NOMINATIM_URL`, `OSM_ATTRIBUTION = "© OpenStreetMap contributors (ODbL)"`, `MIN_QUERY_CHARS = 3`, `LIVE_DEBOUNCE_MS = 300`, `DEFAULT_LIMIT = 5`
- `class NominatimGeocoder implements Geocoder { constructor(d: { baseUrl: string; header: { name: string; value: string } | null; countryCodes: string; lang: () => Locale; http: (url: string, headers: Record<string, string>) => Promise<{ status: number; data: string }>; queue: RequestQueue | null; cache: GeocodeCacheStore | null; beforeQuery?: () => Promise<boolean>; live: boolean }) }` — URLs: `<base>search?format=jsonv2&q=…&limit=…&accept-language=…[&countrycodes=…][&viewbox=w,n,e,s]`; structured `<base>search?format=jsonv2&street=…&city=…&postalcode=…&state=…&country=…&limit=5&accept-language=…`; `<base>reverse?format=jsonv2&lat=…&lon=…&zoom=18&accept-language=…`. Cache first; `beforeQuery` only before a network request (false → `declined`); HTTP 429 → `rate_limited`, 401/403 → `forbidden`
- `parseNominatim(json: unknown, provider: string): Place[]` — `label` = `name` or the first part of `display_name`; `detail` = the rest; reverse `{ error }` → `[]`
- `geocoderFromSettings(s: GeocoderSettings, deps: { http; cache; lang; beforeQuery }): Geocoder` — public → shared `RequestQueue` per base URL (module-level map), `live: false`; self → no queue, `live: true`
- `class RequestQueue { constructor(minIntervalMs = 1000, clock?: { now(): number; sleep(ms: number): Promise<void> }); run<T>(task: () => Promise<T>): Promise<T> }` — one task at a time, each start ≥ previous start + 1000 ms
- `class GeocodeCacheStore { constructor(db: DatabaseService, now?: () => number); get(provider: string, query: string, lang: Locale): Promise<Place[] | null>; put(provider, query, lang, places: Place[]): Promise<void> }` — key `provider\nlang\nquery`; `TTL_MS = 30 * 86_400_000`; `MAX_ROWS = 500`, trimming the oldest by `created_at`

- [ ] **Step 1: Failing tests**
  - parse a jsonv2 fixture (2 results, invented `Rue des Érables, Villeneuve, Pays-Exemple`) → labels, details, numbers from strings, `osmType "way"`; reverse fixture → one place; `{ "error": "Unable to geocode" }` → null.
  - URL: `search("rue des érables", { bias: [20, 10, 20.1, 10.1] })` with countryCodes `"ca"` calls `https://nominatim.openstreetmap.org/search?format=jsonv2&q=rue%20des%20%C3%A9rables&limit=5&accept-language=fr&countrycodes=ca&viewbox=20,10.1,20.1,10`; the header `X-Geocoder-Key` is sent when set.
  - `search("ru")` → `too_short`, no request; cache hit → no request and no notice; `beforeQuery` false → `declined`, no request; 429 → `rate_limited`.
  - secret (Review Focus 4): `http` rejecting `new Error("https://geocode.example.org/search?q=… example-secret-123")` → `GeocodeError` with message `network`, no `example` substring.
  - queue (Review Focus 5, fake clock): search, reverse, search enqueued at once on the public geocoder → starts at 0, 1000, 2000; a 1500 ms task → next start at 1500; self-hosted → no spacing.
  - cache: `get` after 30 days + 1 ms → null; 501 `put` → 500 rows, the first gone.
- [ ] **Step 2–4:** FAIL → implement → PASS.
- [ ] **Step 5: Commit** — `[ADD] navigation: Nominatim geocoder within the public usage policy`.

### Task 11: "Itinéraires et géocodage" settings screen

**Files:** Create `src/components/map/navigation/navigation_settings_component.ts` + `.scss` (register in `src/css/components.scss`); Modify `src/js/routes.ts` (`{ pathname: "/map/navigation", component: NavigationSettingsComponent }` before `/map`), `src/components/map/map_component.ts` (link `guidance.settings` beside Zones and Sources), i18n, catalogue `map.navigation-settings` (`demo: { kind: "route", url: "/map/navigation" }`).

**Interfaces — Consumes:** T7 `Navigator.cleartextPermitted`, T9 store and validation, T10 constants, `mapStore.listSources()`.
- Layout: section Routing — "Serveur de carte ERPLibre" base field (prefilled by `mapServerBase`) and "Remplir" (fills the three URLs by `mapServerUrls`); per profile (car, bike, foot): URL, checkbox `guidance.lan_http` with `guidance.lan_warning` kept under an `http://` URL, header name and masked value (placeholder `••••••` when stored, `guidance.header_keep` hint, "Retirer" button), error text per `EndpointError` (`guidance.endpoint_error.<code>`; `cleartext_build` names the `-PlanCleartext` demonstration APK). Section Geocoding — public / self-hosted, URL (example placeholder `https://geocode.example.org/`), header (name prefilled `X-Geocoder-Key`), country codes, `OSM_ATTRIBUTION` note for public. Section Guidance — keep-screen-on per profile.
- Save: for each `http://` URL with `lan`, query `Navigator.cleartextPermitted({ url })` and pass it to `validateEndpoint`; the self-hosted geocoder goes through `validateEndpoint({ url, lan: false, header })` (https only); nothing is saved while any error remains.
- [ ] **Step 1–4:** no new pure logic (covered by Task 9); `npx vitest run` PASS (i18n key usage, catalogue); `npm run build` OK.
- [ ] **Device check:** default APK refuses `http://192.168.1.20:5000/` with the build message; the `-PlanCleartext` APK accepts it.
- [ ] **Step 5: Commit** — `[ADD] navigation: routing and geocoding settings screen`.

### Task 12: Map view — route layers, markers, arrow, heading-up, long-press

**Files:** Create `src/services/navigation/routeView.ts`, `src/services/navigation/longPress.ts`; Modify `src/components/map/map_view/map_view_component.ts` (+ `.scss`); Test `src/__tests__/navigationRouteView.test.ts`, `src/__tests__/navigationLongPress.test.ts`, `src/__tests__/mapViewCamera.test.ts`; catalogue `map.view` (new files).

**Interfaces — Consumes:** `NavRoute`, `NavPlace`. **Produces:**
- `interface MapViewRoute { coordinates: [number, number][]; travelled: { segment: number; point: [number, number] } | null; endStretch: [[number, number], [number, number]] | null }`
- `routeLayerData(r: MapViewRoute): { remaining: GeoJSON.Feature; travelled: GeoJSON.Feature | null; endStretch: GeoJSON.Feature | null }`; `END_STRETCH_MIN_M = 10`; `endStretch(route: NavRoute): [[number, number], [number, number]] | null`; `toMapViewRoute(route: NavRoute, progress: NavProgress | null): MapViewRoute`
- `formatDistance(m: number, locale: Locale): string` (< 1000 → `"450 m"` rounded to 10; < 10 km → `"1,5 km"` fr / `"1.5 km"` en; else integer km); `formatEta(nowMs: number, remainingS: number, locale: Locale): string` (`HH:MM`); `maneuverIcon(type: string, modifier: string | null): string`
- `LONG_PRESS_MS = 600`, `LONG_PRESS_SLOP_PX = 10`; `class LongPress { constructor(onFire: (x: number, y: number) => void, timers?: { set: typeof setTimeout; clear: typeof clearTimeout }); start(touches: Array<{ x: number; y: number }>): void; move(touches: Array<{ x: number; y: number }>): void; end(): void }` — a second finger cancels
- `MapViewComponent` new optional props: `route: MapViewRoute | null`, `destination: { lat: number; lon: number } | null`, `maneuver: { lat: number; lon: number } | null`, `bearing: number | null | undefined` (number → heading-up, null → north-up, undefined → 3a behaviour), `onLongPress: (p: { lat: number; lon: number }) => void`; `MapViewPosition` gains optional `course: number | null` and `estimated: boolean`. Route layers: casing, remaining, dimmed travelled, dashed end stretch, all below the position layers; the position is an arrow image (`map.addImage`, filled, hollow when `estimated`) rotated by `course` when present, else the 3a dot. Touch handlers on the map container feed `LongPress`; `onFire` → `map.unproject`.

- [ ] **Step 1: Failing tests**
  - `routeLayerData` with travelled `{ segment: 1, point: P }` on 4 coordinates → travelled `[c0, c1, P]`, remaining `[P, c2, c3]`; `travelled: null` → whole line remaining; `endStretch` drawn only when snapped end ≥ 10 m from the destination.
  - `formatDistance(447, "fr")` → `"450 m"`, `(1500, "fr")` → `"1,5 km"`, `(1500, "en")` → `"1.5 km"`, `(12_400, "fr")` → `"12 km"`.
  - LongPress (`vi.useFakeTimers()`): fires once at 600 ms with the start point; a move of 11 px cancels, 9 px does not; `end()` at 599 ms cancels; `start` with two touches never fires.
  - camera: `follow` + `bearing: 90` → `easeTo` called with `bearing: 90`; a new bearing at the same position eases again; `bearing` undefined → no `bearing` key (3a tests unchanged).
- [ ] **Step 2–4:** FAIL → implement → PASS; build OK.
- [ ] **Step 5: Commit** — `[ADD] navigation: route layers, heading-up arrow, map long-press`.

### Task 13: Destination sources and sheet

**Files:**
- Create: `src/services/navigation/target.ts`, `src/services/navigation/notePoints.ts`, `src/components/map/navigation/destination_sheet_component.ts` + `.scss`
- Modify: `src/js/routes.ts` (`{ pathname: "/map/to/:lat/:lon", component: MapComponent }` before `/map`), `src/components/map/map_component.ts` ("Où aller ?" button, long-press, `/map/to/` opening, sheet mode), `src/components/note_entry/geolocation/note_entry_geolocation_component.ts` ("Ouvrir la carte" → `t('button.open_map')`, new "Itinéraire" button), i18n, catalogue new node `map.navigation`
- Test: `src/__tests__/navigationTarget.test.ts`

**Interfaces — Consumes:** T9 store (recents, configured profiles, flags), T10 geocoder, T12 long-press, `noteService.getNotes()`. **Produces:**
- `POOR_ACCURACY_M = 100` (in `target.ts`; Task 17 replaces it by the NFC branch's export); `pointLabel(lat: number, lon: number): string` (`toFixed(5)` joined by `", "`)
- `parseMapTo(pathname: string, search: string): NavPlace | null` — decimal degrees with a dot, in range; `label` from `?label=` (else `pointLabel`); `source` from `?source=` among `note`, `nfc`, `link` (default `link`)
- `mapToUrl(p: { lat: number; lon: number; label?: string; source?: "note" | "nfc" | "link" }): string` — `/map/to/<lat.toFixed(6)>/<lon.toFixed(6)>?label=…&source=…`
- `notePoints(notes: Note[]): NavPlace[]` — every `geolocation` entry, newest first by `params.timestamp`, label = note title (else `pointLabel`), source `note`
- `DestinationSheetComponent` props `{ place: NavPlace | null; profiles: NavProfile[]; profile: NavProfile | null; bias: Bbox | null; onPick(p: NavPlace): void; onProfile(p: NavProfile): void; onCompute(): void; onClose(): void }` — search field (submit-only and ≥ 3 chars for public; 300 ms debounce when `geocoder.live`), results with `OSM_ATTRIBUTION` under them for public, "Points des notes", "Récents"; with a place: label, straight-line distance from the current position, profile chips (configured only, last used preselected), "Calculer" (disabled without profiles, with `guidance.no_profile` and a link to `/map/navigation`). The one-time notice is `Dialog.confirm` with `geocode.public_notice` before the first public query; accepted → flag set. Offline (`GeocodeError` `network`) → `geocode.offline`, cached results and recents filtered by the query.
- Long-press: marker + sheet on the touched point; one `reverse` through the same geocoder (queue, cache, notice); failure or offline → `pointLabel`.

- [ ] **Step 1: Failing tests** — `parseMapTo("/map/to/46.5/-71.25", "?label=Chalet%20du%20lac")` → `{ lat: 46.5, lon: -71.25, label: "Chalet du lac", source: "link" }`; `"?source=note"` → `source "note"`; `"?source=evil"` → `link`; `/map/to/91/0` → null; `/map/to/abc/1` → null; no label → `"46.50000, -71.25000"`; `mapToUrl` round-trips through `parseMapTo`; `notePoints` of two notes (one with two geolocation entries) → 3 places newest first labelled by title.
- [ ] **Step 2–4:** FAIL → implement → PASS; build OK.
- [ ] **Step 5: Commit** — `[ADD] navigation: destination sheet from search, notes, map and links`.

### Task 14: Route preview, guidance panel, recording, offline resume

**Files:**
- Create: `src/services/navigation/guidanceStart.ts`, `src/components/map/navigation/route_preview_component.ts` + `.scss`, `src/components/map/navigation/guidance_panel_component.ts` + `.scss`
- Modify: `src/components/map/map_component.ts` (modes `browse | sheet | preview | guiding`, `Navigator` listeners, overlay props to the view, "Reprendre le dernier trajet"), `StartRecordingDeps` in the same file (optional `title`), `src/js/app.ts` (boot and `resume`: `syncGuidance`), i18n, catalogue `map.navigation`
- Test: `src/__tests__/guidanceStart.test.ts`, `src/__tests__/mapTrackSession.test.ts`

**Interfaces — Consumes:** T7–T13; 3a `startRecording`, `requestTrackPermissions`, `KeepAwakePlugin`. **Produces:**
- `startRecording` accepts `deps.title?: string`, used for the note title and the entry name instead of `trackTitle(now)`
- `startGuidance(d: { permissions: () => Promise<void>; navigator: Pick<NavigatorApi, "start" | "activityPermission">; store: Pick<NavigationStore, "saveRoute" | "addRecent" | "setLastProfile" | "isMuted" | "flag" | "setFlag">; route: NavRoute; endpoint: NavEndpoint; lang: Locale; record: ((title: string) => Promise<string>) | null }): Promise<{ trackEntryId: string | null; trackError: string | null }>` — order: permissions; on foot `activityPermission({ request: !flag("navigation.activity_asked") })` then `setFlag` (refusal still starts, speed model); `navigator.start`; `saveRoute("active")`, `addRecent(route.destination)`, `setLastProfile`; then `record(t("guidance.track_title", { label }))` whose failure is returned, not thrown
- `syncGuidance(d: { navigator: Pick<NavigatorApi, "status" | "setLanguage">; store: Pick<NavigationStore, "saveRoute" | "retireActive">; lang: Locale }): Promise<NavStatus>` — guiding → `saveRoute("active", status.route)` and `setLanguage`; idle → `retireActive()`
- Preview (`route_preview_component.ts`): line drawn, distance (`formatDistance`), duration, arrival (`formatEta`), steps list (`step.text`, icon), `guidance.lan_warning` when the endpoint is `http://`, checkbox "Enregistrer le trajet", "Démarrer". "Calculer" waits for a position with `acc ≤ POOR_ACCURACY_M` (`guidance.waiting_fix`), then `Navigator.route`; errors → `guidance.route_error.<RouteErrorCode>`.
- Panel (`guidance_panel_component.ts`): icon, `formatDistance(distanceToStepM)` (hidden when null), `text`, `thenText`; `guidance.estimated` / `guidance.unknown` badge; off route: `guidance.reroute_impossible` with bearing arrow and distance; bottom: remaining distance, arrival time, mute (persisted via `setMuted` on both sides), Stop, north-up toggle; `voice` unavailable → `guidance.voice_missing` + button `openTtsSettings`.
- Maps screen while guiding: position, course and `estimated` come from `progress` events; bearing = `course` when `speed > 2`, else `compass`; `routeChanged` → `saveRoute("active")` and redraw; `stateChanged` idle → `retireActive()`, back to browse; visible → `setCompass(true)` and `KeepAwakePlugin.setEnabled` per `keepAwake(profile)` (previous state restored when hidden or left), hidden → `setCompass(false)`. "Reprendre le dernier trajet" (idle, a `last` route stored) → `startGuidance` with the stored route and its profile's endpoint, no network needed.

- [ ] **Step 1: Failing tests**
  - `startGuidance`: car → `activityPermission` never called; foot first time → `{ request: true }`, second → `{ request: false }`; `navigator.start` rejecting → nothing saved, rejection propagated; `record` rejecting `already_recording` → guidance started, `trackError "already_recording"`; `record` called with `Trajet vers Chalet du lac` (fr).
  - `syncGuidance`: guiding status → `saveRoute("active", route)` and `setLanguage({ lang: "en" })`; idle → `retireActive` only.
  - `startRecording` with `title: "Trajet vers Chalet du lac"` → note title and entry name use it.
- [ ] **Step 2–4:** FAIL → implement → PASS; full `npx vitest run` PASS; build OK.
- [ ] **Device check:** typed address → preview → Démarrer; "Enregistrer le trajet" shows two notifications; airplane mode → "Reprendre le dernier trajet" guides, a wrong turn shows the way back.
- [ ] **Step 5: Commit** — `[ADD] navigation: route preview, guidance panel, offline resume`.

### Task 15: Documentation, final verification, device checklist

**Files:** `doc/NATIVE_PLUGINS.base.md` (sections `NavigatorPlugin` and `RawHttpPlugin.get`, EN and FR), `CHANGELOG.base.md` (`[Unreleased]`: "Destinations and guidance"), regenerated `.md`/`.fr.md`; `tasks/2026-12-05-navigation-device-checklist.md` in the ERPLibre root (not committed).

- [ ] **Step 1:** Plugin section: methods, events, reject codes, permissions (`ACTIVITY_RECOGNITION` optional), sealed state file, User-Agent, timeouts, cleartext rule and the `-PlanCleartext` build, headers never logged. Changelog entry.
- [ ] **Step 2:** From the ERPLibre root: `source .venv.erplibre/bin/activate && mmg --verbose --yes mobile/erplibre_home_mobile_nav/doc/NATIVE_PLUGINS.base.md && mmg --verbose --yes mobile/erplibre_home_mobile_nav/CHANGELOG.base.md`.
- [ ] **Step 3:** `npx vitest run` all PASS; `cd android && BUNDLE_SKIP_WHISPER=1 ./gradlew testDebugUnitTest assembleDebug` SUCCESS; report the APK path.
- [ ] **Step 4:** Checklist (French, checkboxes), from the spec's Success and device tests and the steps above: drive with maneuvers announced in fr and en, reroute within ~10 s of a wrong turn; walk with the screen off (steps, permission asked once, refused → speed model); mock-location GPS loss of 1 km ("Position estimée", hollow arrow, snaps back); 3 min loss → "Position inconnue"; airplane mode; service killed mid-guidance; TTS without a French voice; public Nominatim notice shown once; LAN http with each APK.
- [ ] **Step 5: Commit** the doc files — `[ADD] doc: Navigator plugin reference and guidance changelog`.

### Task 16 (after `dev/mobile_nfc` is merged): Odoo contacts as destinations

**Files:**
- Create: `src/services/navigation/partnerGeocode.ts`
- Modify: `src/services/syncService.ts` (`PARTNER_FIELDS` gains `partner_latitude`, `partner_longitude`; `OdooPartner` gains both as optional `?: number | false`, like its other fields), `src/components/map/navigation/destination_sheet_component.ts` ("Contacts Odoo" section), i18n, catalogue `map.navigation`, `CHANGELOG.base.md` (one bullet, regenerated with mmg as in Task 15)
- Test: `src/__tests__/partnerGeocode.test.ts`, `src/__tests__/syncService.test.ts`

**Interfaces — Consumes:** `SyncService.searchPartners(creds, query, limit)`, `SyncService.credentialsFrom(app, app.database)`, `appService.getApps()`, `partnerLabel` (`src/services/nfc/vcard.ts`), T9 `partner_geocode` table and `getLastApp`/`setLastApp`, T10 `Geocoder.structured`. **Produces:**
- `partnerAddress(p: OdooPartner): StructuredAddress | null` — `street`, `city`, `zip` → `postalcode`, `state_id[1]` → `state`, `country_id[1]` → `country`; null when neither street nor city
- `partnerCoordinates(p: OdooPartner): { lat: number; lon: number } | null` — both present and not both zero
- `addressHash(a: StructuredAddress): Promise<string>` — SHA-256 hex (`crypto.subtle`) of the fields joined by `\n` in a fixed order
- `class PartnerGeocodeStore { constructor(db: DatabaseService); get(server: string, database: string, partnerId: number, hash: string): Promise<NavPlace | null>; put(server, database, partnerId, hash, place: NavPlace): Promise<void> }` — key `server\ndatabase\npartnerId`; a different hash misses
- `resolvePartner(p: OdooPartner, d: { server: string; database: string; geocoder: Geocoder; store: PartnerGeocodeStore }): Promise<{ kind: "place"; place: NavPlace } | { kind: "choose"; places: NavPlace[] } | { kind: "missing" } | { kind: "none" }>` — coordinates first; else cache; else one `structured` request; one result is cached, several → `choose` (the pick is cached by the sheet), none → `none`
- Sheet: application picker (`getApps()`, last used from `getLastApp()` preselected, `setLastApp` on pick), search → `searchPartners`, pick → `resolvePartner`; `missing` → `guidance.contact_no_address`; source `contact`. Nothing is written to Odoo.

- [ ] **Step 0:** rebase `dev/mobile_nav` on the base holding both `dev/mobile_map` and `dev/mobile_nfc`; full vitest and JUnit PASS before starting.
- [ ] **Step 1: Failing tests** — `searchPartners` requests `partner_latitude`/`partner_longitude` when `fields_get` defines them and omits them otherwise; `partnerAddress` maps an invented partner (`Rue des Érables`, `Villeneuve`, zip `X0X 0X0`, state `[1, "Province-Exemple"]`, country `[2, "Pays-Exemple"]`); no street and no city → null; `partnerCoordinates` `(0, 0)` → null; `addressHash` changes with the street; `resolvePartner`: coordinates → no geocoder call; cached same hash → no call; changed street → one call; two results → `choose`.
- [ ] **Step 2–4:** FAIL → implement → PASS; build OK.
- [ ] **Step 5: Commit** — `[ADD] navigation: Odoo contacts as destinations, geocoded on the phone`.

### Task 17 (after `dev/mobile_nfc` is merged): NFC "Itinéraire" and the shared geo codec

**Files:** Modify `src/components/options/nfc/nfc_records_view_component.ts` (button "Itinéraire" beside `nfc.geo.open` in the `geo` view), `src/services/navigation/target.ts` (coordinates through `parseCoordinate` and `inRange` from `src/services/nfc/geo.ts`; `POOR_ACCURACY_M` imported from `src/services/nfc/geoFix.ts` and the local constant removed), i18n, catalogue (`map.navigation`, the NFC read node), `CHANGELOG.base.md` (one bullet, regenerated); Test `src/__tests__/navigationTarget.test.ts`.

**Interfaces — Consumes:** `RecordView` `{ kind: "geo"; uri; lat; lon; label: string | null }` (`src/services/nfc/tagSummary.ts`), `mapToUrl` (T13), `Events.ROUTER_NAVIGATION`. **Produces:** "Itinéraire" → `mapToUrl({ lat, lon, label: label ?? undefined, source: "nfc" })`; "Ouvrir dans l'app de carte" unchanged; ERPLibre never registers for `geo:`.

- [ ] **Step 1: Failing tests** — `parseMapTo` keeps every Task 13 case; `/map/to/46.5/-71.25` parses through `parseCoordinate`; `mapToUrl({ …, source: "nfc" })` round-trips with `source "nfc"`.
- [ ] **Step 2–4:** FAIL → implement → PASS; full vitest PASS; build OK.
- [ ] **Device check:** a `geo:` card read in ERPLibre offers both buttons; read outside ERPLibre it still opens the default map app.
- [ ] **Step 5: Commit** — `[ADD] navigation: route to a geographic point read from an NFC card`.
