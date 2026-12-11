# ERPLibre mobile: destinations and turn-by-turn guidance (project 3b)

**Status:** approved 2026-12-05 (user answers applied).
**Part of:** project 3 — 3a tracks (done), 3b destinations and guidance
through the user's own OSRM server (this document), 3c tracks to Odoo.
**Builds on:** 3a (`2026-12-04-erplibre-mobile-map-track-design.md`): the
Maps screen and `MapViewComponent`, `MapStore` settings, offline zones, the
`TrackRecorder` foreground service pattern and its `KeystoreJournalCipher`,
`RawHttp`, `KeepAwakePlugin`, the map-server installer (OSRM option, nginx
`/route/<car|foot|bicycle>/`) and its `todo.py` menu entry. Also the NFC
branch (`dev/mobile_nfc`): `services/nfc/geo.ts` (`parseGeoUri`,
`parseGeoInput`), `syncService.searchPartners` and the contact editor's
application picker, and the read view of a `geo:` card designed in
`2026-12-05-erplibre-mobile-nfc-write-redesign-design.md` (shows the point
and "Ouvrir dans l'app de carte"; ERPLibre never registers for `geo:`).

## Intent

The user picks a place — touched on the map, taken from a note or an NFC
card, found by address, or an Odoo contact's address — and the phone guides
them there by car, bike or on foot, on screen and by voice, through the
user's own OSRM server. Off the route, it recomputes. Without network it
keeps the last route and says it cannot recompute. When the GPS loses its
fix (tunnel, underground car park), it keeps advancing along the predicted
route from the phone's motion sensors, and says the position is estimated.

## Decided by the user

- Destinations: map touch, note point or NFC `geo:` card, address search,
  Odoo contact address (geocoded).
- Guidance visual and voice (phone TTS), recomputed when off the route.
- OSRM profiles car, bike, foot, on the user's own server.
- Without network: keep the last route, say recomputing is impossible.
- Progress estimated along the predicted route from motion, speed and
  steps. Asked "without network"; GPS works without network, so this
  design engages it on **GPS fix loss**, network or not.
- Geocoding: self-hosted Nominatim and public Nominatim (tested first).
  The installer in TODO › deploy installs Nominatim only: an earlier
  answer offered "Nominatim or Photon", the later "Nominatim only" holds.
- Engine: approach B, a native foreground service (voice screen off,
  step count).
- OSRM reached in any of four ways, per profile URL: the map server's
  OSRM, the user's own https server, http on a local network as a
  per-URL exception, an authentication header per URL (Routing client).
- The self-hosted geocoder runs on any host, standalone (Installer).
- Its access mode is asked at install: open with a per-address rate
  limit (default), shared secret header, or address allow-list.
- Geocoded Odoo contact coordinates stay on the phone, never written to
  Odoo.

## Success

- A typed address becomes a drawn route with distance, duration, steps.
- A drive announces each maneuver by voice in the app's language and
  recomputes within ~10 s of a wrong turn.
- In a 1 km tunnel the arrow keeps moving, marked "Position estimée", and
  snaps back on the first good fix.
- In airplane mode a stored route still guides; a wrong turn says the
  reroute is impossible and shows the way back to the route.

## Goals (beyond the decisions above)

- Route preview before starting; recent destinations; the driven track
  recorded into a note with 3a's recorder, on request.
- Public Nominatim as the default geocoder until the user's server exists.
- The map server menu entry asks which OSRM profiles to build.

## Non-goals

- An OSRM installer beyond what 3a ships: the user runs their own server.
- Multi-stop routes, alternatives shown side by side, avoid-tolls options.
- Downloading tiles along a route corridor (3a zones cover it by hand).
- Lane guidance, speed limits, traffic.
- Geocoding offline (no on-phone address index).
- Writing coordinates back to Odoo contacts (user decision).
- Photon, as a server or a client (see Geocoding).
- Nominatim data updates (the installer is re-run to refresh).
- iOS (as in 3a: the guidance service is Android Java).
- Units other than metric.

## Anti-goals

- **A server the user did not choose.** No default OSRM server: the public
  OSRM demo forbids this use. The only default anywhere is public Nominatim
  for geocoding, announced once before its first query.
- **Addresses or positions leaving the phone silently.** The geocoder sees
  a query only when the user searches; OSRM sees origin and destination
  only when the user asks for a route. Odoo contacts are geocoded one at a
  time when picked, never in bulk.
