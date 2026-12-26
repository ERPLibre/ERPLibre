#!/usr/bin/env bash

. ./env_var.sh

EL_USER=${USER}
#EL_INSTALL_WKHTMLTOPDF="True"

# apt-get attend le verrou, et en mode non interactif ne pose aucune
# question : voir el_apt_get.
. ./script/install/lib_non_interactive.sh
APT_GET="$(el_apt_get)"

##
###  WKHTMLTOPDF download links
## === Ubuntu Focal x64 === (for other distributions please replace these two links,
## in order to have correct version of wkhtmltopdf installed, for a danger note refer to
## https://github.com/odoo/odoo/wiki/Wkhtmltopdf ):
# Ubuntu 20.04
# /etc/os-release D'ABORD, lsb_release seulement en repli.
#
# « lsb_release » vient du paquet lsb-release, qui arrive avec la tâche
# « standard ». Les images cloud l'ont ; une Debian posée par
# debian-installer, non. Avec lsb_release seul, les trois variables seraient
# VIDES et le script conclurait « Your version of Ubuntu is not supported »
# sur une Debian : c'est le cas de s390x, la seule architecture qui passe par
# debian-installer.
#
# /etc/os-release, lui, appartient à systemd et est toujours là. Il donne
# ID=debian, VERSION_ID=13 et VERSION_CODENAME=trixie sans rien installer.
if [[ -r /etc/os-release ]]; then
  # Sous-shell : « source » importerait NAME, PRETTY_NAME et le reste dans
  # un script qui n'en veut pas.
  UBUNTU_VERSION=$(. /etc/os-release && echo "${VERSION_ID}")
  OS=$(. /etc/os-release && echo "${ID}")
  # lsb_release rend « Ubuntu » et « Debian » ; os-release rend « ubuntu » et
  # « debian ». Les comparaisons plus bas attendent la première forme.
  OS="${OS^}"
else
  UBUNTU_VERSION=$(lsb_release -rs)
  OS=$(lsb_release -si)
fi

# Ubuntu 18.04, 20.04 et 22.04 ne sont plus supportées, sur AUCUNE
# architecture. Le mur le plus net est pikepdf, qui réclame qpdf >= 12.2,
# lui-même en C++20 : focal livre GCC 9 et ne publie même pas de g++-10 pour
# s390x. S'y ajoutaient Python 3.8 à l'amorçage, node 10, cargo 0.67 et
# OpenSSL 1.1.1 — chacun avait son contournement, l'accumulation non.
#
# Le refus est ICI, avant tout le reste : ce script tourne aussi sur une
# machine existante, pas seulement sur une VM fraîchement déployée.
if [[ "${OS}" == "Ubuntu" ]]; then
  case "${UBUNTU_VERSION}" in
    18.04 | 20.04 | 22.04)
      echo "Ubuntu ${UBUNTU_VERSION} n'est plus supporte par ERPLibre :"
      echo "  sa chaine d'outils est trop ancienne (pikepdf exige qpdf 12.2,"
      echo "  compile en C++20, quand cette version livre GCC 9)."
      echo "  Utilisez Ubuntu 24.04, 25.10 ou 26.04."
      exit 1
      ;;
  esac
fi

if [[ "${OS}" == "Ubuntu" ]]; then
  # wkhtmltopdf ne publie pas de build par version d'Ubuntu ; le .deb
  # « jammy » est le plus récent et fonctionne de 24.04 à 26.04 et au-delà.
  WKHTMLTOX_X64=https://github.com/wkhtmltopdf/packaging/releases/download/0.12.6.1-3/wkhtmltox_0.12.6.1-3.jammy_amd64.deb
elif [[ "${OS}" == "Linuxmint" ]]; then
  # Toute Mint 22.x repose sur noble : même .deb. Sans cette branche,
  # WKHTMLTOX_X64 resterait vide et wkhtmltopdf serait sauté.
  WKHTMLTOX_X64=https://github.com/wkhtmltopdf/packaging/releases/download/0.12.6.1-3/wkhtmltox_0.12.6.1-3.jammy_amd64.deb
elif [[ "${OS}" == "Debian" ]]; then
  # bookworm (12), trixie (13) et au-delà : wkhtmltopdf ne publie pas de build
  # au-delà de « bookworm » -> on prend bookworm, le plus récent.
  WKHTMLTOX_X64=https://github.com/wkhtmltopdf/packaging/releases/download/0.12.6.1-3/wkhtmltox_0.12.6.1-3.bookworm_amd64.deb
