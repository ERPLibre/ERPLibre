#!/usr/bin/env bash
# Build + sync + cap run for the ERPLibre mobile app.
#
# Defaults: full release-quality build (every ABI for whisper.cpp, every
# manifest tar.gz, the workspace-root bundle, etc). Drop in any of these
# env vars to trim the dev iteration cycle. Stack as needed.
#
# ── 1. Skip the manifest repos bundle ────────────────────────────────────
# Saves the vite build time spent archiving every manifest repo. The
# Code tool's 'browse a manifest repo' flow fail-softs
# (BundleNotShippedError). The bundle verifier is skipped too: an empty
# manifest.json is then the expected result, not a failed transfer.
#
#   BUNDLE_SKIP_REPOS=1 ./mobile/compile_and_run.sh
#
# ── 1b. Bundle only some repos ───────────────────────────────────────────
# vite reads the manifest at ERPLIBRE_MANIFEST_PATH instead of
# .repo/local_manifests/erplibre_manifest.xml, and takes
# dirname(manifest)/../.. as the root of the repo paths: a reduced
# manifest therefore lives two levels under the ERPLibre root
# (TODO › Run › Mobile writes mobile/.bundle/manifest.xml). The bundle
# verifier then accepts any non-empty transfer (--min-files 1).
#
#   ERPLIBRE_MANIFEST_PATH="$PWD/mobile/.bundle/manifest.xml" \
#       ORG_GRADLE_PROJECT_slimApk=false ./mobile/compile_and_run.sh
#
# ── 1c. Keep the code sources in the APK ─────────────────────────────────
# android/app/build.gradle builds a "slim" APK by default: it leaves out
# repos/ (the manifest repos archives) AND repo/ (the app's own source,
# Code › Bundle › Mobile), whatever vite bundled. The gradle property
# slimApk=false keeps both; `npx cap run android` passes no property, but
# gradle reads it from ORG_GRADLE_PROJECT_slimApk in the environment. With
# every manifest repo, the APK weighs hundreds of MB, over 1 GB on a full
# manifest, and the phone may refuse the install.
#
#   BUNDLE_SKIP_REPOS=1 ORG_GRADLE_PROJECT_slimApk=false \
#       ./mobile/compile_and_run.sh
#
# ── 2. Skip the workspace-root bundle ────────────────────────────────────
# Saves ~3 s of vite build + ~28 MB of APK assets. The Code tool's
# 🏠 ERPLibre racine button fail-softs the same way.
#
#   BUNDLE_SKIP_ERPLIBRE=1 ./mobile/compile_and_run.sh
#
# ── 3. Skip the whisper.cpp native build ─────────────────────────────────
# Saves ~5 min of NDK compile the first time and ~3.5 MB of APK lib/.
# Transcription becomes a no-op at runtime; everything else works.
# MainActivity gates the WhisperPlugin registration on BuildConfig.SKIP_WHISPER.
#
#   BUNDLE_SKIP_WHISPER=1 ./mobile/compile_and_run.sh
#
# A sentencepiece that fetches protobuf and flatbuffers needs a host protoc
# and a host flatc for the native build. Before step 1, the script asks the
# app's android/tools/build-host-tools.sh for them
# (script/mobile/lib_host_tools.sh): when any is missing, a terminal gets ONE
# question « Construire les outils hôtes maintenant ? [o/N] »; no, no
# terminal or EL_NON_INTERACTIVE=1 stop with the command to run. One build
# serves every checkout, from ~/.cache/erplibre/<tool>-<version>/.
# BUNDLE_SKIP_WHISPER=1 skips the check.
#
# ── 4. Strip ABI variants ────────────────────────────────────────────────
# By default the APK only ships arm64-v8a (modern phones — saves ~50%
# of the native libs section). Set ALL_ABIS=1 to package every ABI
# (arm64-v8a + armeabi-v7a + x86 + x86_64) — needed when you run on an
# emulator or want to keep options open.
#
#   ALL_ABIS=1 ./mobile/compile_and_run.sh
#
# ── 5. Tune the manifest bundle parallelism ──────────────────────────────
# Defaults to nproc (logical CPUs). Override the worker pool size if
# disk I/O becomes the bottleneck on slower drives.
#
#   BUNDLE_PARALLEL=4 ./mobile/compile_and_run.sh
#
# ── 6. Choose the device ─────────────────────────────────────────────────
# CAP_TARGET holds an adb serial (`adb devices`). With it, gradle builds
# the APK and `adb -s` installs and launches it, as under --lan-cleartext:
# `npx cap run android` is left out, because its deployer, native-run,
# lists the devices itself and runs `adb shell getprop` on every line of
# `adb devices -l` at once, so one entry that does not answer (offline,
# unauthorized, a stale Wi-Fi entry) drops every phone from its list, and
# --target then stops on "Invalid target ID". Without a serial, adb refuses
# as soon as it sees two devices, the same phone over USB and Wi-Fi
# included. adb comes from the PATH, then from platform-tools under
# $ANDROID_SDK_ROOT, $ANDROID_HOME and ~/Android/Sdk, the order the TODO
# follows. TODO › Run › Mobile asks for the device and sets it; without
# CAP_TARGET, `npx cap run android` shows its own target menu.
#
#   CAP_TARGET=<serial> ./mobile/compile_and_run.sh
#
# ── 7. Bench build ───────────────────────────────────────────────────────
# --bench builds the APK of the local mobile test bench: --lan-cleartext
# plus the gradle property trustUserCa, which makes the APK trust the CAs
# the user installs on the device (the bench CA among them). Gradle
# ignores a property the app does not read: an app without it builds a
# cleartext APK that refuses the bench certificate.
#
#   CAP_TARGET=<serial> ./mobile/compile_and_run.sh --bench
#
# ── 8. Build another checkout of the app ─────────────────────────────────
# MOBILE_APP_DIR names the app checkout to build, relative to the ERPLibre
# root or absolute; it defaults to mobile/erplibre_home_mobile. A git
# worktree of the app on another branch builds this way, with this
# script's options. The first output line is « Application : <directory>
# (<branch>) », « hors git » outside a git checkout, so the log shows what
# was built; a directory that does not exist stops the script before any
# build.
#
#   MOBILE_APP_DIR=<app worktree> BUNDLE_SKIP_REPOS=1 BUNDLE_SKIP_ERPLIBRE=1 \
#       BUNDLE_SKIP_WHISPER=1 CAP_TARGET=<serial> ./mobile/compile_and_run.sh --bench
#
# ── 9. Call probe ────────────────────────────────────────────────────────
# --call-probe adds the phase 0 call probe of the app: the web build runs
# with CALL_SPIKE=1 (vite.config.ts) and gradle gets the property callSpike
# (android/app/build.gradle). Like --lan-cleartext, it builds through
# gradle and installs through adb: `npx cap run android` passes no property
# to gradle. It combines with --bench, its usual use, and with
# --lan-cleartext. The probe stays off in the APK until it is switched on
# in the app (Options › À propos & maintenance › Sonde d'appel (banc),
# developer mode). An app checkout that reads neither builds without it.
#
#   MOBILE_APP_DIR=<app checkout with the probe> BUNDLE_SKIP_REPOS=1 \
#       BUNDLE_SKIP_ERPLIBRE=1 CAP_TARGET=<serial> \
#       ./mobile/compile_and_run.sh --bench --call-probe
#
# ── 10. Voice calls (bench) ──────────────────────────────────────────────
# CALL_VOICE=1, read from the environment, turns the app's voice calls on
# in the web build (vite.config.ts reads it): the bench APK that m5 of
# long_test/mobile_bench_calls_spike.py measures with --app call, never a
# release. It requires --bench: without it, the script stops before any
# build. Only the web build receives it, like CALL_SPIKE, and that build
# runs in development mode (`npm run build:dev`): a production build drops
# the console, and with it the page's [call] lines that m5 reads. Any other
# value, or none, builds the app as it ships. It combines with
# --call-probe; an app checkout that does not read it builds without voice
# calls.
#
#   CALL_VOICE=1 MOBILE_APP_DIR=<app checkout> BUNDLE_SKIP_REPOS=1 \
#       BUNDLE_SKIP_ERPLIBRE=1 CAP_TARGET=<serial> \
#       ./mobile/compile_and_run.sh --bench
#
# ── Progress markers ─────────────────────────────────────────────────────
# Before each step the script prints one line "==> [n/4] <step>", n from 1
# to 4: the web bundle (npm, vite and the bundle verifier), the Capacitor
# sync, the Gradle build, the adb install. The bench TUI reads them to show
# the step in progress; their "==> [n/4]" form stays as it is. Without
# CAP_TARGET, --lan-cleartext, --bench or --call-probe, `npx cap run
# android` builds and installs in one go: step 3 covers both and step 4
# never prints.
#
# ── Install refusal ──────────────────────────────────────────────────────
# Through adb, the install is `install -r`, which keeps the app's data.
# When the installed app is signed with another key, adb answers
# INSTALL_FAILED_UPDATE_INCOMPATIBLE: only an uninstall would get past it,
# and an uninstall erases the app's data. The script then prints why and
# exits with code 3; it never uninstalls.
#
# ── Combos pratiques ─────────────────────────────────────────────────────
# Emulator dev (every ABI for x86_64 host):
#
#   ALL_ABIS=1 ./mobile/compile_and_run.sh
#
# For TS / SCSS only iterations, prefer ./mobile/compile_and_run_livereload.sh
# instead — it installs the APK once, then HMR-reloads on every save.
#
# ─────────────────────────────────────────────────────────────────────────
# 🚀 Ligne magique pour la boucle dev la plus serrée
# (no manifest, no workspace, no whisper, arm64 only, slim APK, bundle
# verifier skipped since nothing is transferred) :
#
#   BUNDLE_SKIP_REPOS=1 BUNDLE_SKIP_WHISPER=1 BUNDLE_SKIP_ERPLIBRE=1 \
#       ./mobile/compile_and_run.sh
# ─────────────────────────────────────────────────────────────────────────

