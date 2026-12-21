#!/usr/bin/env bash
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Construit l'image de migration, docker/Dockerfile.migration : toutes les
# versions d'Odoo du catalogue dans un seul checkout.
#
#   ./script/docker/docker_build_migration.sh [options]
#
#   --versions="12.0 18.0"  seulement ces versions (construction d'essai) ;
#                           par défaut, tout le catalogue
#   --tag=<nom:étiquette>   défaut technolibre/erplibre-migration:<semver>
#   --uid=<N>               uid du compte de l'image, défaut celui de l'appelant
#   --min-free-gb=<N>       espace libre exigé sous la racine de Docker,
#                           défaut 100 ; 0 ne vérifie rien
#   --repo-depth=<N>        profondeur des clones git, défaut celle du
#                           Dockerfile (1) ; --repo-depth= garde
#                           l'historique complet
#   --no-cache              reconstruit toutes les couches
#   --dry-run               affiche la commande docker sans rien préparer
#
# Le code de l'image est l'ARBRE du commit HEAD, sans son historique : un
# seul commit, écrit pour l'occasion sur la branche courante, passé en git
# bundle. Une modification non commitée n'y est pas, rien de ce que git ne
# suit pas — private/, tasks/, une sauvegarde de client, un venv — ne peut y
# entrer, et un fichier retiré d'un commit passé n'y revient pas par
# l'historique. Le Dockerfile et l'entrypoint viennent du même commit. Le
# contexte de construction est un dossier temporaire qui ne contient QUE ces
# trois fichiers.

set -euo pipefail

cd "$(dirname "$0")/../.."
# shellcheck source=script/docker/lib_docker_host.sh
. ./script/docker/lib_docker_host.sh

Red='\033[0;31m'
Color_Off='\033[0m'

# Les seuls fichiers de private/ que le dépôt public suit. Tout autre fichier
# suivi sous private/ est une donnée de client commitée : il entrerait dans
# l'image, et la construction s'arrête.
PRIVATE_PUBLICS="private/.gitignore private/TODO.md private/__init__.py"

VERSIONS=""
TAG=""
EL_UID=""
MIN_FREE_GB=100
NO_CACHE=""
DRY_RUN=false
# « défaut » laisse l'ARG du Dockerfile ; une valeur, même vide, le remplace.
REPO_DEPTH="défaut"

for arg in "$@"; do
  case "${arg}" in
    --versions=*) VERSIONS="${arg#--versions=}" ;;
    --tag=*) TAG="${arg#--tag=}" ;;
    --uid=*) EL_UID="${arg#--uid=}" ;;
    --min-free-gb=*) MIN_FREE_GB="${arg#--min-free-gb=}" ;;
    --repo-depth=*) REPO_DEPTH="${arg#--repo-depth=}" ;;
    --no-cache) NO_CACHE="--no-cache" ;;
    --dry-run) DRY_RUN=true ;;
    -h | --help)
      sed -n '6,21p' "$0" | sed 's/^# \{0,1\}//'
      exit 0
      ;;
    *)
      echo -e "${Red}Error${Color_Off} option inconnue : ${arg}" >&2
      exit 2
      ;;
  esac
done

if ! [[ "${MIN_FREE_GB}" =~ ^[0-9]+$ ]]; then
  echo -e "${Red}Error${Color_Off} --min-free-gb attend un entier : ${MIN_FREE_GB}" >&2
  exit 2
fi

# Le compte de l'image prend l'uid de qui construit, pour que les volumes
# montés depuis l'hôte se lisent des deux côtés. Sous sudo, c'est l'appelant
# de sudo ; root lui-même n'en est jamais un.
if [ -z "${EL_UID}" ]; then
  EL_UID="$(id -u)"
  if [ "${EL_UID}" = 0 ]; then
    EL_UID="${SUDO_UID:-0}"
  fi
