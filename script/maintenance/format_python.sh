#!/usr/bin/env bash
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Des fichiers Python, chacun le formateur de SON contexte.
#
# Un module Odoo et un script d'outillage ne suivent pas la même norme : un
# dépôt d'addons déclare la sienne, quand script/ n'engage que ce dépôt.
#
#   odoo*/addons/…, odoo*/odoo/…, hors de l'arbre ERPLibre, ou sous un
#   dépôt git SÉPARÉ du checkout (le .git le plus proche n'est pas le sien :
#   un clone Google Repo comme script/gnome-extension/erplibre_home)
#       script/maintenance/format_addon.py : la norme que le dépôt déclare,
#       à la version d'outil qu'il fige, sinon celle d'un dépôt tiers ; du
#       Python du cœur odoo<v>/odoo, jamais rien. UN appel pour tous ces
#       fichiers : il les regroupe par dépôt et lit la norme de chacun une
#       seule fois.
#   tout le reste
#       ruff, réglé par .ruff.toml à la racine.
#
# Le classement est zone_de, de zone_formatage.sh, partagé avec format.sh.
#
#   format_python.sh FICHIER...
#
# Code de retour : 0, sinon non nul si un formateur a échoué.

VENV="$(xargs < conf/python-erplibre-venv 2> /dev/null)"
RUFF="./${VENV}/bin/ruff"
# shellcheck source=zone_formatage.sh
source "${BASH_SOURCE[0]%/*}/zone_formatage.sh" || exit 2

addons=()
outillage=()
for fichier in "$@"; do
  relatif="$(realpath -ms --relative-to=. -- "${fichier}")"
  # Le cœur aussi part à format_addon.py : à l'outillage, ruff y
  # appliquerait le ruff.toml de lint du cœur, plus proche que le
  # .ruff.toml racine.
  if [[ "$(zone_de "${relatif}")" == "outillage" ]]; then
    outillage+=("${fichier}")
  else
    addons+=("${fichier}")
  fi
done

rc=0
if [[ ${#addons[@]} -gt 0 ]]; then
  "./${VENV}/bin/python" ./script/maintenance/format_addon.py "${addons[@]}"
  rc=$?
fi
if [[ ${#outillage[@]} -gt 0 ]]; then
  if [[ ! -x "${RUFF}" ]]; then
    echo "ruff absent de ${VENV} : ./script/install/install_erplibre.sh" >&2
    exit 1
  fi
  # Le tri des imports d'abord : il déplace des lignes que le formatage
  # remet ensuite à la bonne largeur.
  "${RUFF}" check --select I --fix --quiet "${outillage[@]}" || rc=1
  "${RUFF}" format --quiet "${outillage[@]}" || rc=1
fi
exit "${rc}"
