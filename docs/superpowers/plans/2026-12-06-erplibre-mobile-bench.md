# ERPLibre mobile test bench Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A Textual TUI, opened from TODO › Execute › Mobile, that runs a
disposable Odoo 18 + ntfy stack over http and https on this computer and
drives the phone (adb over Wi-Fi) and the emulators through the uiautomator
scenarios against it.

**Architecture:** Pure functions (`mobile_bench.py`) decide names, ports,
URLs, file contents and parsing; side-effect modules with injected
`run`/`popen` act on PostgreSQL and processes (`mobile_bench_server.py`)
and on devices (`mobile_bench_phone.py`, `mobile_adb.py`); a facade
(`mobile_bench_control.Bench`) composes them, and the Textual app
(`mobile_bench_tui.py`) drives the facade, which tests replace with a fake.
The ERPLibre side is built first and needs only the scenario name
`bench_setup`; the two app-repo pieces come last.

**Tech Stack:** Python 3 stdlib (`subprocess`, `ipaddress`, `tarfile`,
`urllib`), Textual (lazy import, `textual_setup.ensure()`), PostgreSQL CLI
(`psql`, `createdb`, `dropdb`), Odoo 18 `odoo-bin`, `ntfy` binary, openssl
through `script/reverse_proxy/local_cert.py`, the in-repo asyncio reverse
proxy, adb and the Android emulator, `unittest` with `test/async_case.py`.

**Spec:** `docs/superpowers/specs/2026-12-06-erplibre-mobile-bench-design.md`

## Global Constraints

- Odoo 18.0 only: refuse to start when `.odoo-version` is not `18.0` or the `.venv.odoo18.0_*` venv is missing or ambiguous; find it by glob, never by a hard-coded name.
- Database names are hard-coded: `mobile_bench` and `mobile_bench_tpl`. Every drop or reset goes through `assert_bench_db(name)`, which accepts only these two.
- Ports: Odoo `18069` (loopback), http proxy `18080`, https proxy `18443`, ntfy http `18090`, ntfy https `18453`. Default scheme `https`.
- Odoo binds `127.0.0.1` only; the proxies and ntfy bind the LAN IP only; nothing binds `0.0.0.0`.
- Odoo conf: `http_interface = 127.0.0.1`, `http_port = 18069`, `workers = 0`, `max_cron_threads = 1`, `proxy_mode = True`, `list_db = False`, `dbfilter = ^mobile_bench$`, random `admin_passwd`, `data_dir = cache/mobile_bench/data`, `logfile = cache/mobile_bench/log/odoo.log`, SMTP on a dead local port.
- Module source: `odoo18.0/addons/ERPLibre_erplibre_addons`, ref `ERPLibre/18.0_mobile_chat`, exported with `git archive` into `cache/mobile_bench/addons_extra`; fetch only on the user's request with `git -C <repo> fetch ERPLibre 18.0_mobile_chat` (https remote); never checkout, merge or reset that repo.
- Template modules: `mail,project,crm,erplibre_mobile_chat`, `--without-demo=all`; users `bench_phone` and `bench_peer`; channel "Bench chat"; project "Bench project".
- Writes only under `private/mobile_bench/` (0700, gitignored by a new `/private/mobile_bench/` line) and `cache/mobile_bench/`. Never write `private/mobile/uiautomator.env`.
- Secret files 0600: `bench.env`, `state.json`, `uiautomator.env`, `odoo.conf`, `tls/*/*.key`, `ntfy/server.yml`, `ntfy/user.db`.
- CA "ERPLibre mobile bench test CA" in `private/mobile_bench/tls/ca/`, server certificate in `private/mobile_bench/tls/server/`, names `<lan-ip>`, hostname, `<hostname>.local`, `localhost`, `127.0.0.1`.
- APK: `adb install -r` only. Never uninstall, never `pm clear`. `INSTALL_FAILED_UPDATE_INCOMPATIBLE` stops with the refusal message.
- Never touch the user's demo application in the app: no edit, no delete.
- No sudo; the system `ntfy` service is left alone; ntfy runs from the binary with the bench config.
- WebView floor `WEBVIEW_MIN_MAJOR = 107`; scenarios do not run on a target below it.
- `script/` never imports `long_test/`. `script/todo/ntfy_mobile.py` and its unit test come byte-identical from `dev/mobile_chat`.
- Unit tests live in `test/`, run in seconds, need no Odoo, adb or network.
- The TUI is Textual, imported lazily inside `build_app`; launched out of process with `todo_journal.lancer_au_terminal(..., check=False, jusqu_au_bout=True)`; user-facing strings go through `todo_i18n.t`, like `script/test/couverture_tui.py`.
- Comments say how the code works, present tense, nothing identifying (no hostname, IP, email, serial, user path); examples are invented and use reserved ranges (`192.0.2.0/24`, `example.com`).
- Commits: ERPLibre convention (`[ADD]/[IMP]/[FIX]/[UPD] scope: subject` ≤ 72, English body ≤ 8 lines with `Checked:`, `--- FR ---`, French subject under the same tag, French body, single trailer `Assisted-by: Claude Opus 5.5`); files named at `git add`, never `git add -A`; `python3 script/analyse/check_comment_hygiene.py --staged` before each commit.
- Docs: edit `.base.md` only, regenerate with `source .venv.erplibre/bin/activate && mmg --yes <file>`.

## Review Focus

- A pidfile whose pid now belongs to another process (reboot, pid reuse): the bench must not adopt or signal it; it adopts only when `/proc/<pid>/cmdline` names the bench conf or binary AND the health check answers. Test in Task 3.
- No usable LAN IPv4 (Wi-Fi off, only loopback or a VPN tunnel): start refuses with « no LAN address » and binds nothing, never falling back to `0.0.0.0` or `127.0.0.1` for the proxies. Test in Task 1 (`choose_lan_ip`) and Task 4 (`start_proxies`).
- A template build or a reset interrupted half-way (Ctrl+C, Odoo crash, disk full): the next `create` must see the half-built template as stale and rebuild it, and a half-copied `mobile_bench` must not survive as if valid. Tests in Task 2.
- A corrupt or truncated `state.json` / `bench.env` (manual edit, crash during write by an older tool): loading falls back to defaults, names the file in the TUI, and never crashes the TUI or overwrites the secrets silently. Test in Task 1.
- `run.py` that never returns (biometric prompt nobody answers, adb hang): the run times out, its process group is killed, and the result table shows « timeout », not a frozen TUI. Test in Task 9.

---

## File Structure

| Path | Responsibility | Task |
|---|---|---|
| `.gitignore` | `/private/mobile_bench/` line | 1 |
| `script/todo/mobile_bench.py` | Pure: constants, paths, URLs, conf/yml rendering, state/env I/O, `assert_bench_db`, LAN-IP choice, template key, run.py output parsing, uia env | 1, 4, 5, 9 |
| `script/todo/mobile_bench_server.py` | Module export/fetch, template, copy/reset/drop, Odoo/proxy/ntfy processes, pidfiles, health, ports | 2, 3, 4, 5 |
| `script/reverse_proxy/local_cert.py` | `issue(..., ca_name=None)` | 4 |
| `script/todo/ntfy_mobile.py`, `test/test_ntfy_mobile.py` | Byte-identical port | 5 |
| `script/todo/mobile_adb.py` | Remembered address and reconnect step | 6 |
| `script/todo/mobile_menu.py` | Menu [2]/[3] remember the address; entry [14] | 6, 12 |
| `mobile/compile_and_run.sh` | `--bench`; exit 3 on `INSTALL_FAILED_UPDATE_INCOMPATIBLE` | 7 |
| `script/todo/mobile_bench_phone.py` | Install variant, CA push, push prerequisites, WebView, emulators, scenario runs | 7, 8, 9 |
| `script/todo/mobile_bench_control.py` | `Bench` facade the TUI drives | 10 |
| `script/todo/mobile_bench_tui.py` | Textual app | 10, 11 |
| `script/todo/todo_i18n.py` | TUI and menu strings | 10, 11, 12 |
| `script/todo/README.base.md` (+ generated) | User documentation | 12 |
| `long_test/mobile_bench_smoke.py` | Real create → start → login → reset → drop, no phone | 3 |
| App repo `dev/mobile_chat`: `android/app/build.gradle`, `android/app/src/main/res/xml/network_security_config_bench.xml` | `-PtrustUserCa` | 13 |
| App repo `dev/mobile_uiautomator`: `test-uiautomator/scenarios/bench_setup.py`, `uia/applications.py` | Scenario `bench_setup` | 14 |

