#!/usr/bin/env bash
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Installe un géocodeur Nominatim pour une région : l'import d'un extrait
# .osm.pbf tourne dans un conteneur Docker, le serveur écoute sur
# 127.0.0.1, et nginx l'expose en HTTPS (/search, /reverse et /status
# seulement), limité en débit, ouvert, à secret ou à liste d'adresses.
# Prend en charge : Debian 13+, Ubuntu 24.04+.
#
# Usage :
#   sudo GEO_PBF_URL=https://download.exemple.org/region-latest.osm.pbf \
#        GEO_NAME=region GEO_BASE_URL=https://geo.exemple.org:8444 \
#        GEO_CERT_FILE=/etc/ssl/geo.crt GEO_KEY_FILE=/etc/ssl/geo.key \
#        bash install_geocoder.sh
#
# Entrées (variables d'environnement) :
#   GEO_PBF_URL       extrait .osm.pbf de la région, en https ; vide, l'extrait
#                     du serveur de cartes de même nom est importé s'il existe
#   GEO_NAME          nom du géocodeur, [a-z0-9_-]+ (défaut : region)
#   GEO_BASE_URL      URL publique https du serveur (obligatoire)
#   GEO_PORT          port d'écoute de nginx (défaut : 8444)
#   GEO_CERT_FILE / GEO_KEY_FILE   certificat TLS servi par nginx
#   GEO_BEHIND_PROXY  1 : un mandataire TLS existant est devant nginx
#   GEO_PROXY_FROM    adresses ou plages du mandataire, dont nginx reprend
#                     X-Forwarded-For (défaut : 127.0.0.1)
#   GEO_ACCESS        open (défaut), secret ou allowlist
#   GEO_SECRET        secret attendu dans l'en-tête X-Geocoder-Key ; vide en
#                     mode secret, le secret conservé est repris, sinon un
#                     nouveau est tiré
#   GEO_ALLOW         adresses ou plages admises en mode allowlist,
#                     séparées par des espaces ou des virgules
#
#   GEO_BASE_URL peut porter un préfixe de chemin (https://h/geo) : nginx sert
#   alors /geo/search, /geo/reverse et /geo/status.
#
# Les défauts de ce script, et pourquoi :
#
#   HTTPS est OBLIGATOIRE. L'application n'accepte que des sources https : un
#   serveur en clair lui serait inutilisable. Sans certificat et sans
#   GEO_BEHIND_PROXY=1, le script s'arrête avant d'écrire quoi que ce soit.
#
#   Tout téléchargement passe par telecharger(), qui n'accepte que https,
#   redirections comprises : un extrait reçu en clair se remplace en route,
#   et l'import le lit en root.
#
#   Un extrait téléchargé est comparé au .md5 que le fournisseur publie à
#   côté de lui ; une somme différente retente le couple une fois (un extrait
#   « -latest » peut être remplacé entre les deux téléchargements), puis
#   arrête le script en gardant l'extrait précédent. Sans .md5 publié, le
#   journal dit que l'intégrité n'est pas vérifiée, et l'installation suit.
#
#   Le mot de passe PostgreSQL de Nominatim, tiré à chaque exécution, passe
#   à docker par son environnement (-e NOMINATIM_PASSWORD, sans valeur) :
#   il n'entre dans aucune liste d'arguments.
#
#   Les fichiers du serveur de cartes ne sont que lus : son extrait, monté
#   en lecture seule dans le conteneur d'import, et le port de son site
#   nginx, que GEO_PORT ne peut pas reprendre.
#
#   Un seul géocodeur par hôte : un seul site nginx, un seul conteneur
#   servi, sur 127.0.0.1:8088.
#
#   La limite de débit par adresse cliente s'applique dans les trois modes
#   d'accès : un secret ou une liste ne protège pas d'un client admis qui
#   s'emballe.
#
#   Le secret est gardé dans /etc/erplibre-geocoder/secret, réservé à root
#   comme le site nginx qui le porte : une relance sans GEO_SECRET reprend
#   celui que les téléphones envoient déjà, et quitter le mode secret
#   l'efface. Il n'entre dans aucune liste d'arguments ni aucun message
#   d'erreur.
#
#   Ce qui ferait échouer l'exposition est vérifié avant le téléchargement
#   et l'import, qui durent des heures : la clé TLS doit correspondre au
#   certificat et se lire sans phrase de passe, et GEO_PORT doit être libre
#   ou tenu par nginx seul, car un rechargement de nginx qui ne peut pas
#   écouter garde l'ancienne configuration sans signaler d'erreur ; GEO_PORT
#   est vérifié de nouveau juste avant d'écrire le site. Pour la même raison,
#   nginx n'est rechargé que sur un port libre ou des écoutes inchangées, et
#   redémarre sinon ; chaque adresse du site doit ensuite écouter : sinon le
#   site précédent est rétabli, et le fichier du secret n'est pas touché.
#
#   Deux exécutions ne se chevauchent jamais : un verrou exclusif arrête la
#   seconde aussitôt, avant qu'elle ne retire l'import de la première.
#
#   Une réinstallation ne remplace le géocodeur servi qu'une fois l'import
#   complet : l'import se fait dans un nouveau volume, et le conteneur servi
#   n'est échangé qu'après ; l'ancien revient si le nouveau ne répond pas.
#
#   Un import interrompu (Ctrl-C, session perdue) avant sa fin retire son
#   conteneur et son volume ; complet, il les laisse en place. Pendant
#   l'échange, le script ignore l'interruption, mais la commande docker en
#   cours peut encore la recevoir : ce qui est garanti, c'est que l'exécution
#   suivante reprend ce qu'un arrêt laisse, avant le dimensionnement. Le
#   géocodeur précédent reprend sa place, et les volumes que plus aucun
#   conteneur ne monte sont retirés.
#
#   Un conteneur Nominatim est arrêté avec un délai long (docker stop -t) :
#   PostgreSQL y écrit son point de reprise, qu'un arrêt forcé après les 10 s
#   par défaut ferait rejouer au démarrage suivant de la base, sur le temps
#   que wait_ready accorde au serveur.

set -e

