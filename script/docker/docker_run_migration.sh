#!/usr/bin/env bash
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Lance l'image de migration (docker/docker-compose_migration.yml) sur un
# dossier de sauvegardes, monté en lecture seule sous /backups.
#
#   ./script/docker/docker_run_migration.sh --backups=<dossier> [options] [commande…]
#
#   --backups=<dossier>   les sauvegardes ; défaut EL_MIGRATION_BACKUPS
#   --output=<dossier>    où arrivent les sauvegardes finales des migrations,
#                         private/image_db/ du conteneur ; défaut
#                         EL_MIGRATION_OUTPUT, sinon private/image_db/ de ce
#                         checkout
#   --image=<nom:étiq.>   défaut technolibre/erplibre-migration:<semver>
#   --port=<N>            le port de l'hôte vers Odoo, défaut 8069
#   --no-acl              sous Docker rootless, ne pose aucune ACL
#   commande…             lancée dans le conteneur, « bash » par défaut
#
# Sous Docker rootless, le compte de l'image n'est pas l'uid de l'hôte qui
# a construit : l'uid N du conteneur y est le N-ième uid subordonné du
# compte qui lance le démon. Une sauvegarde lisible du seul propriétaire lui
# serait illisible. Le script lui donne alors, et à lui seul, la lecture du
# dossier par une ACL (setfacl u:<uid>:rX), récursive et par défaut pour les
# sauvegardes à venir, et l'écriture du dossier de sortie (u:<uid>:rwX) ;
# il les annonce avant de les poser et dit comment les retirer. Le compte
# ne peut pas être root : PostgreSQL refuse d'y tourner.
# Sous Docker avec démon root, l'uid est le même des deux côtés : rien
# n'est posé.

set -euo pipefail

cd "$(dirname "$0")/../.."
# shellcheck source=script/docker/lib_docker_host.sh
. ./script/docker/lib_docker_host.sh

Red='\033[0;31m'
Color_Off='\033[0m'

BACKUPS="${EL_MIGRATION_BACKUPS:-}"
OUTPUT="${EL_MIGRATION_OUTPUT:-private/image_db}"
IMAGE=""
PORT=8069
ACL=true
COMMANDE=()

for arg in "$@"; do
  if [ "${#COMMANDE[@]}" -gt 0 ]; then
    COMMANDE+=("${arg}")
    continue
  fi
  case "${arg}" in
    --backups=*) BACKUPS="${arg#--backups=}" ;;
    --output=*) OUTPUT="${arg#--output=}" ;;
    --image=*) IMAGE="${arg#--image=}" ;;
    --port=*) PORT="${arg#--port=}" ;;
    --no-acl) ACL=false ;;
    -h | --help)
      sed -n '6,30p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    --*)
      echo -e "${Red}Error${Color_Off} option inconnue : ${arg}" >&2
      exit 2
      ;;
    *) COMMANDE+=("${arg}") ;;
  esac
done

if [ -z "${BACKUPS}" ] || [ ! -d "${BACKUPS}" ]; then
  echo -e "${Red}Error${Color_Off} --backups=<dossier> : un dossier existant de sauvegardes." >&2
  exit 2
fi
BACKUPS="$(cd "${BACKUPS}" && pwd)"
mkdir -p "${OUTPUT}"
OUTPUT="$(cd "${OUTPUT}" && pwd)"
if [ -z "${IMAGE}" ]; then
  IMAGE="technolibre/erplibre-migration:$(xargs < .erplibre-semver-version)"
fi

el_docker_host
if ! docker info > /dev/null 2>&1; then
  echo -e "${Red}Error${Color_Off} docker ne répond pas : est-il installé et démarré ?" >&2
  exit 1
fi

if el_docker_rootless && [ "${ACL}" = true ]; then
  uid_image="$(docker run --rm --entrypoint id "${IMAGE}" -u)"
  if ! uid_hote="$(el_rootless_uid_hote "${uid_image}")"; then
    echo -e "${Red}Error${Color_Off} Docker rootless : aucune plage dans /etc/subuid pour $(id -un) qui couvre l'uid ${uid_image}." >&2
    exit 1
  fi
  if [ "${uid_hote}" != "$(id -u)" ]; then
    echo "Docker rootless : le compte de l'image (uid ${uid_image}) est l'uid ${uid_hote} de l'hôte."
    echo "ACL de lecture pour l'uid ${uid_hote} sur ${BACKUPS} (récursive, et par défaut"
    echo "pour les sauvegardes à venir). Pour la retirer :"
    echo "  setfacl -R -x u:${uid_hote} '${BACKUPS}' && setfacl -d -x u:${uid_hote} '${BACKUPS}'"
    setfacl -R -m "u:${uid_hote}:rX" "${BACKUPS}"
    setfacl -d -m "u:${uid_hote}:rX" "${BACKUPS}"
    echo "ACL d'écriture pour l'uid ${uid_hote} sur ${OUTPUT}, où le conteneur écrit"
    echo "les sauvegardes finales. Pour la retirer :"
    echo "  setfacl -R -x u:${uid_hote} '${OUTPUT}' && setfacl -d -x u:${uid_hote} '${OUTPUT}'"
    setfacl -R -m "u:${uid_hote}:rwX" "${OUTPUT}"
    setfacl -d -m "u:${uid_hote}:rwX" "${OUTPUT}"
  fi
fi

[ "${#COMMANDE[@]}" -gt 0 ] || COMMANDE=(bash)
EL_MIGRATION_BACKUPS="${BACKUPS}" EL_MIGRATION_OUTPUT="${OUTPUT}" EL_MIGRATION_IMAGE="${IMAGE}" EL_MIGRATION_PORT="${PORT}" \
  exec docker compose -f docker/docker-compose_migration.yml run --rm --service-ports \
  migration "${COMMANDE[@]}"
