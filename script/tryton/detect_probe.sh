#!/bin/sh
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Sonde de détection Tryton, en POSIX sh : lecture seule, aucun privilège
# demandé, aucun secret affiché. detect.py l'envoie sur stdin
# (« sh -s -- <profondeur> <racine>… ») : un seul aller-retour par hôte.
#
#   sh detect_probe.sh <profondeur> [<racine>…]
#
# Sortie, une ligne par fait, champs séparés par une tabulation :
#   TRYTON     yes | no | denied   (denied : rien trouvé, des dossiers illisibles)
#   INSTALL    genre chemin version listen data db_host
#   CONTAINER  moteur nom image état
# genre vaut « conf » (un trytond.conf : listen, data et l'hôte de la base
# y sont lus), « venv » (un venv où trytond est installé : sa version) ou
# « unreadable » (un trytond.conf que ce compte ne lit pas). De l'URI de la
# base, seul l'hôte est extrait : le compte et le mot de passe n'en sortent
# jamais.

depth=${1:-9}
[ $# -gt 0 ] && shift
[ $# -gt 0 ] || set -- /opt /srv /home /var/lib /etc /usr/local
errors=$(mktemp 2>/dev/null) || errors=/tmp/tryton_probe.$$
trap 'rm -f "$errors"' EXIT

# ini_value <fichier> <clé> : la première valeur de « <clé> = … ».
ini_value() {
    sed -n "s/^[[:space:]]*$2[[:space:]]*=[[:space:]]*\(.*[^[:space:]]\)[[:space:]]*$/\1/p" "$1" |
        head -n 1
}

# uri_host <uri> : l'hôte et le port d'une URI, sans compte ni mot de passe.
uri_host() {
    printf '%s\n' "$1" | sed -n 's#^[a-z0-9+]*://\([^/]*@\)\{0,1\}\([^/]*\).*#\2#p'
}

installs=$(
    for root in "$@"; do
        [ -d "$root" ] || continue
        find "$root" -maxdepth "$depth" \
            \( -name .git -o -name node_modules -o -name .cache \
            -o -name site-packages -o -name proc \) -prune \
            -o \( -name trytond.conf -o -name pyvenv.cfg \) -type f \
            -print 2>>"$errors"
    done | while IFS= read -r found; do
        case $found in
        */pyvenv.cfg)
            venv=${found%/pyvenv.cfg}
            for init in "$venv"/lib/python*/site-packages/trytond/__init__.py; do
                [ -f "$init" ] || continue
                version=$(sed -n 's/^__version__ = ["'\'']\([^"'\'']*\)["'\''].*/\1/p' "$init" | head -n 1)
                printf 'INSTALL\tvenv\t%s\t%s\t\t\t\n' "$venv" "$version"
            done
            ;;
        *)
            if [ -r "$found" ]; then
                printf 'INSTALL\tconf\t%s\t\t%s\t%s\t%s\n' "$found" \
                    "$(ini_value "$found" listen)" \
                    "$(ini_value "$found" path)" \
                    "$(uri_host "$(ini_value "$found" uri)")"
            else
                printf 'INSTALL\tunreadable\t%s\t\t\t\t\n' "$found"
            fi
            ;;
        esac
    done
)

containers=$(
    for engine in docker podman; do
        command -v "$engine" >/dev/null 2>&1 || continue
        "$engine" ps -a --format '{{.Names}}|{{.Image}}|{{.Status}}' 2>/dev/null |
            grep -i tryton | while IFS='|' read -r name image status; do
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
printf 'TRYTON\t%s\n' "$status"
[ -n "$installs" ] && printf '%s\n' "$installs"
[ -n "$containers" ] && printf '%s\n' "$containers"
exit 0