GEO_PBF_URL="${GEO_PBF_URL:-}"
GEO_NAME="${GEO_NAME:-region}"
GEO_BASE_URL="${GEO_BASE_URL:-}"
GEO_PORT="${GEO_PORT:-8444}"
GEO_CERT_FILE="${GEO_CERT_FILE:-}"
GEO_KEY_FILE="${GEO_KEY_FILE:-}"
GEO_BEHIND_PROXY="${GEO_BEHIND_PROXY:-0}"
GEO_PROXY_FROM="${GEO_PROXY_FROM:-127.0.0.1}"
GEO_ACCESS="${GEO_ACCESS:-open}"
GEO_SECRET="${GEO_SECRET:-}"
GEO_ALLOW="${GEO_ALLOW:-}"

GEO_DATA_ROOT="/var/lib/erplibre-geocoder"
GEO_CONFIG_DIR="/etc/erplibre-geocoder"
GEO_SECRET_FILE="${GEO_CONFIG_DIR}/secret"
GEO_NGINX_CONF="/etc/nginx/conf.d/erplibre-geocoder.conf"
GEO_LOCK_FILE="/run/erplibre-geocoder.lock"
# Fichiers du serveur de cartes, lus seulement.
MAP_DATA_ROOT="/var/lib/erplibre-map"
MAP_NGINX_CONF="/etc/nginx/conf.d/erplibre-map.conf"
# Image Nominatim figée par l'empreinte de son étiquette publiée.
NOMINATIM_IMAGE="mediagis/nominatim:5.3.3@sha256:168c30e20fbba0c2e8199fca7a8aa2640e8cc1a62f8b05b1958897796fdb38f1"
# Dossier de la base dans l'image : chaque volume y est monté, et l'import y
# dépose le marqueur import-finished une fois complet.
NOMINATIM_PG_DIR="/var/lib/postgresql/16/main"
# Dimensionnement exigé avant l'import : 1900 Mio de mémoire, pour qu'un
# hôte annoncé à 2 Go passe, et un disque libre de 20 fois l'extrait. Les
# deux valeurs valent pour un extrait de moins de 1 Go.
GEO_MIN_RAM_KB=1945600
GEO_DISK_RATIO=20

# ---------------------------------------------------------------------------
# Outils
# ---------------------------------------------------------------------------

log() { echo "[GEO] $*"; }
die() {
  echo "[GEO] ERREUR : $*" >&2
  exit 1
}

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

# Verrou exclusif sur GEO_LOCK_FILE, tenu par le descripteur 9 jusqu'à la
# sortie du script : une seconde exécution s'arrête aussitôt, au lieu de
# retirer le conteneur et le volume de l'import que mène la première. Le
# fichier est sous /run, où seul root crée : sous /run/lock, ouvert à tous,
# un autre compte le créerait d'avance et tiendrait le verrou, bloquant toute
# installation. Un lien symbolique est refusé avant l'ouverture, et le
# fichier ouvert doit appartenir à root (stat lit le descripteur, pas le
# chemin). <> l'ouvre sans le tronquer.
#
# Le fichier reste en 0600 : flock(2) accepte un descripteur en lecture
# seule, et un fichier lisible par tous laisserait n'importe quel compte
# tenir le verrou (flock <fichier> sleep infinity). Il est créé sous umask
# 077, l'umask de l'appelant étant rendu aussitôt après, et chmod, par le
# descripteur ouvert, ramène à 0600 un fichier qu'une version antérieure a
# laissé en 0644. Un compte qui l'a ouvert avant ce chmod garde son
# descripteur : le verrou reste alors tenu jusqu'à ce qu'il le ferme.
take_lock() {
  local masque
  command -v flock >/dev/null 2>&1 ||
    die "flock est requis pour le verrou d'installation (paquet util-linux)."
  if [ -L "${GEO_LOCK_FILE}" ]; then
    die "${GEO_LOCK_FILE} est un lien symbolique : verrou refusé."
  fi
  masque="$(umask)"
  umask 077
  exec 9<>"${GEO_LOCK_FILE}"
  umask "$masque"
  if [ "$(stat -L -c %u /dev/fd/9)" != "0" ]; then
    die "${GEO_LOCK_FILE} n'appartient pas à root : verrou refusé."
  fi
  chmod 600 /dev/fd/9 ||
    die "${GEO_LOCK_FILE} ne passe pas en 0600 : verrou refusé."
  flock -n 9 ||
    die "une installation du géocodeur est déjà en cours (${GEO_LOCK_FILE})."
}

# Hôte public (avec son port éventuel) tiré de GEO_BASE_URL.
public_host() {
  local reste="${GEO_BASE_URL#https://}"
  echo "${reste%%/*}"
}

# Préfixe de chemin de GEO_BASE_URL, sans barre finale ni barre doublée :
# « https://h/geo/ » rend « /geo », « https://h » rend une chaîne vide.
public_path() {
  local reste="${GEO_BASE_URL#https://}"
  case "$reste" in
    */*) reste="/${reste#*/}" ;;
    *) reste="" ;;
  esac
  reste="$(printf '%s' "$reste" | tr -s /)"
  echo "${reste%/}"
}

# Base publique normalisée : hôte et préfixe, sans barre finale.
public_base() {
  echo "https://$(public_host)$(public_path)"
}

# Port du premier « listen » du site nginx du serveur de cartes, adresse
# éventuelle retirée ; rien, et code 0, quand le site n'existe pas.
map_server_port() {
  [ -f "${MAP_NGINX_CONF}" ] || return 0
  sed -nE '/^[[:space:]]*listen[[:space:]]/{s/^[[:space:]]*listen[[:space:]]+([^[:space:];]*:)?([0-9]+).*/\2/p;q}' "${MAP_NGINX_CONF}"
}

# Normalise une liste d'adresses ou de plages séparées par des espaces ou
# des virgules : chacune passe par ipaddress.ip_network(strict=False), et
# la liste sort sur une ligne, séparée par des espaces (192.0.2.10 rend
# 192.0.2.10/32). Le découpage se fait en Python : aucun joker n'est
# développé par le shell. Une zone IPv6 (« %... ») est refusée, ipaddress la
# garderait telle quelle dans la sortie. Code 1, sortie vide, pour une liste
# vide ou à la première entrée refusée, nommée sur la sortie d'erreur.
normalize_networks() {
  python3 -I - "$1" <<'PY'
import ipaddress
import re
import sys

entrees = [e for e in re.split(r"[\s,]+", sys.argv[1]) if e]
if not entrees:
    sys.exit("Liste d'adresses vide.")
sortie = []
for entree in entrees:
    try:
        if "%" in entree:
            raise ValueError
        sortie.append(str(ipaddress.ip_network(entree, strict=False)))
    except ValueError:
        sys.exit("Adresse ou plage refusée : %r" % entree)
print(" ".join(sortie))
PY
}