# Le dépôt construit : MOBILE_APP_DIR, relatif à la racine ERPLibre ou
# absolu, sinon le dépôt de l'application (section 8 de l'en-tête).
APP_DIR="${MOBILE_APP_DIR:-mobile/erplibre_home_mobile}"
if [[ ! -d "${APP_DIR}" ]]; then
  if [[ -n "${MOBILE_APP_DIR:-}" ]]; then
    echo "MOBILE_APP_DIR=${MOBILE_APP_DIR} : ce répertoire n'existe pas, rien n'est construit."
  else
    echo "Please, run installation ./mobile/install_mobile_dev.sh before run this script ./mobile/compile_and_run.sh"
  fi
  exit 1
fi

# `--lan-cleartext` produit l'APK de DEMONSTRATION, qui tolere le HTTP en
# clair vers une adresse du reseau local. Sans lui, Android refuse la requete
# AVANT que l'application la voie — « Cleartext HTTP traffic to <adresse> not
# permitted » — et la passerelle en Wi-Fi ne joint rien. Comme une
# reconstruction ordinaire remplace l'APK de demonstration en silence, la
# demonstration Wi-Fi retombe a chaque passage ici sans cette option.
#
# `--bench` produit l'APK du banc d'essai mobile : celui de demonstration,
# plus la propriete gradle trustUserCa, qui fait accepter a l'APK les
# autorites que l'utilisateur installe sur l'appareil (section 7 de
# l'en-tete).
#
# `--call-probe` ajoute la sonde d'appel de l'application : la compilation
# web tourne sous CALL_SPIKE=1 et gradle recoit la propriete callSpike
# (section 9 de l'en-tete). Elle passe par gradle et adb, comme
# `--lan-cleartext`, et se combine avec les deux autres options.
LAN_CLEARTEXT=""
TRUST_USER_CA=""
CALL_PROBE=""
for argument in "$@"; do
  case "$argument" in
    --lan-cleartext) LAN_CLEARTEXT="oui" ;;
    --call-probe) CALL_PROBE="oui" ;;
    --bench)
      LAN_CLEARTEXT="oui"
      TRUST_USER_CA="oui"
      ;;
    *)
      echo "argument inconnu : $argument"
      exit 1
      ;;
  esac
