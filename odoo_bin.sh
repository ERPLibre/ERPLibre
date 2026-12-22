#!/usr/bin/env bash
# Pendant une migration, Odoo tourne sans réseau sortant : le pilote pose
# ERPLIBRE_NETNS, et ce script se relance dans un espace de noms réseau à
# lui, boucle locale montée — PostgreSQL reste joint par son socket. Déjà
# dedans (ERPLIBRE_IN_NETNS), rien n'est relancé. La commande vient de
# script/odoo/outbound_guard/netns.py (--enter), la même que pour les
# lancements directs : Odoo y tourne sous le vrai utilisateur.
if [ "${ERPLIBRE_NETNS:-}" = "1" ] && [ -z "${ERPLIBRE_IN_NETNS:-}" ]; then
  netns_python=./.venv.erplibre/bin/python
  [ -x "${netns_python}" ] || netns_python=python3
  exec "${netns_python}" -I ./script/odoo/outbound_guard/netns.py \
    --enter -- "$0" "$@"
fi

# This is required to change environment for the running Odoo
source ./.venv.$(< .erplibre-version)/bin/activate

# Le config.conf du DÉPÔT, pas le ~/.odoorc de qui lance. Un « -c »
# explicite l'emporte toujours : Odoo lit opt.config avant ODOO_RC.
source ./script/lib_odoo_rc.sh
odoo_rc_resolve "$(pwd)"

# Vrai quand le cœur odoo${VERSION}/odoo porte encore l'ancienne commande
# « db » à drapeaux, et avec elle les options serveur --uninstall et
# --install-theme : son odoo/cli/db.py n'a pas le _check_target du « db »
# d'OCB. C'est le cas de 12 à 15, et d'un fork 16 ou 17 resté sur ses
# anciens commits (doc/improve_odoo.md). La décision suit le cœur et non le
# module : un module présent à côté d'un ancien cœur ne remplace rien
# (son cli/__init__.py fait le même test), et la traduction reste juste.
odoo_cli_is_legacy() {
  ! grep -qs "def _check_target" "odoo${1}/odoo/odoo/cli/db.py"
}

# Vrai quand le dépôt ERPLibre_erplibre_addons de VERSION porte le module.
odoo_cli_has_module() {
  [ -f "odoo${1}/addons/ERPLibre_erplibre_addons/erplibre_odoo_cli_base/__manifest__.py" ]
}

# Vrai quand le checkout porte l'addon erplibre_db, qui donne les anciens
# drapeaux de « db » à un Odoo amont : 8 à 11 n'ont pas de commande « db »,
# 19 et 20 ont celle d'OCB, sans le module, qu'aucun dépôt ne publie pour eux.
odoo_cli_has_erplibre_db() {
  [ -d "script/odoo/cli_addons/erplibre_db" ]
}

# Les appelants écrivent la syntaxe d'Odoo 18 (« db list », « module
# uninstall », « theme apply »). Sur un ancien cœur, le traducteur la
# convertit ; sur un cœur d'OCB, le module la porte. Sans lui, erplibre_db
# prend le relais par le traducteur ; sans l'un ni l'autre, ces commandes
# n'existent pas : sortie 2, avant qu'Odoo ne refuse la syntaxe moins
# clairement. ERPLIBRE_ODOO_CLI_LEGACY marque les appels du traducteur, qui
# vont tout droit à l'ancienne commande.
# Un zip final de migration de production, chargé sans --move, perd son
# database.uuid et son database.secret : le dire avant, sans rien changer à
# la commande (script/database/backup_marker.py). Une seule fois : le
# traducteur rappelle ce script avec ERPLIBRE_ODOO_CLI_LEGACY.
if [ "${1:-}" = "db" ] && [ "${2:-}" = "load" ] && [ -z "${ERPLIBRE_ODOO_CLI_LEGACY:-}" ]; then
  python3 ./script/database/backup_marker.py --warn-load "$@" || true
fi