- **An estimate shown as a fix.** An estimated position is always labelled,
  never triggers a reroute, never enters a recorded track.
- **Breaking public Nominatim's usage policy** (see Geocoding).

## Approaches

The deciding question is where the guidance loop runs. 3a showed the
WebView loses position when the screen goes off (`visibilityChanged` stops
the watch, timers are throttled).

- **A. Guidance in the WebView, screen kept on.** All logic in TypeScript
  (Vitest), `@capacitor/geolocation` watch, `KeepAwake` while guiding, a TTS
  plugin called from JS, `DeviceMotionEvent` for motion. Smallest. Fails on
  foot with the phone in a pocket, and the step detector is not reachable
  from the WebView. *Considered, rejected.*
- **B. Native navigation service, WebView as the view.** *Chosen by the
  user.* A foreground service of type `location`
  (`NavigationService`, plugin `Navigator`) owns the route, the guidance
  engine, OSRM reroutes, TTS and dead reckoning, in plain Java classes free
  of Android types so JUnit covers them. JS chooses the destination, asks
  for the first route, draws the map and the panel from the service's
  events. Works screen off; more Java; instruction texts live in Java.
- **C. A native navigation SDK** (e.g. Ferrostar or MapLibre Navigation
  Android). Mature snapping and reroute, but a second, native map beside
  the MapLibre GL JS map of 3a, its own UI, a large dependency, and no
  dead reckoning of its own: the sensor part would still be ours.
  *Considered, rejected.*

Only B guides by voice with the screen off and reaches the step detector;
the user asked for both, which A cannot honour. "A now, B later" was also
offered and declined: it rewrites the TypeScript engine in Java.

## Design (approach B)

### Destination flow

Maps screen gains "Où aller ?" opening a destination sheet: search field,
Contacts Odoo, Points des notes, Récents. Long-press (timer on
touchstart/move/end, 600 ms, cancelled by a move over 10 px — MapLibre has
no touch long-press) drops a marker and opens the same sheet on that point,
labelled by one reverse-geocode request. Notes and NFC open
`/map/to/:lat/:lon?label=` (parsed with `parseGeoInput` rules; the router
matches the path only, the label is read from `window.location.search` as
other screens do). The existing "Ouvrir la carte" of a geolocation entry
stays external and gets its i18n key; "Itinéraire" is added beside it. On
NFC, "Itinéraire" sits beside "Ouvrir dans l'app de carte" in the card read
view; a card read outside ERPLibre still opens the default map app.

Builder calls for the sheet:
- "Points des notes" lists every geolocation entry, newest first, labelled
  by the note title.
- "Contacts Odoo" first picks the application (server and database) among
  the configured ones, as the NFC contact editor does
  (`SyncService.credentialsFrom`), last used preselected.
- The long-press reverse request is a user action (the touched point, never
  the GPS fix): same queue, cache and one-time notice as a search; offline
  or failed, the label is the coordinates.
- No profile has a URL: the sheet shows the destination, "Calculer" is
  disabled and a link opens the routing settings.

The sheet then shows the label, straight-line distance and profile chips
(only configured profiles; last used preselected). "Calculer" fetches the
route from the current fix (accuracy ≤ 100 m, `POOR_ACCURACY_M`; else it
waits for one) and shows the preview: line, distance, duration, arrival
time, steps list. "Démarrer" starts the service. "Enregistrer le trajet"
in the preview also starts the 3a recorder unchanged, in a note named
"Trajet vers <label>" (two notifications; the OS shares the GPS). Builder
call: if at "Démarrer" the fix is farther from the route start than the
off-route threshold, the service reroutes at once.

### Routing client (OSRM)

