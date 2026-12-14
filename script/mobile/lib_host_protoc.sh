#!/usr/bin/env bash
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Bibliothèque SOURCÉE depuis la racine d'ERPLibre : le protoc hôte que la
# compilation native de l'application mobile exige.
#
# Un sentencepiece qui récupère protobuf fait construire protoc pour le
# téléphone puis l'exécute sur l'hôte : « Exec format error ». Le script de
# l'application, android/tools/build-host-protoc.sh, construit le protoc hôte
# dans un cache partagé par tous les checkouts, et seul il sait lequel est
# requis : `--print-path` en rend le chemin, ou rien quand aucun ne l'est. Ce
# fichier ne recalcule ni version ni chemin, il lui pose la question.
#
# Un script d'application sans `--print-path` (antérieur au cache partagé)
# n'est pas lancé : sans argument, il construirait sans qu'on l'ait demandé.
# Rien n'est alors vérifié, et Gradle avertit comme avant.
#
# Dépend de script/install/lib_non_interactive.sh pour el_non_interactive.
# Les commandes proposées reprennent $0, le script appelant.

# Rend sur stdout le chemin du script de l'application sous $1 quand il
# connaît `--print-path` ; rend 1 sans rien écrire sinon.
el_host_protoc_script() {
  local script="$1/android/tools/build-host-protoc.sh"
  [[ -f "${script}" ]] || return 1
  grep -q -- "--print-path" "${script}" || return 1
  printf '%s\n' "${script}"
}

# Rend sur stdout le chemin du protoc hôte qu'exige l'application sous $1,
# rien quand aucun n'est requis ou que son script ne sait pas le dire. Rend 1
# quand le script échoue (version illisible), son message sur stderr.
el_host_protoc_path() {
  local script
  script="$(el_host_protoc_script "$1")" || return 0
  bash "${script}" --print-path
}

# Étape d'installation : construit le protoc hôte de l'application sous $1
# s'il est requis et absent, sans question — l'installation est la demande.
# Rend le code du script de construction, 0 quand il n'y a rien à faire.
el_host_protoc_install() {
  local script chemin
  if [[ ! -f "$1/android/tools/build-host-protoc.sh" ]]; then
    echo "protoc hôte : pas d'android/tools/build-host-protoc.sh sous $1,"
    echo "  rien à construire."
    return 0
  fi
  if ! script="$(el_host_protoc_script "$1")"; then
    echo "protoc hôte : le script de l'application ne gère pas le cache"
    echo "  partagé, rien à construire ici."
    return 0
  fi
  chemin="$(bash "${script}" --print-path)" || return 1
  if [[ -z "${chemin}" ]]; then
    echo "protoc hôte : aucun requis par l'application (sentencepiece absent"
    echo "  ou qui embarque protobuf-lite)."
    return 0
  fi
  if [[ -x "${chemin}" ]]; then
    echo "protoc hôte déjà présent : ${chemin}"
    return 0
  fi
  echo "protoc hôte absent, construction (quelques minutes) : ${chemin}"
  bash "${script}"
}

# Garde de la compilation : rend 0 quand la compilation native de
# l'application sous $1 a son protoc hôte, ou n'en exige aucun —
# BUNDLE_SKIP_WHISPER=1 la saute. Sinon, devant un terminal, demande s'il
# faut le construire, non par défaut, et le construit sur oui. Sans terminal
# ou en mode non interactif, rien n'est construit : la commande est donnée et
# la garde rend 1. Sur non aussi, elle rend 1 : sans protoc, la compilation
# native échouerait de toute façon, après le bundle web.
el_host_protoc_ready() {
  local app="$1" script chemin reponse
  [[ "${BUNDLE_SKIP_WHISPER:-}" == "1" ]] && return 0
  script="$(el_host_protoc_script "${app}")" || return 0
  chemin="$(bash "${script}" --print-path)" || return 1
  [[ -z "${chemin}" || -x "${chemin}" ]] && return 0
  echo "protoc hôte absent : la compilation native de sentencepiece"
  echo "  (traduction MarianMT) l'exige, et échouerait sur « Exec format error »."
  echo "  Attendu : ${chemin}"
  if [[ ! -t 0 ]] || el_non_interactive; then
    echo "  Personne pour répondre : arrêt. Construisez-le une fois, il sert"
    echo "  ensuite à chaque checkout :"
    echo "    ${script}"
    echo "  ou sautez la compilation native (ni transcription ni traduction) :"
    echo "    BUNDLE_SKIP_WHISPER=1 ${0}"
    return 1
  fi
  printf '  Construire le protoc hôte maintenant (quelques minutes) ? [o/N] '
  read -r reponse || reponse=""
  case "$(printf '%s' "${reponse}" | tr '[:upper:]' '[:lower:]')" in
    o | oui | y | yes) bash "${script}"; return ;;
  esac
  echo "  Sans lui, la compilation native échouera : arrêt. Plus tard :"
  echo "    ${script}"
  echo "  ou sans compilation native (ni transcription ni traduction) :"
  echo "    BUNDLE_SKIP_WHISPER=1 ${0}"
  return 1
}
