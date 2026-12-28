# ERPLibre geocoder installer and OSRM profiles prompt (3b, server side) — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A `todo.py` Deploy entry that installs a standalone Nominatim geocoder on any Debian/Ubuntu host behind its own HTTPS nginx site, with an access mode chosen at install, and a map server entry that asks which OSRM profiles to build.

**Architecture:** `script/install/install_geocoder.sh` mirrors `install_map_server.sh`: env-var inputs checked before any write, decisions in small shell functions that the unit tests extract and play in a sandbox with `docker`, `nginx`, `systemctl`, `sleep` and `ss` stubbed. Nominatim runs in Docker (`mediagis/nominatim`, pinned by digest); a re-run imports into a new volume and a new container and swaps them in only once the import is complete and the new container answers. A `GeocoderMenuMixin` holds the menu handler and two pure helpers that read the map server's files (extract, certificate) without ever writing them.

**Tech Stack:** Bash (`set -e`), Python 3 stdlib (`ipaddress`), nginx (`limit_req`, `map`, `allow/deny`, `realip`), Docker, `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-05-erplibre-mobile-navigation-design.md` § "Installer (ERPLibre repo)" and § "Constraints". Repo: ERPLibre root, worktree branch `dev/mobile_nav` (based on `dev/mobile_map`). The app side is a separate plan.

## Global Constraints