fi
if ! [[ "${EL_UID}" =~ ^[0-9]+$ ]] || [ "${EL_UID}" = 0 ]; then
  echo -e "${Red}Error${Color_Off} le compte de l'image ne peut pas être root : lancer sans root, ou donner --uid=<N>." >&2
  exit 2
fi

# Les versions du catalogue. Une version demandée qui n'y est pas s'arrête
# ici : dans le Dockerfile, elle ne correspondrait à aucune couche et
# l'image se construirait sans elle, en silence.
CATALOGUE="$(python3 -c '
import json
with open("conf/supported_version_erplibre.json") as f:
    print(" ".join(v["odoo_version"] for v in json.load(f).values()))
')"
if [ -n "${VERSIONS}" ]; then
  for v in ${VERSIONS}; do
    if [[ " ${CATALOGUE} " != *" ${v} "* ]]; then
      echo -e "${Red}Error${Color_Off} version absente du catalogue : ${v} (catalogue : ${CATALOGUE})" >&2
      exit 2
    fi
  done
fi

for fichier in docker/Dockerfile.migration docker/entrypoint_migration.sh; do
  if ! git cat-file -e "HEAD:${fichier}" 2>/dev/null; then
    echo -e "${Red}Error${Color_Off} ${fichier} n'est pas dans le commit HEAD : l'image se construit depuis HEAD, le commiter d'abord." >&2
    exit 1
  fi
done

suivis_prives="$(git ls-tree -r --name-only HEAD -- private/)"
for publique in ${PRIVATE_PUBLICS}; do
  suivis_prives="$(grep -vxF "${publique}" <<< "${suivis_prives}" || true)"
done
if [ -n "${suivis_prives}" ]; then
  echo -e "${Red}Error${Color_Off} le commit HEAD suit des fichiers de private/, qui entreraient dans l'image :" >&2
  sed 's/^/  /' <<< "${suivis_prives}" >&2
  exit 1
fi

BRANCHE="$(git symbolic-ref -q --short HEAD || echo migration-image)"

if [ -z "${TAG}" ]; then
  TAG="technolibre/erplibre-migration:$(xargs < .erplibre-semver-version)"
fi

if [ -n "$(git status --porcelain --untracked-files=normal 2>/dev/null)" ]; then
  echo "Avertissement : les modifications non commitées et les fichiers non suivis ne seront PAS dans l'image."
fi

[ "${DRY_RUN}" = true ] || el_docker_host