- Settings: one URL per profile (car, bike, foot); a profile without URL is
  not offered. Builder call: they are a Maps sub-screen `/map/navigation`
  ("Itinéraires et géocodage") beside Zones and Sources; every URL is
  stored with a trailing `/`. Each URL is reached in one of four ways:
  - **Map server's OSRM**: "Serveur de carte ERPLibre" fills the three
    from a base, `<base>/route/car/`, `/route/bicycle/`, `/route/foot/`,
    the installer's nginx paths, https. Builder call: the base is typed,
    prefilled from the origin and path prefix of a user source whose style
    URL contains `/styles/`.
  - **Own server**: an https URL typed per profile, validated like
    `validateSource`.
  - **http on a local network**: a per-URL checkbox, accepted only for
    RFC 1918 and loopback addresses (the rule of `isPrivateLanUrl`), with
    a warning kept under the URL and on the route preview. Android applies
    `network_security_config` inside its HTTP stack, Java's
    `HttpURLConnection` included: a native request does not escape it, and
    the file is fixed at build time and takes no address ranges. The
    default APK (cleartext denied but for loopback) therefore cannot reach
    such a URL; the exception works in the demonstration APK built with
    `-PlanCleartext`, whose system policy allows cleartext and leaves the
    check to the app, as for the SMS gateway. The plugin reports
    `NetworkSecurityPolicy.isCleartextTrafficPermitted(host)`; when false,
    the settings refuse the URL and name the build it needs. Bypassing
    the policy with a raw socket is refused.
  - **Behind authentication**: one optional header name and value per
    URL. The value is encrypted with `encryptCredential` (AES-GCM, key in
    SecureStorage) in the SQLCipher database, as server passwords are;
    shown masked, kept when the field is left empty. It is never logged,
    never put in an error message or a URL, and refused on an http URL (a
    secret in clear on a shared Wi-Fi).
- Request: `GET <url>route/v1/<driving|cycling|walking>/<lon>,<lat>;
  <lon>,<lat>?overview=full&geometries=polyline6&steps=true&
  annotations=distance,duration,speed`; reroutes add `bearings` from the
  current course. The URL, not the profile segment, selects the data.
- Native GET, User-Agent `ERPLibre-mobile/<version>`, the URL's header if
  any, connect 5 s, total 10 s; `NoRoute`, `NoSegment`… map to a message
  saying what to do.
  polyline6 (1e6, lat first) decoded in Java, handed to JS as GeoJSON.
  Builder call: the preview route also goes through the plugin (a route
  method that returns geometry and steps with their texts), so the steps
  list and the voice share one text source.
- Storage: table `nav_route` (migration like `addMapTables`): profile,
  origin, destination `{lat, lon, label, source}`, distance, duration,
  geometry, steps, created_at — the active and the last route; table
  `nav_destination` keeps the 20 most recent destinations.
- A destination off the road network: the stretch from OSRM's snapped
  end to it is drawn dashed.

### Service state (builder call)

While guiding, the service owns the active route: a reroute made with the
screen off exists only there. It keeps route, progress, profile, mute,
and the profile's URL with its header, in a private file encrypted with
3a's `KeystoreJournalCipher` (a route reveals origin and destination; a
reroute with the screen off needs the header), and is `START_STICKY`:
killed by the system, it restarts from that file, as the 3a recorder
does. JS mirrors the route into `nav_route` on each route event and, on
return to the foreground, from the plugin's status. The service cannot
read the app language (`app_lang` in `localStorage`, `fr` or `en`): JS
passes it at start and on change.

### Guidance engine (Java, pure)

- **Snap**: project each fix onto the route polyline, searching a window
  ahead of the last matched segment (a looping route never jumps to its
  other half); gives distance to the route and progress along it.
- **Announcements**, each once per maneuver, from distance to it:
  car 2 km (only above 90 km/h), 500 m, and ~8 s before at current speed;
  bike 300 m and 50 m; foot 100 m and 20 m. A maneuver closer than 100 m
  after the current one is chained ("puis à gauche"). Thresholds are
  designer's calls, tuned on device.
- **Off-route**: distance to route > max(profile threshold — car 50 m,
  bike 30 m, foot 25 m — , 1.5 × fix accuracy) on 3 consecutive fixes, or
  course opposite to the route over 5 s. Reroute at most once per 10 s;
  on failure retry after 15 s, 30 s, 60 s.
- **Arrival**: within 30 m (car) or 15 m (bike, foot) of the destination,
  or past the `arrive` maneuver: announced, service stops after 2 min or on
  Stop.
- **Texts** from `maneuver.type`, `modifier`, `exit`, `name`, `ref` in fr
  and en (OSRM sends none); one text feeds voice, panel, notification.

### Voice

Android `TextToSpeech` inside the service (a JS TTS plugin cannot speak
while the WebView sleeps): language of the app (fr-CA, then fr; en),
`AudioAttributes.USAGE_ASSISTANCE_NAVIGATION_GUIDANCE`, audio focus
`GAIN_TRANSIENT_MAY_DUCK`. No voice for the language → a message with a
button to the system TTS settings; visual guidance continues. Mute toggle
in the panel and in the notification, persisted. Manifest gains the
`TTS_SERVICE` `<queries>` entry. Builder call: no voice during a phone
call (audio mode in call); the panel and notification still update.

### Dead reckoning

