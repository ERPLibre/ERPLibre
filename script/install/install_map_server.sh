#!/usr/bin/env bash
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Installe un serveur de cartes vectorielles pour une région, et OSRM en
# option. Planetiler construit un fichier PMTiles (schéma OpenMapTiles) à
# partir d'un extrait .osm.pbf ; Martin le sert en tuiles ; nginx expose le
# tout en HTTPS avec CORS, avec un style MapLibre dérivé de « liberty »
# d'OpenFreeMap réécrit vers les URLs locales.
# Prend en charge : Debian 13+, Ubuntu 24.04+ (Java 21 dans les dépôts).
#
# Usage :
#   sudo MAP_PBF_URL=https://download.exemple.org/region-latest.osm.pbf \
#        MAP_NAME=region MAP_BASE_URL=https://cartes.exemple.org:8443 \
#        MAP_CERT_FILE=/etc/ssl/cartes.crt MAP_KEY_FILE=/etc/ssl/cartes.key \
#        bash install_map_server.sh
#
# Entrées (variables d'environnement) :
#   MAP_PBF_URL       extrait .osm.pbf de la région, en https (obligatoire)
#   MAP_NAME          nom de la carte, [a-z0-9_-]+ (défaut : region)
#   MAP_BASE_URL      URL publique https du serveur (obligatoire)
#   MAP_PORT          port d'écoute de nginx (défaut : 8443)
#   MAP_CERT_FILE / MAP_KEY_FILE   certificat TLS servi par nginx
#   MAP_BEHIND_PROXY  1 : un mandataire TLS existant est devant nginx
#
#   MAP_BASE_URL peut porter un préfixe de chemin (https://h/cartes) : nginx
#   sert alors /cartes/tiles/, /cartes/styles/... Un mandataire placé devant
#   transmet le chemin tel quel, préfixe compris, sans le retirer.
#   MAP_WITH_OSRM     1 : calcul d'itinéraires OSRM (défaut : 0)
#   OSRM_PROFILES     profils OSRM parmi car, foot, bicycle (défaut : car foot)
#
# Les défauts de ce script, et pourquoi :
#
#   HTTPS est OBLIGATOIRE. L'application n'accepte que des sources https : un
#   serveur en clair lui serait inutilisable. Sans certificat et sans
#   MAP_BEHIND_PROXY=1, le script s'arrête avant d'écrire quoi que ce soit.
#
#   Tout téléchargement passe par telecharger(), qui n'accepte que https,
#   redirections comprises : un extrait, un jar ou une archive reçus en
#   clair se remplacent en route, et ce qu'ils contiennent est lu ou
#   exécuté en root.
#
#   Un extrait téléchargé est comparé au .md5 que le fournisseur publie à
#   côté de lui ; une somme différente retente le couple une fois (un extrait
#   « -latest » peut être remplacé entre les deux téléchargements), puis
#   arrête le script en gardant l'extrait précédent. Sans .md5 publié, le
#   journal dit que l'intégrité n'est pas vérifiée, et l'installation suit.
#
#   Planetiler est figé à une version construite pour Java 21, et son jar
#   vérifié par empreinte SHA-256 : à partir de 0.11, Planetiler exige
#   Java 25, absent des dépôts d'Ubuntu 24.04.
#
#   Le style d'OpenFreeMap vient du réseau : ses URLs glyphs et sprite ne
#   sont suivies que si elles sont en https sur l'hôte du style lui-même,
#   sans redirection, et chaque fichier est écrit sous WEB_ROOT seulement.
#
#   Martin et OSRM n'écoutent que sur 127.0.0.1 : nginx seul est exposé, et
#   pose seul les en-têtes CORS. Les leurs sont masqués, car une réponse qui
#   porte deux fois Access-Control-Allow-Origin est refusée par le navigateur.
#
#   OSRM est désactivé par défaut : il exige Docker et une mémoire de
#   l'ordre de plusieurs fois la taille de l'extrait par profil.
#
#   Une reconstruction ne remplace la carte servie qu'une fois complète :
#   Planetiler écrit dans build/, et le fichier n'est renommé à sa place
#   (rename atomique, même système de fichiers) que s'il est non vide.
#
#   Les polices ne couvrent que les plages 0-255 et 256-511 : l'alphabet
#   latin et ses accents. Un texte dans une autre écriture s'affiche sans
#   étiquette.
#
#   Relancer le script reconstruit les tuiles et réécrit les configurations
#   (unité systemd, site nginx, conteneurs OSRM) sans les dupliquer.