Unit test files: `test/test_todo_mobile_bench.py` (Tasks 1–5, 7–9),
`test/test_todo_mobile_adb.py` (Task 6), `test/test_mobile_bench_tui.py`
(Tasks 10–11), `test/test_todo_menu.py` (Task 12). Run any of them with
`.venv.erplibre/bin/python -m unittest test.<module> -v` from the checkout
root.

---

### Task 1: Pure core of the bench

**Files:**
- Modify: `.gitignore` (after the `/private/sceau/` block)
- Create: `script/todo/mobile_bench.py`
- Test: `test/test_todo_mobile_bench.py`

**Interfaces:**
- Consumes: `mobile_uia.write_file(racine, chemin, valeurs)`, `mobile_uia.read_file(chemin)`.
- Produces:
  - Constants: `DB = "mobile_bench"`, `TEMPLATE = "mobile_bench_tpl"`, `PORTS = {"odoo": 18069, "http": 18080, "https": 18443, "ntfy_http": 18090, "ntfy_https": 18453}`, `SCHEMES = ("http", "https")`, `DEFAULT_SCHEME = "https"`, `MODULES = ("mail", "project", "crm", "erplibre_mobile_chat")`, `CHAT_MODULE = "erplibre_mobile_chat"`, `ADDONS_REPO = Path("odoo18.0/addons/ERPLibre_erplibre_addons")`, `REMOTE = "ERPLibre"`, `BRANCH = "18.0_mobile_chat"`, `REF = "ERPLibre/18.0_mobile_chat"`, `USERS = ("bench_phone", "bench_peer")`, `CHANNEL = "Bench chat"`, `PROJECT = "Bench project"`, `CA_NAME = "ERPLibre mobile bench test CA"`, `WEBVIEW_MIN_MAJOR = 107`, `BENCH_SETUP = "bench_setup"`, `SCENARIOS = ("migration_history", "create_and_sync", "sync_stars", "chat_push")`.
  - `class BenchError(Exception)` — message is user-facing.
  - `@dataclass(frozen=True) class Paths` with fields `root, private, cache, env, state, uia_env, odoo_conf, tls_ca, tls_server, ntfy_dir, ntfy_yml, ntfy_auth, data, log, run, addons_extra, ntfy_cache, ca_bundle` (all `Path`); `paths(root: Path) -> Paths`.
  - `assert_bench_db(name: str) -> str` — returns `name`, raises `ValueError` for any other name.
  - `odoo_venv_python(root: Path) -> Path` — `BenchError` when `.odoo-version` ≠ `18.0`, when `odoo18.0/odoo/odoo-bin` is missing, or when `.venv.odoo18.0_*` matches 0 or ≥ 2 dirs.
  - `urls(lan_ip: str, ports: dict) -> dict[str, str]` — keys `http`, `https`, `ntfy_http`, `ntfy_https`.
  - `addons_path(root: Path) -> list[Path]` — `cache/mobile_bench/addons_extra` FIRST (the exported module wins over any same-named module), then `odoo18.0/odoo/addons`, `odoo18.0/odoo/odoo/addons`, `odoo18.0/addons/ERPLibre_erplibre_addons`.
  - `render_odoo_conf(p: Paths, *, addons: list[Path], admin_passwd: str, db_user: str, smtp_port: int, ports: dict) -> str`.
  - `new_secrets(rng=secrets) -> dict[str, str]` — keys `BENCH_ADMIN_PASSWD`, `BENCH_PHONE_PASSWORD`, `BENCH_PEER_PASSWORD`, each ≥ 24 URL-safe chars.
  - `load_state(path: Path) -> tuple[dict, str | None]` — (state, problem); missing file → (`default_state()`, None); unreadable/invalid JSON or not a dict → (`default_state()`, "<path>: <reason>") and the file is left untouched.
  - `default_state() -> dict` — `{"scheme": "https", "ports": dict(PORTS), "lan_ip": None, "adb": {}, "variant": None, "module": None, "tests_checkout": None, "auto_reconnect": True}`.
  - `save_state(p: Paths, state: dict) -> None` — atomic, 0600, dir 0700 (temp file + `os.replace`).
  - `ensure_private(p: Paths) -> None` — creates/chmods `p.private` 0700 and `p.cache`.
  - `write_env(p: Paths, path: Path, values: dict) -> None` — through `mobile_uia.write_file`, then `os.chmod(path, 0o600)`; refuses (`BenchError`) a `path` outside `p.private`.
  - `parse_ip_addr(text: str) -> list[tuple[str, ipaddress.IPv4Interface]]` from `ip -4 -o addr show`; loopback excluded.
  - `parse_route_src(text: str) -> str | None` from `ip -4 route get 192.0.2.1` (`src X`).
  - `choose_lan_ip(interfaces, phone_ip: str | None, route_src: str | None) -> str | None` — the interface on the phone's subnet; else `route_src` if it is one of the interfaces; else None. Never `0.0.0.0`/loopback.
  - `cert_names(lan_ip: str, hostname: str) -> list[str]` — `[lan_ip, hostname, f"{hostname}.local", "localhost", "127.0.0.1"]`, order kept, duplicates removed.
  - `template_key(module_sha: str, odoo_sha: str, post_install: str) -> str` — `"mobile_bench:" + sha256(...)[:16]`.

- [ ] **Step 1: Write the failing tests** in `test/test_todo_mobile_bench.py`, class `TestPure`:

```python
def test_assert_bench_db_accepts_only_the_two_names(self):
    self.assertEqual(mb.assert_bench_db("mobile_bench"), "mobile_bench")
    self.assertEqual(mb.assert_bench_db("mobile_bench_tpl"), "mobile_bench_tpl")
    for name in ("postgres", "mobile_bench ", "MOBILE_BENCH", "mobile_bench_tpl_x", ""):
        with self.assertRaises(ValueError):
            mb.assert_bench_db(name)

def test_gitignore_covers_private_mobile_bench(self):
    lines = (ROOT / ".gitignore").read_text().splitlines()
    self.assertIn("/private/mobile_bench/", lines)

def test_odoo_conf_binds_loopback_and_filters_the_bench_db(self):
    conf = mb.render_odoo_conf(P, addons=[P.addons_extra], admin_passwd="x" * 24,
                               db_user="u", smtp_port=1, ports=mb.PORTS)
    for line in ("http_interface = 127.0.0.1", "http_port = 18069", "workers = 0",
                 "max_cron_threads = 1", "proxy_mode = True", "list_db = False",
                 "dbfilter = ^mobile_bench$", "smtp_server = 127.0.0.1", "smtp_port = 1"):
        self.assertIn(line, conf.splitlines())
    self.assertNotIn("0.0.0.0", conf)

def test_addons_path_puts_the_exported_module_first(self): ...
    # mb.addons_path(root)[0] == root / "cache/mobile_bench/addons_extra"

def test_odoo_venv_python_refuses_other_version_and_ambiguous_venv(self): ...
    # tmp root: .odoo-version "17.0" -> BenchError; "18.0" + two .venv.odoo18.0_* -> BenchError;
    # one venv + odoo18.0/odoo/odoo-bin -> <venv>/bin/python

def test_choose_lan_ip(self):
    ifs = mb.parse_ip_addr(
        "1: lo    inet 127.0.0.1/8 scope host lo\\ ...\n"
        "2: wlan0    inet 192.0.2.10/24 brd 192.0.2.255 scope global wlan0\\ ...\n"
        "3: tun0    inet 198.51.100.7/32 scope global tun0\\ ...\n")
    self.assertEqual(mb.choose_lan_ip(ifs, "192.0.2.55", None), "192.0.2.10")
    self.assertEqual(mb.choose_lan_ip(ifs, None, "192.0.2.10"), "192.0.2.10")
    self.assertIsNone(mb.choose_lan_ip(ifs[:0], None, None))
    self.assertIsNone(mb.choose_lan_ip(mb.parse_ip_addr("1: lo    inet 127.0.0.1/8 scope host lo\\\n"), None, "127.0.0.1"))

def test_state_round_trip_is_0600_in_a_0700_dir(self): ...
def test_corrupt_state_falls_back_and_names_the_file(self):
    P.state.write_text("{not json")
    state, problem = mb.load_state(P.state)
    self.assertEqual(state, mb.default_state())
    self.assertIn(str(P.state), problem)
    self.assertEqual(P.state.read_text(), "{not json")  # left untouched

def test_write_env_refuses_a_path_outside_private_mobile_bench(self):
    with self.assertRaises(mb.BenchError):
        mb.write_env(P, ROOT_TMP / "private" / "mobile" / "uiautomator.env", {"A": "b"})

def test_cert_names_and_urls(self):
    self.assertEqual(mb.cert_names("192.0.2.10", "benchhost"),
                     ["192.0.2.10", "benchhost", "benchhost.local", "localhost", "127.0.0.1"])
    self.assertEqual(mb.urls("192.0.2.10", mb.PORTS)["https"], "https://192.0.2.10:18443")

def test_template_key_changes_with_each_input(self): ...
```