# Chemin de l'extrait à importer : celui que télécharge GEO_PBF_URL sous
# GEO_DATA_ROOT, sinon l'extrait non vide du serveur de cartes de même nom.
# Code 1 quand ni l'un ni l'autre n'existe.
resolve_pbf() {
  local carte="${MAP_DATA_ROOT}/${GEO_NAME}/${GEO_NAME}.osm.pbf"
  if [ -n "${GEO_PBF_URL}" ]; then
    echo "${GEO_DATA_ROOT}/${GEO_NAME}/${GEO_NAME}.osm.pbf"
  elif [ -s "$carte" ]; then
    echo "$carte"
  else
    return 1
  fi
}

# ---------------------------------------------------------------------------
# Validation : avant toute écriture
# ---------------------------------------------------------------------------

# GEO_BASE_URL, GEO_ALLOW, GEO_PROXY_FROM, GEO_SECRET, GEO_CERT_FILE et
# GEO_KEY_FILE entrent dans le site nginx : chacun est limité à des
# caractères qui ne peuvent ni fermer une directive (« ; »), ni ouvrir un
# bloc (« { »), une variable (« $ »), un commentaire (« # »), une chaîne ou
# une ligne. Les listes normalisées remplacent celles reçues. Le secret n'est
# jamais répété dans un message.
validate_inputs() {
  local motif_base motif_chemin port_carte
  motif_base='^https://[A-Za-z0-9.-]+(:[0-9]+)?(/[A-Za-z0-9._~/-]*)?$'
  motif_chemin='^/[A-Za-z0-9._/+@-]+$'
  if ! [[ "${GEO_NAME}" =~ ^[a-z0-9_-]+$ ]]; then
    die "GEO_NAME « ${GEO_NAME} » : minuscules, chiffres, « _ » et « - »" \
      "seulement. Le nom entre dans des chemins de fichiers."
  fi
  case "${GEO_PBF_URL}" in
    "" | https://?*.osm.pbf) ;;
    *) die "GEO_PBF_URL doit viser un extrait .osm.pbf en https://" \
      "(reçu : « ${GEO_PBF_URL} »)." ;;
  esac
  if ! [[ "${GEO_BASE_URL}" =~ $motif_base ]]; then
    die "GEO_BASE_URL doit être une URL https:// faite d'un hôte, d'un" \
      "port et d'un chemin en lettres, chiffres et « . _ ~ / - » :" \
      "l'application refuse toute source qui n'est pas https, et l'URL" \
      "entre dans le site nginx."
  fi
  if ! [[ "${GEO_PORT}" =~ ^[1-9][0-9]{0,4}$ ]] || [ "${GEO_PORT}" -gt 65535 ]; then
    die "GEO_PORT doit être un numéro de port de 1 à 65535" \
      "(reçu : « ${GEO_PORT} »)."
  fi
  # 8443 est le port par défaut du serveur de cartes, 8088 le port local
  # du conteneur servi.
  if [ "${GEO_PORT}" = "8443" ] || [ "${GEO_PORT}" = "8088" ]; then
    die "GEO_PORT ne peut valoir ni 8443, port par défaut du serveur de" \
      "cartes, ni 8088, port local du géocodeur."
  fi
  port_carte="$(map_server_port)"
  if [ -n "$port_carte" ] && [ "${GEO_PORT}" = "$port_carte" ]; then
    die "GEO_PORT ${GEO_PORT} est déjà le port du serveur de cartes" \
      "(${MAP_NGINX_CONF})."
  fi
  case "${GEO_BEHIND_PROXY}" in
    0 | 1) ;;
    *) die "GEO_BEHIND_PROXY vaut 0 ou 1 (reçu : « ${GEO_BEHIND_PROXY} »)." ;;
  esac
  if [ "${GEO_BEHIND_PROXY}" != "1" ]; then
    if [ -z "${GEO_CERT_FILE}" ] || [ -z "${GEO_KEY_FILE}" ]; then
      die "Ni certificat (GEO_CERT_FILE et GEO_KEY_FILE) ni" \
        "GEO_BEHIND_PROXY=1 : l'application n'accepte que https," \
        "un serveur en clair lui serait inutilisable."
    fi
    if ! [[ "${GEO_CERT_FILE}" =~ $motif_chemin ]]; then
      die "GEO_CERT_FILE : chemin absolu en lettres, chiffres et" \
        "« . _ / + @ - » seulement ; il entre dans le site nginx."
    fi
    if ! [[ "${GEO_KEY_FILE}" =~ $motif_chemin ]]; then
      die "GEO_KEY_FILE : chemin absolu en lettres, chiffres et" \
        "« . _ / + @ - » seulement ; il entre dans le site nginx."
    fi
    [ -f "${GEO_CERT_FILE}" ] || die "Certificat introuvable : ${GEO_CERT_FILE}"
    [ -f "${GEO_KEY_FILE}" ] || die "Clé introuvable : ${GEO_KEY_FILE}"
  fi
  case "${GEO_ACCESS}" in
    open | secret | allowlist) ;;
    *) die "GEO_ACCESS vaut open, secret ou allowlist" \
      "(reçu : « ${GEO_ACCESS} »)." ;;
  esac
  if [ "${GEO_BEHIND_PROXY}" = "1" ] || [ "${GEO_ACCESS}" = "allowlist" ]; then
    command -v python3 >/dev/null ||
      die "python3 est requis pour vérifier GEO_ALLOW et GEO_PROXY_FROM."
  fi
  if [ "${GEO_BEHIND_PROXY}" = "1" ]; then
    GEO_PROXY_FROM="$(normalize_networks "${GEO_PROXY_FROM}")" ||
      die "GEO_PROXY_FROM : adresses ou plages du mandataire, séparées" \
        "par des espaces ou des virgules."
  fi
  if [ "${GEO_ACCESS}" = "allowlist" ]; then
    GEO_ALLOW="$(normalize_networks "${GEO_ALLOW}")" ||
      die "GEO_ALLOW : adresses ou plages admises, séparées par des" \
        "espaces ou des virgules."
  fi
  if [ -n "${GEO_SECRET}" ] && ! [[ "${GEO_SECRET}" =~ ^[A-Za-z0-9_-]{32,128}$ ]]; then
    die "GEO_SECRET : de 32 à 128 lettres, chiffres, « _ » ou « - »."
  fi
  resolve_pbf >/dev/null ||
    die "Ni GEO_PBF_URL ni extrait du serveur de cartes" \
      "(${MAP_DATA_ROOT}/${GEO_NAME}/${GEO_NAME}.osm.pbf) : donner" \
      "l'URL https d'un extrait .osm.pbf."
}

