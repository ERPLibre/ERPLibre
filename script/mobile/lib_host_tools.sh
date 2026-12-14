#!/usr/bin/env bash
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Bibliothèque SOURCÉE depuis la racine d'ERPLibre : les outils hôtes, protoc
# et flatc, que la compilation native de l'application mobile exige.
#
# Un sentencepiece qui récupère protobuf et flatbuffers fait construire
# protoc et flatc pour le téléphone puis les exécute sur l'hôte : « Exec
# format error ». Le script de l'application, android/tools/build-host-tools.sh,
# les construit dans un cache partagé par tous les checkouts, et seul il sait
# lesquels sont requis : `--print-path <outil>` en rend le chemin, ou rien
# quand l'outil n'est pas requis. Ce fichier ne recalcule ni version ni
# chemin, il lui pose la question pour chaque outil d'EL_HOST_TOOLS.
#
# Une application sans ce script (antérieure au cache partagé) n'est pas
# vérifiée : Gradle avertit comme avant.
#
# Dépend de script/install/lib_non_interactive.sh pour el_non_interactive.
# Les commandes proposées reprennent $0, le script appelant.

EL_HOST_TOOLS=(protoc flatc)

# Rend sur stdout le chemin du script de l'application sous $1 ; rend 1 sans
# rien écrire quand l'application n'en a pas.
el_host_tools_script() {
  local script="$1/android/tools/build-host-tools.sh"
  [[ -f "${script}" ]] || return 1
  printf '%s\n' "${script}"
}

# Rend sur stdout, un par ligne, le chemin de chaque outil hôte qu'exige
# l'application sous $1 et qui manque ; rien quand tout est là, qu'aucun
# n'est requis ou que l'application n'a pas le script. Rend 1 quand le script
# échoue (version illisible), son message sur stderr.
el_host_tools_missing() {
  local script outil chemin
  script="$(el_host_tools_script "$1")" || return 0
  for outil in "${EL_HOST_TOOLS[@]}"; do
    chemin="$(bash "${script}" --print-path "${outil}")" || return 1
    [[ -z "${chemin}" || -x "${chemin}" ]] || printf '%s\n' "${chemin}"
  done
}

# Écrit la liste $1 (un chemin par ligne) en lignes indentées « outil :
# chemin ».
el_host_tools_list() {
  local chemin
  while IFS= read -r chemin; do
    echo "    $(basename "${chemin}") : ${chemin}"
  done <<<"$1"
}

# Étape d'installation : construit les outils hôtes de l'application sous $1
# qui sont requis et absents, sans question — l'installation est la demande.
# Rend le code du script de construction, 0 quand il n'y a rien à faire.
el_host_tools_install() {
  local script manque
  if ! script="$(el_host_tools_script "$1")"; then
    echo "Outils hôtes : pas d'android/tools/build-host-tools.sh sous $1,"
    echo "  rien à construire."
    return 0
  fi
  manque="$(el_host_tools_missing "$1")" || return 1
  if [[ -z "${manque}" ]]; then
    echo "Outils hôtes (protoc, flatc) : déjà présents, ou aucun requis"
    echo "  (sentencepiece absent ou qui embarque protobuf-lite)."
    return 0
  fi
  echo "Outils hôtes absents, construction (quelques minutes) :"
  el_host_tools_list "${manque}"
  bash "${script}"
}

# Garde de la compilation : rend 0 quand la compilation native de
# l'application sous $1 a ses outils hôtes, ou n'en exige aucun —
# BUNDLE_SKIP_WHISPER=1 la saute. Sinon, devant un terminal, pose UNE
# question pour tout ce qui manque, non par défaut, et construit sur oui. Sans
# terminal ou en mode non interactif, rien n'est construit : la commande est
# donnée et la garde rend 1. Sur non aussi, elle rend 1 : sans ces outils, la
# compilation native échouerait de toute façon, après le bundle web.
el_host_tools_ready() {
  local app="$1" script manque reponse
  [[ "${BUNDLE_SKIP_WHISPER:-}" == "1" ]] && return 0
  script="$(el_host_tools_script "${app}")" || return 0
  manque="$(el_host_tools_missing "${app}")" || return 1
  [[ -z "${manque}" ]] && return 0
  echo "Outils hôtes absents : la compilation native de sentencepiece"
  echo "  (traduction MarianMT) les exige, et échouerait sur « Exec format error »."
  el_host_tools_list "${manque}"
  if [[ ! -t 0 ]] || el_non_interactive; then
    echo "  Personne pour répondre : arrêt. Construisez-les une fois, ils"
    echo "  servent ensuite à chaque checkout :"
    echo "    ${script}"
    echo "  ou sautez la compilation native (ni transcription ni traduction) :"
    echo "    BUNDLE_SKIP_WHISPER=1 ${0}"
    return 1
  fi
  printf '  Construire les outils hôtes maintenant (quelques minutes) ? [o/N] '
  read -r reponse || reponse=""
  case "$(printf '%s' "${reponse}" | tr '[:upper:]' '[:lower:]')" in
    o | oui | y | yes) bash "${script}"; return ;;
  esac
  echo "  Sans eux, la compilation native échouera : arrêt. Plus tard :"
  echo "    ${script}"
  echo "  ou sans compilation native (ni transcription ni traduction) :"
  echo "    BUNDLE_SKIP_WHISPER=1 ${0}"
  return 1
}