`P = mb.paths(<tempdir>)`; every test works in a `tempfile.TemporaryDirectory`.

- [ ] **Step 2: Run** `.venv.erplibre/bin/python -m unittest test.test_todo_mobile_bench -v` — Expected: FAIL (`ModuleNotFoundError: script.todo.mobile_bench`).
- [ ] **Step 3: Add** the `/private/mobile_bench/` line to `.gitignore` with a one-line comment (bench secrets: CA key, passwords), and **implement** `script/todo/mobile_bench.py` with the interfaces above. `render_odoo_conf` also writes `db_host = False`, `db_port = False`, `db_user`, `data_dir`, `logfile` and `log_level = info`; it writes no `gevent_port` (with `workers = 0` the bus is on the web port).
- [ ] **Step 4: Run** the same command — Expected: PASS, in under a second.
- [ ] **Step 5: Commit** `.gitignore`, `script/todo/mobile_bench.py`, `test/test_todo_mobile_bench.py` — `[ADD] todo mobile: pure core of the local test bench`.

---

### Task 2: Module source and database lifecycle

**Files:**
- Create: `script/todo/mobile_bench_server.py`
- Test: `test/test_todo_mobile_bench.py` (class `TestServerDb`)

**Interfaces:**
- Consumes: Task 1 (`Paths`, `assert_bench_db`, `template_key`, `REF`, `REMOTE`, `BRANCH`, `CHAT_MODULE`, `MODULES`, `DB`, `TEMPLATE`, `BenchError`).
- Produces:
  - `run` callables everywhere have the `subprocess.run` signature and are injected (`run=subprocess.run` default).
  - `@dataclass class ModuleSource: sha: str; subject: str; version: str` — defined in `mobile_bench.py` (pure; `BenchStatus` in Task 10 uses it).
  - `module_source(repo: Path, ref: str = REF, run=...) -> ModuleSource | None` — `git -C repo log -1 --format=%H%x00%s ref` + `git -C repo show ref:erplibre_mobile_chat/__manifest__.py` read with `ast.literal_eval`; None when the ref or module is absent.
  - `fetch_module(repo: Path, run=...) -> tuple[bool, str]` — exactly `["git", "-C", str(repo), "fetch", REMOTE, BRANCH]`; returns (ok, combined output).
  - `export_module(p: Paths, repo: Path, ref: str = REF, run=...) -> ModuleSource` — `git archive --format=tar <ref> erplibre_mobile_chat` into a temp dir under `p.cache`, extracted with `tarfile` (`filter="data"`), then swapped in place of `p.addons_extra/erplibre_mobile_chat`; `BenchError` with the fetch command when the ref is missing.
  - `POST_INSTALL: str` — the `odoo-bin shell` script (users with passwords from env vars `BENCH_PHONE_PASSWORD`/`BENCH_PEER_PASSWORD`, channel, project, VAPID keys via `env["mail.push.device"].get_web_push_vapid_public_key()`, `web.base.url` from `BENCH_BASE_URL`, `web.base.url.freeze = True`, `env.cr.commit()`).
  - `psql(sql: str, db: str = "postgres", run=..., variables: dict | None = None) -> str` — `psql -X -A -t -v ON_ERROR_STOP=1 [-v k=v] -d db -c sql`.
  - `db_exists(name, run=...) -> bool`; `key_on(name, run=...) -> str` (`shobj_description`, "" when none).
  - `template_state(p, expected_key, run=...) -> str` — `"missing" | "stale" | "ok"`.
  - `build_template(p, python: Path, secrets: dict, base_url: str, key: str, run=..., log=print) -> None` — drop `TEMPLATE` if present, `odoo-bin -c odoo.conf -d mobile_bench_tpl -i mail,project,crm,erplibre_mobile_chat --without-demo=all --stop-after-init`, then `odoo-bin shell` with `POST_INSTALL` on stdin, then `COMMENT ON DATABASE mobile_bench_tpl IS '<key>'` LAST. Raises `BenchError` with the last 40 log lines on failure.
  - `copy_template(p, run=...) -> None` — `createdb -T mobile_bench_tpl --strategy=file_copy mobile_bench`, copy `data/filestore/mobile_bench_tpl` → `data/filestore/mobile_bench`, new `database.uuid` (`uuid4`) via `psql`. Any failure after `createdb` drops `mobile_bench` and its filestore before re-raising.
  - `terminate(name, run=...)`, `drop(p, name, run=...) -> None` (always `assert_bench_db(name)` first; `dropdb --if-exists`; removes `data/filestore/<name>`).
  - `set_base_url(url: str, run=...) -> None` — `UPDATE ir_config_parameter` on `mobile_bench` with a psql variable (`:'url'`), never string formatting.

**Decision recorded (spec §5.2 step 4):** the template is built under its
final name and its key is written LAST, so a half-built template has no
key and `template_state` reports it `stale`; this keeps `assert_bench_db`
at the two names the anti-goals allow, instead of a third temporary name.

- [ ] **Step 1: Write the failing tests** with a fake `run` that records argv and answers from a dict:

```python
def test_drop_refuses_any_other_name_before_running_anything(self):
    calls = []
    with self.assertRaises(ValueError):
        srv.drop(P, "postgres", run=recorder(calls))
    self.assertEqual(calls, [])

def test_fetch_runs_exactly_the_https_remote_fetch(self):
    srv.fetch_module(Path("repo"), run=recorder(calls))
    self.assertEqual(calls[0], ["git", "-C", "repo", "fetch", "ERPLibre", "18.0_mobile_chat"])
    self.assertFalse(any(a in ("checkout", "merge", "reset", "pull") for c in calls for a in c))

def test_module_source_reads_sha_subject_and_manifest_version(self): ...
    # fake git log -> "c9d42c8...\x00[FIX] x"; fake git show -> "{'version': '18.0.1.6.0'}"
    # -> ModuleSource("c9d42c8...", "[FIX] x", "18.0.1.6.0")

def test_export_extracts_into_addons_extra_from_a_real_tar(self): ...
    # fake run returns a tar (built with tarfile in the test) on stdout for `git archive`

def test_template_without_key_is_stale(self):
    self.assertEqual(srv.template_state(P, "k", run=fake(db_exists=True, key="")), "stale")
    self.assertEqual(srv.template_state(P, "k", run=fake(db_exists=False)), "missing")
    self.assertEqual(srv.template_state(P, "k", run=fake(db_exists=True, key="k")), "ok")

def test_build_template_writes_the_key_last(self): ...
    # the COMMENT ON DATABASE call is the final call; a failing -i step never reaches it

def test_copy_template_failure_after_createdb_drops_the_half_copy(self): ...
    # filestore copy raises OSError -> a `dropdb --if-exists mobile_bench` call follows, error re-raised

def test_set_base_url_passes_the_url_as_a_psql_variable(self): ...
    # url "https://192.0.2.10:18443'; DROP" appears only after "-v", never inside the -c SQL
```

- [ ] **Step 2: Run** `.venv.erplibre/bin/python -m unittest test.test_todo_mobile_bench -v` — Expected: new tests FAIL (`ModuleNotFoundError: mobile_bench_server`).
- [ ] **Step 3: Implement** the interfaces above in `script/todo/mobile_bench_server.py`. Port the logic of `cle_gabarit`, `construire_gabarit`, `copier_gabarit` from `long_test/mobile_sync_odoo.py` on `dev/mobile_chat` (read with `git show dev/mobile_chat:long_test/mobile_sync_odoo.py`), rewritten, not imported.
- [ ] **Step 4: Run** the tests — Expected: PASS.
- [ ] **Step 5: Commit** — `[ADD] todo mobile: bench module export and disposable database`.