elif [[ "${OS}" == *"Ubuntu"* ]]; then
  echo "Your version of Ubuntu is not supported, only support 24.04, 25.10 and 26.04"
  WKHTMLTOX_X64=https://github.com/wkhtmltopdf/packaging/releases/download/0.12.6.1-3/wkhtmltox_0.12.6.1-3.jammy_amd64.deb
else
  echo "Your version of Ubuntu is not supported, only support 24.04, 25.10 and 26.04"
  exit 1
fi

#--------------------------------------------------
# Mainframe 390x
#--------------------------------------------------
if [ "$(uname -m)" = "s390x" ]; then
  . ./script/install/S390x/debian.sh
fi

#--------------------------------------------------
# Update Server
#--------------------------------------------------
echo -e "\n---- Update Server ----"


#--------------------------------------------------
# Install PostgreSQL Server
#--------------------------------------------------
echo -e "\n---- Install PostgreSQL Server ----"
# Au moins la 16 : c'est le MIN_PG_VERSION d'Odoo 20, et une base y échoue
# sur « any_value() n'existe pas » en dessous. Le paquet de la distribution
# sert quand il suffit ; sinon — Debian 12 livre la 15 — la version vient du
# dépôt officiel PostgreSQL (PGDG).
#
# PG_VERSION impose une version, par exemple « make install_os PG_VERSION=15 »
# pour une machine qui n'accueillera qu'Odoo 10 ou 11.
PG_MIN=16
DISTRO_PG=$(LC_ALL=C apt-cache depends postgresql 2>/dev/null \
  | sed -n 's/.*Depends: postgresql-\([0-9][0-9]*\)$/\1/p' | head -1)
PG_WANT="${PG_VERSION:-}"
if [[ -z "${PG_WANT}" && -n "${DISTRO_PG}" && "${DISTRO_PG}" -ge "${PG_MIN}" ]]; then
  echo "PostgreSQL ${DISTRO_PG} de la distribution."
  ${APT_GET} install postgresql postgresql-contrib libpq-dev -y
else
  PG_WANT="${PG_WANT:-${PG_MIN}}"
  if [[ "${PG_WANT}" != "${DISTRO_PG}" ]]; then
    echo "PostgreSQL ${PG_WANT} du dépôt PGDG (la distribution fournit ${DISTRO_PG:-aucune version})."
    ${APT_GET} install postgresql-common -y \
      && sudo /usr/share/postgresql-common/pgdg/apt.postgresql.org.sh -y \
      || { echo "Ajout du dépôt PGDG en erreur."; exit 1; }
  fi
  # PGDG ne publie que pour certaines architectures (amd64, arm64, ppc64el) :
  # ailleurs, s390x en tête, aucune version n'y existe et l'installation
  # s'arrêtait sur « Unable to locate package ». Sans version imposée, la
  # version de la distribution est retenue et l'écart est dit ; une version
  # imposée par PG_VERSION reste exigée telle quelle.
  if [[ -z "${PG_VERSION:-}" && -n "${DISTRO_PG}" ]] \
    && ! LC_ALL=C apt-cache policy "postgresql-${PG_WANT}" 2>/dev/null \
      | grep -q 'Candidate: [0-9]'; then
    echo "AVERTISSEMENT : postgresql-${PG_WANT} introuvable pour $(dpkg --print-architecture),"
    echo "  ni dans la distribution ni dans PGDG. PostgreSQL ${DISTRO_PG} de la"
    echo "  distribution est installé : il sert Odoo 18 et les versions antérieures,"
    echo "  pas Odoo 20, qui exige ${PG_MIN}."
    PG_WANT="${DISTRO_PG}"
  fi
  ${APT_GET} install "postgresql-${PG_WANT}" libpq-dev -y
fi
retVal=$?
if [[ $retVal -ne 0 ]]; then
  echo "apt-get install postgresql installation error."
  exit 1
fi
# PostGIS : optionnel (géospatial). Le nom du paquet « postgis » n'existe pas
# sur toutes les versions (Ubuntu 24.04) -> best-effort, ne bloque pas.
${APT_GET} install postgis -y \
  || ${APT_GET} install postgresql-postgis -y \
  || echo "PostGIS non installé (optionnel)."

echo -e "\n---- Creating the ERPLibre PostgreSQL User  ----"
. ./script/install/lib_postgres_role.sh
el_postgres_role "${EL_USER}" || exit 1

#--------------------------------------------------
# Install Dependencies
#--------------------------------------------------
echo -e "\n--- Installing debian dependency --"
${APT_GET} install git build-essential wget libxslt-dev libzip-dev libldap2-dev libsasl2-dev libffi-dev libbz2-dev parallel pysassc swig cmake portaudio19-dev libcups2-dev xmlsec1 -y
retVal=$?
if [[ $retVal -ne 0 ]]; then
  echo "apt-get debian tool installation error."
  exit 1
