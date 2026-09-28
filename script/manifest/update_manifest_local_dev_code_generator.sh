#!/usr/bin/env bash

. ./env_var.sh

# Verbosité de git-repo. Par défaut, repo sync affiche sa barre de
# progression : dépôts terminés, dépôts en cours, temps écoulé. « -q » la
# coupe, et un gros dépôt qui se télécharge en silence passe pour un blocage.
# EL_VERBOSE=1 ajoute les logs détaillés (repo sync -v, git daemon --verbose).
if [ "${EL_VERBOSE:-0}" = "1" ]; then
  REPO_VERBOSE="-v"; DAEMON_VERBOSE="--verbose"
else
  REPO_VERBOSE=""; DAEMON_VERBOSE=""
fi

# --freeze : chaque dépôt est installé sur le SHA de son freeze-revision
# plutôt que sur la tête de sa branche ; un projet sans freeze-revision suit
# sa branche. Le choix vaut pour cet appel et n'est conservé nulle part.
# EL_FREEZE=1 fait le même choix pour un appelant qui ne transmet pas
# d'argument : le Makefile l'exporte quand une cible reçoit FREEZE=1.
# L'argument est retiré de "$@" ; les autres sont gardés dans leur ordre.
MERGE_FREEZE=()
if [ "${EL_FREEZE:-0}" = "1" ]; then
  MERGE_FREEZE=(--freeze)
fi
FORWARD_ARGS=()
for arg in "$@"; do
  if [ "${arg}" = "--freeze" ]; then
    MERGE_FREEZE=(--freeze)
  else
    FORWARD_ARGS+=("${arg}")
  fi
done
set -- "${FORWARD_ARGS[@]}"


# Avant le démon : une sortie ici ne le laisse pas tourner.
. ./script/manifest/manifest_revision.sh
MANIFEST_REV=$(manifest_revision) || exit 1

# Update git-repo
git daemon --base-path=. --export-all --listen=127.0.0.1 --reuseaddr --informative-errors ${DAEMON_VERBOSE} &
DAEMON_PID=$!

if [ -L "$EL_MANIFEST_DEV" ]; then
  MANIFEST_TARGET=$(readlink -f "$EL_MANIFEST_DEV")
else
  MANIFEST_TARGET="$EL_MANIFEST_DEV"
fi

if command -v nproc >/dev/null 2>&1; then
  JOBS="$(nproc --all)"
else
  JOBS="$(sysctl -n hw.ncpu)"
fi

# Generate local manifest
.venv.erplibre/bin/python ./script/git/git_merge_repo_manifest.py --output .repo/local_manifests/erplibre_manifest.xml --with_OCA "${MERGE_FREEZE[@]}"

# streamdeck, erplibre_home : un groupe absent de l'init fait supprimer par
# repo le répertoire du projet, programme du deck et extension GNOME de
# la session comprises.
# « setops » garde le moteur Set-OPS d'un poste qui l'a rapatrié : un sync
# qui l'écarte supprime son arbre. Sur un autre poste, la fusion ne le
# déclare pas, et le groupe ne sélectionne rien.
. ./script/manifest/repo_init.sh
repo_init -u git://127.0.0.1:9418/ -b "${MANIFEST_REV}" -m ${MANIFEST_TARGET} -g base,code_generator,streamdeck,erplibre_home,setops
# Un sync supprimerait, avec leurs branches locales, les projets encore
# sur le disque que le manifeste ne nomme plus : la garde les nomme et
# arrête avant lui.
. ./script/manifest/repo_shrink_guard.sh
manifest_shrink_guard .venv.erplibre/bin/repo || exit 1
# Nomme les dépôts posés sur une branche datée de mise à niveau, que le
# sync va détacher. N'arrête jamais le script.
.venv.erplibre/bin/python ./script/git/repo_sync_guard.py
.venv.erplibre/bin/repo sync -c -j "$JOBS" ${REPO_VERBOSE} -m ${MANIFEST_TARGET}
# image_db/ est le clone d'un dépôt public : ce qu'on y dépose n'est jamais
# committable (image_db_guard.py).
.venv.erplibre/bin/python ./script/database/image_db_guard.py

kill ${DAEMON_PID}