---

### Task 3: Odoo process, pidfiles, ports and the real smoke check

**Files:**
- Modify: `script/todo/mobile_bench_server.py`
- Create: `long_test/mobile_bench_smoke.py`
- Test: `test/test_todo_mobile_bench.py` (class `TestServerProcess`)

**Interfaces:**
- Consumes: Tasks 1–2.
- Produces:
  - `odoo_argv(p: Paths, python: Path) -> list[str]` — `[python, root/odoo18.0/odoo/odoo-bin, "-c", p.odoo_conf]`.
  - `spawn(name: str, argv: list, p: Paths, popen=subprocess.Popen, env=None) -> int` — `start_new_session=True`, stdout/stderr to `p.log/<name>.out`, pid written to `p.run/<name>.pid`.
  - `adopt(name: str, p: Paths, marker: str, health, proc=Path("/proc")) -> int | None` — pid from the pidfile, alive, `cmdline` contains `marker`, `health()` true; otherwise removes the stale pidfile and returns None.
  - `stop(name: str, p: Paths, kill=os.killpg, alive=..., sleep=time.sleep, grace=10.0) -> None` — SIGTERM to the group, SIGKILL after `grace`; removes the pidfile. Only after `adopt`-style marker check.
  - `health_odoo(base: str, timeout=2.0, opener=urllib.request.urlopen) -> bool` — JSON-RPC POST `/web/webclient/version_info`.
  - `port_owner(port: int, run=...) -> str | None` from `ss -ltnp 'sport = :<port>'`; `next_free_port(start: int, is_free) -> int`.
  - `start_odoo(p, python, run, popen) -> int` / `stop_odoo(p)` — conf written 0600 first; `REQUESTS_CA_BUNDLE=p.ca_bundle` in env when the file exists (Task 5 writes it).
- `long_test/mobile_bench_smoke.py`: `main(argv)` with `--root` (default: the checkout holding the script). Steps: create → start → JSON-RPC `/web/session/authenticate` as `bench_peer` with the password from `bench.env` → reset → drop all. No phone, no adb.

- [ ] **Step 1: Write the failing tests:**

```python
def test_adopt_refuses_a_live_pid_running_something_else(self):
    (P.run / "odoo.pid").write_text("4242")
    proc = fake_proc({4242: b"/usr/bin/vim\x00notes"})
    self.assertIsNone(srv.adopt("odoo", P, str(P.odoo_conf), health=lambda: True, proc=proc))
    self.assertFalse((P.run / "odoo.pid").exists())

def test_adopt_requires_the_health_check(self): ...
def test_adopt_takes_a_bench_pid_that_answers(self): ...
def test_stop_never_signals_without_a_pidfile(self): ...
def test_spawn_starts_a_new_session_and_writes_the_pidfile(self): ...
def test_port_owner_parses_ss_output(self):
    out = 'LISTEN 0 128 127.0.0.1:18069 0.0.0.0:* users:(("python3",pid=77,fd=5))'
    self.assertEqual(srv.port_owner(18069, run=answer(out)), "python3 (pid 77)")
def test_next_free_port_skips_busy_ports(self): ...
def test_conf_is_written_0600_before_odoo_starts(self): ...
```

- [ ] **Step 2: Run** the unit tests — Expected: new tests FAIL.
- [ ] **Step 3: Implement** the interfaces above and `long_test/mobile_bench_smoke.py`.
- [ ] **Step 4: Run** the unit tests — Expected: PASS.
- [ ] **Step 5: Real check** from the main ERPLibre checkout (the one with `odoo18.0/`): `.venv.erplibre/bin/python long_test/mobile_bench_smoke.py --root <checkout>` — Expected: « login bench_peer ok », exit 0, and afterwards `psql -l` lists neither `mobile_bench` nor `mobile_bench_tpl`. Record the timings (template build, reset) in `tasks/`, not in the commit.
- [ ] **Step 6: Commit** — `[ADD] todo mobile: bench Odoo process, pidfiles and smoke check`.

---

### Task 4: Certificates and the two proxies

**Files:**
- Modify: `script/reverse_proxy/local_cert.py` (`issue`)
- Modify: `script/todo/mobile_bench.py`, `script/todo/mobile_bench_server.py`
- Test: `test/test_reverse_proxy_local_cert.py`, `test/test_todo_mobile_bench.py` (class `TestTls`)

**Interfaces:**
- Consumes: Tasks 1–3 (`spawn`, `adopt`, `stop`, `cert_names`).
- Produces:
  - `local_cert.issue(directory, names, ca_dir=None, ca_name=None)` — `ca_name` None keeps `"/CN=ERPLibre local test CA"`; otherwise `/CN=<ca_name>`. Used only when the CA is created.
  - `mobile_bench.proxy_argv(p: Paths, scheme: str, lan_ip: str, ports: dict, python: str) -> list[str]` — `[python, root/script/reverse_proxy/main.py, "--listen", lan_ip, "--port", str(ports[scheme]), "--odoo-host", "127.0.0.1", "--web-port", "18069", "--websocket-port", "18069", "--quiet"]` plus `--tls-cert/--tls-key` for https. `ValueError` when `lan_ip` is `0.0.0.0`, loopback or None.
  - `mobile_bench_server.issue_cert(p, lan_ip, hostname) -> dict` — `local_cert.issue(p.tls_server, cert_names(...), ca_dir=p.tls_ca, ca_name=CA_NAME)`.
  - `cert_expiry(crt: Path, run=...) -> datetime | None` — `openssl x509 -enddate -noout`.
  - `start_proxies(p, lan_ip, ports, popen) -> dict[str, int]` / `stop_proxies(p)` — names `proxy_http`, `proxy_https`; `BenchError("no LAN address")` when `lan_ip` is None, before spawning anything.

- [ ] **Step 1: Write the failing tests:**

```python
# test_reverse_proxy_local_cert.py
def test_issue_names_the_ca_when_asked(self):  # real openssl in a tempdir, as the file's other tests do
    p = local_cert.issue(d, ["localhost"], ca_name="ERPLibre mobile bench test CA")
    self.assertIn("CN = ERPLibre mobile bench test CA", subject_of(p["ca_crt"]))
def test_issue_keeps_the_default_ca_name(self): ...

# test_todo_mobile_bench.py
def test_reissue_keeps_the_ca(self): ...  # two issue_cert calls with different lan_ip: same ca.crt bytes, new server.crt
def test_proxy_argv_https_carries_the_bench_cert_and_the_web_port_for_the_bus(self): ...
def test_proxy_argv_refuses_wildcard_and_loopback(self):
    for ip in ("0.0.0.0", "127.0.0.1", None):
        with self.assertRaises(ValueError):
            mb.proxy_argv(P, "http", ip, mb.PORTS, "python3")
def test_start_proxies_without_lan_ip_spawns_nothing(self): ...
def test_keys_are_0600(self): ...
```

- [ ] **Step 2: Run** `.venv.erplibre/bin/python -m unittest test.test_reverse_proxy_local_cert test.test_todo_mobile_bench -v` — Expected: new tests FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** the same command — Expected: PASS (existing `local_cert` tests unchanged).
- [ ] **Step 5: Commit** — `[ADD] todo mobile: bench CA, LAN certificate and http/https proxies`.

---

### Task 5: ntfy over http and https, accesses and the setup link

**Files:**
- Create (byte-identical): `script/todo/ntfy_mobile.py`, `test/test_ntfy_mobile.py` via `git checkout dev/mobile_chat -- script/todo/ntfy_mobile.py test/test_ntfy_mobile.py`
- Modify: `script/todo/mobile_bench.py`, `script/todo/mobile_bench_server.py`
- Test: `test/test_todo_mobile_bench.py` (class `TestNtfy`)

