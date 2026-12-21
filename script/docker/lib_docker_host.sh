#!/usr/bin/env bash
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Bibliothèque SOURCÉE par les scripts docker de la migration.
#
# el_docker_host : pose DOCKER_HOST sur le socket de Docker rootless quand
# rien d'autre n'est configuré. Docker rootless écoute sous
# $XDG_RUNTIME_DIR/docker.sock, et le client vise /var/run/docker.sock tant
# que ni DOCKER_HOST ni un contexte docker ne lui dit le contraire : sans
# cela, un poste en rootless répond « docker ne répond pas ».
el_docker_host() {
  [ -n "${DOCKER_HOST:-}" ] && return 0
  local contexte
  contexte="$(docker context show 2>/dev/null || true)"
  if [ -n "${contexte}" ] && [ "${contexte}" != "default" ]; then
    return 0
  fi
  local rootless="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/docker.sock"
  if [ ! -S /var/run/docker.sock ] && [ -S "${rootless}" ]; then
    export DOCKER_HOST="unix://${rootless}"
  fi
}

# el_docker_rootless : vrai quand le démon est Docker rootless.
el_docker_rootless() {
  docker info --format '{{range .SecurityOptions}}{{.}} {{end}}' 2>/dev/null |
    grep -q 'name=rootless'
}

# el_rootless_uid_hote <uid du conteneur> : l'uid de l'hôte qui porte cet
# uid du conteneur sous Docker rootless. L'uid 0 du conteneur est le compte
# qui lance le démon ; l'uid N >= 1 est le N-ième de sa plage subordonnée
# (/etc/subuid, ou EL_SUBUID_FILE) : début + N - 1. Rend 1 quand le compte
# n'a pas de plage, ou que N la dépasse.
el_rootless_uid_hote() {
  local uid="$1" fichier="${EL_SUBUID_FILE:-/etc/subuid}"
  local nom moi debut nombre
  moi="$(id -u)"
  nom="$(id -un)"
  if [ "${uid}" = 0 ]; then
    echo "${moi}"
    return 0
  fi
  read -r debut nombre < <(awk -F: -v n="${nom}" -v u="${moi}" \
    '$1 == n || $1 == u { print $2, $3; exit }' "${fichier}" 2>/dev/null)
  if [ -z "${debut:-}" ] || [ "${uid}" -gt "${nombre}" ]; then
    return 1
  fi
  echo $((debut + uid - 1))
}