set -e

MAP_PBF_URL="${MAP_PBF_URL:-}"
MAP_NAME="${MAP_NAME:-region}"
MAP_BASE_URL="${MAP_BASE_URL:-}"
MAP_PORT="${MAP_PORT:-8443}"
MAP_CERT_FILE="${MAP_CERT_FILE:-}"
MAP_KEY_FILE="${MAP_KEY_FILE:-}"
MAP_BEHIND_PROXY="${MAP_BEHIND_PROXY:-0}"
MAP_WITH_OSRM="${MAP_WITH_OSRM:-0}"
OSRM_PROFILES="${OSRM_PROFILES:-car foot}"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
MAP_DATA_ROOT="/var/lib/erplibre-map"
WEB_ROOT="/var/www/erplibre-map"
CONFIG_DIR="/etc/erplibre-map"
# Les sources que Planetiler télécharge (océans, lacs, Natural Earth) sont
# partagées entre les cartes et se retéléchargent : c'est un cache.
PLANETILER_DIR="/var/cache/erplibre-map"
MARTIN_BIN="/usr/local/bin/martin"
MARTIN_UNIT="/etc/systemd/system/erplibre-map-martin.service"
NGINX_CONF="/etc/nginx/conf.d/erplibre-map.conf"
STYLE_SOURCE_URL="https://tiles.openfreemap.org/styles/liberty"
OSRM_IMAGE="ghcr.io/project-osrm/osrm-backend"
# Dernière version de Planetiler construite pour Java 21, et l'empreinte
# SHA-256 de son planetiler.jar publié.
PLANETILER_VERSION="v0.10.2"
PLANETILER_SHA256="f310bd0413e2e4512b27f4046d418664e8e1d3bf31603c2a70e23de06c167e4d"
# Version de Martin prise si l'API GitHub ne répond pas.
MARTIN_FALLBACK_TAG="martin-v2.0.0"

# ---------------------------------------------------------------------------
# Outils
# ---------------------------------------------------------------------------

log() { echo "[MAP] $*"; }
die() { echo "[MAP] ERREUR : $*" >&2; exit 1; }

# curl restreint à https, y compris pour chaque redirection suivie : sans
# --proto, curl accepte file://, gopher://, http://... Les autres options
# sont passées telles quelles.
telecharger() {
    curl --proto '=https' --proto-redir '=https' "$@"
}

check_root() {
    if [ "$EUID" -ne 0 ]; then
        die "Ce script doit être lancé en root : sudo bash $0"
    fi
}

# Port local d'OSRM pour un profil ; code 1 pour un profil inconnu. Le port
# suit le profil et non sa position dans OSRM_PROFILES : l'URL /route/car/
# vise toujours le même conteneur.
osrm_port() {
    case "$1" in
        car) echo 5000 ;;
        foot) echo 5001 ;;
        bicycle) echo 5002 ;;
        *) return 1 ;;
    esac
}

# Hôte public (avec son port éventuel) tiré de MAP_BASE_URL.
public_host() {
    local reste="${MAP_BASE_URL#https://}"
    echo "${reste%%/*}"
}

# Préfixe de chemin de MAP_BASE_URL, sans barre finale ni barre doublée :
# « https://h/cartes/ » rend « /cartes », « https://h » rend une chaîne vide.
public_path() {
    local reste="${MAP_BASE_URL#https://}"
    case "$reste" in
        */*) reste="/${reste#*/}" ;;
        *) reste="" ;;
    esac
    reste="$(printf '%s' "$reste" | tr -s /)"
    echo "${reste%/}"
}