**Interfaces:**
- Consumes: `ntfy_mobile.access_script(config, user, prefix, label, cli)`, `ntfy_mobile.parse_token(output)`, `ntfy_mobile.random_prefix()`, `ntfy_mobile.phone_user(label)`, `ntfy_mobile.build_link(phone_url, token, prefix, cache_s, odoo_url)`, `ntfy_mobile.DEFAULT_CACHE_SECONDS`; Tasks 1–4.
- Produces:
  - `mobile_bench.render_ntfy_yml(p: Paths, lan_ip: str, ports: dict) -> str` — `listen-http: "<lan-ip>:18090"`, `listen-https: "<lan-ip>:18453"`, `cert-file`/`key-file` = bench server cert, `base-url: "https://<lan-ip>:18453"`, `auth-file` = `p.ntfy_auth`, `auth-default-access: "deny-all"`, `cache-file` = `p.ntfy_cache`.
  - `mobile_bench_server.ntfy_binary(which=shutil.which) -> str | None`.
  - `start_ntfy(p, lan_ip, ports, popen) -> int` (`["ntfy", "serve", "--config", p.ntfy_yml]`, yml written 0600) / `stop_ntfy(p)`; `health_ntfy(url) -> bool` (`/v1/health`).
  - `ensure_access(p, secrets: dict, run=...) -> dict` — when `bench.env` has no `BENCH_NTFY_TOKEN`: `sh -c access_script(str(p.ntfy_yml), phone_user("bench"), prefix, label="erplibre-mobile-bench")` (no sudo), stores `BENCH_NTFY_TOKEN` and `BENCH_NTFY_PREFIX` in `bench.env`; returns them.
  - `setup_link(scheme: str, u: dict, token: str, prefix: str) -> str` (in `mobile_bench`) — `build_link(u["ntfy_https"] if scheme == "https" else u["ntfy_http"], token, prefix, DEFAULT_CACHE_SECONDS, odoo_url=u["ntfy_http"])`.
  - `write_ca_bundle(p, certifi_path: str) -> Path` — certifi bundle + bench `ca.crt` into `p.ca_bundle`; `start_odoo` (Task 3) sets `REQUESTS_CA_BUNDLE` to it.

**Decision recorded (spec §5.3, §11):** the CA bundle is always written and
passed to Odoo, so a push endpoint registered on the https ntfy URL works
too; the `odoo=` part of the link stays the plain-http path. The builder
still checks, by reading the app code (`grep -rn "odoo" src/` in the app
checkout around the setup-link parser), which base the app registers, and
notes the answer in `tasks/`.

- [ ] **Step 1: Port** the two files with `git checkout dev/mobile_chat -- …` and run `.venv.erplibre/bin/python -m unittest test.test_ntfy_mobile -v` — Expected: PASS unchanged. `git diff --stat dev/mobile_chat -- script/todo/ntfy_mobile.py test/test_ntfy_mobile.py` — Expected: empty.
- [ ] **Step 2: Write the failing tests:**

```python
def test_ntfy_yml_is_deny_all_on_the_lan_ip_only(self):
    yml = mb.render_ntfy_yml(P, "192.0.2.10", mb.PORTS)
    self.assertIn('auth-default-access: "deny-all"', yml)
    self.assertIn('listen-https: "192.0.2.10:18453"', yml)
    self.assertNotIn("0.0.0.0", yml)
def test_setup_link_gives_odoo_the_plain_http_ntfy(self):
    link = mb.setup_link("https", mb.urls("192.0.2.10", mb.PORTS), "tk_x", "abc")
    q = urllib.parse.parse_qs(link.split("?", 1)[1])
    self.assertEqual(q["url"], ["https://192.0.2.10:18453"])
    self.assertEqual(q["odoo"], ["http://192.0.2.10:18090"])
def test_ensure_access_runs_sh_without_sudo_and_stores_the_token(self): ...
def test_ensure_access_is_skipped_when_a_token_exists(self): ...
def test_ca_bundle_is_certifi_then_the_bench_ca(self): ...
```

- [ ] **Step 3: Run** — Expected: new tests FAIL. **Step 4: Implement.** **Step 5: Run** — Expected: PASS.
- [ ] **Step 6: Commit** — `[ADD] todo mobile: bench ntfy server, phone access and setup link` (the port and the bench code in one commit; the body says `ntfy_mobile.py` is byte-identical to `dev/mobile_chat`).

---

### Task 6: Remembered adb address and the reconnect step

**Files:**
- Modify: `script/todo/mobile_adb.py`, `script/todo/mobile_menu.py` (`_mobile_wifi_auto`, `_mobile_pair`)
- Test: `test/test_todo_mobile_adb.py` (class `TestReconnect`)

