# ERPLibre map server installer (3a, server side) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `todo.py` menu entry that installs, on a Linux host, a vector tile server for one region whose style the mobile app accepts as a map source, with OSRM (car and foot) as an option.

**Architecture:** Planetiler builds one PMTiles file (OpenMapTiles schema) from a Geofabrik `.osm.pbf` extract; Martin serves it as XYZ tiles + TileJSON (config `base_path: /tiles`); nginx fronts everything over HTTPS with CORS and range requests, and serves a MapLibre style derived from OpenFreeMap's "liberty" (same schema as the app's default source) rewritten to local URLs. OSRM runs in Docker behind the same nginx. The decisions live in small testable units: a Python style rewriter and shell functions extracted by the tests, as `test/test_install_ntfy.py` does.

**Tech Stack:** Bash (`set -e`), Python 3 stdlib, Planetiler (Java 21), Martin (single binary), nginx, Docker (`ghcr.io/project-osrm/osrm-backend`), `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-04-erplibre-mobile-map-track-design.md` § "Server installer". Repo: ERPLibre root, branch `dev/mobile_map`.

## Global Constraints

- Pattern to follow: `script/install/install_ntfy.sh` (env-var inputs, header comment of defaults and why) and its menu in `script/todo/todo.py` (~l.1929 entry, ~l.3060-3090 handler), strings in `script/todo/todo_i18n.py`.
- The app only accepts `https://` sources: the installer serves HTTPS with `MAP_CERT_FILE`/`MAP_KEY_FILE`, or runs behind an existing TLS reverse proxy (`MAP_BEHIND_PROXY=1`); without either it stops with a message saying why.
- Inputs: `MAP_PBF_URL` (Geofabrik extract URL), `MAP_NAME` (`[a-z0-9_-]+`), `MAP_BASE_URL` (public https base), `MAP_PORT` (default 8443), `MAP_WITH_OSRM` (`0`/`1`, default `0`), `OSRM_PROFILES` (default `car foot`).
- Layout: data in `/var/lib/erplibre-map/<name>/`, web root `/var/www/erplibre-map/`, Martin on `127.0.0.1:3000`, OSRM car on `127.0.0.1:5000`, foot on `127.0.0.1:5001`.
- URLs exposed: `<base>/styles/<name>.json`, `<base>/tiles/<name>` (TileJSON) and `/{z}/{x}/{y}`, `<base>/fonts/{fontstack}/{range}.pbf`, `<base>/sprites/...`, `<base>/route/car/...`, `<base>/route/foot/...`.
- Idempotent: re-running rebuilds tiles and rewrites configs without duplicating units.
- Comments and commits per ERPLibre rules (`.claude/rules/04-code-conventions.md`): nothing identifying; `example.org` in tests; bilingual commit, `Assisted-by:` only.

## Review Focus

1. **`MAP_BASE_URL` with a trailing slash or a path prefix** → generated URLs have exactly one `/` between parts. Test in Task 1.
2. **A style whose layers use font stacks absent from the downloaded fonts** → the rewriter reports them instead of publishing a style that renders without labels. Test in Task 1.
3. **Re-run after a failed build** → the previous PMTiles keeps serving until the new one is complete (build to a temp file, then atomic rename). Test in Task 2.
4. **`MAP_NAME` with `/` or `..`** → refused before any file is written. Test in Task 2.
5. **OSRM off** → no `/route/` location in nginx and no Docker requirement. Test in Task 2.

---

### Task 1: Style rewriter

**Files:** Create `script/install/map_style_rewrite.py`; Test `test/test_map_style_rewrite.py`

**Interfaces — Produces:** `rewrite_style(style: dict, base_url: str, name: str) -> dict` — `sources.openmaptiles.url` → `<base>/tiles/<name>`, `glyphs` → `<base>/fonts/{fontstack}/{range}.pbf`, `sprite` → `<base>/sprites/<name>`; other sources dropped with their layers. `font_stacks(style: dict) -> list[str]` — sorted distinct `text-font` stacks of the layers. CLI: `python3 map_style_rewrite.py <in.json> <out.json> <base_url> <name> [--fonts-dir DIR]` exits 2 listing missing font stacks when `--fonts-dir` lacks one.