# ---------------------------------------------------------------------------
# Dimensionnement : avant l'import
# ---------------------------------------------------------------------------

# Vérifie <octets de l'extrait> <mémoire totale en ko> <disque libre en ko>
# contre GEO_MIN_RAM_KB et GEO_DISK_RATIO fois l'extrait ; un manque arrête
# le script en nommant le besoin et ce qui est disponible, en Mio. Au-delà
# de 1 Gio d'extrait, un avertissement rappelle que les seuils valent pour
# moins de 1 Go ; il vient avant les refus.
check_sizing() {
  local pbf="$1" memoire="$2" libre="$3" disque
  disque=$((pbf * GEO_DISK_RATIO / 1024))
  if [ "$pbf" -gt $((1024 * 1024 * 1024)) ]; then
    log "Avertissement : extrait de plus de 1 Go ; les seuils de mémoire et" \
      "de disque ont été fixés pour des extraits plus petits."
  fi
  if [ "$memoire" -lt "${GEO_MIN_RAM_KB}" ]; then
    die "mémoire insuffisante pour l'import : $((GEO_MIN_RAM_KB / 1024)) Mio" \
      "requis, $((memoire / 1024)) Mio disponibles."
  fi
  if [ "$libre" -lt "$disque" ]; then
    die "disque insuffisant pour l'import : $((disque / 1024)) Mio requis" \
      "(${GEO_DISK_RATIO} fois l'extrait), $((libre / 1024)) Mio libres."
  fi
}

# ---------------------------------------------------------------------------
# Secret partagé
# ---------------------------------------------------------------------------

# Rend 32 octets aléatoires en base64url sans remplissage : 43 caractères
# [A-Za-z0-9_-], sur une ligne. Le secret ne passe que par des tubes, jamais
# par les arguments d'une commande.
generate_secret() {
  head -c 32 /dev/urandom | base64 -w0 | tr '+/' '-_' | tr -d '='
  echo
}

# Fixe GEO_SECRET et SECRET_ETAT : « fourni » quand GEO_SECRET arrive non
# vide, « conserve » quand GEO_SECRET_FILE porte un secret bien formé, qui
# reste celui que les téléphones envoient déjà, « genere » sinon. Le fichier
# est lu par read, interne au shell : le secret n'entre dans aucune liste
# d'arguments.
resolve_secret() {
  local lu=""
  if [ -n "${GEO_SECRET}" ]; then
    SECRET_ETAT="fourni"
    return 0
  fi
  if [ -f "${GEO_SECRET_FILE}" ]; then
    IFS= read -r lu <"${GEO_SECRET_FILE}" || true
  fi
  if [[ "$lu" =~ ^[A-Za-z0-9_-]{32,128}$ ]]; then
    GEO_SECRET="$lu"
    SECRET_ETAT="conserve"
  else
    GEO_SECRET="$(generate_secret)"
    SECRET_ETAT="genere"
  fi
}

# Écrit GEO_SECRET dans GEO_SECRET_FILE, en 0600 sous un dossier en 0700. Le
# .part est recréé sous umask 077 (un fichier existant garderait son mode),
# rempli par printf, interne au shell, puis renommé : aucun lecteur ne voit
# un secret tronqué ni un fichier lisible par d'autres que root.
save_secret() {
  local dossier="${GEO_SECRET_FILE%/*}"
  mkdir -p "$dossier"
  chmod 0700 "$dossier"
  rm -f "${GEO_SECRET_FILE}.part"
  (
    umask 077
    printf '%s\n' "${GEO_SECRET}" >"${GEO_SECRET_FILE}.part"
  )
  mv -f "${GEO_SECRET_FILE}.part" "${GEO_SECRET_FILE}"
}

# Hors du mode secret, le secret enregistré ne sert plus : il est retiré.
forget_secret() {
  rm -f "${GEO_SECRET_FILE}" "${GEO_SECRET_FILE}.part"
}

# ---------------------------------------------------------------------------
# Site nginx
# ---------------------------------------------------------------------------