- **Entry**: no fix for 3 s, or fixes worse than 30 m (3a's filter) for
  3 s. Panel and map switch to "Position estimée", arrow hollow, voice says
  it once.
- **Advance** along the route from the last snapped position by an
  estimated distance:
  - car, bike: mean GPS speed of the last 5 s of good fixes, capped at the
    segment's OSRM `speed` annotation; zero while the accelerometer
    (linear acceleration variance, no permission) says still for 3 s.
  - foot: step detector × stride, stride calibrated from GPS distance over
    steps during good fixes (default 0.7 m). Needs `ACTIVITY_RECOGNITION`
    on Android 10+ (asked once at the first foot guidance; refused → speed
    model); below Android 10 no runtime permission is needed.
- **Confidence**: radius = last accuracy + 15 % of estimated distance
  + 2 m per 10 s. Announcements continue while the radius is under the
  distance to the maneuver. Beyond 300 m or 3 min: "Position inconnue",
  progress frozen, next instruction shown without countdown.
- **Resync**: the first fix ≤ 30 m ends estimation, snapped normally (the
  off-route rule then applies).
- No vehicle speed sensor exists: the car estimate is a held speed, honest
  in a tunnel at steady pace, wrong in a jam the accelerometer misreads.

### Offline

A reroute that fails for lack of network keeps the route and shows "Hors
trajet — recalcul impossible sans réseau" with the bearing and distance to
the nearest route point. "Reprendre le dernier trajet" starts guidance from
`nav_route` without network. Network state comes from `ConnectivityManager`
in the plugin; a failed request also counts. Geocoding offline answers from
cache and Récents only. Tiles: 3a zones.

### Map and panel

`MapViewComponent` gains: long-press callback, destination marker,
next-maneuver point, a route layer distinct from tracks (casing, travelled
part dimmed, dashed end stretch), heading-up follow (bearing from GPS course
above 2 m/s, compass below; north-up toggle). Builder call: the compass
bearing comes in the service's position events (rotation vector sensor,
only while the guidance screen is visible), not from the WebView. Panel:
maneuver icon, distance (metric), street; bottom: remaining distance,
arrival time, mute, Stop. Screen kept on (`KeepAwakePlugin`) while the
guidance screen is visible, default on for car and bike, off for foot.

### Geocoding

One interface `Geocoder { search(q, {lang, bias, limit}); structured(addr);
reverse(lat, lon) }` returning `Place {lat, lon, label, detail, provider,
osmType, osmId}`. One provider, **Nominatim**, self-hosted or public:
`/search?format=jsonv2`, also structured (`street`, `city`, `postalcode`,
`country`), `/reverse`.

User decision: no Photon client either. With
no Photon server installed, it would be a provider, its parsing and its
tests that nothing exercises; the interface lets one be added later.

Settings screen "Géocodage": self-hosted or public, URL (https, example
`https://geocode.example.org/`), the optional secret header of the
server's access mode (stored and handled as an OSRM header), optional
country codes. Requests go through `RawHttp.get(url, headers)` (new;
RawHttp is POST-only) so the User-Agent is set natively:
`ERPLibre-mobile/<version>`, no user or organisation in it. Bias is the
visible map area, never the GPS fix.

Public Nominatim policy, enforced in code: one request in flight and 1 s
between requests (queue), search only on submit (min. 3 characters),
cache `geocode_cache` (provider, query, lang → result, 30 days, 500 rows),
"© OpenStreetMap contributors (ODbL)" under results, a one-time notice
that queries go to the OpenStreetMap Foundation's public server. A
self-hosted server allows search-as-you-type (300 ms debounce).

### Odoo contacts

`searchPartners` (NFC branch) gains `partner_latitude`/`partner_longitude`
in its wanted fields; its `fields_get` filter already drops them where
`base_geolocalize` is absent. Non-zero coordinates are used as is.
Otherwise the picked contact's address is geocoded (structured), once, and
cached on the phone only (user decision: nothing is written to Odoo, no
write right is needed), keyed by server, database, partner id and an
address hash;
a changed address geocodes again. Several results → the user picks.
Builder call: the structured query uses `street`, `city`, `zip` →
`postalcode`, `state_id` → `state`, `country_id` → `country` (names as
Odoo returns them); a contact with neither street nor city is not geocoded
and the sheet says its address is missing.

### Installer (ERPLibre repo)