case "${1:-}" in
  db | module | theme)
    if [ -z "${ERPLIBRE_ODOO_CLI_LEGACY:-}" ]; then
      ODOO_CLI_VERSION="$(< .odoo-version)"
      if odoo_cli_is_legacy "${ODOO_CLI_VERSION}" \
        || { ! odoo_cli_has_module "${ODOO_CLI_VERSION}" \
          && odoo_cli_has_erplibre_db; }; then
        exec python3 ./script/database/odoo_db_legacy.py "$@"
      elif ! odoo_cli_has_module "${ODOO_CLI_VERSION}"; then
        echo "odoo_bin.sh ${1}: erplibre_odoo_cli_base missing for" \
          "odoo${ODOO_CLI_VERSION}: the Odoo core has OCB's db command," \
          "and the module odoo${ODOO_CLI_VERSION}/addons/ERPLibre_erplibre_addons/erplibre_odoo_cli_base" \
          "brings db, module and theme (doc/improve_odoo.md)." >&2
        exit 2
      fi
    fi
    ;;
esac

ODOO_PATH="$(pwd)/odoo$(< .odoo-version)"
#export PATH=$ODOO_PATH:$PATH
#echo $PATH
#echo $PYTHONPATH
#export PYTHONPATH="${ODOO_PATH}:${ODOO_PATH}/addons:$PYTHONPATH"
export PYTHONPATH="${ODOO_PATH}:$PYTHONPATH"
#echo $PYTHONPATH

# Odoo 8 et 9 s'appellent encore « openerp » : paquet openerp/, lanceur
# openerp-server. Depuis 10, paquet odoo/ et lanceur odoo-bin. Chaque
# détection ci-dessous lit les sources du paquet de CETTE version.
if [[ -d "${ODOO_PATH}/odoo/openerp" ]]; then
  EL_PKG="${ODOO_PATH}/odoo/openerp"
  EL_LAUNCHER="${ODOO_PATH}/odoo/openerp-server"
else
  EL_PKG="${ODOO_PATH}/odoo/odoo"
  EL_LAUNCHER="${ODOO_PATH}/odoo/odoo-bin"
fi
EL_CONFIG_PY="${EL_PKG}/tools/config.py"
EL_CLI_ADDONS="--addons-path=$(pwd)/script/odoo/cli_addons"

# el_option_connue <option> : la configuration de cette version déclare-t-elle
# l'option ? Odoo l'écrit entre guillemets doubles ou simples selon la version.
el_option_connue() {
  grep -qE "[\"']${1}[\"']" "${EL_CONFIG_PY}" 2> /dev/null
}

# Les anciens drapeaux de « db », qu'écrit le traducteur, sont ceux du fork
# ERPLibre d'Odoo, que reconnaît son option --restore_image. Un Odoo amont
# n'en a pas (8 à 11) ou a celle d'OCB (19, 20) : l'appel va alors à
# erplibre_db, qui prend les mêmes options, dans script/odoo/cli_addons. Le
# lanceur ne découvre la commande d'un addon que si --addons-path la précède.
if [[ "${1:-}" == "db" && -n "${ERPLIBRE_ODOO_CLI_LEGACY:-}" ]] \
  && odoo_cli_has_erplibre_db \
  && ! grep -q "restore_image" "${EL_PKG}/cli/db.py" 2> /dev/null; then
  shift
  set -- "${EL_CLI_ADDONS}" erplibre_db "$@"
fi

# « shell » n'existe que depuis Odoo 9 : en 8, erplibre_shell exécute l'entrée
# standard avec « env », comme le shell d'Odoo quand elle n'est pas un terminal.
if [[ "${1:-}" == "shell" && "${EL_PKG}" == */openerp ]] \
  && [ ! -f "${EL_PKG}/cli/shell.py" ]; then
  shift
  set -- "${EL_CLI_ADDONS}" erplibre_shell "$@"
fi