# Site nginx rendu sur la sortie standard. Au niveau http : la zone de
# limite par adresse et, en mode secret, le map qui vaut 0 pour la valeur
# attendue de X-Geocoder-Key, 1 pour toute autre ou pour son absence. Le
# secret y est une expression ancrée, « ~^<secret>$ » : une clé en chaîne
# simple serait comparée sans égard à la casse, et entrerait dans une table
# de hachage dont les cases, de 64 octets par défaut, refusent toute clé de
# plus de 46 caractères (nginx -t échouerait). L'alphabet du secret,
# [A-Za-z0-9_-], ne porte aucun métacaractère d'expression. Un seul
# server : TLS direct, ou derrière un mandataire dont nginx reprend
# X-Forwarded-For, pour que la limite et la liste d'adresses visent le
# client et non le mandataire ; quand toutes les adresses du mandataire sont
# de bouclage (127.0.0.0/8, ::1), nginx n'écoute que sur elles : le port en
# clair ne s'ouvre pas au réseau. Seules <préfixe>/search, /reverse et /status
# atteignent Nominatim ; tout le reste rend 404. Les listes, normalisées par
# validate_inputs, ne portent aucun joker ; aucune accolade fermante n'est
# en colonne 0.
render_nginx_conf() {
  local hote prefixe reseau nom boucle4=0 boucle6=0 ailleurs=0
  hote="$(public_host)"
  prefixe="$(public_path)"
  echo "# Écrit par install_geocoder.sh, réécrit à chaque exécution."
  echo 'limit_req_zone $binary_remote_addr zone=erplibre_geocoder:10m rate=5r/s;'
  if [ "${GEO_ACCESS}" = "secret" ]; then
    echo 'map $http_x_geocoder_key $erplibre_geocoder_refus {'
    echo '    default 1;'
    printf '    "~^%s$" 0;\n' "${GEO_SECRET}"
    echo "}"
  fi
  echo
  echo "server {"
  if [ "${GEO_BEHIND_PROXY}" = "1" ]; then
    # Les plages normalisées de 127.0.0.0/8 commencent par « 127. ».
    for reseau in ${GEO_PROXY_FROM}; do
      case "$reseau" in
        127.*) boucle4=1 ;;
        ::1/128) boucle6=1 ;;
        *) ailleurs=1 ;;
      esac
    done
    if [ "$ailleurs" = 1 ]; then
      printf '    listen %s;\n' "${GEO_PORT}"
    else
      if [ "$boucle4" = 1 ]; then
        printf '    listen 127.0.0.1:%s;\n' "${GEO_PORT}"
      fi
      if [ "$boucle6" = 1 ]; then
        printf '    listen [::1]:%s;\n' "${GEO_PORT}"
      fi
    fi
  else
    printf '    listen %s ssl;\n' "${GEO_PORT}"
    printf '    ssl_certificate %s;\n' "${GEO_CERT_FILE}"
    printf '    ssl_certificate_key %s;\n' "${GEO_KEY_FILE}"
  fi
  printf '    server_name %s;\n' "${hote%%:*}"
  if [ "${GEO_BEHIND_PROXY}" = "1" ]; then
    for reseau in ${GEO_PROXY_FROM}; do
      printf '    set_real_ip_from %s;\n' "$reseau"
    done
    echo '    real_ip_header X-Forwarded-For;'
    echo '    real_ip_recursive on;'
  fi
  echo
  echo '    limit_req zone=erplibre_geocoder burst=10 nodelay;'
  echo '    limit_req_status 429;'
  if [ "${GEO_ACCESS}" = "secret" ]; then
    echo '    if ($erplibre_geocoder_refus) {'
    echo '        return 403;'
    echo '    }'
  fi
  if [ "${GEO_ACCESS}" = "allowlist" ]; then
    for reseau in ${GEO_ALLOW}; do
      printf '    allow %s;\n' "$reseau"
    done
    echo '    deny all;'
  fi
  echo
  echo '    location / {'
  echo '        return 404;'
  echo '    }'
  for nom in search reverse status; do
    printf '\n    location = %s/%s {\n' "$prefixe" "$nom"
    printf '        proxy_pass http://127.0.0.1:8088/%s;\n' "$nom"
    echo '    }'
  done
  echo "}"
}

# Lignes « listen » du site <fichier>, telles qu'écrites ; rien, et code 0,
# quand le fichier n'existe pas.
listen_lines() {
  [ -f "$1" ] || return 0
  sed -nE 's/^[[:space:]]*(listen[[:space:]].*)$/\1/p' "$1"
}

# Code 0 quand chaque « listen » du site <fichier> a son adresse locale en
# écoute (ss -ltnH) : « listen <port> » attend 0.0.0.0:<port> ou *:<port>
# (IPv6 générale ouverte à IPv4), une adresse écrite l'attend telle quelle,
# 127.0.0.1:<port> ou [::1]:<port>, après un rechargement (<commande>
# reload-or-restart, le défaut) : une écoute générale peut alors être un
# reste de l'ancien site, que nginx garde quand il ne peut pas ouvrir la
# nouvelle. Après un redémarrage (<commande> restart), aucune ancienne
# écoute ne survit : une écoute générale de la même famille, 0.0.0.0:<port>
# pour 127.0.0.1, [::]:<port> ou *:<port> pour [::1], est celle d'un autre
# site du même nginx, par laquelle nginx sert aussi celui-ci sans ouvrir
# l'adresse écrite. GEO_LISTEN_TRIES essais (défaut 10) à 1 s d'intervalle :
# un rechargement par systemctl ne fait que signaler le maître nginx, qui
# ouvre ses ports ensuite.
site_listening() {
  local fichier="$1" commande="${2:-reload-or-restart}" essai adresse port
  local locales manque
  local -a admises
  for ((essai = 0; essai < ${GEO_LISTEN_TRIES:-10}; essai++)); do
    locales="$(ss -ltnH "sport = :${GEO_PORT}" | awk '{print $4}')"
    manque=0
    while read -r _ adresse _; do
      adresse="${adresse%;}"
      port="${adresse##*:}"
      case "$adresse" in
        *:*) admises=(-e "$adresse") ;;
        *) admises=(-e "0.0.0.0:${port}" -e "*:${port}") ;;
      esac
      if [ "$commande" = "restart" ]; then
        case "$adresse" in
          127.0.0.1:*) admises+=(-e "0.0.0.0:${port}") ;;
          "[::1]:"*) admises+=(-e "[::]:${port}" -e "*:${port}") ;;
        esac
      fi
      grep -qxF "${admises[@]}" <<<"$locales" || manque=1
    done < <(listen_lines "$fichier")
    if [ "$manque" = 0 ]; then
      return 0
    fi
    sleep 1
  done
  return 1
}