**Interfaces:**
- Consumes: `devices`, `connect_retry`, `wifi_ip`, `enable_tcpip`, `find_connect_port`, `PORT_TCPIP`, `private_dir`.
- Produces:
  - `remember(memory: dict, hote_port: str, appareil: Appareil) -> dict` — new dict with `address`, `model`, `serial_usb` (the USB serial when known).
  - `remembered_address(memory: dict) -> str | None`.
  - `reconnect_step(memory: dict, adb="adb", run=None, dormir=None) -> tuple[str, dict, str]` — (status, new memory, message); status in `"ok"`, `"reconnected"`, `"phone_ip_changed"`, `"mdns"`, `"lost"`, following spec §8 steps 1–5 in that order.
  - `load_memory(racine) -> dict` / `save_memory(racine, memory) -> None` — `private/mobile/adb.json`, 0600 (the menu's memory; the bench keeps its own copy in `state.json["adb"]`).
  - Menu [2] and [3] call `remember` + `save_memory` after a successful connect.

- [ ] **Step 1: Write the failing tests** with the file's existing fake `run` helpers:

```python
def test_step_does_nothing_when_the_address_is_listed(self): ...       # -> "ok", no connect call
def test_step_reconnects_the_remembered_address(self): ...             # -> "reconnected"
def test_step_over_usb_reissues_tcpip_and_stores_the_new_ip(self):
    # remembered 192.0.2.20:5555 fails, USB serial present, wifi_ip -> 192.0.2.21
    status, mem, _ = adb.reconnect_step({"address": "192.0.2.20:5555", "serial_usb": "USBFAKE1"}, run=fake)
    self.assertEqual((status, mem["address"]), ("phone_ip_changed", "192.0.2.21:5555"))
def test_step_without_usb_tries_mdns_on_the_same_host(self): ...      # -> "mdns"
def test_step_without_anything_is_lost(self): ...                      # -> "lost", message names USB or pair
def test_memory_file_is_0600(self): ...
```

- [ ] **Step 2: Run** `.venv.erplibre/bin/python -m unittest test.test_todo_mobile_adb test.test_todo_menu -v` — Expected: new tests FAIL.
- [ ] **Step 3: Implement**; the menu calls are two lines each after the existing success messages.
- [ ] **Step 4: Run** the same command — Expected: PASS, numbering test unchanged.
- [ ] **Step 5: Commit** — `[IMP] todo mobile: remember the adb Wi-Fi address and reconnect step`.

---

### Task 7: Bench APK, install refusal, CA push, push prerequisites, WebView

**Files:**
- Modify: `mobile/compile_and_run.sh`
- Create: `script/todo/mobile_bench_phone.py`
- Test: `test/test_todo_mobile_bench.py` (class `TestPhone`), `test/test_todo_mobile_build.py` (script text checks)

**Interfaces:**
- Consumes: `mobile_adb.lancer`, `mobile_adb.PAQUET_DEFAUT`, Task 1.
- Produces:
  - `compile_and_run.sh --bench` — sets `LAN_CLEARTEXT=oui` and adds `-PtrustUserCa` to `GRADLE_ARGS`; prints that the APK trusts user CAs. The `install -r` line captures its output (`tee` to a temp file); on `INSTALL_FAILED_UPDATE_INCOMPATIBLE` it prints the refusal message and `exit 3`. No `uninstall` anywhere in the script.
  - `INCOMPATIBLE = 3`; `REFUSAL` — the i18n key « The app on this device is signed with another key; installing would need an uninstall, which erases its data. The bench never uninstalls. ».
  - `build_argv(root: Path, bench: bool) -> list[str]` — `["bash", "mobile/compile_and_run.sh", "--bench"]` or without the flag; `build_env(serial: str, environ: dict) -> dict` — adds `CAP_TARGET=serial`, `ALL_ABIS=1`.
  - `install_outcome(code: int, output: str = "") -> str` — `"ok"`, `"incompatible_signature"` (code 3 or the marker in output), `"failed"`.
  - `install_apk(serial, apk: Path, adb="adb", run=None) -> tuple[str, str]` — `adb -s serial install -r apk` only.
  - `push_ca(serial, ca_crt: Path, adb, run) -> tuple[bool, str]` — to `/sdcard/Download/erplibre-bench-ca.crt`; `open_security_settings(serial, adb, run)`; `ca_steps(sdk: int) -> list[str]` (i18n keys).
  - `sdk_int(serial, adb, run) -> int | None`; `push_prerequisites(sdk: int, package=PAQUET_DEFAUT) -> list[list[str]]` — `["shell", "pm", "grant", package, "android.permission.POST_NOTIFICATIONS"]` when `sdk >= 33`, always `["shell", "dumpsys", "deviceidle", "whitelist", "+" + package]`.
  - `can_reach(serial, lan_ip, port, adb, run) -> bool | None` — `adb -s serial shell toybox nc -z -w 2 <lan_ip> <port>`; None when the device has no `nc` (diagnostic for firewall or client isolation).
  - `parse_webview_version(dumpsys: str) -> str | None`; `webview_major(version: str | None) -> int | None`; `webview_version(serial, adb, run) -> str | None` — `dumpsys package com.google.android.webview`, then `com.android.webview`; `webview_problem(major: int | None) -> str | None` — None when `major >= WEBVIEW_MIN_MAJOR`.

- [ ] **Step 1: Write the failing tests:**

```python
def test_install_outcome_maps_the_signature_refusal(self):
    self.assertEqual(ph.install_outcome(3), "incompatible_signature")
    self.assertEqual(ph.install_outcome(1, "Failure [INSTALL_FAILED_UPDATE_INCOMPATIBLE: ...]"), "incompatible_signature")
    self.assertEqual(ph.install_outcome(0, "Success"), "ok")
def test_install_apk_is_install_r_only(self): ...      # argv == ["-s", "S", "install", "-r", apk]
def test_no_uninstall_or_clear_command(self):
    script = (ROOT / "mobile/compile_and_run.sh").read_text()
    self.assertNotRegex(script, r'"\$\{ADB\}"[^\n]*\buninstall\b')
    self.assertNotIn("pm clear", script)
    for argv in all_adb_argvs_recorded_by_this_class():   # every fake-run call made by TestPhone
        self.assertNotIn("uninstall", argv); self.assertNotIn("clear", argv)
def test_compile_and_run_bench_flag_and_exit_3(self): ...  # script text: "--bench)", "-PtrustUserCa", "INSTALL_FAILED_UPDATE_INCOMPATIBLE", "exit 3"
def test_push_prerequisites_grant_only_from_api_33(self): ...
def test_webview_major_and_floor(self):
    v = ph.parse_webview_version("Packages:\n  Package [com.google.android.webview]\n    versionName=74.0.3729.185\n")
    self.assertEqual(ph.webview_major(v), 74)
    self.assertIsNotNone(ph.webview_problem(74))
    self.assertIsNone(ph.webview_problem(107))
    self.assertIsNotNone(ph.webview_problem(None))
```

def test_can_reach_parses_nc_and_reports_missing_nc_as_none(self): ...
```

The refusal message contains the word « uninstalls », so the no-uninstall
test checks command shapes (the script's adb lines, the recorded argv),
never the bare word.

- [ ] **Step 2: Run** `.venv.erplibre/bin/python -m unittest test.test_todo_mobile_bench test.test_todo_mobile_build -v` — Expected: new tests FAIL.
- [ ] **Step 3: Implement**; run `bash -n mobile/compile_and_run.sh` — Expected: no output.
- [ ] **Step 4: Run** the tests — Expected: PASS.
- [ ] **Step 5: Commit** — `[ADD] todo mobile: bench APK variant, install refusal and WebView floor`.

---

### Task 8: Emulators as extra targets

**Files:**
- Modify: `script/todo/mobile_bench_phone.py`
- Test: `test/test_todo_mobile_bench.py` (class `TestEmulators`)

**Interfaces:**
- Consumes: `mobile_adb.devices`, `mobile_adb.lancer`, Task 7 (`webview_version`).
- Produces:
  - `emulator_path(environ=None, home=None) -> Path | None` — `$ANDROID_SDK_ROOT`, `$ANDROID_HOME`, then `~/Android/Sdk`, `/emulator/emulator`.
  - `list_avds(emulator: Path, run=...) -> list[str]` — `emulator -list-avds`, filtered on `ERPLibre_`.
  - `kvm_problem(path=Path("/dev/kvm"), access=os.access) -> str | None`.
  - `start_emulator(emulator, avd, popen=...) -> subprocess.Popen` — `[emulator, "-avd", avd, "-no-boot-anim"]`, `start_new_session=True`.
  - `avd_of(serial, adb, run) -> str | None` (`adb -s serial emu avd name`, first line); `boot_completed(serial, adb, run) -> bool` (`getprop sys.boot_completed == "1"`); `wait_boot(serial, timeout=300, ...) -> bool`.
  - `stop_emulator(serial, adb, run)` — `adb -s serial emu kill`; refuses (`ValueError`) a serial that is not `emulator-\d+`.

- [ ] **Step 1: Write the failing tests:** `test_list_avds_keeps_only_erplibre`, `test_stop_refuses_a_phone_serial` (`"192.0.2.10:5555"` and `"USBFAKE1"` raise), `test_kvm_missing_names_the_reason`, `test_wait_boot_polls_until_completed` (fake clock), `test_start_uses_a_new_session`.
- [ ] **Step 2: Run** — Expected: FAIL. **Step 3: Implement.** **Step 4: Run** — Expected: PASS. No emulator is started by any test.
- [ ] **Step 5: Commit** — `[ADD] todo mobile: bench emulator targets`.

---

### Task 9: Scenario runs against the bench

**Files:**
- Modify: `script/todo/mobile_bench.py`, `script/todo/mobile_bench_phone.py`
- Test: `test/test_todo_mobile_bench.py` (class `TestRuns`)

**Interfaces:**
- Consumes: `mobile_uia.argv(python, run, scenarios, serial)`, `mobile_uia.meaning(code)`, `mobile_uia.RUN_PY`, Tasks 1, 5, 7.
- Produces:
  - `mobile_bench.uia_env(*, scheme, u: dict, serial, secrets: dict, ntfy_link: str) -> dict` — `UIA_SYNC_SERVER` and `UIA_CHAT_SERVER` = `u[scheme]`, `UIA_SYNC_PROJECT = "Bench project"`, `UIA_SERIAL`, `UIA_CHAT_DB = "mobile_bench"`, `UIA_SELF_LOGIN = "bench_phone"`, `UIA_SELF_PASSWORD`, `UIA_PEER_LOGIN = "bench_peer"`, `UIA_PEER_PASSWORD`, `UIA_CHAT_CHANNEL = "Bench chat"`, `UIA_ALLOW_HTTP = "1"` for http else `"0"`, `UIA_BENCH_SETUP = "1"`, `UIA_NTFY_LINK`.
  - `mobile_bench.check_uia_env(values: dict, lan_ip: str, ports: dict) -> list[str]` — the keys ending in `_SERVER` or `_LINK` whose URL host is not `lan_ip` or whose port is not a bench port.
  - `@dataclass class CheckResult: scenario: str; check: str; status: str` (`"ok" | "fail" | "skip"`); `parse_run_summary(text: str) -> list[CheckResult]` — lines `  [OK] s › c`, `  [ÉCHEC / FAIL] s › c`, `  [IGNORÉ / SKIP] s › c` after `== Résumé / Summary`.
  - `parse_scenario_list(text: str) -> list[str]` — first column of `run.py --list` lines that do not start with a space.
  - `screenshots_since(out_dir: Path, t0: float) -> list[Path]`; `xml_texts(xml: Path) -> list[str]` (`text` and `content-desc` attributes, non-empty, in order).
  - `mobile_bench_phone.tests_checkout(root: Path, state: dict) -> Path` — `state["tests_checkout"]` or `root/mobile/erplibre_home_mobile_uia`.
  - `scenario_available(checkout: Path, name: str, python: str, run=...) -> bool` — through `run.py --list`.
  - `run_scenarios(p, checkout, scenarios, serial, python, popen=..., on_line=print, timeout=1800.0, clock=time.monotonic) -> RunOutcome` with `@dataclass class RunOutcome: code: int | None; meaning: str; results: list[CheckResult]; screenshots: list[Path]` — env `UIA_CONFIG=p.uia_env`, `SSL_CERT_FILE=p.tls_ca/ca.crt`; `start_new_session=True`; on timeout the group gets SIGTERM then SIGKILL and `meaning == "timeout"`. Before running, `check_uia_env` must be empty, else `BenchError` naming the keys.

- [ ] **Step 1: Write the failing tests:**

```python
SUMMARY = ("\n== Résumé / Summary (12s)\n"
           "  [OK] create_and_sync › task created\n"
           "  [ÉCHEC / FAIL] chat_push › notification shown\n"
           "  [IGNORÉ / SKIP] bench_setup › ntfy link\n"
           "  1 OK, 1 échec(s) / failed, 1 ignoré(s) / skipped\n")
def test_parse_run_summary(self):
    r = mb.parse_run_summary(SUMMARY)
    self.assertEqual([(x.scenario, x.check, x.status) for x in r],
        [("create_and_sync", "task created", "ok"), ("chat_push", "notification shown", "fail"),
         ("bench_setup", "ntfy link", "skip")])
def test_uia_env_carries_only_bench_urls(self):
    env = mb.uia_env(scheme="https", u=mb.urls("192.0.2.10", mb.PORTS), serial="S",
                     secrets=SECRETS, ntfy_link=mb.setup_link(...))
    self.assertEqual(mb.check_uia_env(env, "192.0.2.10", mb.PORTS), [])
    env["UIA_SYNC_SERVER"] = "https://demo.example.com"
    self.assertEqual(mb.check_uia_env(env, "192.0.2.10", mb.PORTS), ["UIA_SYNC_SERVER"])
def test_uia_env_file_is_0600_under_private_mobile_bench(self): ...
def test_run_scenarios_sets_uia_config_and_ssl_cert_file(self): ...
def test_run_scenarios_timeout_kills_the_group(self):
    out = ph.run_scenarios(P, CHECKOUT, ["chat_push"], "S", "python3", popen=hanging_popen,
                           timeout=5, clock=fake_clock_stepping(10))
    self.assertEqual(out.meaning, "timeout"); self.assertTrue(hanging_popen.group_killed)
def test_scenario_list_and_availability(self): ...
def test_screenshots_since_keeps_newer_png_only(self): ...
```

- [ ] **Step 2: Run** — Expected: FAIL. **Step 3: Implement.** **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** — `[ADD] todo mobile: bench scenario runs with their own uiautomator env`.

---

### Task 10: Bench facade and the TUI shell (header, Server, Log, quit)

**Files:**
- Create: `script/todo/mobile_bench_control.py`, `script/todo/mobile_bench_tui.py`
- Modify: `script/todo/todo_i18n.py`
- Test: `test/test_mobile_bench_tui.py`

**Interfaces:**
- Consumes: Tasks 1–9.
- Produces:
  - `mobile_bench.BenchStatus` dataclass: `server: str` (`"no db" | "building template" | "stopped" | "starting" | "running" | "degraded" | "error"`), `degraded: list[str]`, `scheme: str`, `lan_ip: str | None`, `lan_changed: bool`, `phone: str`, `phone_state: str`, `ca: str` (`"unknown" | "confirmed" | "not installed"`), `template: str` (`"missing" | "stale" | "ok"`), `module: ModuleSource | None`, `module_newer: bool`, `urls: dict`, `ports: dict`, `cert_expiry: datetime | None`, `problems: list[str]`.
  - `mobile_bench_control.Bench(root: Path, run=subprocess.run, popen=subprocess.Popen, log=None)` with methods `status() -> BenchStatus`, `create()`, `reset()`, `drop(all_: bool = False)`, `start_all()`, `stop_all()`, `set_scheme(scheme)`, `reissue_cert()`, `fetch_module() -> tuple[bool, str]`, `users() -> dict`, `follow_lan_change()`; Task 11 adds the device methods. Every method logs the exact argv it runs through `log(source, line)`.
  - `mobile_bench_tui.header_segments(s: BenchStatus) -> list[tuple[str, str]]` — (text, style) for `Server ● <state> <scheme>`, `LAN <ip>`, `Phone ● <label>`, `CA ✓/?/✗`, `Template ✓ <sha7>`; style `green`/`yellow`/`red` with a one-word reason.
  - `build_app(bench, *, tick_seconds: float = 5.0, confirm_quit=True)` → Textual `App`; tabs Server (1), Phone (2), Tests (3), Emulators (4), Log (5); Server keys `c r d D s h k m u`; Log: `RichLog` with source filter and `f` follow.
  - `run_tui(root: Path | None = None) -> int`; `main(argv=None)` for `python script/todo/mobile_bench_tui.py`.
  - Quit asks « stop servers / leave running » (default stop); `confirm_quit=False` in tests.

- [ ] **Step 1: Write the failing tests** (`AsyncCase`, `app.run_test(size=(140, 50))`, a `FakeBench` with the method set above that records calls and returns canned `BenchStatus`):

```python
def test_header_is_red_without_lan_ip(self):
    self.assertIn("red", [style for _, style in tui.header_segments(status(lan_ip=None))])
async def test_server_keys_call_the_bench(self):
    async with app.run_test(size=(140, 50)) as pilot:
        await pilot.press("1", "c"); await pilot.pause()
        self.assertIn("create", fake.calls)
async def test_drop_all_needs_a_second_key(self): ...        # "D" alone does not call drop(all_=True); "D" then "y" does
async def test_module_line_shows_sha7_and_version(self): ... # "c9d42c8 18.0.1.6.0" from a fake ModuleSource; "newer commit available" when module_newer
async def test_m_fetches_and_logs_the_git_command(self): ...
async def test_stale_template_shows_a_banner(self): ...
async def test_log_filter_by_source(self): ...
async def test_lan_change_turns_yellow_and_one_key_follows_it(self): ...  # lan_changed=True -> yellow LAN segment; the action calls follow_lan_change once
```

- [ ] **Step 2: Run** `.venv.erplibre/bin/python -m unittest test.test_mobile_bench_tui -v` — Expected: FAIL (module missing).
- [ ] **Step 3: Implement** following `script/test/couverture_tui.py`: lazy textual import in `build_app`, `textual_setup.ensure()` in `run_tui`, background work via `@work(thread=True)` + `call_from_thread`, builds under `App.suspend`. Strings through `todo_i18n.t` with new fr/en keys.
- [ ] **Step 4: Run** — Expected: PASS.
- [ ] **Step 5: Commit** — `[ADD] todo mobile: bench TUI with the Server and Log panels`.

---

### Task 11: TUI Phone, Tests and Emulators panels

**Files:**
- Modify: `script/todo/mobile_bench_control.py`, `script/todo/mobile_bench_tui.py`, `script/todo/todo_i18n.py`
- Test: `test/test_mobile_bench_tui.py`

**Interfaces:**
- Consumes: Tasks 6–10.
- Produces:
  - `Bench` device methods: `devices() -> list[Appareil]`, `wifi_auto()`, `pair(hote_port, code)`, `disconnect()`, `reconnect_tick() -> str` (one `mobile_adb.reconnect_step`, stores memory in `state.json["adb"]`, ignored when `auto_reconnect` is off), `build_install(serial, bench=True) -> str` (install outcome), `bench_setup_available() -> bool`, `run_bench_setup(serial) -> RunOutcome`, `push_prerequisites(serial) -> list[list[str]]` (listed) and `apply_prerequisites(serial)`, `install_ca(serial)`, `webview(serial) -> tuple[str | None, str | None]` (version, problem), `avds()`, `start_avd(name)`, `stop_emulator(serial)`, `kvm_problem()`, `run(scenarios, serial) -> RunOutcome`.
  - Phone keys `w p x b a n i`; Tests: target selector, scenario checklist, `enter` runs; Emulators keys `e q`.
  - `chat_push` is disabled with its reason when ntfy is not running or the setup link is missing; every scenario is disabled on a target whose `webview()` problem is not None; `a` is disabled with « bench_setup is not in the tests checkout yet » while `bench_setup_available()` is false.
  - `run_bench_setup` over https sets `state["ca"] = "confirmed"` on success and `"not installed"` when its output carries a TLS/certificate error, then opens the CA steps (`i`).
  - `reachability(serial) -> dict[int, bool | None]` — `can_reach` on each LAN-facing port, shown when a setup or a run cannot reach the server.
  - `build_install` result `"incompatible_signature"` shows the `REFUSAL` text and leaves `state["variant"]` unchanged.
  - Results `DataTable` columns scenario › check › status › detail; failure screenshots listed, preview with `textual-image` when importable, else `xdg-open`.

- [ ] **Step 1: Write the failing tests:**

```python
async def test_incompatible_signature_shows_the_refusal(self): ...  # fake build_install -> "incompatible_signature"; text contains "never uninstalls"
async def test_a_is_disabled_until_bench_setup_exists(self): ...
async def test_low_webview_target_cannot_run(self):               # fake webview -> ("74.0", problem)
    ... ; await pilot.press("3", "enter"); self.assertNotIn("run", fake.calls)
async def test_chat_push_disabled_without_ntfy(self): ...
async def test_results_table_from_a_canned_summary(self): ...     # SUMMARY from Task 9 -> 3 rows
async def test_timeout_row_is_shown(self): ...                   # RunOutcome(meaning="timeout")
async def test_reconnect_tick_runs_on_the_interval(self): ...    # tick_seconds=0.05
async def test_emulator_tab_disabled_without_kvm(self): ...
async def test_prerequisites_are_listed_before_they_run(self): ...
async def test_tls_error_in_bench_setup_marks_ca_not_installed(self): ...
```

- [ ] **Step 2: Run** — Expected: FAIL. **Step 3: Implement.** **Step 4: Run** `.venv.erplibre/bin/python -m unittest test.test_mobile_bench_tui test.test_todo_mobile_bench -v` — Expected: PASS.
- [ ] **Step 5: Commit** — `[ADD] todo mobile: bench TUI phone, tests and emulator panels`.

---

### Task 12: TODO › Execute › Mobile entry [14] and documentation

**Files:**
- Modify: `script/todo/mobile_menu.py` (`prompt_execute_mobile`, new `_mobile_bench_tui`), `script/todo/todo_i18n.py`, `test/test_todo_menu.py` (`TestMobileMenuNumbering.EXPECTED`), `script/todo/README.base.md` (then `README.md`, `README.fr.md` regenerated)
- Test: `test/test_todo_menu.py`, `test/test_todo_mobile_uia.py`

**Interfaces:**
- Consumes: `mobile_bench_tui.py` `main`, `todo_journal.lancer_au_terminal`, `textual_setup.ensure`.
- Produces: entry `[14]` « Mobile test bench (TUI) » in a new section « Test bench » after « Diagnostic »; `_mobile_bench_tui(self)` runs `todo_journal.lancer_au_terminal([sys.executable, "script/todo/mobile_bench_tui.py"], check=False, jusqu_au_bout=True)` and returns its code (None without Textual).

- [ ] **Step 1: Write the failing tests:** add `"Mobile test bench": "_mobile_bench_tui"` to `EXPECTED`; a test that `_mobile_bench_tui` passes exactly that argv with `check=False, jusqu_au_bout=True` (mock `lancer_au_terminal` and `textual_setup.ensure`).
- [ ] **Step 2: Run** `.venv.erplibre/bin/python -m unittest test.test_todo_menu test.test_todo_mobile_uia -v` — Expected: FAIL.
- [ ] **Step 3: Implement** the entry, the i18n keys (fr/en), and a « Mobile test bench » section in `script/todo/README.base.md` (what it starts, ports, the one-time CA install, how to retire the CA from the phone, that it never uninstalls) plus the file-table rows for the new modules; regenerate with `source .venv.erplibre/bin/activate && mmg --yes script/todo/README.base.md`.
- [ ] **Step 4: Run** the tests — Expected: PASS; `git diff --stat` shows the three README files.
- [ ] **Step 5: Run the full unit suite** `.venv.erplibre/bin/python -m unittest discover -s test -p "test_*.py"` — Expected: no new failure compared with the branch base.
- [ ] **Step 6: Commit** — `[ADD] todo mobile: menu entry and documentation for the test bench`.

---

### Task 13: App repo — `-PtrustUserCa` (branch `dev/mobile_chat`)

**Precondition:** the app checkout `mobile/erplibre_home_mobile` is on `dev/mobile_chat` with a clean working tree (`git status --short` empty). Otherwise stop and ask; never stash or reset someone else's work.

**Files (app repo):**
- Create: `android/app/src/main/res/xml/network_security_config_bench.xml`
- Modify: `android/app/build.gradle` (the `lanCleartext` block)

**Interfaces:**
- Consumes: `compile_and_run.sh --bench` (Task 7) passes `-PlanCleartext -PtrustUserCa`.
- Produces: with `trustUserCa`, `netSecConfig = "network_security_config_bench"` and `cleartextAllowed = "true"`; the XML has `cleartextTrafficPermitted="true"` and `<trust-anchors><certificates src="system"/><certificates src="user"/></trust-anchors>`. Without the property, release and `-PlanCleartext` builds are byte-for-byte unchanged in their manifest placeholders. No `<debug-overrides>`.

- [ ] **Step 1: Build without the property** `(cd android && ./gradlew :app:processDebugMainManifest -PlanCleartext)` and note the merged manifest's `networkSecurityConfig` — Expected: `@xml/network_security_config_lan`.
- [ ] **Step 2: Implement** the property and the XML.
- [ ] **Step 3: Build with it** `(cd android && ./gradlew :app:processDebugMainManifest -PlanCleartext -PtrustUserCa)` — Expected: merged manifest names `@xml/network_security_config_bench`; Step 1's command still gives `network_security_config_lan`; a plain `:app:processReleaseMainManifest` gives `network_security_config`. No device is used.
- [ ] **Step 4: Commit in the app repo** — `[ADD] android: bench build trusts user CAs with -PtrustUserCa`.

---

### Task 14: App repo — scenario `bench_setup` (branch `dev/mobile_uiautomator`)

**Precondition:** in `mobile/erplibre_home_mobile_uia`, the `chat_push` work is committed: `git status --short test-uiautomator` shows no `chat_push`, `uia/chat.py` or `uia/notifications.py` entry. Otherwise stop: this task waits for it.

**Files (app repo):**
- Create: `test-uiautomator/scenarios/bench_setup.py`, `test-uiautomator/uia/applications.py`, `test-uiautomator/tests/test_bench_setup.py`, `test-uiautomator/tests/fixtures/applications_list.xml` (invented)
- Modify: `test-uiautomator/scenarios/__init__.py` (register), `test-uiautomator/uia/config.py` (`KNOWN_KEYS` += `UIA_BENCH_SETUP`, `UIA_NTFY_LINK`), `test-uiautomator/README.md`

**Interfaces:**
- Consumes: `UIA_CHAT_SERVER`, `UIA_CHAT_DB`, `UIA_SELF_LOGIN`, `UIA_SELF_PASSWORD`, `UIA_ALLOW_HTTP`, `UIA_NTFY_LINK`, `UIA_BENCH_SETUP` (Task 9 writes them).
- Produces:
  - `NAME = "bench_setup"`, `TITLE`, `run(ctx)`.
  - Without `UIA_BENCH_SETUP=1` every check is SKIP « only the bench runs bench_setup », so a run of every scenario against the user's own server adds nothing.
  - `uia.applications.find_entry(xml: str, url: str, username: str) -> bool`; `add_application(ctx, method="ui")` fills `#app-add__url`, `#app-add__username`, `#app-add__password`, `#app-add__database` and submits; never opens an edit route, never presses delete.
  - Biometric prompt: waits up to 60 s, then FAIL with « touch the sensor » (run.py exit 1).
  - http: turns on « Autoriser http »; then pastes `UIA_NTFY_LINK` in Options › Notifications du clavardage for the bench account only.

- [ ] **Step 1: Write the failing tests** (`python3 -m unittest discover -s tests` from `test-uiautomator`): `test_find_entry_matches_url_and_username` on the invented fixture; `test_skips_without_bench_flag`; `test_never_targets_edit_or_delete` (the scenario source holds no edit route and no delete selector); `test_registered_in_scenarios`.
- [ ] **Step 2: Run** — Expected: FAIL. **Step 3: Implement.** **Step 4: Run** — Expected: PASS; `python3 run.py --list` lists `bench_setup` (no device needed for `--list`).
- [ ] **Step 5: ERPLibre side check:** `Bench.bench_setup_available()` against this checkout — Expected: True.
- [ ] **Step 6: Commit in the app repo** — `[ADD] uiautomator: bench_setup scenario adds the bench application`.
