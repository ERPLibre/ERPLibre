#!/usr/bin/env bash
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Formate un dépôt d'addons NOMMÉ, où qu'il soit rapatrié, et se tait s'il
# n'est pas là.
#
# Le chemin dépend du manifeste : la production range les addons sous
# « odoo<version>/addons/ », le manifeste de développement sous « addons/ ».
# Un chemin deviné à tort lancerait le formateur sur un dossier inexistant.
#
# Un dépôt absent n'est pas une erreur : chaque version d'Odoo n'en rapatrie
# qu'une partie. On le dit, et on passe au suivant.
#
# Le Python suit la norme que le dépôt déclare, à la version d'outil qu'il
# fige : script/maintenance/format_addon.py la lit et l'applique. Un dépôt
# qui n'en déclare aucune n'est formaté que sur ses lignes modifiées.
#
#   format_addons.sh [--xml] <nom de dépôt>...
#   --xml   passe aussi prettier sur les vues, quand le dépôt s'y prête

AVEC_XML=0
if [[ "$1" == "--xml" ]]; then
  AVEC_XML=1
  shift
fi

VENV="$(xargs < conf/python-erplibre-venv 2> /dev/null)"
ODOO="$(xargs < .odoo-version 2> /dev/null)"

for nom in "$@"; do
  chemin=""
  for candidat in "odoo${ODOO}/addons/${nom}" "addons/${nom}"; do
    if [[ -n "${ODOO}" || "${candidat}" == addons/* ]] \
      && [[ -d "${candidat}" ]]; then
      chemin="${candidat}"
      break
    fi
  done
  if [[ -z "${chemin}" ]]; then
    echo "${nom} : absent de ce checkout, ignore."
    continue
  fi
  echo "---- ${chemin} ----"
  "./${VENV}/bin/python" ./script/maintenance/format_addon.py "${chemin}" \
    || exit 1
  if [[ ${AVEC_XML} -eq 1 ]]; then
    ./script/maintenance/prettier_xml.sh "${chemin}/" || exit 1
  fi
done
