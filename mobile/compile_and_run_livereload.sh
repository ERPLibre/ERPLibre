#!/usr/bin/env bash
# Capacitor livereload mode: install the APK once with the WebView pointed at
# a Vite dev server on this machine, then iterate on src/**.{ts,scss,html}
# with HMR / hot reload — no rebuild, no reinstall on every change.
#
# Capacitor 8 dropped the --external flag from previous versions. The
# supported equivalents are --live-reload + --host + --port (+ optional
# --forwardPorts to enable 'adb reverse' so the phone can hit localhost
# over USB). `cap run --live-reload` points the WebView at that address
# but starts no server: this script starts the Vite dev server itself
# (`npx vite --port <port> --strictPort`, from the app directory), waits
# until its port answers, then runs `cap run`. Without the server, the
# WebView shows "web page not available".
#
# The dev server's output goes to a log file whose path the script prints.
# `cap run` stays in the foreground until Ctrl+C ("Press Ctrl+C to quit");
# Ctrl+C, the end of `cap run` or any exit of the script stops the dev
# server it started, and only that one: it runs in its own process group,
# because `npx` leaves its child server running when only `npx` is killed.
#
# A port that already answers is refused before anything starts, with the
# listening process when `ss` names it: a server left from another run or
# another checkout would serve other sources. Stop it, or pick another
# LIVERELOAD_PORT. LIVERELOAD_WAIT (seconds, default 60) bounds the wait
# for the dev server.
#
# This script defaults to the USB-tethering path (--forwardPorts) which
# uses `adb reverse` to route the phone's localhost:5173 back to this
# machine. No WiFi config required, works on any network, only USB cable
# + adb. The dev server then listens on 127.0.0.1 only: `adb reverse`
# connects to the IPv4 loopback first, where a "localhost" bind may land on
# ::1 alone.
#
# Set LIVERELOAD_HOST=auto (or any LAN IP) to switch to WiFi mode — the
# phone hits the dev machine over the LAN at the chosen IP. Phone and
# dev machine must then share the same network. The dev server then
# listens on that address only, not 0.0.0.0: the phone needs no other
# interface, and an address that is not this machine's fails at start.
#
# Override examples:
#   LIVERELOAD_HOST=auto       ./mobile/compile_and_run_livereload.sh
#       Auto-detect LAN IP via `hostname -I`. Phone connects over WiFi.
#
#   LIVERELOAD_HOST=<lan-ip>   ./mobile/compile_and_run_livereload.sh
#       Explicit LAN IP. Useful when `hostname -I` returns the wrong
#       interface (multiple NICs, VPN, etc.).
#
#   LIVERELOAD_PORT=5174       ./mobile/compile_and_run_livereload.sh
#       Use port 5174 instead of the default 5173. Both the dev server
#       and the adb-reverse port are remapped together.
#
#   LIVERELOAD_HOST=auto LIVERELOAD_PORT=5174 \
#       ./mobile/compile_and_run_livereload.sh
#       Stack overrides as expected.
#
#   CAP_TARGET=<serial>        ./mobile/compile_and_run_livereload.sh
#       Install on this adb serial (`adb devices`) through --target,
#       instead of the Capacitor target menu, which also lists the
#       emulators (AVDs). TODO › Run › Mobile asks for the device and sets
#       it. Live reload needs `cap run`, hence its deployer, native-run,
#       which lists the devices itself: it runs `adb shell getprop` on every
#       line of `adb devices -l` at once, so one entry that does not answer
#       (offline, unauthorized, a stale Wi-Fi entry) drops every phone, and
#       --target then stops on "Invalid target ID". The script first asks
#       Capacitor for its targets and, when the serial is not among them,
#       says so and stops before the dev server starts.
#
# Trade-offs vs compile_and_run.sh:
#   ✓ ~500 ms iteration on TS / SCSS / template changes
#   ✗ Native code changes (Java, Gradle, AndroidManifest, migrations)
#     still need a full rebuild via compile_and_run.sh
#   ✗ Asset URLs differ from prod — final QA must happen against the
#     regular build.

# Le dépôt de l'application que lance ce script, celui que vérifie la garde
# des outils hôtes.
APP_DIR="mobile/erplibre_home_mobile"
if [[ ! -d "${APP_DIR}" ]]; then
  echo "Please, run installation ./mobile/install_mobile_dev.sh before run this script ./mobile/compile_and_run_livereload.sh"
  exit 1
fi

# `cap run` construit l'APK, compilation native comprise : même garde des
# outils hôtes que compile_and_run.sh (script/mobile/lib_host_tools.sh).
. ./script/install/lib_non_interactive.sh
# Le JDK et le SDK Android, que l'installateur de l'application désigne et
# que Gradle comme le déployeur de `cap run` lisent dans l'environnement
# (script/mobile/lib_android_sdk.sh). Avant les outils hôtes : sans SDK
# la compilation ne peut pas aboutir, et l'installateur construit aussi
# ces outils.
. ./script/mobile/lib_android_sdk.sh
el_android_ready "${APP_DIR}" || exit 1
. ./script/mobile/lib_host_tools.sh
el_host_tools_ready "${APP_DIR}" || exit 1

cd "${APP_DIR}" || exit 1

npm install

PORT="${LIVERELOAD_PORT:-5173}"
HOST="${LIVERELOAD_HOST:-localhost}"