fi
# shfmt : ABSENT des dépôts Ubuntu < 22.04. Il était dans le lot critique
# ci-dessus -> un seul paquet introuvable faisait échouer TOUT l'apt-get
# (donc pas de build-essential/gcc -> pyenv ne pouvait plus compiler Python).
# C'est un simple formateur shell (dev), non requis pour exécuter ERPLibre :
# on l'installe SÉPARÉMENT et en best-effort (jamais fatal).
${APT_GET} install shfmt -y \
  || echo "shfmt indisponible dans les dépôts (Ubuntu < 22.04 ?) — ignoré."
# gettext : outil de DÉVELOPPEMENT des catalogues de traduction, comme
# shfmt plus haut, et posé de même sans jamais bloquer. Odoo lit ses « .po »
# avec son propre analyseur : aucun binaire gettext n'est nécessaire pour
# FAIRE TOURNER ERPLibre. « msgfmt --check » refuse un catalogue dont une
# traduction a perdu un « %s » de sa source — une faute qui ne se voit
# autrement qu'à l'exécution, sur la page traduite ; « msgmerge » reporte
# les traductions existantes sur un « .pot » régénéré, au lieu de les
# réécrire à la main.
${APT_GET} install gettext -y \
  || echo "gettext indisponible — ignoré (outils de traduction, optionnel)."
${APT_GET} install libmariadbd-dev freetds-dev -y
retVal=$?
if [[ $retVal -ne 0 ]]; then
  echo "apt-get libmariadb installation error."
  exit 1
fi
# Dependencies for pyenv
${APT_GET} install make libssl-dev zlib1g-dev libreadline-dev libsqlite3-dev curl llvm libncurses5-dev libncursesw5-dev xz-utils tk-dev liblzma-dev -y
retVal=$?
if [[ $retVal -ne 0 ]]; then
  echo "apt-get pyenv dependencies installation error."
  exit 1
fi
# python3-venv : le venv d'OUTILS (.venv.erplibre) est bâti avec le python du
# SYSTÈME, et sur Debian et Ubuntu « python3 -m venv » n'embarque pas ensurepip
# sans ce paquet. Sans lui le venv naît infirme — bin/python existe, ni pip ni
# activate — et tout ce qui en dépend tombe : « repo », la fusion du manifeste
# (ModuleNotFoundError: No module named 'git'), la configuration PyCharm, la
# compilation mobile.
${APT_GET} install python3-venv -y
retVal=$?
if [[ $retVal -ne 0 ]]; then
  echo "apt-get python3-venv installation error."
  exit 1
fi
# Dépendances de selenium. libgirepository1.0-dev sert le PyGObject 3.44
# que verrouille Odoo 14.
${APT_GET} install libcairo2-dev python3-dev pkg-config libxt-dev libgirepository1.0-dev -y
retVal=$?
if [[ $retVal -ne 0 ]]; then
  echo "apt-get selenium dependencies installation error."
  exit 1
fi
# PyGObject 3.50 et plus, dont le 3.58.1 de script/selenium/requirements.txt,
# se compile contre girepository-2.0 et exige GLib 2.80. Ce paquet vient avec
# GLib 2.80 : Debian 13 et Ubuntu 24.04 l'ont, Debian 12 (GLib 2.74) ne l'a
# ni dans ses dépôts ni dans ses backports. Seul l'enregistrement vidéo de
# selenium en dépend : son absence est signalée, jamais fatale.
${APT_GET} install libgirepository-2.0-dev -y \
  || echo "libgirepository-2.0-dev indisponible (GLib < 2.80, ex. Debian 12) :" \
    "PyGObject 3.58.1 ne s'y compile pas, la vidéo selenium est indisponible."

echo -e "\n---- Installing nodeJS NPM and rtlcss for LTR support ----"
${APT_GET} update
${APT_GET} install -y ca-certificates curl gnupg
sudo mkdir -p /etc/apt/keyrings
# Une clé déjà posée par une installation précédente fait demander à gpg
# « Overwrite? » : en mode non interactif, --batch --yes la remplace.
GPG_OPTS=""
el_non_interactive && GPG_OPTS="--batch --yes"
# shellcheck disable=SC2086
curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key | sudo gpg ${GPG_OPTS} --dearmor -o /etc/apt/keyrings/nodesource.gpg

# Node 22+ required by @capacitor/cli v8.x (mobile app dependency)
NODE_MAJOR=22