done
# CALL_VOICE=1 from the environment turns voice calls on (section 10 of the
# header); it leaves the environment here, so the web build alone gets it.
CALL_VOICE_ON=""
if [[ "${CALL_VOICE:-}" == "1" ]]; then
  if [[ -z "${TRUST_USER_CA}" ]]; then
    echo "CALL_VOICE=1 ne vaut que pour une compilation du banc (--bench) :"
    echo "  CALL_VOICE=1 ./mobile/compile_and_run.sh --bench"
    exit 1
  fi
  CALL_VOICE_ON="oui"
fi
unset CALL_VOICE

WORKSPACE="$(pwd)"

# Les outils hôtes se règlent AVANT les minutes du bundle web : une
# compilation native qui en manque n'échouerait qu'à l'étape Gradle (section 3
# de l'en-tête).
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
echo "Application : $(pwd) ($(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo 'hors git'))"

echo "==> [1/4] web bundle (npm install, npm run build)"
npm install
# CALL_SPIKE and CALL_VOICE reach the web build only, the one step that
# reads them. Under CALL_VOICE=1 that build runs in development mode, which
# keeps the console and the page's [call] lines (section 10 of the header).
BUILD_ENV=()
BUILD_SCRIPT=build
if [[ -n "${CALL_PROBE}" ]]; then
  BUILD_ENV+=(CALL_SPIKE=1)