# Base publique normalisée : hôte et préfixe, sans barre finale. Les URLs
# du style, le base_path de Martin et les locations nginx en dérivent tous.
public_base() {
    echo "https://$(public_host)$(public_path)"
}

# ---------------------------------------------------------------------------
# Validation : avant toute écriture
# ---------------------------------------------------------------------------

validate_inputs() {
    local profil
    if ! [[ "${MAP_NAME}" =~ ^[a-z0-9_-]+$ ]]; then
        die "MAP_NAME « ${MAP_NAME} » : minuscules, chiffres, « _ » et « - »" \
            "seulement. Le nom entre dans des chemins de fichiers."
    fi
    case "${MAP_PBF_URL}" in
        https://?*.osm.pbf) ;;
        *) die "MAP_PBF_URL doit viser un extrait .osm.pbf en https://" \
            "(reçu : « ${MAP_PBF_URL} »)." ;;
    esac
    case "${MAP_BASE_URL}" in
        https://?*) ;;
        *) die "MAP_BASE_URL doit commencer par https:// : l'application" \
            "refuse toute source qui n'est pas https (reçu : « ${MAP_BASE_URL} »)." ;;
    esac
    if ! [[ "${MAP_PORT}" =~ ^[0-9]+$ ]]; then
        die "MAP_PORT doit être un numéro de port (reçu : « ${MAP_PORT} »)."
    fi
    case "${MAP_BEHIND_PROXY}" in
        0 | 1) ;;
        *) die "MAP_BEHIND_PROXY vaut 0 ou 1 (reçu : « ${MAP_BEHIND_PROXY} »)." ;;
    esac
    case "${MAP_WITH_OSRM}" in
        0 | 1) ;;
        *) die "MAP_WITH_OSRM vaut 0 ou 1 (reçu : « ${MAP_WITH_OSRM} »)." ;;
    esac
    if [ "${MAP_BEHIND_PROXY}" != "1" ]; then
        if [ -z "${MAP_CERT_FILE}" ] || [ -z "${MAP_KEY_FILE}" ]; then
            die "Ni certificat (MAP_CERT_FILE et MAP_KEY_FILE) ni" \
                "MAP_BEHIND_PROXY=1 : l'application n'accepte que https," \
                "un serveur en clair lui serait inutilisable."
        fi
        [ -f "${MAP_CERT_FILE}" ] || die "Certificat introuvable : ${MAP_CERT_FILE}"
        [ -f "${MAP_KEY_FILE}" ] || die "Clé introuvable : ${MAP_KEY_FILE}"
    fi
    if [ "${MAP_WITH_OSRM}" = "1" ]; then
        [ -n "${OSRM_PROFILES// /}" ] || die "OSRM_PROFILES est vide."
        for profil in ${OSRM_PROFILES}; do
            osrm_port "$profil" >/dev/null ||
                die "Profil OSRM inconnu : « ${profil} » (car, foot, bicycle)."
        done
    fi
}

# ---------------------------------------------------------------------------
# Configurations rendues sur la sortie standard
# ---------------------------------------------------------------------------

