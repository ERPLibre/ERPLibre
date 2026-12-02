#!/usr/bin/env bash
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Ouvre bash dans le conteneur ERPLibre du projet compose du dossier courant,
# en odoo : le propriétaire du code et des dépôts git. git refuse un dépôt qui
# appartient à un autre utilisateur (safe.directory), root compris.
#
# --privilege : en root, avec toutes les capacités Linux, pour apt-get par
# exemple. Compose ne laisse au conteneur que SETUID et SETGID ; un exec en
# root seul hérite de ce jeu réduit, et dpkg échoue faute de CHOWN. Seul ce
# processus reçoit les capacités, pas Odoo.
#
# Les arguments qui suivent forment la commande lancée à la place de bash.
#
# Le conteneur se nomme <projet>-ERPLibre-1 sous compose v2 et
# <projet>_ERPLibre_1 sous compose v1. Le nom est trouvé AVANT l'exec : le code
# de sortie du shell, celui de la dernière commande tapée, ne relance rien.

set -euo pipefail

user=odoo
privilege=()
if [[ "${1:-}" == "--privilege" ]]; then
  user=root
  privilege=(--privileged)
  shift
fi
if [[ $# -eq 0 ]]; then
  set -- bash
fi

# Nom du projet compose : le dossier, sans point, en minuscules.
projet=$(basename "$(pwd)")
projet="${projet//./}"
projet="${projet,,}"

conteneur=""
for nom in "${projet}-ERPLibre-1" "${projet}_ERPLibre_1"; do
  if docker container inspect "${nom}" >/dev/null 2>&1; then
    conteneur="${nom}"
    break
  fi
done
if [[ -z "${conteneur}" ]]; then
  echo "No ERPLibre container for the docker compose project ${projet}: start it with make docker_run_daemon." >&2
  exit 1
fi

exec docker exec -ti -u "${user}" "${privilege[@]}" "${conteneur}" "$@"