# Installe le site en 0600, puisqu'il porte le secret : rendu sous umask 077
# dans un .part recréé, puis renommé. Une copie du site précédent, en 0600
# elle aussi, sert le temps des vérifications : un site refusé est remplacé
# par elle, ou retiré s'il n'y en avait pas, sans quoi le prochain démarrage
# de nginx échouerait. Les deux fichiers de travail ne finissent pas en
# .conf : nginx ne les charge pas.
#
# Un rechargement garde les ports ouverts dont l'adresse ne change pas et
# ouvre les autres avant de fermer les anciens ; or le noyau refuse une
# écoute de bouclage sur un port qu'une écoute générale tient encore, et
# l'inverse : nginx garde alors l'ancien site, sans que systemctl le
# signale. nginx n'est donc rechargé que si GEO_PORT n'a aucune écoute
# (aucun bind ne peut y échouer), ou si les lignes « listen » sont celles du
# site précédent et que chacune tient déjà son adresse exacte (le
# rechargement les reprend telles quelles). Sinon il redémarre : il ferme
# tout avant de rouvrir, ce qui coupe un instant ses autres sites. Après
# coup, site_listening vérifie que chaque adresse du site écoute ; sinon le
# site précédent est rétabli, ou le nouveau retiré, et nginx relancé de la
# même façon. Un redémarrage qui échoue laisse nginx arrêté, tous ses sites
# avec lui : si celui du site rétabli échoue aussi, le message le dit.
configure_nginx() {
  local precedente="${GEO_NGINX_CONF}.precedente" recharge="restart" ecoute
  local issue
  rm -f "$precedente" "${GEO_NGINX_CONF}.part"
  if [ -f "${GEO_NGINX_CONF}" ]; then
    (
      umask 077
      cp "${GEO_NGINX_CONF}" "$precedente"
    )
  fi
  (
    umask 077
    render_nginx_conf >"${GEO_NGINX_CONF}.part"
  )
  ecoute="$(listen_lines "${GEO_NGINX_CONF}.part")"
  if [ -z "$(ss -ltnH "sport = :${GEO_PORT}")" ]; then
    recharge="reload-or-restart"
  elif [ -f "$precedente" ] && [ "$ecoute" = "$(listen_lines "$precedente")" ] &&
    GEO_LISTEN_TRIES=1 site_listening "$precedente"; then
    recharge="reload-or-restart"
  fi
  mv -f "${GEO_NGINX_CONF}.part" "${GEO_NGINX_CONF}"
  if ! nginx -t; then
    if [ -f "$precedente" ]; then
      mv -f "$precedente" "${GEO_NGINX_CONF}"
      die "nginx refuse le site généré ; le précédent est rétabli."
    fi
    rm -f "${GEO_NGINX_CONF}"
    die "nginx refuse le site généré ; il est retiré."
  fi
  systemctl enable nginx
  if ! systemctl "$recharge" nginx ||
    ! site_listening "${GEO_NGINX_CONF}" "$recharge"; then
    if [ -f "$precedente" ]; then
      mv -f "$precedente" "${GEO_NGINX_CONF}"
      issue="le précédent est rétabli"
    else
      rm -f "${GEO_NGINX_CONF}"
      issue="il est retiré"
    fi
    if ! systemctl "$recharge" nginx; then
      if [ "$recharge" = "restart" ]; then
        die "nginx n'écoute pas sur GEO_PORT ${GEO_PORT} comme le site" \
          "généré le demande ; ${issue}, mais nginx ne redémarre pas et reste" \
          "arrêté, avec tous ses sites. Voir systemctl status nginx, libérer" \
          "GEO_PORT s'il est pris (ss -ltnp 'sport = :${GEO_PORT}'), puis :" \
          "systemctl start nginx"
      fi
      die "nginx n'écoute pas sur GEO_PORT ${GEO_PORT} comme le site" \
        "généré le demande ; ${issue}, mais nginx ne se recharge pas :" \
        "systemctl status nginx"
    fi
    die "nginx n'écoute pas sur GEO_PORT ${GEO_PORT} comme le site" \
      "généré le demande ; ${issue}."
  fi
  rm -f "$precedente"
}

# ---------------------------------------------------------------------------
# Paquets et extrait
# ---------------------------------------------------------------------------

# Installe par apt ce que le script appelle. nginx, docker.io et iproute2
# (ss) ne sont ajoutés que si leur commande manque : un nginx ou un Docker
# déjà présent (docker-ce) n'est pas remplacé par celui de la distribution.
install_packages() {
  command -v apt-get >/dev/null 2>&1 ||
    die "Seuls Debian et Ubuntu sont pris en charge (apt-get introuvable)."
  local paquets="curl ca-certificates openssl python3"
  command -v ss >/dev/null 2>&1 || paquets="${paquets} iproute2"
  command -v nginx >/dev/null 2>&1 || paquets="${paquets} nginx"
  command -v docker >/dev/null 2>&1 || paquets="${paquets} docker.io"
  apt-get update -qq
  # shellcheck disable=SC2086
  apt-get install -y --no-install-recommends ${paquets}
}

# Compare la clé publique du certificat GEO_CERT_FILE à celle que dérive la
# clé privée GEO_KEY_FILE : nginx -t ne charge la paire qu'après l'import.
# -passin pass: n'essaie aucune phrase de passe, donc une clé chiffrée est
# refusée, nginx ne pouvant pas la saisir au démarrage. Derrière un
# mandataire, nginx ne sert aucun certificat : rien à vérifier.
check_tls_pair() {
  local certificat cle
  if [ "${GEO_BEHIND_PROXY}" = "1" ]; then
    return 0
  fi
  certificat="$(openssl x509 -noout -pubkey -in "${GEO_CERT_FILE}" 2>/dev/null)" ||
    die "Certificat illisible : ${GEO_CERT_FILE} (PEM attendu)."
  cle="$(openssl pkey -pubout -passin pass: -in "${GEO_KEY_FILE}" 2>/dev/null)" ||
    die "Clé illisible ou protégée par une phrase de passe : ${GEO_KEY_FILE} ;" \
      "nginx doit la lire seul au démarrage."
  if [ "$certificat" != "$cle" ]; then
    die "La clé ${GEO_KEY_FILE} ne correspond pas au certificat ${GEO_CERT_FILE}."
  fi
}

