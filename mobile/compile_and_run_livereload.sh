#!/usr/bin/env bash
# Capacitor livereload mode: install the APK once with the WebView pointed at
# a Vite dev server on this machine, then iterate on src/**.{ts,scss,html}
# with HMR / hot reload — no rebuild, no reinstall on every change.
#
# Capacitor 8 dropped the --external flag from previous versions. The
# supported equivalents are --live-reload + --host + --port (+ optional
# --forwardPorts to enable 'adb reverse' so the phone can hit localhost
# over USB).
#
# This script defaults to the USB-tethering path (--forwardPorts) which
# uses `adb reverse` to route the phone's localhost:5173 back to this
# machine. No WiFi config required, works on any network, only USB cable
# + adb.
#
# Set LIVERELOAD_HOST=auto (or any LAN IP) to switch to WiFi mode — the
# phone hits the dev machine over the LAN at the chosen IP. Phone and
# dev machine must then share the same network.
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

# `cap run` construit l'APK, compilation native comprise : même garde du
# protoc hôte que compile_and_run.sh (script/mobile/lib_host_protoc.sh).
. ./script/install/lib_non_interactive.sh
. ./script/mobile/lib_host_protoc.sh
el_host_protoc_ready "${APP_DIR}" || exit 1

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

if [[ "$HOST" == "localhost" || "$HOST" == "127.0.0.1" ]]; then
  echo "[livereload] USB tethering mode: phone reaches dev server via 'adb reverse'."
  exec npx cap run android ${CAP_TARGET:+--target "$CAP_TARGET"} \
    --live-reload \
    --host="$HOST" \
    --port="$PORT" \
    --forwardPorts="${PORT}:${PORT}"
else
  echo "[livereload] WiFi mode: phone reaches dev server at http://${HOST}:${PORT}"
  echo "             Make sure phone and this machine share the same network."
  exec npx cap run android ${CAP_TARGET:+--target "$CAP_TARGET"} \
    --live-reload \
    --host="$HOST" \
    --port="$PORT"
fi