# Site nginx : CORS et Range sur tout le serveur, /tiles/ vers Martin,
# /styles/, /fonts/ et /sprites/ servis depuis WEB_ROOT, /route/<profil>/
# vers OSRM seulement si MAP_WITH_OSRM=1. Chaque location porte le préfixe
# de MAP_BASE_URL ; un proxy_pass qui finit par « / » le retire, Martin et
# OSRM reçoivent donc le chemin à partir de leur racine.
render_nginx_conf() {
    local hote prefixe ecoute tls profil port
    hote="$(public_host)"
    prefixe="$(public_path)"
    if [ "${MAP_BEHIND_PROXY}" = "1" ]; then
        ecoute="listen ${MAP_PORT};"
        tls=""
    else
        ecoute="listen ${MAP_PORT} ssl;"
        tls="$(printf '    ssl_certificate %s;\n    ssl_certificate_key %s;' \
            "${MAP_CERT_FILE}" "${MAP_KEY_FILE}")"
    fi
    cat <<NGINX
# Écrit par install_map_server.sh, réécrit à chaque exécution.
server {
    ${ecoute}
    server_name ${hote%%:*};
${tls}

    # Les en-têtes CORS sont posés ici seulement : les blocs location n'ont
    # aucun add_header, ils héritent donc de ceux-ci.
    add_header Access-Control-Allow-Origin "*" always;
    add_header Access-Control-Allow-Methods "GET, HEAD, OPTIONS" always;
    add_header Access-Control-Allow-Headers "Range" always;
    add_header Access-Control-Expose-Headers "Content-Length, Content-Range, ETag" always;
    if (\$request_method = OPTIONS) {
        return 204;
    }

    # Hors des locations publiées, rien n'est servi.
    location / {
        return 404;
    }

    location ${prefixe}/tiles/ {
        proxy_pass http://127.0.0.1:3000/;
        proxy_hide_header Access-Control-Allow-Origin;
        # Martin construit les URLs de tuiles du TileJSON avec ces en-têtes.
        proxy_set_header Host ${hote};
        proxy_set_header X-Forwarded-Host ${hote};
        proxy_set_header X-Forwarded-Proto https;
    }

    # alias et non root : le préfixe ne figure pas sous WEB_ROOT.
    location ${prefixe}/styles/ {
        alias ${WEB_ROOT}/styles/;
        default_type application/json;
    }

    location ${prefixe}/fonts/ {
        alias ${WEB_ROOT}/fonts/;
        default_type application/x-protobuf;
    }

    location ${prefixe}/sprites/ {
        alias ${WEB_ROOT}/sprites/;
    }
NGINX
    if [ "${MAP_WITH_OSRM}" = "1" ]; then
        for profil in ${OSRM_PROFILES}; do
            port="$(osrm_port "$profil")"
            printf '\n    location %s/route/%s/ {\n' "$prefixe" "$profil"
            printf '        proxy_pass http://127.0.0.1:%s/;\n' "$port"
            printf '        proxy_hide_header Access-Control-Allow-Origin;\n'
            printf '    }\n'
        done
    fi
    echo "}"
}

render_martin_unit() {
    cat <<UNIT
[Unit]
Description=Martin, tuiles vectorielles des cartes ERPLibre
After=network.target

[Service]
ExecStart=${MARTIN_BIN} --config ${CONFIG_DIR}/martin.yaml
Restart=on-failure
RestartSec=5
DynamicUser=yes
ProtectSystem=strict
ProtectHome=yes
NoNewPrivileges=yes

[Install]
WantedBy=multi-user.target
UNIT
}

# Configuration de Martin : une source par carte publiée, soit
# MAP_DATA_ROOT/<nom>/<nom>.pmtiles. Une construction en cours, sous
# <nom>/build/, n'en fait pas partie. base_path porte le préfixe de
# MAP_BASE_URL, pour que les URLs de tuiles du TileJSON soient publiques.
render_martin_config() {
    local dossier nom
    echo "listen_addresses: 127.0.0.1:3000"
    echo "base_path: $(public_path)/tiles"
    echo "pmtiles:"
    echo "  sources:"
    for dossier in "${MAP_DATA_ROOT}"/*/; do
        nom="$(basename "$dossier")"
        [ -f "${dossier}${nom}.pmtiles" ] || continue
        echo "    \"${nom}\": ${dossier}${nom}.pmtiles"
    done
}

# Liste, une par ligne « <chemin sous WEB_ROOT><TAB><URL> », les polices et
# sprites à télécharger, pris aux URLs glyphs et sprite du style lui-même.
# Le style vient du réseau, il est donc vérifié avant de rien lister :
#   - glyphs et sprite commencent par « https://<hôte de STYLE_SOURCE_URL>/ »,
#     testé sur la chaîne brute : urlsplit retire \t, \r et \n avant
#     d'analyser, et verrait l'hôte attendu dans une URL qui en porte ;
#   - aucune chaîne (URL ou pile) ne porte de caractère de contrôle, qui
#     ajouterait une ligne ou une colonne à la sortie ;
#   - une pile dont le nom porte « / » ou commence par « . » sortirait de
#     WEB_ROOT/fonts.
# Le premier refus arrête le script, sortie standard vide.
list_style_assets() {
    python3 -I - "$1" "${SCRIPT_DIR}" "${MAP_NAME}" "${STYLE_SOURCE_URL}" <<'PY'
import json
import sys
from urllib.parse import quote, urlsplit

sys.path.insert(0, sys.argv[2])
from map_style_rewrite import font_stacks


def porte_un_controle(texte):
    return any(ord(c) < 0x20 or ord(c) == 0x7F for c in texte)


hote = urlsplit(sys.argv[4]).hostname
with open(sys.argv[1], encoding="utf-8") as flux:
    style = json.load(flux)
glyphs, sprite = style.get("glyphs"), style.get("sprite")
if not isinstance(glyphs, str) or not isinstance(sprite, str):
    sys.exit("Le style doit porter des URLs glyphs et sprite simples.")
prefixe = "https://%s/" % hote
for nom, url in (("glyphs", glyphs), ("sprite", sprite)):
    morceaux = urlsplit(url)
    if (
        porte_un_controle(url)
        or not url.startswith(prefixe)
        or morceaux.scheme != "https"
        or morceaux.hostname != hote
    ):
        sys.exit(
            "URL %s du style refusée : seule %s est acceptée, l'hôte du style"
            " lui-même (reçu : %r)." % (nom, prefixe, url)
        )
lignes = []
for pile in font_stacks(style):
    if porte_un_controle(pile) or "/" in pile or pile.startswith("."):
        sys.exit("Nom de pile de polices refusé : %r" % pile)
    for plage in ("0-255", "256-511"):
        url = glyphs.replace("{fontstack}", quote(pile, safe=","))
        lignes.append(
            "fonts/%s/%s.pbf\t%s" % (pile, plage, url.replace("{range}", plage))
        )
for suffixe in (".json", ".png", "@2x.json", "@2x.png"):
    lignes.append("sprites/%s%s\t%s%s" % (sys.argv[3], suffixe, sprite, suffixe))
print("\n".join(lignes))
PY
}

# Télécharge sous WEB_ROOT chaque ligne « <chemin><TAB><URL> » de <tsv>.
# Toutes les lignes sont vérifiées avant le premier téléchargement : un
# chemin qui n'a pas la forme fonts/<pile>/<plage>.pbf ou
# sprites/<nom>[@2x].(json|png), qui porte « .. » ou un caractère de
# contrôle, arrête le script sans rien écrire. Aucune redirection n'est
# suivie : l'hôte vérifié par list_style_assets est celui qui répond.
download_style_assets() {
    local tsv="$1" dest url
    while IFS=$'\t' read -r dest url; do
        if [[ "$dest" == *..* ]] || [[ "$dest" =~ [[:cntrl:]] ]] ||
            ! [[ "$dest" =~ ^fonts/[^/.][^/]*/[0-9]+-[0-9]+\.pbf$ ||
                "$dest" =~ ^sprites/[a-z0-9_-]+(@2x)?\.(json|png)$ ]]; then
            die "Chemin de police ou de sprite refusé : « ${dest} »."
        fi
        [[ "$url" == https://* ]] || die "URL refusée pour ${dest} : « ${url} »."
    done <"$tsv"
    while IFS=$'\t' read -r dest url; do
        mkdir -p "$(dirname "${WEB_ROOT}/${dest}")"
        telecharger -fsSL --max-redirs 0 -o "${WEB_ROOT}/${dest}.part" "$url"
        mv -f "${WEB_ROOT}/${dest}.part" "${WEB_ROOT}/${dest}"
    done <"$tsv"
}

# Remplace <final> par <tmp> d'un seul rename, seulement si <tmp> est non
# vide : sinon la carte en place reste servie et le script s'arrête.
publish_pmtiles() {
    local tmp="$1" final="$2"
    if [ ! -s "$tmp" ]; then
        die "Construction vide ou absente : ${tmp}. La carte en place reste servie."
    fi
    mv -f "$tmp" "$final"
}

# ---------------------------------------------------------------------------
# Étapes de l'installation
# ---------------------------------------------------------------------------

install_packages() {
    command -v apt-get >/dev/null 2>&1 ||
        die "Seuls Debian et Ubuntu sont pris en charge (apt-get introuvable)."
    local paquets="openjdk-21-jre-headless nginx curl ca-certificates python3"
    # Docker n'est requis que par OSRM ; un Docker déjà présent (docker-ce)
    # n'est pas remplacé par celui de la distribution.
    if [ "${MAP_WITH_OSRM}" = "1" ] && ! command -v docker >/dev/null 2>&1; then
        paquets="${paquets} docker.io"
    fi
    apt-get update -qq
    apt-cache show openjdk-21-jre-headless >/dev/null 2>&1 ||
        die "Java 21 absent des dépôts : Planetiler l'exige (Debian 13+, Ubuntu 24.04+)."
    # shellcheck disable=SC2086
    apt-get install -y --no-install-recommends ${paquets}
}

# Télécharge <url>.md5 dans <sortie> et rend, en minuscules, les 32 chiffres
# hexadécimaux de son premier champ (format « <somme>  <fichier> »). Un
# téléchargement en échec ou un premier champ d'une autre forme (une page
# d'erreur HTML) ne rend rien : code 0 dans tous les cas, l'appelant décide.
fetch_md5() {
    local url="$1" sortie="$2" somme=""
    if telecharger -fsSL -o "$sortie" "${url}.md5" 2>/dev/null; then
        read -r somme _ <"$sortie" || true
    fi
    if [[ "$somme" =~ ^[0-9a-fA-F]{32}$ ]]; then
        echo "${somme,,}"
    fi
    return 0
}

# Télécharge MAP_PBF_URL dans <pbf>.part, le compare au .md5 publié, puis le
# renomme en <pbf>. Le .md5 est lu AVANT l'extrait ; une somme différente
# retente le couple une fois, une seconde arrête le script : le .part est
# effacé et l'extrait précédent reste en place. Sans .md5 lisible, l'extrait
# est pris tel quel et le journal le dit. <pbf>.md5.part est effacé sitôt lu.
download_pbf() {
    local pbf="$1" somme recue essai
    mkdir -p "${pbf%/*}"
    for essai in 1 2; do
        rm -f "${pbf}.part" "${pbf}.md5.part"
        somme="$(fetch_md5 "${MAP_PBF_URL}" "${pbf}.md5.part")"
        rm -f "${pbf}.md5.part"
        if [ -z "$somme" ]; then
            log "pas de somme .md5 publiée pour ${MAP_PBF_URL} : intégrité de" \
                "l'extrait non vérifiée."
        fi
        log "Téléchargement de ${MAP_PBF_URL}..."
        if ! telecharger -fL --retry 3 -o "${pbf}.part" "${MAP_PBF_URL}"; then
            rm -f "${pbf}.part"
            die "téléchargement de l'extrait en échec ; l'extrait précédent est gardé."
        fi
        if [ -n "$somme" ]; then
            recue="$(md5sum <"${pbf}.part")"
            recue="${recue%% *}"
        fi
        if [ -z "$somme" ] || [ "$recue" = "$somme" ]; then
            mv -f "${pbf}.part" "$pbf"
            return 0
        fi
        log "somme md5 différente (essai ${essai} sur 2)."
    done
    rm -f "${pbf}.part"
    die "somme md5 différente : extrait incomplet ou corrompu, l'extrait" \
        "précédent est gardé."
}

# Le jar de PLANETILER_VERSION est gardé en cache sous son nom de version et
# retéléchargé seulement si son empreinte ne vaut pas PLANETILER_SHA256. Un
# jar téléchargé dont l'empreinte diffère est effacé sans être lancé.
build_tiles() {
    local pbf="$1" tmp="$2"
    local jar="${PLANETILER_DIR}/planetiler-${PLANETILER_VERSION}.jar"
    mkdir -p "${PLANETILER_DIR}" "$(dirname "$tmp")"
    if ! echo "${PLANETILER_SHA256}  ${jar}" | sha256sum -c --status 2>/dev/null; then
        telecharger -fsSL -o "${jar}.part" \
            "https://github.com/onthegomap/planetiler/releases/download/${PLANETILER_VERSION}/planetiler.jar"
        if ! echo "${PLANETILER_SHA256}  ${jar}.part" | sha256sum -c --status; then
            rm -f "${jar}.part"
            die "Planetiler ${PLANETILER_VERSION} : empreinte SHA-256 inattendue, jar refusé."
        fi
        mv -f "${jar}.part" "$jar"
    fi
    rm -f "$tmp"
    log "Construction des tuiles (Planetiler ${PLANETILER_VERSION})..."
    # Planetiler range ses sources et ses fichiers de travail sous data/ du
    # dossier courant.
    (cd "${PLANETILER_DIR}" && java -jar "$jar" --osm-path="${pbf}" \
        --download --output="${tmp}" --force)
}

install_martin() {
    local arch tag travail binaire
    case "$(uname -m)" in
        x86_64 | amd64) arch="x86_64" ;;
        aarch64 | arm64) arch="aarch64" ;;
        *) die "Architecture non prise en charge par Martin : $(uname -m)" ;;
    esac
    # Le dépôt de Martin publie plusieurs crates : la dernière version du
    # serveur est la première étiquette « martin-v », pas « latest ».
    tag="$(telecharger -fsSL "https://api.github.com/repos/maplibre/martin/releases?per_page=30" \
        2>/dev/null | grep -o '"tag_name": *"martin-v[^"]*"' | head -1 |
        sed 's/.*"\(martin-v[^"]*\)"/\1/')" || true
    if [ -z "$tag" ]; then
        tag="${MARTIN_FALLBACK_TAG}"
        log "API GitHub injoignable, Martin ${tag}."
    fi
    travail="$(mktemp -d)"
    telecharger -fsSL -o "${travail}/martin.tar.gz" \
        "https://github.com/maplibre/martin/releases/download/${tag}/martin-${arch}-unknown-linux-musl.tar.gz"
    tar -xzf "${travail}/martin.tar.gz" -C "$travail"
    binaire="$(find "$travail" -name martin -type f | head -1)"
    [ -n "$binaire" ] || die "Binaire martin absent de l'archive ${tag}."
    install -m 755 "$binaire" "${MARTIN_BIN}"
    rm -rf "$travail"
    log "Martin ${tag} installé dans ${MARTIN_BIN}."
}