- Pattern to follow: `script/install/install_map_server.sh` and `test/test_install_map_server.py` (header comment listing inputs and "Les défauts de ce script, et pourquoi", `validate_inputs` before `check_root`, `telecharger()` as the only `curl`, `configure_nginx` with `nginx -t` rollback; tests extract one function with `extraire_fonction(nom)` and run it with `jouer(fonctions, appel, env)`). The map script and its runtime files are **not modified**, except by Task 7, which adds the same `.md5` check to its extract download; `public_host`, `public_path`, `public_base`, `telecharger`, `check_root` are copied, because the tests extract functions from a single file.
- Extraction constraint: `extraire_fonction` cuts a function at the first line that is exactly `}`. Inside a function body (heredocs included) no line may be a bare `}` at column 0: close blocks of rendered configs with an indented `}` or `echo "}"`, as `render_nginx_conf` of the map script does.
- Script comments in French, under `.claude/rules/04-code-conventions.md`: say how the code works, nothing identifying. Test values are invented or documentation ranges: `example.org`, `192.0.2.0/24`, `198.51.100.0/24`, `2001:db8::/32`.
- Inputs (env), exact names and defaults: `GEO_PBF_URL` (https `.osm.pbf`, optional when the map's extract exists), `GEO_NAME` (`[a-z0-9_-]+`, default `region`), `GEO_BASE_URL` (https, may carry a path prefix, required), `GEO_PORT` (default `8444`), `GEO_CERT_FILE`/`GEO_KEY_FILE` or `GEO_BEHIND_PROXY=1`, `GEO_PROXY_FROM` (only with the proxy; default `127.0.0.1`), `GEO_ACCESS` (`open` default, `secret`, `allowlist`), `GEO_SECRET` (optional), `GEO_ALLOW` (required for `allowlist`).
- Layout, one geocoder per host: data `/var/lib/erplibre-geocoder/<name>/<name>.osm.pbf`; nginx site `/etc/nginx/conf.d/erplibre-geocoder.conf` mode `0600`; secret `/etc/erplibre-geocoder/secret` mode `0600` (dir `0700`); serving container `erplibre-geocoder` on `127.0.0.1:8088` → `8080`, `--restart unless-stopped`; import container `erplibre-geocoder-import`; during a swap the old one is `erplibre-geocoder-precedent`; volumes `erplibre-geocoder-<name>-<UTC %Y%m%d%H%M%S>` mounted on `/var/lib/postgresql/16/main`.
- Map server paths, read only: `/var/lib/erplibre-map/<name>/<name>.osm.pbf` (mounted `:ro` into the import container, never copied, linked or moved), `/etc/nginx/conf.d/erplibre-map.conf` (its `listen` port and `ssl_certificate*` lines).
- Image: `NOMINATIM_IMAGE="mediagis/nominatim:5.3.3@sha256:168c30e20fbba0c2e8199fca7a8aa2640e8cc1a62f8b05b1958897796fdb38f1"` (Docker Hub digest of tag `5.3.3`). Import env: `PBF_PATH=/nominatim/data.osm.pbf`, `IMPORT_WIKIPEDIA=false` (the container downloads nothing), `NOMINATIM_PASSWORD` passed by name only (`-e NOMINATIM_PASSWORD`, value in the docker CLI's environment, never in argv), `--shm-size=1g`. Completion marker: `/var/lib/postgresql/16/main/import-finished`.
- Access modes in nginx: rate limit in **all three** modes, `limit_req_zone $binary_remote_addr zone=erplibre_geocoder:10m rate=5r/s;`, `limit_req zone=erplibre_geocoder burst=10 nodelay;`, `limit_req_status 429;`. `secret`: header `X-Geocoder-Key`, compared through an http-level `map $http_x_geocoder_key $erplibre_geocoder_refus { default 1; "~^<secret>$" 0; }`, `return 403` when refused. The key is an anchored regex, not a plain string: regex keys are not hashed, so a 32-128 character secret fits (a plain key over 46 characters fails `nginx -t` with the default `map_hash_bucket_size`), and `~` makes the match case-sensitive. `allowlist`: one `allow <net>;` per entry, then `deny all;`.
- Exposed: exact locations `<prefix>/search`, `<prefix>/reverse`, `<prefix>/status` → `http://127.0.0.1:8088/<same>`; `location / { return 404; }`. No CORS headers (the app calls natively through `RawHttp.get`).
- Secret: 32 random bytes, base64url without padding (43 chars); accepted when typed if it matches `^[A-Za-z0-9_-]{32,128}$`. Never in an error message, a URL, the menu's printed command or `argv`. Printed once at the end, only when generated, as the line `GEO_SECRET=<value>` (which `redact_secrets` masks in TODO's display and session log), followed by `sudo cat /etc/erplibre-geocoder/secret` to read it again.
- Sizing before import: `GEO_MIN_RAM_KB=1945600` (1900 MiB: a nominal 2 GB host passes), free space on Docker's root dir ≥ `GEO_DISK_RATIO=20` × pbf size. Above 1 GiB of pbf, a warning says the ratio was set for extracts under 1 GB. Both values are to be confirmed on a test import (Task 6).
- Extract integrity (user decision): a downloaded `.osm.pbf` is checked against the `.md5` the provider publishes next to it (`<url>.md5`, Geofabrik format `<32 hex>  <file name>`). Fetched BEFORE the extract; a mismatch retries the pair once (a `-latest` extract may be replaced between the two downloads), then dies and keeps the previous extract. No `.md5` (HTTP error, or a body whose first field is not 32 hex digits) → a log line saying integrity is not checked, and the install continues.
- Unit tests: no network, no Docker, no root, seconds each; all under `test/`. Nothing in this plan creates a machine; the real import of Task 6 is a manual check, recorded in `tasks/`, never committed. A VM-driving test would belong in `long_test/`.
- Python venv: the worktree has none. Once per worktree: `ln -s <main checkout>/.venv.erplibre .venv.erplibre` (untracked, never added). Run tests with `./script/test/run_unit_test.sh <files>` from the worktree root.
- Commits: `git config core.hooksPath script/git/hooks` once; `[TAG] scope: subject` in English ≤ 72 chars; body ≤ 8 lines per language saying what the code now does and refuses; `--- FR ---` then the French subject under the same tag and the French body; trailer `Assisted-by: <model>` only — no `Co-authored-by:` for an AI, no session trailer. Name files in `git add`, never `-A`. `make format` and `python3 script/analyse/check_comment_hygiene.py --staged` before each commit.

## Designer calls (beyond the spec, flagged for review)

- `GEO_PROXY_FROM`: behind a TLS proxy nginx would see the proxy's address, which breaks the per-address limit and the allow-list; `set_real_ip_from` + `real_ip_header X-Forwarded-For; real_ip_recursive on;` restore the client's.
- Only `/search`, `/reverse`, `/status` are proxied: the app uses the first two, the third checks the server.
- The secret is kept in `/etc/erplibre-geocoder/secret` so a re-run without `GEO_SECRET` keeps it; regenerating would lock out every configured phone. Leaving `secret` mode deletes the file.
- `GEO_PORT` refuses `8443`, the map site's `listen` port and `8088`; the swap needs `127.0.0.1:8088` free or held by `erplibre-geocoder`.
- The swap restarts the server for the time Nominatim needs to start on the new volume (tens of seconds); the old data serves until the new import is complete, and comes back if the new container does not answer.

## Review Focus

1. **Re-run in `secret` mode without `GEO_SECRET`** → the saved secret is reused, phones keep working; nothing is printed. Test in Task 3.
2. **Behind a TLS proxy** → limit and allow-list apply to the client address, not the proxy's. Test in Task 3.
3. **Re-run whose import fails, or whose new container never answers** → the previous geocoder serves again and the new container and volume are removed. Tests in Task 4.
4. **`GEO_PORT` colliding with the map server, or `127.0.0.1:8088` held by another service (an Asterisk ARI listens on 8088 by default)** → refused before the multi-hour import. Tests in Tasks 2 and 4.
5. **`GEO_BASE_URL`, `GEO_ALLOW` or `GEO_SECRET` carrying `;`, `{`, a quote or a newline** → refused before any write: each lands in the nginx site. Test in Task 2.

---

### Task 1: Map server menu asks for the OSRM profiles

**Files:**
- Modify: `script/todo/todo.py` (`_deploy_map_server`, after the `Install OSRM routing (y/N)` answer, ~l.3132)
- Modify: `script/todo/todo_i18n.py` (next to `"Install OSRM routing (y/N): "`, ~l.6844)
- Test: `test/test_deploy_map_server_menu.py`

**Interfaces:**
- Consumes: `install_map_server.sh` already accepts `OSRM_PROFILES` (`car`, `foot`, `bicycle`; its own default `car foot` stays).
- Produces: `OSRM_PROFILES` in the command when OSRM is chosen; absent otherwise.

- [ ] **Step 1: Update and add tests**

`test_command_with_cert_and_osrm`: append `""` to the answers; the expected env gains `"OSRM_PROFILES": "car bicycle foot"`.

```python
def test_osrm_profiles_typed_are_kept(self):
    commande, _ = run_handler([
        "https://download.example.org/zone-latest.osm.pbf", "", "https://cartes.example.org:8443",
        "", "/etc/ssl/c.crt", "/etc/ssl/c.key", "y", "  car   foot ",
    ])
    env = dict(m.split("=", 1) for m in shlex.split(commande)[1:-2])
    self.assertEqual("car foot", env["OSRM_PROFILES"])

def test_profiles_label_in_both_languages(self):
    entree = todo_i18n.TRANSLATIONS["OSRM profiles among car, bicycle, foot (default: car bicycle foot): "]
    self.assertEqual("Profils OSRM parmi car, bicycle, foot (défaut : car bicycle foot) : ", entree["fr"])
```

`test_behind_proxy_without_osrm`: add `self.assertNotIn("OSRM_PROFILES", env)`.

- [ ] **Step 2: Run, expect FAIL** — `./script/test/run_unit_test.sh test/test_deploy_map_server_menu.py`: `StopIteration` from `input` / missing key.

- [ ] **Step 3: Implement**

When OSRM is yes: print `t("Each OSRM profile holds its own routing data in memory.")` (fr `"Chaque profil OSRM garde ses propres données d'itinéraires en mémoire."`), then `env["OSRM_PROFILES"] = " ".join(input(t(<key>)).split()) or "car bicycle foot"`. No validation here: the script refuses an unknown profile.

- [ ] **Step 4: Run, expect PASS**; `make format`.

- [ ] **Step 5: Commit**

```bash
git add script/todo/todo.py script/todo/todo_i18n.py test/test_deploy_map_server_menu.py
git commit   # [IMP] todo: map server menu asks which OSRM profiles to build
             # --- FR --- [IMP] todo: le menu du serveur de cartes demande les profils OSRM
```

Body: OSRM yes asks for the profiles, default `car bicycle foot`; the script's own default stays `car foot`; each profile is a full dataset in memory.

### Task 2: Installer inputs, validation and sizing

**Files:**
- Create: `script/install/install_geocoder.sh` (header, constants, tools, validation, sizing; no `main` yet)
- Test: `test/test_install_geocoder.py` (harness copied from `test/test_install_map_server.py`: `SCRIPT`, `ENTETE`, `extraire_fonction`, `jouer` — `jouer` also deletes inherited `GEO_*` variables)

**Interfaces — Produces (shell functions, all extracted by the tests):**
- `log`, `die` (prefix `[GEO]`), `telecharger` (verbatim copy), `check_root`, `public_host`, `public_path`, `public_base` (copies, reading `GEO_BASE_URL`).
- `map_server_port` → the first `listen <n>` of `${MAP_NGINX_CONF}`, empty when the file is absent.
- `normalize_networks "<list>"` → space- or comma-separated addresses/ranges, printed normalized and space-separated through `python3 -I` and `ipaddress.ip_network(e, strict=False)`; exit 1 naming the bad entry; empty list → exit 1.
- `resolve_pbf` → `${GEO_DATA_ROOT}/${GEO_NAME}/${GEO_NAME}.osm.pbf` when `GEO_PBF_URL` is set; else `${MAP_DATA_ROOT}/${GEO_NAME}/${GEO_NAME}.osm.pbf` when non-empty; else return 1.
- `validate_inputs` (needs `map_server_port`, `normalize_networks`, `resolve_pbf`): name pattern; `GEO_PBF_URL` empty or `https://?*.osm.pbf`; `GEO_BASE_URL` matches `^https://[A-Za-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._~/-]*)?$`; `GEO_PORT` in 1–65535 and not `8443`, not `8088`, not `map_server_port`; `GEO_BEHIND_PROXY` 0/1; cert and key present unless proxy; `GEO_PROXY_FROM` normalized when proxy; `GEO_ACCESS` in `open secret allowlist`; `GEO_ALLOW` normalized when `allowlist`; `GEO_SECRET` empty or `^[A-Za-z0-9_-]{32,128}$` (the message never echoes it); `resolve_pbf` succeeds. Normalized lists are written back into `GEO_ALLOW` and `GEO_PROXY_FROM`.
- `check_sizing <pbf_bytes> <mem_kb> <avail_kb>`: dies naming « mémoire » or « disque » with needed and available sizes; warns above 1 GiB of pbf.

- [ ] **Step 1: Write the failing tests** (`setUp` writes dummy cert/key, a map conf and a map extract in a temp dir; `_valide(**changements)` passes `MAP_NGINX_CONF`, `MAP_DATA_ROOT`, `GEO_DATA_ROOT` pointing into it)

```python
class TestValidateInputs(unittest.TestCase):
    def test_un_jeu_valide_passe(self): ...                      # returncode 0
    def test_sans_extrait_reutilise_celui_de_la_carte(self):
        # GEO_PBF_URL="" with <map root>/region/region.osm.pbf present → 0
    def test_sans_url_ni_extrait_de_carte_est_refuse(self):
        # GEO_PBF_URL="" and map extract absent → != 0, "GEO_PBF_URL" in stderr
    def test_un_extrait_http_est_refuse(self): ...
    def test_un_nom_qui_remonte_l_arborescence_est_refuse(self):  # "../x", "a/b", "Region", ""
    def test_le_port_de_la_carte_est_refuse(self):
        # map conf "listen 9443 ssl;" → GEO_PORT 9443 refused; 8443 and 8088 refused without map conf
    def test_une_base_qui_injecte_dans_nginx_est_refusee(self):
        for base in ("http://geo.example.org", "https://geo.example.org/a;b",
                     "https://geo.example.org/{x}", "https://geo.example.org/a\nb",
                     "https://geo.example.org/a'b"):
            ...  # != 0, "GEO_BASE_URL" in stderr
    def test_ni_certificat_ni_proxy_est_refuse(self): ...         # "GEO_BEHIND_PROXY" in stderr
    def test_un_mode_d_acces_inconnu_est_refuse(self): ...        # GEO_ACCESS="ferme"
    def test_liste_d_adresses_vide_ou_invalide_refusee(self):
        # allowlist with "", "example.org", "192.0.2.0/24;deny" → != 0
    def test_un_secret_mal_forme_est_refuse_sans_etre_repete(self):
        valeur = "court;" + "x" * 40
        fait = self._valide(GEO_ACCESS="secret", GEO_SECRET=valeur)
        self.assertNotEqual(fait.returncode, 0)
        self.assertNotIn(valeur, fait.stderr + fait.stdout)

class TestNormalizeNetworks(unittest.TestCase):
    def test_adresses_et_plages_normalisees(self):
        # "192.0.2.10 198.51.100.0/24,2001:db8::/32" → "192.0.2.10/32 198.51.100.0/24 2001:db8::/32"

class TestCheckSizing(unittest.TestCase):
    MIO, GIO_KO = 1024 * 1024, 1024 * 1024
    def test_assez_de_memoire_et_de_disque_passe(self):     # pbf 100 MiB, mem 2 GiB, free 3 GiB → 0
    def test_disque_court_est_refuse(self):                 # free 1.5 GiB → != 0, "disque" in stderr
    def test_memoire_courte_est_refusee(self):              # mem 1 GiB → != 0, "mémoire" in stderr

class TestTelecharger(unittest.TestCase):
    def test_un_schema_autre_que_https_est_refuse_par_curl(self): ...  # as the map test
    def test_aucun_curl_hors_de_telecharger(self):
        # as the map test, but lines containing "docker exec" are excluded:
        # the readiness probe runs curl INSIDE the container (Task 4)

class TestSyntaxe(unittest.TestCase):
    def test_bash_n(self): ...
```

- [ ] **Step 2: Run, expect FAIL** — `./script/test/run_unit_test.sh test/test_install_geocoder.py`: file absent.

- [ ] **Step 3: Implement** the header (inputs, usage with `geo.exemple.org`, "Les défauts de ce script, et pourquoi": https mandatory, https-only downloads, map files only read, one geocoder per host, rate limit in every mode, swap only once complete), the constants of Global Constraints, and the functions above. `set -e`; `validate_inputs` dies `"python3 est requis pour vérifier GEO_ALLOW et GEO_PROXY_FROM."` when `python3` is absent and a list must be checked.

- [ ] **Step 4: Run, expect PASS**; `bash -n script/install/install_geocoder.sh`; `make format`.

- [ ] **Step 5: Commit**

```bash
git add script/install/install_geocoder.sh test/test_install_geocoder.py
git commit   # [ADD] geocoder: installer inputs, validation and sizing check
             # --- FR --- [ADD] geocoder: entrées, validation et dimensionnement de l'installateur
```

### Task 3: nginx site, access modes and the shared secret

**Files:**
- Modify: `script/install/install_geocoder.sh`
- Test: `test/test_install_geocoder.py`

**Interfaces:**
- Consumes: Task 2's `public_host`, `public_path`, normalized `GEO_ALLOW` / `GEO_PROXY_FROM`.
- Produces:
  - `generate_secret` → 43 chars `[A-Za-z0-9_-]` (`head -c 32 /dev/urandom | base64 -w0 | tr '+/' '-_' | tr -d '='`).
  - `resolve_secret` → sets `GEO_SECRET` and `SECRET_ETAT` ∈ `fourni` (from env), `conserve` (from a valid `${GEO_SECRET_FILE}`), `genere`.
  - `save_secret` → writes `${GEO_SECRET_FILE}` `0600` (dir `0700`) through `.part` + `mv`; in a mode other than `secret`, `forget_secret` removes the file.
  - `render_nginx_conf` → prints the site: http-level `limit_req_zone`, the `map` in `secret` mode; one `server` with `listen ${GEO_PORT} ssl;` + `ssl_certificate*` or behind a proxy `listen ${GEO_PORT};` when a normalised `GEO_PROXY_FROM` entry is not loopback, else `listen 127.0.0.1:${GEO_PORT};` and/or `listen [::1]:${GEO_PORT};` (entries in `127.0.0.0/8`, `::1/128`), + `set_real_ip_from` per `GEO_PROXY_FROM` entry, `real_ip_header X-Forwarded-For;`, `real_ip_recursive on;`; `limit_req` and `limit_req_status 429`; `if ($erplibre_geocoder_refus) { return 403; }` in `secret` mode; `allow …; deny all;` in `allowlist` mode; the three exact locations and the 404 catch-all.
  - `configure_nginx` → `(umask 077; render_nginx_conf >"${GEO_NGINX_CONF}.part")`, `mv -f`, `nginx -t` with rollback to the previous file (or removal), `systemctl enable nginx`, then `systemctl reload-or-restart nginx` when `GEO_PORT` has no listener, or when the site's `listen` lines equal the previous site's and each already listens on its exact address; else `systemctl restart nginx`: a reload cannot bind a loopback address while a wildcard socket on the same port still listens, or the reverse, and keeps the old site without an error. Then `ss -ltnH` must show each listen address (`0.0.0.0:P` or `*:P` for `listen P`, the exact address otherwise). After a restart no old socket survives, so a wildcard of the same family (`0.0.0.0:P` for `127.0.0.1`, `[::]:P` or `*:P` for `[::1]`) also counts: another site of the same nginx holds it and serves this one through it. On failure the previous site is restored (or the new one removed), nginx is reloaded the same way, and the run dies before the secret file changes; when that second restart fails too, the message says nginx is stopped and gives `systemctl start nginx`. `main` runs `public_port_free` again right before `configure_nginx`, since the import lasts hours.

- [ ] **Step 1: Write the failing tests** (`_conf(**env)` plays `public_host public_path render_nginx_conf`; base `https://geo.example.org:8444`)

```python
class TestRenderNginxConf(unittest.TestCase):
    def test_ouvert_limite_par_adresse_sans_secret(self):
        conf = self._conf(GEO_ACCESS="open")
        self.assertIn("limit_req_zone $binary_remote_addr zone=erplibre_geocoder:10m rate=5r/s;", conf)
        self.assertIn("limit_req zone=erplibre_geocoder burst=10 nodelay;", conf)
        self.assertIn("limit_req_status 429;", conf)
        self.assertNotIn("$http_x_geocoder_key", conf)
        self.assertNotIn("deny all;", conf)
    def test_secret_refuse_sans_l_entete_et_garde_la_limite(self):
        conf = self._conf(GEO_ACCESS="secret", GEO_SECRET=SECRET)   # SECRET = "A" * 43
        self.assertIn("map $http_x_geocoder_key $erplibre_geocoder_refus", conf)
        self.assertIn('"%s" 0;' % SECRET, conf)
        self.assertIn("return 403;", conf)
        self.assertIn("limit_req zone=erplibre_geocoder", conf)
    def test_liste_d_adresses_puis_deny_all(self):
        conf = self._conf(GEO_ACCESS="allowlist", GEO_ALLOW="192.0.2.0/24 2001:db8::/32")
        allow = conf.index("allow 192.0.2.0/24;")
        self.assertLess(allow, conf.index("allow 2001:db8::/32;"))
        self.assertLess(conf.index("allow 2001:db8::/32;"), conf.index("deny all;"))
    def test_seules_search_reverse_status_sont_servies(self):
        # with GEO_BASE_URL="https://example.org/geo/": locations are exactly
        # ["/", "= /geo/search", "= /geo/reverse", "= /geo/status"];
        # each exact one proxies to "http://127.0.0.1:8088/<same name>;"
    def test_tls_direct_ou_derriere_un_proxy(self):
        # direct: "listen 8444 ssl;", "ssl_certificate /etc/ssl/geo.crt;", no "set_real_ip_from"
        # proxy (GEO_PROXY_FROM="127.0.0.1/32 198.51.100.7/32"): "listen 8444;",
        # "set_real_ip_from 198.51.100.7/32;", "real_ip_header X-Forwarded-For;", no "ssl_certificate"

class TestSecret(unittest.TestCase):
    def test_un_secret_genere_est_base64url_de_32_octets(self):  # regex ^[A-Za-z0-9_-]{43}$, two calls differ
    def test_une_relance_sans_secret_garde_celui_enregistre(self):
        # secret file holds "B"*43, GEO_SECRET="" → prints "B"*43 conserve
    def test_un_secret_fourni_remplace_celui_enregistre(self):  # → "C"*43 fourni
    def test_le_fichier_du_secret_est_reserve_a_root(self):
        # save_secret in a temp dir → stat mode 0o600, dir 0o700

class TestConfigureNginx(unittest.TestCase):
    # stubs: nginx() { [ "$1" = -t ] && return "${FAUX_NGINX_T:-0}"; }, systemctl() { :; }
    def test_le_site_est_ecrit_en_0600(self): ...
    def test_un_site_refuse_par_nginx_rend_le_precedent(self):
        # previous file content "ancien" + FAUX_NGINX_T=1 → != 0, file content still "ancien"
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** the functions above (Global Constraints give the exact directives).
- [ ] **Step 4: Run, expect PASS**; `bash -n`; `make format`.
- [ ] **Step 5: Commit**

```bash
git add script/install/install_geocoder.sh test/test_install_geocoder.py
git commit   # [ADD] geocoder: nginx site with open, secret or allow-list access
             # --- FR --- [ADD] geocoder: site nginx en accès ouvert, secret ou liste d'adresses
```

### Task 4: Nominatim import in Docker, swap once complete, main flow

**Files:**
- Modify: `script/install/install_geocoder.sh`
- Test: `test/test_install_geocoder.py`

**Interfaces:**
- Consumes: Tasks 2–3 (`validate_inputs`, `resolve_pbf`, `check_sizing`, `resolve_secret`, `save_secret`/`forget_secret`, `configure_nginx`).
- Produces:
  - `install_packages` → apt only; `nginx` and `docker.io` only when their command is absent; always `curl ca-certificates python3`.
  - `fetch_md5 <url> <out>` → `telecharger -fsSL -o <out> <url>.md5`; prints the 32 lower-case hex digits of the first field on success, prints nothing and returns 0 when the download fails or the first field is not `^[0-9a-fA-F]{32}$` (the caller then logs « pas de somme .md5 publiée pour <url> : intégrité de l'extrait non vérifiée »).
  - `download_pbf <pbf>` → `fetch_md5 "$GEO_PBF_URL" <pbf>.md5.part`, then `telecharger -fL --retry 3 -o <pbf>.part`; with a sum: `md5sum <pbf>.part` compared to it, a mismatch retries the md5 + extract pair once, a second mismatch removes `<pbf>.part` and dies « somme md5 différente : extrait incomplet ou corrompu, l'extrait précédent est gardé »; then `mv -f` (only when `GEO_PBF_URL` is set). `<pbf>.md5.part` is removed in every case.
  - `local_port_free` → 0 when `ss -ltnH "sport = :8088"` prints nothing or `docker inspect erplibre-geocoder` succeeds; else dies naming 8088 — called before the import.
  - `import_geocoder <pbf> <volume>` → `docker rm -f erplibre-geocoder-import`, `docker volume create <volume>`, `NOMINATIM_PASSWORD="$GEO_PG_PASSWORD" docker run -d --name erplibre-geocoder-import --shm-size=1g -e PBF_PATH=/nominatim/data.osm.pbf -e IMPORT_WIKIPEDIA=false -e NOMINATIM_PASSWORD -v <pbf>:/nominatim/data.osm.pbf:ro -v <volume>:/var/lib/postgresql/16/main "$NOMINATIM_IMAGE"`; then `wait_import`; failure → `docker logs --tail 50` to stderr, `docker rm -f` the import container, `docker volume rm <volume>`, die « le géocodeur en place reste servi »; success → `docker stop` + `docker rm` the import container.
  - `wait_import <container>` → loop: `docker exec <c> test -f /var/lib/postgresql/16/main/import-finished` → 0; `docker inspect -f '{{.State.Running}}' <c>` not `true` → 1; `sleep "${GEO_POLL_S:-30}"`.
  - `swap_geocoder <volume>` → reads the old volume (`docker inspect` of `erplibre-geocoder`, mount whose destination is the PG dir); if an old container exists: `docker rm -f erplibre-geocoder-precedent`, `docker stop erplibre-geocoder`, `docker rename erplibre-geocoder erplibre-geocoder-precedent`; `NOMINATIM_PASSWORD="$GEO_PG_PASSWORD" docker run -d --name erplibre-geocoder --restart unless-stopped --shm-size=1g -e NOMINATIM_PASSWORD -p 127.0.0.1:8088:8080 -v <volume>:/var/lib/postgresql/16/main "$NOMINATIM_IMAGE"`; `wait_ready`; success → `docker rm erplibre-geocoder-precedent`, `docker volume rm <old volume>`; failure → `docker rm -f erplibre-geocoder`, rename the previous back, `docker start erplibre-geocoder`, `docker volume rm <volume>`, die.
  - `wait_ready <container>` → up to `${GEO_READY_TRIES:-60}` × `sleep 2`: `docker exec <c> curl -fsS -o /dev/null http://localhost:8080/status`.
  - `print_summary` → name, `$(public_base)/` « à coller dans l'application (Géocodage) », mode; `secret`: header `X-Geocoder-Key`, `GEO_SECRET=<value>` only when `SECRET_ETAT=genere`, then the `sudo cat` line.
  - `main` → `validate_inputs`, `check_root`, `umask 022`, `install_packages`, download when `GEO_PBF_URL`, `check_sizing "$(stat -c %s "$pbf")" <MemTotal kB> <df --output=avail -k of docker info DockerRootDir>`, `local_port_free`, `GEO_PG_PASSWORD` = 32 random hex bytes, `docker pull "$NOMINATIM_IMAGE"`, `import_geocoder`, `swap_geocoder`, `resolve_secret` + `save_secret` (or `forget_secret`), `configure_nginx`, `print_summary`. Last line `main "$@"`.

- [ ] **Step 1: Write the failing tests** — a `FAUX_DOCKER` bash function appends `docker $*` to `$JOURNAL` and answers from env: `FAUX_IMPORT=ok|echec` (`exec … test -f` succeeds, or `inspect … State.Running` prints `false`), `FAUX_PRET=ok|echec` (`exec … curl`), `FAUX_ANCIEN=<volume>|""` (`inspect erplibre-geocoder` fails when empty); `sleep() { :; }`; `GEO_READY_TRIES=2`.

```python
class TestImport(unittest.TestCase):
    def test_l_extrait_de_la_carte_est_monte_en_lecture_seule(self):
        # import_geocoder "<map root>/region/region.osm.pbf" vol → a "docker run" line contains
        # "-v <map root>/region/region.osm.pbf:/nominatim/data.osm.pbf:ro" and NOMINATIM_IMAGE
    def test_le_mot_de_passe_postgres_n_est_pas_dans_la_commande(self):
        # GEO_PG_PASSWORD="motdepasse-exemple" → journal has "-e NOMINATIM_PASSWORD " and not the value
    def test_un_import_echoue_laisse_le_geocodeur_en_place(self):
        # FAUX_IMPORT=echec → != 0; journal has "rm -f erplibre-geocoder-import" and "volume rm vol";
        # no line "stop erplibre-geocoder" nor "rename erplibre-geocoder"

class TestSwap(unittest.TestCase):
    def test_premiere_installation(self):          # FAUX_ANCIEN="" → run on 127.0.0.1:8088:8080, no rename
    def test_relance_remplace_puis_retire_l_ancien(self):
        # FAUX_ANCIEN=vieux, FAUX_PRET=ok → order: stop erplibre-geocoder < rename … precedent
        # < run … --name erplibre-geocoder < rm erplibre-geocoder-precedent < volume rm vieux
    def test_un_nouveau_conteneur_muet_rend_l_ancien(self):
        # FAUX_PRET=echec → != 0; journal ends with rename precedent→erplibre-geocoder,
        # start erplibre-geocoder, volume rm <new>; never "volume rm vieux"

class TestPortLocal(unittest.TestCase):
    def test_8088_tenu_par_un_autre_service_est_refuse(self):   # ss stub prints a line, no container → != 0, "8088"
    def test_8088_tenu_par_le_geocodeur_passe(self): ...

class TestResume(unittest.TestCase):
    def test_un_secret_genere_est_affiche_une_fois_et_masque_par_todo(self):
        from script.execute.execute import redact_secrets
        sortie = ...  # print_summary with GEO_ACCESS=secret, GEO_SECRET="D"*43, SECRET_ETAT=genere
        self.assertEqual(sortie.count("D" * 43), 1)
        self.assertIn("GEO_SECRET=" + "D" * 43, sortie)
        self.assertNotIn("D" * 43, redact_secrets(sortie))
        self.assertIn("sudo cat /etc/erplibre-geocoder/secret", sortie)
        self.assertIn("X-Geocoder-Key", sortie)           # the header name the app's settings prefill
    def test_un_secret_conserve_n_est_pas_affiche(self):   # SECRET_ETAT=conserve → value absent
    def test_l_url_a_coller_finit_par_une_barre(self):
        # GEO_BASE_URL="https://example.org/geo" → summary has "https://example.org/geo/": the app
        # appends "search" and "reverse" to it, matching the exact locations of Task 3

class TestMd5(unittest.TestCase):
    # telecharger stubbed: writes FAUX_PBF bytes for the extract, FAUX_MD5 text for "<url>.md5"
    # (FAUX_MD5 unset → the stub fails for .md5, as on a 404); counts calls in $JOURNAL
    def test_une_somme_juste_installe_l_extrait(self):        # md5 of FAUX_PBF + "  zone.osm.pbf" → 0, pbf in place, no .part left
    def test_une_somme_fausse_retente_une_fois_puis_refuse(self):
        # FAUX_MD5 = "0"*32 → != 0, "md5" in stderr, extract downloaded exactly twice,
        # previous pbf content unchanged, no .part left
    def test_sans_md5_publie_le_dit_et_continue(self):        # FAUX_MD5 unset → 0, "non vérifiée" in output
    def test_un_md5_illisible_compte_comme_absent(self):       # FAUX_MD5="<html>" → 0, "non vérifiée" in output

class TestCarteIntacte(unittest.TestCase):
    def test_les_fichiers_de_la_carte_ne_sont_que_lus(self):
        # every non-comment line naming MAP_DATA_ROOT or MAP_NGINX_CONF, outside their
        # definitions, has none of: ">", "rm ", "mv ", "ln ", "cp ", "chmod", "chown", "sed -i"

class TestImage(unittest.TestCase):
    def test_l_image_est_figee_par_empreinte(self):
        # NOMINATIM_IMAGE read from the script matches r"^mediagis/nominatim:[0-9.]+@sha256:[0-9a-f]{64}$"
```

- [ ] **Step 2: Run, expect FAIL.**
- [ ] **Step 3: Implement** the functions and `main`.
- [ ] **Step 4: Run, expect PASS** — `./script/test/run_unit_test.sh test/test_install_geocoder.py test/test_install_map_server.py`; `bash -n`; `make format`.
- [ ] **Step 5: Commit**

```bash
git add script/install/install_geocoder.sh test/test_install_geocoder.py
git commit   # [ADD] geocoder: Nominatim import in Docker, swapped in once complete
             # --- FR --- [ADD] geocoder: import Nominatim en Docker, servi une fois complet
```

Body: image pinned by digest; the extract checked against its published .md5; the map's extract mounted read only; a failed import or a silent new container leaves the previous one serving; the generated secret is printed once.

### Task 5: TODO Deploy menu entry

**Files:**
- Create: `script/todo/geocoder_menu.py` (`GeocoderMenuMixin`, header stating its boundary: the Deploy entry of the geocoder, which only reads the map server's files)
- Modify: `script/todo/todo.py` (import and add `GeocoderMenuMixin` to `class TODO(...)`; in `prompt_execute_deploy` insert `{"prompt_description": t("Deploy - Install geocoder (Nominatim)")}` right after the map entry; dispatch `"10"` → `self._deploy_geocoder()`, then `"11"` qemu cache, `"12"` Asterisk, `"13"` VPN)
- Modify: `script/todo/todo_i18n.py` (new keys after the map server block)
- Test: `test/test_deploy_geocoder_menu.py`

`script/todo/todo.json` has no Deploy section: unchanged.

**Interfaces:**
- Consumes: Task 4's script and its `GEO_*` inputs.
- Produces:
  - `MAP_DATA_ROOT = "/var/lib/erplibre-map"`, `MAP_NGINX_CONF = "/etc/nginx/conf.d/erplibre-map.conf"` (module constants, patched by tests).
  - `map_extract_path(name: str, data_root: str = MAP_DATA_ROOT) -> str | None` → the extract path when `name` matches `[a-z0-9_-]+` and the file is non-empty.
  - `map_server_tls_paths(conf_path: str = MAP_NGINX_CONF) -> tuple[str, str] | None` → `(ssl_certificate, ssl_certificate_key)` when both lines exist; `None` on absence or `OSError`.
  - `GeocoderMenuMixin._deploy_geocoder(self) -> None`. Prompts in order: name (default `region`); extract URL — blank allowed only when `map_extract_path` finds one; base URL; port (default `8444`); certificate: when `map_server_tls_paths` finds one, « reuse (Y/n) », else the existing cert prompt (empty → `GEO_BEHIND_PROXY=1` and the proxy address prompt, default `127.0.0.1`); access mode (default `open`); `secret` → `getpass` (blank: kept or generated); `allowlist` → address list (required). Command: `sudo [--preserve-env=GEO_SECRET ]GEO_…=<shlex.quote> bash <script>` through `self.execute.exec_command_live(cmd, source_erplibre=False)`; a typed secret travels only in `os.environ["GEO_SECRET"]`, restored in `finally` as the Asterisk handler does. After success in `secret` mode, prints the `sudo cat` hint.

i18n keys (en = key unless noted; fr given):

| key | fr |
|---|---|
| `Deploy - Install geocoder (Nominatim)` (en `📍 Deploy - Install geocoder (Nominatim)`) | `📍 Déployer - Installer le géocodeur (Nominatim)` |
| `Deploy a geocoder (Nominatim address search)` | `Déployer un géocodeur (recherche d'adresses Nominatim)` |
| `Geocoder name (default: region): ` | `Nom du géocodeur (défaut : region) : ` |
| `Region extract URL (.osm.pbf, blank: the map server's extract): ` | `URL de l'extrait de la région (.osm.pbf, vide : l'extrait du serveur de cartes) : ` |
| `Geocoder port (default: 8444): ` | `Port du géocodeur (défaut : 8444) : ` |
| `Reuse the map server's certificate %s (Y/n): ` | `Reprendre le certificat du serveur de cartes %s (O/n) : ` |
| `TLS reverse proxy address (default: 127.0.0.1): ` | `Adresse du mandataire TLS (défaut : 127.0.0.1) : ` |
| `Access mode: open, secret or allowlist (default: open): ` | `Mode d'accès : open, secret ou allowlist (défaut : open) : ` |
| `Unknown access mode: %s` | `Mode d'accès inconnu : %s` |
| `Shared secret (blank: keep the current one or generate one): ` | `Secret partagé (vide : garder l'actuel ou en générer un) : ` |
| `Allowed addresses or ranges, space separated: ` | `Adresses ou plages autorisées, séparées par des espaces : ` |
| `An address list is required.` | `Une liste d'adresses est requise.` |
| `Geocoder install script not found: ` | `Script d'installation du géocodeur introuvable : ` |
| `Installing geocoder (requires sudo)...` | `Installation du géocodeur (sudo requis)...` |
| `Geocoder installed successfully!` | `Géocodeur installé avec succès !` |
| `Read the shared secret with: %s` | `Relire le secret partagé avec : %s` |
| `Error installing geocoder: ` | `Erreur lors de l'installation du géocodeur : ` |

Reused keys: `Public https base URL: `, `TLS certificate file (empty: behind a TLS reverse proxy): `, `TLS private key file: `, `An extract URL is required.`, `Will execute:`.

- [ ] **Step 1: Write the failing tests** (`run_handler(reponses, secret=None, carte=None)` as in `test_deploy_map_server_menu.py`, `getpass.getpass` patched, `MAP_DATA_ROOT`/`MAP_NGINX_CONF` patched to a temp dir; `carte=True` writes `region/region.osm.pbf` and a conf with `ssl_certificate /etc/ssl/geo.crt;` / `ssl_certificate_key /etc/ssl/geo.key;`)

```python
def test_label_in_both_languages(self): ...
def test_entry_follows_map_server_and_dispatches(self):
    # SOURCE.index(map label) < SOURCE.index(geocoder label);
    # 'elif status == "10":\n                self._deploy_geocoder()' in SOURCE
def test_reuses_map_extract_and_certificate(self):
    # answers ["", "", "https://geo.example.org:8444", "", "", ""], carte=True →
    # env == {GEO_NAME: region, GEO_BASE_URL: …, GEO_PORT: 8444, GEO_CERT_FILE: /etc/ssl/geo.crt,
    #         GEO_KEY_FILE: /etc/ssl/geo.key, GEO_ACCESS: open}; no GEO_PBF_URL
def test_typed_secret_never_in_the_command(self):
    # mode "secret", secret "E"*43 → "--preserve-env=GEO_SECRET" in command, "E"*43 not in
    # command nor printed output; os.environ["GEO_SECRET"] == "E"*43 during the call
    # (captured in exec_command_live's side_effect) and absent afterwards
def test_allowlist_behind_proxy(self):
    # no map files; ["zone", "https://download.example.org/zone-latest.osm.pbf",
    #  "https://example.org/geo", "9444", "", "", "allowlist", "192.0.2.0/24 2001:db8::/32"] →
    # GEO_BEHIND_PROXY=1, GEO_PROXY_FROM=127.0.0.1, GEO_ALLOW="192.0.2.0/24 2001:db8::/32"
def test_missing_extract_runs_nothing(self):          # no map extract, blank URL → command None
def test_unknown_mode_runs_nothing(self): ...
def test_map_server_tls_paths(self):
    # both lines → tuple; proxy conf without ssl lines → None; missing file → None
```

- [ ] **Step 2: Run, expect FAIL** — `./script/test/run_unit_test.sh test/test_deploy_geocoder_menu.py`.
- [ ] **Step 3: Implement** module, mixin wiring, menu insertion and renumbering, i18n keys.
- [ ] **Step 4: Run, expect PASS**, then the menu tests that read the Deploy chain by rank: `./script/test/run_unit_test.sh test/test_deploy_geocoder_menu.py test/test_deploy_map_server_menu.py test/test_qemu_cache_menu.py test/test_todo_socks_proxy.py test/test_todo_menu.py`, then the whole suite `./script/test/run_unit_test.sh`; `make format`.
- [ ] **Step 5: Commit**

```bash
git add script/todo/geocoder_menu.py script/todo/todo.py script/todo/todo_i18n.py test/test_deploy_geocoder_menu.py
git commit   # [ADD] todo: deploy menu installs the Nominatim geocoder
             # --- FR --- [ADD] todo: le menu Deploy installe le géocodeur Nominatim
```

### Task 7: Map server installer checks the extract's .md5

Runs after Task 5 and before Task 6. Same rule as Task 4 (Global Constraints › Extract integrity), applied to `install_map_server.sh`, whose `MAP_PBF_URL` is always downloaded.

**Files:**
- Modify: `script/install/install_map_server.sh` (the download at « Téléchargement de ${MAP_PBF_URL} »; the header's « Les défauts de ce script, et pourquoi » gains one line on the check)
- Test: `test/test_install_map_server.py`

**Interfaces:**
- Consumes: nothing from earlier tasks; the function bodies mirror Task 4's `fetch_md5` and the md5 part of `download_pbf`, copied (the tests extract functions from a single file), with `log`/`die` of this script (`[MAP]`).
- Produces: `fetch_md5 <url> <out>` and `download_pbf <pbf>` in `install_map_server.sh`, same contracts as Task 4 with `MAP_PBF_URL`; the main flow calls `download_pbf` where it now calls `telecharger` + `mv` for the extract. Everything else in the script unchanged.

- [ ] **Step 1: Write the failing tests** — class `TestMd5` in `test/test_install_map_server.py`, the four tests of Task 4's `TestMd5` with `MAP_PBF_URL`, plus `test_le_flux_principal_passe_par_download_pbf` (the main body calls `download_pbf` and no longer calls `telecharger` on `MAP_PBF_URL` directly).
- [ ] **Step 2: Run, expect FAIL** — `./script/test/run_unit_test.sh test/test_install_map_server.py`.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run, expect PASS** — `./script/test/run_unit_test.sh test/test_install_map_server.py test/test_install_geocoder.py`; `bash -n script/install/install_map_server.sh`; `make format`.
- [ ] **Step 5: Commit**

```bash
git add script/install/install_map_server.sh test/test_install_map_server.py
git commit   # [IMP] map: check the downloaded extract against its published .md5
             # --- FR --- [IMP] map: vérifier l'extrait téléchargé contre son .md5 publié
```

Body: a truncated or corrupted extract is refused before the build and the previous one kept; a `-latest` extract replaced between the two downloads gets one retry; without a published `.md5` the install says so and continues.

### Task 6: Changelog and a real import

**Files:**
- Modify: `CHANGELOG.base.md` (`## [Unreleased]` › Added, en and fr), regenerated `CHANGELOG.md`, `CHANGELOG.fr.md`

- [ ] **Step 1: Changelog** — one bullet per language: TODO › Deploy › Install geocoder (Nominatim): standalone on any host, own nginx site and certificate (or TLS proxy), the map server's extract and certificate offered when present, access mode open (5 r/s per address, burst 10), shared secret header `X-Geocoder-Key` or address allow-list, a re-run swapped in only once its import is complete; the map server entry asks for the OSRM profiles, default `car bicycle foot`; both installers check a downloaded extract against its published `.md5` (said and skipped when none is published). Regenerate: `source .venv.erplibre/bin/activate && mmg --verbose --yes CHANGELOG.base.md`.
- [ ] **Step 2: Commit**

```bash
git add CHANGELOG.base.md CHANGELOG.md CHANGELOG.fr.md
git commit   # [UPD] changelog: geocoder installer and OSRM profiles prompt
             # --- FR --- [UPD] changelog: installateur du géocodeur et profils OSRM
```

- [ ] **Step 3: Manual import (not committed)** — on a disposable Debian 13 or Ubuntu 24.04 VM with ≥ 2 GB RAM, through the menu, with a small Geofabrik extract and a self-signed certificate: `secret` mode; then check `curl -k -H 'X-Geocoder-Key: <secret>' 'https://<vm>:8444/search?q=<street>&format=jsonv2'` → 200 with results, without the header → 403, 30 fast requests → some 429; re-run in `open` mode → old answers until the swap, new one after; `docker volume ls` shows one geocoder volume. Note in `tasks/` the pbf size, peak disk and RAM of the import, to confirm or correct `GEO_DISK_RATIO` and `GEO_MIN_RAM_KB` in a follow-up `[FIX]`. If no VM is available in the session, report this step as pending to the user.