fi
if [[ -n "${CALL_VOICE_ON}" ]]; then
  echo "  Appels vocaux allumés (CALL_VOICE=1) : APK du banc pour m5 --app call,"
  echo "  jamais une version publiée."
  echo "  Compilation web en mode développement (npm run build:dev) : elle"
  echo "  garde les lignes [call] que lit m5."
  BUILD_ENV+=(CALL_VOICE=1)
  BUILD_SCRIPT=build:dev
fi
env "${BUILD_ENV[@]}" npm run "${BUILD_SCRIPT}" || exit 1

# Le transfert des dépôts du manifeste DANS l'application est ce qui fait
# l'intérêt de son navigateur de code hors ligne, et il peut être vide sans que
# la compilation le dise. Ces dépôts entrent dans des conteneurs — un APK est
# un ZIP borné à 65535 entrées, quand un fichier par source en réclamait
# 124 350 —
# soit une archive tar.gz par dépôt, soit des tranches pack. Le vérificateur
# accepte les deux, prouve la présence de CHAQUE fichier promis, et relit un
# échantillon octet pour octet contre la source. Quatre pannes qu'un
# « build OK » passe sous silence : transfert vide, conteneur absent, index qui
# promet un fichier que son conteneur n'a pas, octets qui diffèrent.
#
# Même vérification que l'installation d'une VM, même script : une seule
# autorité.
#
# Sous BUNDLE_SKIP_REPOS=1, manifest.json est vide PAR CHOIX : le vérifier le
# refuserait comme un transfert vide. Un manifeste réduit
# (ERPLIBRE_MANIFEST_PATH) porte moins que le plancher d'un manifeste complet
# sans être vide : le seuil tombe à 1, et chaque fichier promis reste prouvé.
if [[ "${BUNDLE_SKIP_REPOS:-}" == "1" ]]; then
  echo "BUNDLE_SKIP_REPOS=1 : aucun dépôt transféré, vérification du transfert sautée."
else
  SEUIL=()
  if [[ -n "${ERPLIBRE_MANIFEST_PATH:-}" ]]; then
    SEUIL=(--min-files 1)
  fi
  "${WORKSPACE}/script/mobile/check_bundle_transfer.py" . --workspace "${WORKSPACE}" "${SEUIL[@]}" || exit 1
fi

echo "==> [2/4] Capacitor sync"
npx cap sync || exit 1

# Sans --lan-cleartext, --call-probe ni CAP_TARGET, `cap run` construit,
# installe et lance, après avoir montré son menu des cibles. Sinon gradle
# construit et adb pose puis ouvre l'application comme `cap run` l'aurait
# fait : `cap run` ne sait pas passer une propriété à gradle, et son
# déployeur ne voit pas toujours l'appareil que CAP_TARGET désigne
# (section 6 de l'en-tête).
if [[ -z "${LAN_CLEARTEXT}" && -z "${CALL_PROBE}" && -z "${CAP_TARGET:-}" ]]; then
  echo "==> [3/4] npx cap run android (Gradle build, install)"
  npx cap run android || exit 1