# NodeSource ne publie que amd64, arm64 et armhf : vérifié, binary-s390x
# répond 404. Ajouter le dépôt sur une autre architecture n'apporte rien et
# fait échouer « apt update » sur un index introuvable. La distribution
# fournit alors nodejs elle-même — Ubuntu 26.04 s390x livre la 22.22.1, ce qui
# convient.
NODE_ARCH="$(dpkg --print-architecture)"
case "${NODE_ARCH}" in
  amd64 | arm64 | armhf)
    echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_$NODE_MAJOR.x nodistro main" | sudo tee /etc/apt/sources.list.d/nodesource.list
    ${APT_GET} update
    ;;
  *)
    echo "NodeSource ne publie pas pour ${NODE_ARCH} : nodejs vient de la distribution."
    sudo rm -f /etc/apt/sources.list.d/nodesource.list
    ${APT_GET} update
    # Le paquet « nodejs » de NodeSource embarque npm ; celui d'Ubuntu NON —
    # vérifié : /usr/bin/npm est absent du paquet sur jammy, noble et questing.
    # Sans cette ligne, tout ce qui suit tombe sur « npm: command not found ».
    NODE_PKG="nodejs npm"
    ;;
esac
${APT_GET} install ${NODE_PKG:-nodejs} -y

node_major() {
  node --version 2>/dev/null | sed -n 's/^v\([0-9]*\).*/\1/p'
}

# Le node de la distribution suffit sur les versions récentes, pas sur les
# anciennes : focal livre la 10, jammy la 12, alors que « less » exige node 18
# et « rtlcss » node 12. Là où NodeSource n'a rien à offrir, l'archive
# officielle de nodejs.org prend le relais — elle publie bien linux-s390x,
# vérifié dans son index. Rien n'est téléchargé si la distribution suffit.
NODE_MIN=18
node_have="$(node_major)"
if [[ -n "${NODE_PKG}" && ! (${node_have:-0} -ge ${NODE_MIN}) ]]; then
  echo "node $(node --version 2>/dev/null || echo absent) trop ancien (< ${NODE_MIN}) : archive officielle Node ${NODE_MAJOR}."
  case "${NODE_ARCH}" in
    # Node 22 publie linux-{x64,arm64,armv7l,ppc64le,s390x} — vérifié dans son
    # index. Pas de riscv64 : cette architecture garde le node de sa
    # distribution, et le message plus bas le dit.
    s390x) NODE_DIST_ARCH=s390x ;;
    ppc64el) NODE_DIST_ARCH=ppc64le ;;
    *) NODE_DIST_ARCH="" ;;
  esac
  NODE_VER="$(curl -fsSL --max-time 60 https://nodejs.org/dist/index.json |
    grep -o "\"version\":\"v${NODE_MAJOR}\.[0-9.]*\"" | head -1 | cut -d'"' -f4)"
  if [[ -z "${NODE_DIST_ARCH}" || -z "${NODE_VER}" ]]; then
    echo "Pas d'archive Node officielle pour ${NODE_ARCH} : on garde celle de la distribution."
  else
    NODE_TGZ="node-${NODE_VER}-linux-${NODE_DIST_ARCH}.tar.xz"
    NODE_TMP="$(mktemp -d)"
    if curl -fsSL --max-time 600 -o "${NODE_TMP}/${NODE_TGZ}" \
      "https://nodejs.org/dist/${NODE_VER}/${NODE_TGZ}" &&
      curl -fsSL --max-time 120 -o "${NODE_TMP}/SHASUMS256.txt" \
        "https://nodejs.org/dist/${NODE_VER}/SHASUMS256.txt" &&
      (cd "${NODE_TMP}" && grep " ${NODE_TGZ}\$" SHASUMS256.txt | sha256sum -c -); then
      # Un « npm install npm@latest -g » antérieur a pu déposer un npm
      # incompatible ici : l'archive écrase les fichiers mais ne supprime pas
      # ceux qu'elle n'a pas, ce qui laisserait un mélange des deux versions.
      sudo rm -rf /usr/local/lib/node_modules/npm
      sudo tar -xJf "${NODE_TMP}/${NODE_TGZ}" -C /usr/local --strip-components=1
      hash -r
      echo "node $(node --version) / npm $(npm --version) installés dans /usr/local."
    else
      echo "Telechargement de Node ${NODE_VER} impossible : on garde celle de la distribution."
    fi
    rm -rf "${NODE_TMP}"
  fi
fi

if ! command -v npm >/dev/null 2>&1; then
  echo "npm est introuvable apres l'installation de nodejs (${NODE_ARCH})."
  exit 1
fi