if [[ "$HOST" == "auto" ]]; then
  # First non-loopback IPv4 on this machine.
  HOST="$(hostname -I 2>/dev/null | awk '{print $1}')"
  if [[ -z "$HOST" ]]; then
    echo "[livereload] could not detect LAN IP via 'hostname -I' — falling back to localhost"
    HOST="localhost"
  fi
fi

if [[ -n "${CAP_TARGET:-}" ]]; then
  # `--list --json` prints the targets as Capacitor's deployer sees them,
  # one {"name", "api", "id"} object each, without spaces.
  TARGETS="$(npx cap run android --list --json 2>/dev/null)"
  if ! grep -qF "\"id\":\"${CAP_TARGET}\"" <<<"$TARGETS"; then
    echo "[livereload] Capacitor's deployer (native-run) does not list ${CAP_TARGET}."
    echo "             It reads every line of 'adb devices -l', and one entry that"
    echo "             does not answer (offline, unauthorized, a stale Wi-Fi entry)"
    echo "             hides every phone: disconnect or unplug that entry, or build"
    echo "             with ./mobile/compile_and_run.sh, which installs through adb -s."
    echo "             Targets it lists: ${TARGETS:-none}"
    exit 1
  fi
fi

# Wi-Fi mode binds the dev server to HOST itself; USB mode to the IPv4
# loopback, which `adb reverse` reaches.
if [[ "$HOST" == "localhost" || "$HOST" == "127.0.0.1" ]]; then
  USB_MODE=1
  BIND="127.0.0.1"
else
  USB_MODE=0
  BIND="$HOST"
fi
WAIT="${LIVERELOAD_WAIT:-60}"
if [[ ! "$WAIT" =~ ^[0-9]+$ ]]; then
  echo "[livereload] LIVERELOAD_WAIT must be a whole number of seconds, not '${WAIT}'."
  exit 1
fi

# Succeeds when something accepts a TCP connection on $1:$2. The subshell
# keeps a failed /dev/tcp redirection from ending the script.
port_answers() {
  (: <>"/dev/tcp/${1}/${2}") 2>/dev/null
}

port_busy_message() {
  echo "[livereload] port ${PORT} is already in use on ${BIND}: the dev server cannot start."
  if command -v ss >/dev/null 2>&1; then
    ss -Hltnp "sport = :${PORT}" 2>/dev/null | sed 's/^/             /'
  fi
  echo "             Stop that process, or choose another port: LIVERELOAD_PORT=$((PORT + 1))."
}

if port_answers "$BIND" "$PORT"; then
  port_busy_message
  exit 1
fi

VITE_PID=""
VITE_LOG="$(mktemp "${TMPDIR:-/tmp}/erplibre_livereload_vite.XXXXXX")" || exit 1

# Stops the dev server's process group: `npx` runs the server as a child,
# which a signal to `npx` alone leaves running. TERM first, KILL after 5 s.
stop_dev_server() {
  [[ -n "$VITE_PID" ]] || return 0
  local pid="$VITE_PID"
  VITE_PID=""
  kill -TERM -- "-${pid}" 2>/dev/null || return 0
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    kill -0 -- "-${pid}" 2>/dev/null || break
    sleep 0.5
  done
  kill -KILL -- "-${pid}" 2>/dev/null
  echo "[livereload] dev server stopped (log: ${VITE_LOG})"
}
trap stop_dev_server EXIT
trap 'exit 130' INT
trap 'exit 129' HUP
trap 'exit 143' TERM

echo "[livereload] starting the Vite dev server on ${BIND}:${PORT}, log: ${VITE_LOG}"
# `set -m` gives the background job its own process group (PGID = PID),
# which stop_dev_server signals whole. Its stdin is /dev/null: in another
# process group, a read from the terminal would stop it.
set -m
npx vite --port "$PORT" --strictPort --host "$BIND" </dev/null >"$VITE_LOG" 2>&1 &
VITE_PID=$!
set +m

ELAPSED=0
until port_answers "$BIND" "$PORT"; do
  if ! kill -0 "$VITE_PID" 2>/dev/null; then
    if grep -qi "already in use" "$VITE_LOG"; then
      port_busy_message
    else
      echo "[livereload] the Vite dev server stopped before answering on ${BIND}:${PORT}."
    fi
    echo "             Last lines of ${VITE_LOG}:"
    tail -n 20 "$VITE_LOG" | sed 's/^/             /'
    exit 1
  fi
  if ((ELAPSED >= WAIT * 2)); then
    echo "[livereload] the Vite dev server did not answer on ${BIND}:${PORT} within ${WAIT} s (LIVERELOAD_WAIT)."
    echo "             Last lines of ${VITE_LOG}:"
    tail -n 20 "$VITE_LOG" | sed 's/^/             /'
    exit 1
  fi
  sleep 0.5
  ELAPSED=$((ELAPSED + 1))
done
echo "[livereload] dev server ready on http://${BIND}:${PORT} — Ctrl+C ends the session and stops it."

if ((USB_MODE)); then
  echo "[livereload] USB tethering mode: phone reaches dev server via 'adb reverse'."
  npx cap run android ${CAP_TARGET:+--target "$CAP_TARGET"} \
    --live-reload \
    --host="$HOST" \
    --port="$PORT" \
    --forwardPorts="${PORT}:${PORT}"
else
  echo "[livereload] WiFi mode: phone reaches dev server at http://${HOST}:${PORT}"
  echo "             Make sure phone and this machine share the same network."
  npx cap run android ${CAP_TARGET:+--target "$CAP_TARGET"} \
    --live-reload \
    --host="$HOST" \
    --port="$PORT"
fi
exit $?