`script/install/install_geocoder.sh` (root, `set -e`, French comments,
same helpers as `install_map_server.sh`, https-only downloads) installs
Nominatim on any host, standalone. Inputs mirror the map server's:
`GEO_PBF_URL`, `GEO_NAME`, `GEO_BASE_URL` (may carry a path prefix),
`GEO_PORT` (default 8444, never the map server's 8443),
`GEO_CERT_FILE`/`GEO_KEY_FILE` or `GEO_BEHIND_PROXY=1`, and without either
it stops before writing anything, as the map server does. It installs
nginx if absent, writes its own site
`/etc/nginx/conf.d/erplibre-geocoder.conf` and downloads its own extract
under `/var/lib/erplibre-geocoder/<name>/`.

On a host that already runs the map server, it reuses without requiring:
nginx is already there; without `GEO_PBF_URL` it imports the map's
extract `/var/lib/erplibre-map/<name>/<name>.osm.pbf` if present; the
menu proposes the certificate paths read from the map's nginx site. The
map server's files are never modified. A re-run replaces the served data
only once complete: the import goes into a new volume and container,
swapped on success.

- Nominatim: Docker image pinned by digest, import of the pbf, container
  on `127.0.0.1:8088`, `--restart unless-stopped`; nginx alone is exposed.
- Access mode `GEO_ACCESS`, asked at install:
  - `open` (default): `limit_req` per client address (designer's call:
    5 r/s, burst 10), 429 beyond. The app sends no secret.
  - `secret`: nginx answers 403 unless the request carries the header
    `X-Geocoder-Key` with `GEO_SECRET` (32 random bytes, base64url,
    generated when absent, printed once at the end); the rate limit still
    applies. The site file is root-only, `0600`. The app's "Géocodage"
    settings take the header and store it encrypted.
  - `allowlist`: `allow` for each address or range of `GEO_ALLOW`, `deny
    all`. A phone on mobile data is refused, unless through a VPN ending
    in an allowed network.
- Sizing checked before import, refusing when short: ≈ 2 GB RAM and disk
  10–20× the pbf (extract under 1 GB). Ratios to confirm on a test
  import. Prints the URL to paste in the app.

`todo.py`: "Deploy - Install geocoder (Nominatim)" right after the map
server entry, bilingual, prompts name, pbf URL (blank reuses the map's
extract when found), base URL, port, certificate or proxy, access mode
and its secret or address list; the later entries shift by one (tests
hardcoding indices follow). The map server entry, which today only asks
"Install OSRM routing (y/N)", gains an `OSRM_PROFILES` prompt when OSRM is
chosen, defaulting to `car bicycle foot` (the script's own default stays
`car foot`; each profile is a full OSRM dataset in memory).

## Constraints

- Permissions: location, `FOREGROUND_SERVICE_LOCATION` (present),
  `ACTIVITY_RECOGNITION` (new, optional). The service starts while the app
  is visible: no background location. GPS provider at 1 s, as in 3a.
- Battery: GPS and service only while guiding; accelerometer at
  `SENSOR_DELAY_NORMAL`; step detector only on foot.
- https for every server URL, but the per-URL local network exception
  for OSRM; MapLibre data outside Owl reactivity. Headers and secrets
  never in a log, an error message or a URL.
- fr/en strings, feature catalogue nodes, `doc/NATIVE_PLUGINS.base.md` and
  CHANGELOG through `.base.md`; no identifying data, examples on
  example.org.
- App branch from `dev/mobile_map`; the NFC button lands once
  `dev/mobile_nfc` and `dev/mobile_map` are both merged. Builder call:
  `searchPartners` and the NFC read view exist only on `dev/mobile_nfc`,
  so "Contacts Odoo" and the NFC "Itinéraire" are the plan's last tasks,
  started once that branch is merged; everything else needs only
  `dev/mobile_map`.

## Tests

- Vitest: Nominatim parsing, throttle, cache TTL, partner query, URL
  validation (LAN exception, header refused on http), header encrypted
  at rest, `/map/to/` parsing, long-press timer.
- JUnit: polyline6, snapping on a looping route, announcement schedule,
  off-route debounce, arrival, fr/en texts, dead reckoning, resync.
- Python: geocoder installer (standalone, reuse of the map's extract,
  the three access modes rendered in nginx) and menu, like the map
  server's tests.
- Device: drive, walk screen off, mock-location GPS loss, airplane mode.

## Left to the builder

- Plugin methods, event payloads, Java class split; where texts live.
- Icons, colours and layout of the panel and route layer.
- The Nominatim image pinned, once verified.