configure_martin() {
    mkdir -p "${CONFIG_DIR}"
    render_martin_config >"${CONFIG_DIR}/martin.yaml"
    render_martin_unit >"${MARTIN_UNIT}"
    systemctl daemon-reload
    systemctl enable erplibre-map-martin
    # Martin garde ouvert le fichier qu'il servait : le redémarrer lui fait
    # lire la carte qui vient d'être publiée.
    systemctl restart erplibre-map-martin
}

install_style() {
    local travail
    travail="$(mktemp -d)"
    telecharger -fsSL --max-redirs 0 -o "${travail}/style.json" "${STYLE_SOURCE_URL}"
    list_style_assets "${travail}/style.json" >"${travail}/assets.tsv"
    download_style_assets "${travail}/assets.tsv"
    mkdir -p "${WEB_ROOT}/styles"
    # Le réécrivain sort en code 2 sans rien écrire si une pile de polices
    # manque : un style publié sans elle s'afficherait sans étiquettes.
    python3 -I "${SCRIPT_DIR}/map_style_rewrite.py" "${travail}/style.json" \
        "${WEB_ROOT}/styles/.${MAP_NAME}.json.part" "$(public_base)" \
        "${MAP_NAME}" --fonts-dir "${WEB_ROOT}/fonts"
    mv -f "${WEB_ROOT}/styles/.${MAP_NAME}.json.part" "${WEB_ROOT}/styles/${MAP_NAME}.json"
    rm -rf "$travail"
}

