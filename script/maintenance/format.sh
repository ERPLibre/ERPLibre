#!/usr/bin/env bash
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Formate les fichiers et les dossiers nommés, chaque type par son outil :
# Python, XML, JS, CSS, SCSS, HTML et shell. Les fichiers sous un dossier
# « not_supported_files » sont laissés tels quels.
#
# Le Python part en UN appel de format_python.sh pour tous ses fichiers :
# format_addon.py, qu'il appelle pour les addons, lit la norme d'un dépôt
# une fois par appel, et un appel par fichier la relirait à chaque fichier.
# Les autres outils prennent un fichier à la fois, en parallèle.
#
# Hors Python, chaque fichier suit la zone que lui donne zone_de
# (zone_formatage.sh) :
#   coeur      son JavaScript va à format_addon.py, qui applique l'outil
#              que le cœur déclare (addons/web/tooling) : un fichier nommé,
#              ou, sous un dossier nommé, ses seuls fichiers indexés ; ses
#              autres fichiers restent tels quels.
#   separe     un dépôt séparé du checkout : sa famille prettier (JS, MJS,
#              TS, CSS, SCSS, HTML, XML) va à format_addon.py, qui applique
#              la configuration prettier que le dépôt déclare, et rien sans
#              elle.
#   addons, outillage
#              prettier.sh et prettier_xml.sh, aux options d'ERPLibre.
#
#   format.sh CHEMIN...
#
# Code de retour : 0, sinon 1 si un formateur a échoué.

if [[ $# -eq 0 ]]; then
  echo "usage : format.sh CHEMIN..." >&2
  exit 2
fi

VENV="$(xargs < conf/python-erplibre-venv 2> /dev/null)"
# shellcheck source=zone_formatage.sh
source "${BASH_SOURCE[0]%/*}/zone_formatage.sh" || exit 2

# trouver_type EXTENSION CHEMIN... : les fichiers de ce type, séparés par NUL.
trouver_type() {
  local extension="$1"
  shift
  find "$@" -type f -not -path "*/not_supported_files/*" \
    -name "*.${extension}" -print0
}

# trier ZONE... : du flux NUL, les seuls fichiers dont zone_de rend l'une
# des ZONES, pour leur chemin relatif à la racine d'ERPLibre.
trier() {
  local fichier relatif zone garder
  while IFS= read -r -d '' fichier; do
    relatif="$(realpath -ms --relative-to=. -- "${fichier}")"
    zone="$(zone_de "${relatif}")"
    for garder in "$@"; do
      if [[ "${zone}" == "${garder}" ]]; then
        printf '%s\0' "${fichier}"
        break
      fi
    done
  done
}

# coeur_vise CHEMIN... : ce que format_addon.py reçoit du cœur, séparé par
# NUL. Un fichier .js nommé y va tel quel. Un dossier n'est jamais développé
# en ses fichiers : format_addon.py traite toujours un fichier nommé, et tout
# le JS amont du dossier serait réécrit. Il y va comme dossier, lui-même s'il
# est dans le cœur, sinon chaque cœur qu'il contient, et format_addon.py n'y
# prend que les fichiers indexés.
coeur_vise() {
  local chemin relatif fichier
  for chemin in "$@"; do
    relatif="$(realpath -ms --relative-to=. -- "${chemin}")"
    if [[ -f "${chemin}" ]]; then
      if [[ "${chemin}" == *.js && "$(zone_de "${relatif}")" == "coeur" ]]; then
        printf '%s\0' "${chemin}"
      fi
    elif [[ ! -d "${chemin}" ]]; then
      continue
    elif [[ "$(zone_de "${relatif}/")" == "coeur" ]]; then
      printf '%s\0' "${chemin}"
    else
      # odoo<v>/odoo/… : le cœur est le dossier de ses deux premiers niveaux.
      trouver_type js "${chemin}" | trier coeur \
        | while IFS= read -r -d '' fichier; do
          relatif="$(realpath -ms --relative-to=. -- "${fichier}")"
          printf '%s\0' "${relatif%%/*}/odoo"
        done | sort -zu
    fi
  done
}

# pour_format_addon CHEMIN... : ce que format_addon.py reçoit, en UN appel.
pour_format_addon() {
  coeur_vise "$@"
  for extension in js mjs ts tsx css scss html xml; do
    trouver_type "${extension}" "$@" | trier separe
  done
}

pids=()
trouver_type py "$@" | xargs -0 -r ./script/maintenance/format_python.sh &
pids+=($!)
pour_format_addon "$@" \
  | xargs -0 -r "./${VENV}/bin/python" ./script/maintenance/format_addon.py &
pids+=($!)
trouver_type xml "$@" | trier addons outillage \
  | parallel -0 ./script/maintenance/prettier_xml.sh {} &
pids+=($!)
for extension in js css scss html; do
  trouver_type "${extension}" "$@" | trier addons outillage \
    | parallel -0 ./script/maintenance/prettier.sh {} &
  pids+=($!)
done
trouver_type sh "$@" | trier addons separe outillage \
  | parallel -0 ./script/maintenance/format_bash.sh {} &
pids+=($!)

rc=0
for pid in "${pids[@]}"; do
  wait "${pid}" || rc=1
done
exit "${rc}"
