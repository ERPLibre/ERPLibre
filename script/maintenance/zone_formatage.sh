#!/usr/bin/env bash
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# La norme dont relève un fichier, selon son chemin relatif au dossier
# courant, la racine d'ERPLibre, sans résoudre les liens symboliques. Sourcé
# par format.sh et format_python.sh, qui en tirent leur aiguillage.
#
#   zone_de RELATIF
#     coeur      odoo*/odoo/… : le cœur d'Odoo, et l'outil qu'il déclare
#     addons     odoo*/addons/…, ou hors de l'arbre (../…) : un dépôt
#                d'addons ; odoo*/ se reconnaît par son chemin, le dépôt
#                privé odoo<v>/addons/addons n'ayant pas de .git propre
#     separe     sous un dépôt git SÉPARÉ du checkout, le .git le plus
#                proche n'étant pas le sien : un clone Google Repo comme
#                script/gnome-extension/erplibre_home
#     outillage  tout le reste : l'outillage d'ERPLibre

# depot_git RELATIF : le dossier du .git le plus proche de RELATIF, en
# remontant jusqu'à la racine, « . » si c'est le checkout ERPLibre. Le .git
# d'un clone Google Repo peut être un lien, que -L reconnaît même brisé.
depot_git() {
  local dossier="."
  [[ "$1" == */* ]] && dossier="${1%/*}"
  while [[ "${dossier}" != "." && ! -e "${dossier}/.git" ]] \
    && [[ ! -L "${dossier}/.git" ]]; do
    if [[ "${dossier}" == */* ]]; then
      dossier="${dossier%/*}"
    else
      dossier="."
    fi
  done
  printf '%s' "${dossier}"
}

zone_de() {
  case "$1" in
    odoo*/odoo/*) printf 'coeur' ;;
    odoo*/addons/* | ../*) printf 'addons' ;;
    *)
      if [[ "$(depot_git "$1")" != "." ]]; then
        printf 'separe'
      else
        printf 'outillage'
      fi
      ;;
  esac
}