configure_nginx() {
    local precedente="${NGINX_CONF}.precedente"
    rm -f "$precedente"
    [ -f "${NGINX_CONF}" ] && cp -p "${NGINX_CONF}" "$precedente"
    render_nginx_conf >"${NGINX_CONF}"
    # Une configuration refusée par nginx -t est retirée : la laisser en
    # place ferait échouer le prochain redémarrage de nginx.
    if ! nginx -t; then
        if [ -f "$precedente" ]; then
            mv -f "$precedente" "${NGINX_CONF}"
        else
            rm -f "${NGINX_CONF}"
        fi
        die "nginx refuse la configuration générée ; la précédente est rétablie."
    fi
    rm -f "$precedente"
    systemctl enable nginx
    systemctl reload-or-restart nginx
}

install_osrm() {
    local pbf="$1" data="$2" profil port dossier conteneur
    systemctl enable --now docker
    docker pull "${OSRM_IMAGE}"
    for profil in ${OSRM_PROFILES}; do
        port="$(osrm_port "$profil")"
        dossier="${data}/osrm-${profil}"
        mkdir -p "$dossier"
        ln -f "$pbf" "${dossier}/${MAP_NAME}.osm.pbf"
        log "OSRM ${profil} : extract, partition, customize..."
        docker run --rm -v "${dossier}:/data" "${OSRM_IMAGE}" \
            osrm-extract -p "/opt/${profil}.lua" "/data/${MAP_NAME}.osm.pbf"
        docker run --rm -v "${dossier}:/data" "${OSRM_IMAGE}" \
            osrm-partition "/data/${MAP_NAME}.osrm"
        docker run --rm -v "${dossier}:/data" "${OSRM_IMAGE}" \
            osrm-customize "/data/${MAP_NAME}.osrm"
        # Un conteneur par profil, au nom fixe : une nouvelle exécution le
        # remplace au lieu d'en ajouter un sur le même port.
        conteneur="erplibre-map-osrm-${profil}"
        docker rm -f "$conteneur" >/dev/null 2>&1 || true
        docker run -d --name "$conteneur" --restart unless-stopped \
            -p "127.0.0.1:${port}:5000" -v "${dossier}:/data" "${OSRM_IMAGE}" \
            osrm-routed --algorithm mld "/data/${MAP_NAME}.osrm"
    done
}