# GEO_PORT doit être libre, ou tenu par nginx seul (une relance, un autre
# site du même nginx) : nginx -t n'ouvre aucun port, et un rechargement dont
# l'écoute échoue garde l'ancienne configuration sans erreur, si bien qu'un
# port tenu par un autre service ne serait jamais servi. Une écoute sans
# processus nommé compte comme un autre service. ss -p ne nomme les
# processus qu'à root.
public_port_free() {
  local ecoute
  command -v ss >/dev/null 2>&1 ||
    die "ss est requis pour vérifier les ports (paquet iproute2)."
  ecoute="$(ss -ltnpH "sport = :${GEO_PORT}")"
  if [ -z "$ecoute" ]; then
    return 0
  fi
  if ! printf '%s\n' "$ecoute" | grep -qv 'users:((' &&
    ! printf '%s\n' "$ecoute" | grep -o '("[^"]*",pid=' | grep -qvx '("nginx",pid='; then
    return 0
  fi
  die "GEO_PORT ${GEO_PORT} est déjà tenu par un autre service que nginx :" \
    "nginx n'y écouterait pas. Choisir un autre GEO_PORT."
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

# Télécharge GEO_PBF_URL dans <pbf>.part, le compare au .md5 publié, puis le
# renomme en <pbf>. Le .md5 est lu AVANT l'extrait ; une somme différente
# retente le couple une fois, une seconde arrête le script : le .part est
# effacé et l'extrait précédent reste en place. Sans .md5 lisible, l'extrait
# est pris tel quel et le journal le dit. <pbf>.md5.part est effacé sitôt lu.
download_pbf() {
  local pbf="$1" somme recue essai
  mkdir -p "${pbf%/*}"
  for essai in 1 2; do
    rm -f "${pbf}.part" "${pbf}.md5.part"
    somme="$(fetch_md5 "${GEO_PBF_URL}" "${pbf}.md5.part")"
    rm -f "${pbf}.md5.part"
    if [ -z "$somme" ]; then
      log "pas de somme .md5 publiée pour ${GEO_PBF_URL} : intégrité de" \
        "l'extrait non vérifiée."
    fi
    log "Téléchargement de ${GEO_PBF_URL}..."
    if ! telecharger -fL --retry 3 -o "${pbf}.part" "${GEO_PBF_URL}"; then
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

# ---------------------------------------------------------------------------
# Import et échange du conteneur servi
# ---------------------------------------------------------------------------

# Le conteneur servi publie 127.0.0.1:8088 : le port doit être libre, ou
# tenu par le géocodeur en place, que l'échange remplace. Seul un
# erplibre-geocoder en marche compte : arrêté, il ne tient pas le port, et
# l'écoute vient d'un autre service. Vérifié avant l'import, qui dure des
# heures ; sans ss, toute écoute passerait inaperçue : le script s'arrête.
local_port_free() {
  command -v ss >/dev/null 2>&1 ||
    die "ss est requis pour vérifier les ports (paquet iproute2)."
  if [ -z "$(ss -ltnH 'sport = :8088')" ]; then
    return 0
  fi
  if [ "$(docker inspect -f '{{.State.Running}}' erplibre-geocoder 2>/dev/null)" = "true" ]; then
    return 0
  fi
  die "127.0.0.1:8088 est déjà tenu par un autre service : le géocodeur" \
    "y publie son serveur. Libérer le port 8088 avant l'import."
}

# Attend la fin de l'import dans <conteneur> : code 0 dès que le marqueur
# import-finished existe, 1 dès que le conteneur ne tourne plus sans lui.
# GEO_POLL_S règle l'intervalle (défaut 30 s).
wait_import() {
  local conteneur="$1"
  while true; do
    if docker exec "$conteneur" test -f "${NOMINATIM_PG_DIR}/import-finished" 2>/dev/null; then
      return 0
    fi
    if [ "$(docker inspect -f '{{.State.Running}}' "$conteneur" 2>/dev/null)" != "true" ]; then
      return 1
    fi
    sleep "${GEO_POLL_S:-30}"
  done
}

# Retire le conteneur d'import et le volume <volume> qu'il remplissait. Sans
# sortie et sans échec : sert aussi au piège d'interruption, quand le
# terminal peut avoir disparu.
abandon_import() {
  docker rm -f erplibre-geocoder-import >/dev/null 2>&1 || true
  docker volume rm "$1" >/dev/null 2>&1 || true
}

# Importe <pbf> dans le volume neuf <volume>, par un conteneur à part,
# erplibre-geocoder-import, qui lit l'extrait en lecture seule et ne
# télécharge rien. Le volume porte l'étiquette erplibre-geocoder, par
# laquelle reconcile_leftovers le retrouve. Le conteneur servi n'est pas
# touché : un import en échec laisse ses 50 dernières lignes de journal sur
# la sortie d'erreur, retire son conteneur et son volume, et arrête le
# script ; un import interrompu (INT, TERM, HUP) avant son marqueur de fin
# retire les deux de même et sort en 130.
import_geocoder() {
  local pbf="$1" volume="$2" import="erplibre-geocoder-import"
  docker rm -f "$import" >/dev/null 2>&1 || true
  # shellcheck disable=SC2064 # le nom du volume est figé à la pose du piège
  trap "abandon_import $(printf '%q' "$volume"); exit 130" INT TERM HUP
  docker volume create --label erplibre-geocoder "$volume" >/dev/null
  log "Import de ${pbf} dans ${volume} : de quelques minutes à plusieurs" \
    "heures selon la région..."
  if ! NOMINATIM_PASSWORD="${GEO_PG_PASSWORD}" docker run -d --name "$import" \
    --shm-size=1g -e PBF_PATH=/nominatim/data.osm.pbf \
    -e IMPORT_WIKIPEDIA=false -e NOMINATIM_PASSWORD \
    -v "${pbf}:/nominatim/data.osm.pbf:ro" -v "${volume}:${NOMINATIM_PG_DIR}" \
    "${NOMINATIM_IMAGE}" >/dev/null || ! wait_import "$import"; then
    docker logs --tail 50 "$import" >&2 || true
    abandon_import "$volume"
    die "l'import Nominatim a échoué ; le géocodeur en place reste servi."
  fi
  # L'import est complet : le piège est levé avant le long docker stop, pour
  # qu'une interruption n'y retire pas le volume importé. Le conteneur et le
  # volume restent alors à reconcile_leftovers de l'exécution suivante.
  trap - INT TERM HUP
  docker stop -t 300 "$import" >/dev/null
  docker rm "$import" >/dev/null
}

# Code 0 dès que <conteneur> répond sur /status, essayé de l'intérieur
# (curl de l'image), GEO_READY_TRIES fois (défaut 60) à 2 s d'intervalle.
wait_ready() {
  local conteneur="$1" essai
  for ((essai = 0; essai < ${GEO_READY_TRIES:-60}; essai++)); do
    if docker exec "$conteneur" curl -fsS -o /dev/null http://localhost:8080/status 2>/dev/null; then
      return 0
    fi
    sleep 2
  done
  return 1
}

# Rend son nom à erplibre-geocoder-precedent et le redémarre. Code non nul
# si le renommage ou le démarrage échoue, par exemple quand un autre service
# a pris 127.0.0.1:8088 : l'appelant décide de la suite.
restore_precedent() {
  docker rename erplibre-geocoder-precedent erplibre-geocoder || return 1
  docker start erplibre-geocoder >/dev/null
}

# Sert le volume importé <volume> par le conteneur erplibre-geocoder. Le
# conteneur en place, s'il existe, est arrêté et renommé
# erplibre-geocoder-precedent le temps que le nouveau réponde : alors il est
# retiré avec son volume. Un nouveau conteneur qui ne répond pas est retiré
# avec <volume>, et le précédent reprend son nom et redémarre ; s'il ne
# redémarre pas, le message le dit, et <volume> est retiré quand même.
# Le script ignore INT, TERM et HUP le temps de l'échange, pour ne pas
# s'arrêter entre l'arrêt de l'ancien conteneur et la réponse du nouveau. La
# commande docker en cours peut réarmer ces signaux et s'interrompre quand
# même : reconcile_leftovers, à l'exécution suivante, rend alors le précédent.
swap_geocoder() {
  local volume="$1" ancien="" present=0 retabli=0 format
  trap '' INT TERM HUP
  format="$(printf '{{range .Mounts}}{{if eq .Destination "%s"}}{{.Name}}{{end}}{{end}}' \
    "${NOMINATIM_PG_DIR}")"
  if ancien="$(docker inspect -f "$format" erplibre-geocoder 2>/dev/null)"; then
    present=1
    docker rm -f erplibre-geocoder-precedent >/dev/null 2>&1 || true
    docker stop -t 120 erplibre-geocoder >/dev/null
    docker rename erplibre-geocoder erplibre-geocoder-precedent
  fi
  if ! NOMINATIM_PASSWORD="${GEO_PG_PASSWORD}" docker run -d --name erplibre-geocoder \
    --restart unless-stopped --shm-size=1g -e NOMINATIM_PASSWORD \
    -p 127.0.0.1:8088:8080 -v "${volume}:${NOMINATIM_PG_DIR}" \
    "${NOMINATIM_IMAGE}" >/dev/null || ! wait_ready erplibre-geocoder; then
    docker rm -f erplibre-geocoder >/dev/null 2>&1 || true
    if [ "$present" = 1 ] && restore_precedent; then
      retabli=1
    fi
    docker volume rm "$volume" >/dev/null 2>&1 || true
    if [ "$present" = 0 ]; then
      die "le nouveau géocodeur ne répond pas ; il est retiré."
    fi
    if [ "$retabli" = 1 ]; then
      die "le nouveau géocodeur ne répond pas ; le précédent est rétabli."
    fi
    die "le nouveau géocodeur ne répond pas, et le précédent, rendu à son" \
      "nom, ne redémarre pas : 127.0.0.1:8088 est-il tenu par un autre service ?"
  fi
  if [ "$present" = 1 ]; then
    docker rm erplibre-geocoder-precedent >/dev/null
    if [ -n "$ancien" ]; then
      docker volume rm "$ancien" >/dev/null
    fi
  fi
  trap - INT TERM HUP
}

# Reprend ce qu'une exécution arrêtée net (SIGKILL, coupure de courant)
# laisse derrière elle, avant que le dimensionnement ne mesure le disque :
# le conteneur d'import est retiré ; un erplibre-geocoder-precedent, dernier
# géocodeur vérifié, reprend son nom et sa place, et le erplibre-geocoder
# non vérifié qu'il côtoie est retiré ; enfin les volumes étiquetés
# erplibre-geocoder qu'aucun conteneur ne monte sont retirés. Un précédent
# qui ne redémarre pas est signalé sans arrêter le script : local_port_free
# tranche ensuite.
reconcile_leftovers() {
  local orphelin
  docker rm -f erplibre-geocoder-import >/dev/null 2>&1 || true
  if docker inspect erplibre-geocoder-precedent >/dev/null 2>&1; then
    log "erplibre-geocoder-precedent, laissé par un échange interrompu," \
      "reprend sa place."
    docker rm -f erplibre-geocoder >/dev/null 2>&1 || true
    restore_precedent || log "erplibre-geocoder ne redémarre pas."
  fi
  for orphelin in $(docker volume ls -q --filter label=erplibre-geocoder \
    --filter dangling=true); do
    log "Volume ${orphelin}, monté par aucun conteneur, retiré."
    docker volume rm "$orphelin" >/dev/null || log "${orphelin} reste."
  done
}

# ---------------------------------------------------------------------------
# Principal
# ---------------------------------------------------------------------------

# Résumé final. En mode secret, la valeur n'est affichée que si elle vient
# d'être tirée, une seule fois, sur une ligne GEO_SECRET=... que TODO masque
# à l'affichage et dans son journal ; le fichier qui la garde est nommé.
print_summary() {
  echo ""
  echo "======================================================="
  echo " Géocodeur installé : ${GEO_NAME}"
  echo "======================================================="
  echo " URL à coller dans l'application (Géocodage) :"
  echo "   $(public_base)/"
  echo " Accès : ${GEO_ACCESS}"
  if [ "${GEO_ACCESS}" = "secret" ]; then
    echo " En-tête attendu : X-Geocoder-Key"
    if [ "${SECRET_ETAT}" = "genere" ]; then
      echo " Secret tiré pour ce géocodeur, affiché cette fois seulement :"
      echo "   GEO_SECRET=${GEO_SECRET}"
    fi
    echo " Pour relire le secret : sudo cat ${GEO_SECRET_FILE}"
  fi
  echo "======================================================="
}

main() {
  validate_inputs
  check_root
  take_lock
  umask 022

  local pbf volume racine_docker memoire libre
  pbf="$(resolve_pbf)"
  install_packages
  check_tls_pair
  public_port_free
  if [ -n "${GEO_PBF_URL}" ]; then
    download_pbf "$pbf"
  fi
  systemctl enable --now docker
  reconcile_leftovers
  racine_docker="$(docker info -f '{{.DockerRootDir}}')"
  memoire="$(awk '/^MemTotal:/ {print $2}' /proc/meminfo)"
  libre="$(df --output=avail -k "$racine_docker" | tail -n 1 | tr -d ' ')"
  check_sizing "$(stat -c %s "$pbf")" "$memoire" "$libre"
  local_port_free

  GEO_PG_PASSWORD="$(od -An -tx1 -N32 /dev/urandom | tr -d ' \n')"
  docker pull "${NOMINATIM_IMAGE}"
  volume="erplibre-geocoder-${GEO_NAME}-$(date -u +%Y%m%d%H%M%S)"
  import_geocoder "$pbf" "$volume"
  swap_geocoder "$volume"

  # Le fichier du secret ne change qu'une fois le site accepté par nginx : un
  # site refusé rend le précédent, qui garde ainsi le secret qu'il attend.
  if [ "${GEO_ACCESS}" = "secret" ]; then
    resolve_secret
  fi
  # Un autre service peut prendre GEO_PORT pendant l'import, qui dure des
  # heures : le port est vérifié de nouveau, et le script s'arrête alors
  # avant de toucher à nginx, qui garde l'ancien site.
  public_port_free
  configure_nginx
  if [ "${GEO_ACCESS}" = "secret" ]; then
    save_secret
  else
    forget_secret
  fi
  print_summary
}

main "$@"