# Les options « --http-* », « -p » et « --no-http » n'existent que depuis
# Odoo 11 ; Odoo 8 à 10 les nomment « --xmlrpc-* » et « --no-xmlrpc », que 11
# garde en alias cachés. Les scripts écrivent la forme récente, traduite ici
# pour l'Odoo qui ne la connaît pas. Sans config.py lisible, rien n'est
# traduit : l'absence d'une option ne se déduit pas d'un fichier absent.
if [ -f "${EL_CONFIG_PY}" ] && ! el_option_connue "--no-http"; then
  EL_ARGS=()
  for arg in "$@"; do
    case "${arg}" in
      --no-http) arg="--no-xmlrpc" ;;
      -p) arg="--xmlrpc-port" ;;
      --http-port | --http-port=* | --http-interface | --http-interface=*)
        arg="--xmlrpc-${arg#--http-}"
        ;;
    esac
    EL_ARGS+=("${arg}")
  done
  set -- "${EL_ARGS[@]}"
fi

# « 0 » vaut « sans limite » pour --limit-memory-hard et --limit-memory-soft
# depuis Odoo 12, qui teste la valeur avant de l'appliquer. Odoo 8 à 11
# l'appliquent telle quelle : RLIMIT_AS à 0 fait échouer toute allocation
# d'un processus du serveur, et une limite douce à 0 recycle chaque worker
# après chaque tour. Ils reçoivent à la place une limite finie qu'aucun
# processus n'atteint, 1 Tio. Sans server.py lisible, rien n'est réécrit.
EL_SERVER_PY="${EL_PKG}/service/server.py"
if [ -f "${EL_SERVER_PY}" ] \
  && ! grep -q "config\['limit_memory_soft'\] and" "${EL_SERVER_PY}"; then
  EL_SANS_LIMITE=1099511627776
  EL_ARGS=()
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --limit-memory-hard=0 | --limit-memory-soft=0)
        EL_ARGS+=("${1%=0}=${EL_SANS_LIMITE}")
        ;;
      --limit-memory-hard | --limit-memory-soft)
        EL_ARGS+=("$1")
        if [[ $# -gt 1 && "$2" == "0" ]]; then
          EL_ARGS+=("${EL_SANS_LIMITE}")
          shift
        fi
        ;;
      *) EL_ARGS+=("$1") ;;
    esac
    shift
  done
  set -- "${EL_ARGS[@]}"
fi

# « --dev <mode> » prend une valeur depuis Odoo 10. Odoo 9 n'a qu'un drapeau
# « --dev », sans valeur ; Odoo 8 n'a pas l'option du tout. Le mode y passe
# alors par ERPLIBRE_DEV_MODE, que lisent les modules de neutralisation du
# dépôt development pour refuser une installation hors développement.
if [ -f "${EL_CONFIG_PY}" ] && { ! el_option_connue "--dev" \
  || grep -qE "[\"']--dev[\"'].*store_true" "${EL_CONFIG_PY}"; }; then
  EL_ARGS=()
  while [[ $# -gt 0 ]]; do
    case "$1" in
      --dev | --dev=*)
        if [[ "$1" == --dev=* ]]; then
          EL_DEV="${1#--dev=}"
        elif [[ $# -gt 1 && "$2" != -* ]]; then
          EL_DEV="$2"
          shift
        else
          EL_DEV="all"
        fi
        export ERPLIBRE_DEV_MODE="${EL_DEV}"
        el_option_connue "--dev" && EL_ARGS+=("--dev")
        ;;
      *) EL_ARGS+=("$1") ;;
    esac
    shift
  done
  set -- "${EL_ARGS[@]}"
fi

# « --uninstall » est une option du fork ERPLibre d'Odoo. Pour un Odoo amont,
# l'appel va à erplibre_uninstall, qui prend les mêmes arguments.
if [[ " $* " == *" --uninstall "* || " $* " == *" --uninstall="* ]] \
  && [ -f "${EL_CONFIG_PY}" ] && ! el_option_connue "--uninstall"; then
  set -- "${EL_CLI_ADDONS}" erplibre_uninstall "$@"
fi

if [ "$ODOO_MODE_COVERAGE" = "true" ]; then
  coverage run -p "${EL_LAUNCHER}" "$@"
else
  # « python » : celui du venv activé, Python 2 compris, qui n'a pas de python3.
  python "${EL_LAUNCHER}" "$@"
fi