else
  GRADLE_ARGS=(:app:assembleDebug)
  if [[ -n "${LAN_CLEARTEXT}" ]]; then
    echo
    echo "  ⚠️  APK de DEMONSTRATION : le HTTP en clair est tolere par le"
    echo "      systeme. Numeros et corps des messages circulent alors en"
    echo "      clair sur le reseau. A ne pas laisser sur un appareil qui"
    echo "      sert autre chose qu'une demonstration."
    echo
    GRADLE_ARGS+=(-PlanCleartext)
  fi
  if [[ -n "${TRUST_USER_CA}" ]]; then
    echo "  APK du banc (-PtrustUserCa) : il fait confiance aux autorités"
    echo "  de certification que l'utilisateur installe sur l'appareil."
    echo
    GRADLE_ARGS+=(-PtrustUserCa)
  fi
  if [[ -n "${CALL_PROBE}" ]]; then
    echo "  APK avec la sonde d'appel (-PcallSpike, CALL_SPIKE=1) : elle"
    echo "  reste éteinte jusqu'à ce qu'on l'allume dans l'application."
    echo
    GRADLE_ARGS+=(-PcallSpike)
  fi
  echo "==> [3/4] Gradle ${GRADLE_ARGS[0]}"
  (cd android && ./gradlew "${GRADLE_ARGS[@]}") || exit 1
  ADB="$(command -v adb)"
  if [[ -z "${ADB}" ]]; then
    for SDK in "${ANDROID_SDK_ROOT:-}" "${ANDROID_HOME:-}" "${HOME}/Android/Sdk"; do
      if [[ -n "${SDK}" && -x "${SDK}/platform-tools/adb" ]]; then
        ADB="${SDK}/platform-tools/adb"
        break
      fi
    done
  fi
  if [[ -z "${ADB}" ]]; then
    echo "adb introuvable : ni dans le PATH, ni sous platform-tools du SDK Android."
    exit 1
  fi
  # La sortie d'adb passe par tee : elle s'affiche, et le refus d'une
  # signature différente s'y lit. adb le dit sur l'erreur standard, et un
  # adb ancien sort en 0 sur un échec : le texte tranche autant que le
  # code. Passer ce refus exigerait une désinstallation, qui efface les
  # données de l'application : le script sort en 3 et ne désinstalle
  # jamais.
  INSTALL_LOG="$(mktemp)"
  echo "==> [4/4] adb install -r"
  "${ADB}" ${CAP_TARGET:+-s "$CAP_TARGET"} install -r \
    android/app/build/outputs/apk/debug/app-debug.apk 2>&1 | tee "${INSTALL_LOG}"
  INSTALL_CODE="${PIPESTATUS[0]}"
  if grep -q "INSTALL_FAILED_UPDATE_INCOMPATIBLE" "${INSTALL_LOG}"; then
    rm -f "${INSTALL_LOG}"
    echo
    echo "  L'application de cet appareil est signée par une autre clé :"
    echo "  l'installer exigerait une désinstallation, qui efface ses données."
    echo "  Ce script ne désinstalle jamais."
    exit 3
  fi
  if [[ "${INSTALL_CODE}" != "0" ]] || grep -q "^Failure" "${INSTALL_LOG}"; then
    rm -f "${INSTALL_LOG}"
    exit 1
  fi
  rm -f "${INSTALL_LOG}"
  # Le paquet installé est l'applicationId de build.gradle, que
  # rename_android.sh réécrit ; ca.erplibre.home quand il n'en déclare pas.
  APP_ID="$(sed -nE "s/^[[:space:]]*applicationId[[:space:]]*=?[[:space:]]*[\"']([A-Za-z][A-Za-z0-9_.]*)[\"'].*/\\1/p" \
    android/app/build.gradle 2>/dev/null | head -n 1)"
  APP_ID="${APP_ID:-ca.erplibre.home}"
  "${ADB}" ${CAP_TARGET:+-s "$CAP_TARGET"} shell monkey -p "${APP_ID}" \
    -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1
fi

cd - || exit 1
