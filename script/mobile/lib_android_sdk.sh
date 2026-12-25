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
# Une application dont l'installateur ignore ces options (antérieure) n'est
# pas vérifiée : la compilation garde l'environnement qu'elle reçoit. Un
# installateur ancien lancé avec une option inconnue installerait tout, d'où
# la lecture du script avant de l'appeler.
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

# Garde de la compilation : rend 0 quand le JDK et le SDK de l'application
# sous $1 sont là, et les exporte (el_android_env). Sinon, devant un
# terminal, pose UNE question, non par défaut, et lance l'installateur sur
# oui (sudo pour les paquets du système, quelques gigaoctets de SDK). Sans
# terminal ou en mode non interactif, rien n'est installé : la commande est
# donnée et la garde rend 1, comme sur non. Sans SDK, Gradle s'arrêterait
# après les minutes du bundle web.
el_android_ready() {
  local app="$1" script manque reponse
  script="$(el_android_installer "${app}")" || return 0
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