# « npm@latest » dépasse régulièrement le node en place : sur Ubuntu 26.04
# s390x, npm 12 exige node ^22.22.2 alors que l'archive livre la 22.22.1 — un
# correctif d'écart, et EBADENGINE. Pire sur un node ancien : npm 6 n'applique
# PAS « engines », il se contente d'avertir, installe npm 12 par-dessus et le
# rend inutilisable (« Cannot find module 'node:path' », absent avant node
# 14.18). Le npm livré AVEC node est compatible par construction ; cette mise à
# niveau n'est qu'un confort, on ne la tente que si node est assez récent.
if [[ "$(node_major)" =~ ^[0-9]+$ && $(node_major) -ge ${NODE_MAJOR} ]]; then
  sudo npm install npm@latest -g
  retVal=$?
  if [[ $retVal -ne 0 ]]; then
    echo "Avertissement : npm n'a pas pu être mis à niveau, on garde $(npm --version)."
  fi
else
  echo "npm $(npm --version) conservé : node $(node --version) est en deçà de ${NODE_MAJOR}."
fi
sudo npm install -g rtlcss
retVal=$?
if [[ $retVal -ne 0 ]]; then
  echo "npm install rtlcss installation error."
  exit 1
fi
sudo npm install -g less
retVal=$?
if [[ $retVal -ne 0 ]]; then
  echo "npm install less installation error."
  exit 1
fi

echo -e "\n---- Test tool ----"
npm install
retVal=$?
if [[ $retVal -ne 0 ]]; then
  echo "npm install prettier + plugin-xml installation error."
  exit 1
fi

sudo ln -fs /usr/local/bin/lessc /usr/bin/lessc

if [ ${EL_INSTALL_NGINX} = "True" ]; then
  echo -e "\n---- Installing nginx ----"
  ${APT_GET} install -y nginx
  retVal=$?
  if [[ $retVal -ne 0 ]]; then
    echo "apt install nginx installation error."
    exit 1
  fi
fi

#--------------------------------------------------
# Install Wkhtmltopdf if needed
#--------------------------------------------------
if [ "$(uname -m)" != "x86_64" ]; then
  # WKHTMLTOX_X64 pointe vers un .deb amd64 : sur toute autre architecture
  # (s390x, arm64/aarch64…) apt-get le refuserait. On saute proprement
  # plutôt que d'avorter tout l'install (wkhtmltopdf est optionnel).
  echo "wkhtmltopdf : pas de build pour $(uname -m), ignoré (optionnel)."
elif [ ${EL_INSTALL_WKHTMLTOPDF} = "True" ]; then
  echo -e "\n---- Installing wkhtml ----"
  INSTALLED=$(dpkg -s wkhtmltox | grep installed)
  if [ "" == "${INSTALLED}" ]; then
    echo -e "\n---- Install wkhtml and place shortcuts on correct place ----"
    _url=${WKHTMLTOX_X64}
    if [ -z "${_url}" ]; then
      # Aucune URL (version non mappée) : wkhtmltopdf est OPTIONNEL, on saute
      # proprement plutôt que de lancer apt-get sans fichier à installer.
      echo "wkhtmltopdf : aucune URL pour cette version, ignoré (optionnel)."
    else
      sudo wget ${_url}
      # apt-get installe le .deb local et ses dépendances, avec le verrou
      # attendu et, en mode non interactif, sans question (el_apt_get).
      # Pas gdebi : sous sudo-rs (Ubuntu 25.10 et suivantes, use_pty),
      # gdebi lancé avec l'entrée sur un terminal et la sortie dans un tube
      # — l'étape système lancée par TODO — se suspend sur un signal de
      # contrôle du terminal et n'en sort plus.
      ${APT_GET} install -y "./$(basename "${_url}")"
      retVal=$?
      if [[ $retVal -ne 0 ]]; then
        # wkhtmltopdf est OPTIONNEL (rapports PDF). NON bloquant : sur Debian
        # 13 (trixie) le .deb dépendait de libssl1.1 (absent) et « exit 1 »
        # faisait échouer TOUT install_os -> Odoo jamais installé. On avertit
        # et on continue (comme Arch qui poursuit sans wkhtmltopdf).
        echo "wkhtmltopdf : installation échouée, ignoré (optionnel — pas de PDF)."
      else
        sudo ln -fs /usr/local/bin/wkhtmltopdf /usr/bin
        sudo ln -fs /usr/local/bin/wkhtmltoimage /usr/bin
      fi
    fi
  else
    echo -e "\n---- Already installed wkhtml ----"
  fi
else
  echo "Wkhtmltopdf isn't installed due to the choice of the user!"
fi
