#!/bin/sh
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Sonde de détection ERPNext, en POSIX sh : lecture seule, aucun privilège
# demandé, aucun secret affiché. detect.py l'envoie sur stdin
# (« sh -s -- <profondeur> <racine>… ») : un seul aller-retour par hôte.
#
#   sh detect_probe.sh <profondeur> [<racine>…]
#
# Sortie, une ligne par fait, champs séparés par une tabulation :
#   ERPNEXT    yes | no | denied   (denied : rien trouvé, des dossiers illisibles)
#   INSTALL    genre chemin frappe erpnext site port
#   CONTAINER  moteur nom image état
# genre vaut « bench » (un bench frappe : le dossier qui porte
# sites/common_site_config.json et apps/frappe ; les versions de frappe et
# d'erpnext lues dans leur __init__.py, le site par défaut et le port web
# dans common_site_config.json) ou « unreadable » (un common_site_config.json
# que ce compte ne lit pas). De common_site_config.json, seules ces deux
# clés sont extraites : root_password ou admin_password, qu'une
# installation y pose le temps d'une commande, n'en sortent jamais.

depth=${1:-9}
[ $# -gt 0 ] && shift
[ $# -gt 0 ] || set -- /opt /srv /home /var/lib /usr/local
errors=$(mktemp 2>/dev/null) || errors=/tmp/erpnext_probe.$$
trap 'rm -f "$errors"' EXIT

# json_value <fichier> <clé> : la valeur, chaîne ou nombre, de « "clé": … ».
json_value() {
    sed -n "s/^[[:space:]]*\"$2\"[[:space:]]*:[[:space:]]*\"\{0,1\}\([^\",]*\)\"\{0,1\}[[:space:]]*,\{0,1\}[[:space:]]*$/\1/p" "$1" |
        head -n 1
}

# py_version <fichier> : la valeur de « __version__ = "…" ».
py_version() {
    [ -r "$1" ] || return 0
    sed -n 's/^__version__ = ["'\'']\([^"'\'']*\)["'\''].*/\1/p' "$1" | head -n 1
}

installs=$(
    for root in "$@"; do
        [ -d "$root" ] || continue
        find "$root" -maxdepth "$depth" \
            \( -name .git -o -name node_modules -o -name .cache \
            -o -name site-packages -o -name assets -o -name proc \) -prune \
            -o -name common_site_config.json -type f -print 2>>"$errors"
    done | while IFS= read -r found; do
        sites=${found%/common_site_config.json}
        bench=${sites%/sites}
        [ "$bench" != "$sites" ] || continue
        [ -d "$bench/apps/frappe" ] || continue
        if [ -r "$found" ]; then
            printf 'INSTALL\tbench\t%s\t%s\t%s\t%s\t%s\n' "$bench" \
                "$(py_version "$bench/apps/frappe/frappe/__init__.py")" \
                "$(py_version "$bench/apps/erpnext/erpnext/__init__.py")" \
                "$(json_value "$found" default_site)" \
                "$(json_value "$found" webserver_port)"
        else
            printf 'INSTALL\tunreadable\t%s\t\t\t\t\n' "$bench"
        fi
    done
)

containers=$(
    for engine in docker podman; do
        command -v "$engine" >/dev/null 2>&1 || continue
        "$engine" ps -a --format '{{.Names}}|{{.Image}}|{{.Status}}' 2>/dev/null |
            grep -i -e erpnext -e frappe | while IFS='|' read -r name image status; do
                printf 'CONTAINER\t%s\t%s\t%s\t%s\n' "$engine" "$name" \
                    "$image" "$status"
            done
    done
)

if [ -n "$installs$containers" ]; then
    status=yes
elif grep -q 'Permission denied' "$errors" 2>/dev/null; then
    status=denied
else
    status=no
fi
printf 'ERPNEXT\t%s\n' "$status"
[ -n "$installs" ] && printf '%s\n' "$installs"
[ -n "$containers" ] && printf '%s\n' "$containers"
exit 0