# ---------------------------------------------------------------------------
# Principal
# ---------------------------------------------------------------------------

main() {
    validate_inputs
    check_root
    umask 022

    local data="${MAP_DATA_ROOT}/${MAP_NAME}"
    local pbf="${data}/${MAP_NAME}.osm.pbf"
    local tmp="${data}/build/${MAP_NAME}.pmtiles"
    local base
    base="$(public_base)"

    install_packages
    mkdir -p "$data" "${WEB_ROOT}"
    download_pbf "$pbf"
    build_tiles "$pbf" "$tmp"
    publish_pmtiles "$tmp" "${data}/${MAP_NAME}.pmtiles"
    install_martin
    configure_martin
    install_style
    configure_nginx
    if [ "${MAP_WITH_OSRM}" = "1" ]; then
        install_osrm "$pbf" "$data"
    fi

    echo ""
    echo "======================================================="
    echo " Serveur de cartes installé : ${MAP_NAME}"
    echo "======================================================="
    echo " Style à coller dans l'application :"
    echo "   ${base}/styles/${MAP_NAME}.json"
    echo " Tuiles (TileJSON) : ${base}/tiles/${MAP_NAME}"
    if [ "${MAP_WITH_OSRM}" = "1" ]; then
        local profil
        for profil in ${OSRM_PROFILES}; do
            echo " Itinéraires ${profil} : ${base}/route/${profil}/"
        done
    fi
    echo "======================================================="
}

main "$@"
