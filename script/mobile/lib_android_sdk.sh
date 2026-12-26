#!/usr/bin/env bash
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Bibliothèque SOURCÉE depuis la racine d'ERPLibre : le JDK et le SDK Android
# que la compilation de l'application mobile exige.
#
# L'installateur de l'application, install-android.sh, seul sait où il pose le
# SDK et quel JDK la compilation demande : `--print-sdk-root` en rend la
# racine, même vide, `--print-java-home` le JDK installé de la bonne version,
# ou rend 1, et `--check` écrit chaque pièce absente (JDK, outils du SDK,
# plateforme, NDK, sources natives), ou rend 0. Ce fichier ne recalcule ni chemin ni version, il lui
# pose la question, comme lib_host_tools.sh le fait pour protoc et flatc.
#
# Un installateur qui ignore ces options (dépôt mobile antérieur, celui que
# ramène un `repo sync` tant que la branche suivie ne les a pas) n'est jamais
# lancé : avec une option inconnue il installerait tout, d'où la lecture du
# script avant de l'appeler. La garde cherche alors elle-même un SDK qui a
# adb (el_android_legacy_sdk) ; sans lui elle arrête la compilation, que
# native-run ferait échouer sur ERR_SDK_NOT_FOUND après le bundle web.
# Une application sans install-android.sh n'est pas vérifiée.
#
# Dépend de script/install/lib_non_interactive.sh pour el_non_interactive.
# Les commandes proposées reprennent $0, le script appelant.

# Rend sur stdout le chemin de l'installateur de l'application sous $1 ; rend
# 1 sans rien écrire quand il manque ou ignore `--print-sdk-root`.
el_android_installer() {
  local script="$1/install-android.sh"
  [[ -f "${script}" ]] || return 1
  grep -q -- "--print-sdk-root" "${script}" || return 1
  printf '%s\n' "${script}"
}

# Rend sur stdout, une par ligne, les pièces que `--check` de l'installateur
# de l'application sous $1 déclare absentes. Rien quand tout est là ou que
# l'installateur ne répond pas aux options.
el_android_missing() {
  local script
  script="$(el_android_installer "$1")" || return 0
  bash "${script}" --check || true
}

# Exporte JAVA_HOME, ANDROID_HOME et ANDROID_SDK_ROOT que l'installateur de
# l'application sous $1 désigne, et met le JDK et platform-tools sur le PATH.
# Gradle lit ANDROID_HOME, et le déployeur de `npx cap run` (native-run) ne
# cherche sans lui que ~/Android/sdk, en minuscules. Ne fait rien quand
# l'installateur ne répond pas aux options, ou quand un des deux manque.
el_android_env() {
  local script racine java
  script="$(el_android_installer "$1")" || return 0
  java="$(bash "${script}" --print-java-home)" || return 0
  racine="$(bash "${script}" --print-sdk-root)"
  export JAVA_HOME="${java}"
  export ANDROID_HOME="${racine}"
  export ANDROID_SDK_ROOT="${racine}"
  export PATH="${java}/bin:${PATH}:${racine}/platform-tools"
}

# Rend sur stdout la racine d'un SDK Android qui a platform-tools/adb, parmi
# $ANDROID_HOME, $ANDROID_SDK_ROOT, ~/Android/Sdk et ~/android ; rend 1 sans
# rien écrire quand aucune ne l'a. Sert quand l'installateur ne répond pas.
el_android_legacy_sdk() {
  local racine
  for racine in "${ANDROID_HOME:-}" "${ANDROID_SDK_ROOT:-}" \
    "${HOME}/Android/Sdk" "${HOME}/android"; do
    if [[ -n "${racine}" && -x "${racine}/platform-tools/adb" ]]; then
      printf '%s\n' "${racine}"
      return 0
    fi
  done
  return 1
}

# Écrit pourquoi aucun SDK n'est installé quand l'installateur de
# l'application sous $1 est antérieur, et la marche qui aboutit : un
# installateur qui porte --print-sdk-root, lancé à la main, puis la
# compilation lancée directement. TODO › Installation › m refait un
# `repo sync`, qui ramène la branche suivie du dépôt mobile et son
# installateur antérieur.
el_android_legacy_message() {
  local app="$1"
  echo "Compilation Android impossible : aucun SDK Android (adb introuvable"
  echo "sous \$ANDROID_HOME, \$ANDROID_SDK_ROOT, ~/Android/Sdk ou ~/android)."
  echo "  '${app}/install-android.sh' est antérieur à cet ERPLibre (il ignore"
  echo "  --print-sdk-root) : il n'est pas lancé, il ne se relance pas sans erreur."
  echo "  Le repo sync de l'installation (TODO › Installation › m) ramène la"
  echo "  branche que suit le manifeste ; tant qu'elle ne porte pas le nouvel"
  echo "  installateur, placez le dépôt mobile sur une branche qui le porte et"
  echo "  lancez sans repasser par cette installation :"
  echo "    git -C '${app}' checkout <branche>"
  echo "    '${app}/install-android.sh' && source ~/.bashrc"
  echo "    ./mobile/compile_and_run.sh"
}

# Garde de la compilation : rend 0 quand le JDK et le SDK de l'application
# sous $1 sont là, et les exporte (el_android_env). Devant un installateur
# antérieur, un SDK qui a adb suffit : seuls ANDROID_HOME et ANDROID_SDK_ROOT
# sont exportés, le JDK reste celui de l'environnement (le bloc de ~/.bashrc
# qu'un installateur récent a écrit, ou le java du PATH). Sinon, devant un
# terminal, pose UNE question, non par défaut, et lance l'installateur sur
# oui (sudo pour les paquets du système, quelques gigaoctets de SDK). Sans
# terminal ou en mode non interactif, rien n'est installé : la commande est
# donnée et la garde rend 1, comme sur non. Sans SDK, Gradle s'arrêterait
# après les minutes du bundle web.
el_android_ready() {
  local app="$1" script manque reponse racine
  if ! script="$(el_android_installer "${app}")"; then
    [[ -f "${app}/install-android.sh" ]] || return 0
    if racine="$(el_android_legacy_sdk)"; then
      export ANDROID_HOME="${racine}"
      export ANDROID_SDK_ROOT="${racine}"
      export PATH="${PATH}:${racine}/platform-tools"
      return 0
    fi
    el_android_legacy_message "${app}"
    return 1
  fi
  manque="$(el_android_missing "${app}")"
  if [[ -z "${manque}" ]]; then
    el_android_env "${app}"
    return 0
  fi
  echo "Compilation Android impossible, il manque :"
  while IFS= read -r ligne; do
    echo "    ${ligne}"
  done <<<"${manque}"
  if [[ ! -t 0 ]] || el_non_interactive; then
    echo "  Personne pour répondre : arrêt. Installez-les une fois :"
    echo "    ${script}"
    return 1
  fi
  printf '  Lancer %s maintenant (sudo, quelques Go) ? [o/N] ' "${script}"
  read -r reponse || reponse=""
  case "$(printf '%s' "${reponse}" | tr '[:upper:]' '[:lower:]')" in
    o | oui | y | yes)
      bash "${script}" || return 1
      el_android_env "${app}"
      return 0
      ;;
  esac
  echo "  Sans eux, la compilation échouera : arrêt. Plus tard :"
  echo "    ${script}"
  return 1
}