- [ ] **Step 1: Failing tests** — rewrite of a minimal style (one vector source, one symbol layer with `text-font ["Noto Sans Regular"]`, one raster source + layer) gives the three local URLs and drops the raster pair; base `https://example.org/map/` and `https://example.org/map` give identical URLs; `font_stacks` returns `["Noto Sans Regular"]`; CLI with a fonts dir missing that stack exits 2 and names it.
- [ ] **Step 2–4:** `.venv.erplibre/bin/python -m unittest test.test_map_style_rewrite` FAIL → implement → PASS.
- [ ] **Step 5: Commit** — `[ADD] map server: MapLibre style rewriter to local URLs`.

### Task 2: Installer script

**Files:** Create `script/install/install_map_server.sh`; Test `test/test_install_map_server.py`

**Interfaces — Produces (shell functions the tests extract):** `validate_inputs` (name pattern, https base, TLS or proxy, exits non-zero with a message), `render_nginx_conf` (prints the site config from env: CORS `Access-Control-Allow-Origin *`, `Range` allowed, `/tiles/` → Martin, `/styles/`, `/fonts/` (downloaded glyph ranges) and `/sprites/` static, `/route/<profile>/` → OSRM only when `MAP_WITH_OSRM=1`), `render_martin_unit`, `publish_pmtiles <tmp> <final>` (`mv -f` atomic, only when `<tmp>` non-empty).
Main flow: packages (Java 21, nginx, curl; Docker only with OSRM) → download `.osm.pbf` → Planetiler (`--download --output=<tmp>.pmtiles`) → `publish_pmtiles` → Martin binary + unit → style from `https://tiles.openfreemap.org/styles/liberty` through `map_style_rewrite.py`, fonts and sprites fetched from that style's own `glyphs`/`sprite` URLs for `font_stacks` ranges `0-255`,`256-511` → nginx site → OSRM (`osrm-extract`, `osrm-partition`, `osrm-customize`, `osrm-routed --algorithm mld` per profile, `--restart unless-stopped`) → print the style URL to paste in the app.

- [ ] **Step 1: Failing tests** (extraction like `test/test_install_ntfy.py`): `validate_inputs` refuses `MAP_NAME="../x"`, `http://` base without proxy, no cert and no proxy; accepts a valid set. `render_nginx_conf` with OSRM off has no `/route/`; on has `/route/car/` → `127.0.0.1:5000` and `/route/foot/` → `5001`; both have the CORS header. `publish_pmtiles` with an empty temp leaves the old file intact; with content replaces it.
- [ ] **Step 2–4:** `.venv.erplibre/bin/python -m unittest test.test_install_map_server` FAIL → implement → PASS; `bash -n script/install/install_map_server.sh` clean.
- [ ] **Step 5: Commit** — `[ADD] map server: installer for vector tiles and optional OSRM`.

### Task 3: `todo.py` menu entry

**Files:** Modify `script/todo/todo.py` (entry after "Deploy - Install NTFY notification server" ~l.1929, handler `_deploy_map_server` beside the NTFY one), `script/todo/todo_i18n.py`; Test: the existing todo menu test that covers the deploy entries (find it with `grep -rl "Install NTFY" test/`), extended for the new entry.

**Interfaces — Consumes:** Task 2 env inputs. **Produces:** menu label `"Deploy - Install map server (tiles, OSRM)"` (fr `"🗺️ Déployer - Installer le serveur de cartes (tuiles, OSRM)"`, en `"🗺️ Deploy - Install map server (tiles, OSRM)"`); handler prompts region URL, name (default `region`), base URL, port, TLS cert/key or proxy, OSRM y/N; prints and runs `sudo <ENV…> bash install_map_server.sh` with `exec_command_live`, like NTFY.

- [ ] **Step 1: Failing test** — the menu lists the new entry; `_deploy_map_server` with mocked `input` builds the expected `sudo MAP_…=… bash …/install_map_server.sh` command (OSRM `y` → `MAP_WITH_OSRM=1`).
- [ ] **Step 2–4:** run the test FAIL → implement (keys in both languages) → PASS; `make format` clean on the touched files.
- [ ] **Step 5: Commit** — `[ADD] todo: deploy menu installs the map server`.