if [ "${DRY_RUN}" = false ] && [ "${MIN_FREE_GB}" -gt 0 ]; then
  racine="$(docker info --format '{{.DockerRootDir}}' 2>/dev/null || true)"
  if [ -z "${racine}" ]; then
    echo -e "${Red}Error${Color_Off} docker ne répond pas : est-il installé et démarré ?" >&2
    exit 1
  fi
  # Le disque ne se mesure qu'ici, pour un démon local : un démon distant
  # (DOCKER_HOST, contexte docker) ou dans une VM (Docker Desktop) a sa
  # racine ailleurs, et la mesurer ici lirait le mauvais disque.
  point="${DOCKER_HOST:-$(docker context inspect --format '{{.Endpoints.docker.Host}}' 2>/dev/null || true)}"
  if [[ -n "${point}" && "${point}" != unix://* ]] || [ ! -e "$(dirname "${racine}")" ]; then
    echo "Avertissement : démon Docker distant ou en VM, l'espace libre n'est pas vérifié."
  else
    # La racine de Docker n'est souvent lisible que par root : on mesure le
    # premier parent lisible, qui est sur le même système de fichiers.
    mesure="${racine}"
    while [ ! -r "${mesure}" ] && [ "${mesure}" != "/" ]; do
      mesure="$(dirname "${mesure}")"
    done
    libre_gb=$(($(df --output=avail -k "${mesure}" | tail -1) / 1024 / 1024))
    if [ "${libre_gb}" -lt "${MIN_FREE_GB}" ]; then
      echo -e "${Red}Error${Color_Off} ${libre_gb} Go libres sous ${racine}, ${MIN_FREE_GB} exigés." >&2
      echo "  L'image complète pèse de 25 à 40 Go, et la construction en écrit autant" >&2
      echo "  en couches intermédiaires. --min-free-gb=<N> change le seuil." >&2
      exit 1
    fi
  fi
fi

args_build() {
  # $1 : le dossier du contexte.
  CMD=(docker build
    --file "$1/Dockerfile.migration"
    --tag "${TAG}"
    --build-arg "EL_UID=${EL_UID}"
    --build-arg "EL_GIT_BRANCH=${BRANCHE}")
  if [ -n "${VERSIONS}" ]; then
    CMD+=(--build-arg "EL_ODOO_VERSIONS=${VERSIONS}")
  fi
  if [ "${REPO_DEPTH}" != "défaut" ]; then
    CMD+=(--build-arg "EL_REPO_DEPTH=${REPO_DEPTH}")
  fi
  if [ -n "${NO_CACHE}" ]; then
    CMD+=("${NO_CACHE}")
  fi
  CMD+=("$1")
}

echo "Image ${TAG}, code $(git log -1 --format='%h %s'), branche ${BRANCHE}"
echo "Versions : ${VERSIONS:-${CATALOGUE}}"

if [ "${DRY_RUN}" = true ]; then
  # Rien n'est préparé : le contexte réel est un dossier temporaire, effacé
  # à la sortie, qui porte le bundle de HEAD, le Dockerfile et l'entrypoint.
  args_build "<contexte>"
  printf 'DOCKER_BUILDKIT=1 '
  printf '%q ' "${CMD[@]}"
  echo
  exit 0
fi

CONTEXTE="$(mktemp -d)"
trap 'rm -rf "${CONTEXTE}"' EXIT

# L'instantané : l'arbre de HEAD sous un commit sans parent, aux auteur,
# message et dates de HEAD, donc le même pour deux constructions du même
# commit. Il est écrit dans un dépôt jetable qui emprunte les objets du
# dépôt (alternates) : aucune branche ni référence du dépôt n'est touchée.
objets="$(cd "$(git rev-parse --git-common-dir)" && pwd)/objects"
git init --quiet "${CONTEXTE}/instantane"
echo "${objets}" > "${CONTEXTE}/instantane/.git/objects/info/alternates"
instantane="$(
  GIT_AUTHOR_NAME="$(git log -1 --format=%an)" \
  GIT_AUTHOR_EMAIL="$(git log -1 --format=%ae)" \
  GIT_AUTHOR_DATE="$(git log -1 --format=%aI)" \
  GIT_COMMITTER_NAME="$(git log -1 --format=%cn)" \
  GIT_COMMITTER_EMAIL="$(git log -1 --format=%ce)" \
  GIT_COMMITTER_DATE="$(git log -1 --format=%cI)" \
  git -C "${CONTEXTE}/instantane" commit-tree "$(git rev-parse 'HEAD^{tree}')" \
    -m "$(git log -1 --format='%s (ERPLibre %H)')"
)"
git -C "${CONTEXTE}/instantane" update-ref "refs/heads/${BRANCHE}" "${instantane}"
git -C "${CONTEXTE}/instantane" symbolic-ref HEAD "refs/heads/${BRANCHE}"
git -C "${CONTEXTE}/instantane" bundle create "${CONTEXTE}/erplibre.bundle" \
  HEAD "refs/heads/${BRANCHE}" 2>/dev/null
rm -rf "${CONTEXTE}/instantane"

git show HEAD:docker/Dockerfile.migration > "${CONTEXTE}/Dockerfile.migration"
git show HEAD:docker/entrypoint_migration.sh > "${CONTEXTE}/entrypoint_migration.sh"

args_build "${CONTEXTE}"
# --mount et --chmod du Dockerfile exigent BuildKit.
DOCKER_BUILDKIT=1 "${CMD[@]}"
