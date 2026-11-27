#!/usr/bin/env bash
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Bibliothèque SOURÇABLE : compiler sans se faire tuer par manque de mémoire.
#
# Le symptôme est toujours le même, et il ne nomme jamais la mémoire :
#   c++: fatal error: Killed signal terminated program cc1plus
# « Killed » est un SIGKILL, donc le tueur de mémoire du noyau. Il est arrivé
# sur matplotlib, dont _backend_agg_wrapper.cpp instancie assez de gabarits
# C++ pour demander 1,5 à 2,5 Gio à cc1plus — À LUI SEUL.
#
# Deux causes se cumulent, et il faut les traiter toutes les deux :
#   1. la VM est petite (le catalogue démarre à 1 ou 2 Gio) ;
#   2. le moteur de build lance nproc compilations EN PARALLÈLE, chacune avec
#      son propre cc1plus. Six cœurs suffisent à épuiser 8 Gio.
#
# Réservé aux architectures sans roue PyPI par l'appelant : ailleurs pip pose
# des binaires et rien de tout cela ne s'exécute.

# RAM + swap visés, en Gio. « 0 » désactive entièrement la création de swap,
# pour qui préfère dimensionner sa machine lui-même.
EL_SWAP_TARGET_GIB="${EL_SWAP_TARGET_GIB:-8}"
EL_SWAP_FILE="${EL_SWAP_FILE:-/swapfile.erplibre}"
# Mio de mémoire à réserver par compilation simultanée. 2048 vient du pic
# mesuré de cc1plus sur matplotlib ; en dessous, le tueur revient.
EL_MEM_PER_JOB_MB="${EL_MEM_PER_JOB_MB:-2048}"

el_mem_mb() {
  awk '/^MemTotal:/ {print int($2 / 1024)}' /proc/meminfo 2> /dev/null || echo 0
}

el_swap_mb() {
  awk '/^SwapTotal:/ {print int($2 / 1024)}' /proc/meminfo 2> /dev/null || echo 0
}

# Complète la mémoire par un fichier d'échange, si elle manque.
#
# Volontairement NON persisté dans /etc/fstab : un swap déclaré et disparu
# dégrade le démarrage, et cette machine n'en a besoin que le temps de
# l'installation. La fonction est idempotente, elle repassera au besoin.
#
# Sur btrfs, un fichier d'échange doit être sans copie sur écriture et sans
# compression : celui de fallocate est refusé par swapon (« Invalid
# argument »), et Fedora comme openSUSE montent leur racine en btrfs
# compressé. Il doit aussi vivre hors de tout sous-volume photographié — la
# racine d'openSUSE l'est par snapper. D'où un sous-volume dédié, qu'aucun
# instantané de son parent n'inclut, et un fichier marqué « +C » (sans copie
# sur écriture, donc sans compression) avant d'être rempli.
el_swap_ensure() {
  local ram swap missing free_mb size file btrfs=0
  [ "${EL_SWAP_TARGET_GIB}" -gt 0 ] 2> /dev/null || return 0
  ram="$(el_mem_mb)"
  swap="$(el_swap_mb)"
  missing=$((EL_SWAP_TARGET_GIB * 1024 - ram - swap))
  if [ "${missing}" -le 0 ]; then
    echo "  memoire : ${ram} Mio + ${swap} Mio de swap, suffisant."
    return 0
  fi
  file="${EL_SWAP_FILE}"
  if [ "$(findmnt -no FSTYPE -T "$(dirname "${file}")" 2> /dev/null)" = "btrfs" ]; then
    btrfs=1
    # « %/ » : dirname de « /swapfile » rend « / », qui doublerait la barre.
    file="$(dirname "${file}")"
    file="${file%/}/.erplibre-swap/$(basename "${EL_SWAP_FILE}")"
  fi
  # Déjà actif : on n'y touche plus. Quand la première passe a été bornée par
  # le disque, il « manque » encore de la mémoire, et la suite recréerait le
  # fichier — Linux laisse supprimer un swap actif, qui garderait alors son
  # espace disque jusqu'au redémarrage.
  if awk 'NR > 1 {print $1}' /proc/swaps 2> /dev/null | grep -qxF "${file}"; then
    echo "  swap : ${file} deja actif."
    return 0
  fi
  if [ -e "${file}" ]; then
    # Déjà là mais pas actif : un « swapon » suffit, on ne le réécrit pas.
    sudo swapon "${file}" 2> /dev/null && {
      echo "  swap : ${file} reactive."
      return 0
    }
  fi
  # Ne jamais remplir le disque pour gagner de la mémoire : au plus la moitié
  # de ce qui reste libre. Un disque plein casse l'installation autrement.
  # Mesurée là où le fichier ira, pas sur « / » : EL_SWAP_FILE peut viser un
  # autre système de fichiers.
  free_mb="$(df -Pm "$(dirname "${EL_SWAP_FILE}")" | awk 'NR==2 {print $4}')"
  size="${missing}"
  [ "${size}" -gt $((free_mb / 2)) ] && size=$((free_mb / 2))
  # Deux raisons de ne rien ajouter, à ne pas confondre : un manque trop
  # petit pour valoir un fichier, ou un disque trop plein pour l'accueillir.
  if [ "${missing}" -lt 512 ]; then
    echo "  memoire : ${ram} Mio + ${swap} Mio de swap, il manque moins de 512 Mio : rien n'est ajoute."
    return 0
  fi
  if [ "${size}" -lt 512 ]; then
    echo "  swap : pas assez d'espace disque libre (${free_mb} Mio), abandon." >&2
    return 0
  fi
  echo "  memoire : ${ram} Mio seulement — ajout de ${size} Mio de swap."
  if [ "${btrfs}" -eq 1 ]; then
    [ -d "$(dirname "${file}")" ] \
      || sudo btrfs subvolume create "$(dirname "${file}")" > /dev/null
    # « +C » ne prend que sur un fichier encore VIDE, d'où l'ordre : créer,
    # marquer, puis réserver. « btrfs filesystem mkswapfile » n'est pas
    # employé : il peut rendre un fichier sans l'attribut, que swapon refuse.
    sudo rm -f "${file}"
    sudo touch "${file}"
    sudo chattr +C "${file}" 2> /dev/null
    sudo fallocate -l "${size}M" "${file}" 2> /dev/null || {
      echo "  swap : creation impossible, on continue sans." >&2
      sudo rm -f "${file}"
      return 0
    }
  # fallocate est instantané ; dd est le repli des systèmes de fichiers qui
  # ne le supportent pas (et un swap sur trous ne fonctionnerait pas).
  elif ! sudo fallocate -l "${size}M" "${file}" 2> /dev/null; then
    sudo dd if=/dev/zero of="${file}" bs=1M count="${size}" \
      status=none 2> /dev/null || {
      echo "  swap : creation impossible, on continue sans." >&2
      # Un dd interrompu laisse un fichier partiel, qui occupe le disque.
      sudo rm -f "${file}"
      return 0
    }
  fi
  sudo chmod 600 "${file}"
  if sudo mkswap "${file}" > /dev/null 2>&1 \
    && sudo swapon "${file}"; then
    echo "  swap : ${size} Mio actifs (${file})."
  else
    echo "  swap : activation impossible, on continue sans." >&2
    sudo rm -f "${file}"
  fi
}

# Nombre de compilations simultanées que la mémoire tolère.
el_build_jobs() {
  local total cpus jobs
  total=$(($(el_mem_mb) + $(el_swap_mb)))
  cpus="$(nproc 2> /dev/null || echo 1)"
  jobs=$((total / EL_MEM_PER_JOB_MB))
  [ "${jobs}" -lt 1 ] && jobs=1
  [ "${jobs}" -gt "${cpus}" ] && jobs="${cpus}"
  echo "${jobs}"
}

# Gio libres qu'il faut au répertoire temporaire des compilations.
EL_BUILD_TMP_MIN_GIB="${EL_BUILD_TMP_MIN_GIB:-8}"

# Redirige TMPDIR vers le disque quand le répertoire temporaire courant a
# moins de ${EL_BUILD_TMP_MIN_GIB} Gio libres.
#
# pip bâtit chaque roue sous TMPDIR, et plusieurs à la fois sous Poetry : un
# arbre de grpc et un de numpy ensemble dépassent 2 Gio. Une distribution qui
# monte /tmp en tmpfs à la moitié de la RAM (openSUSE Leap 16, Fedora) n'en
# offre que 2 sur 4 Gio de mémoire, et la compilation s'arrête sur « No space
# left on device » alors que le disque est presque vide. Le répertoire de
# remplacement vit dans le cache de l'utilisateur, sur le disque ; il n'est
# retenu que s'il offre lui-même davantage.
el_build_tmpdir() {
  local courant libre cible libre_cible
  courant="${TMPDIR:-/tmp}"
  libre="$(df --output=avail -BG "${courant}" 2> /dev/null | tail -1 | tr -dc 0-9)"
  [ -n "${libre}" ] || return 0
  [ "${libre}" -ge "${EL_BUILD_TMP_MIN_GIB}" ] && return 0
  cible="${XDG_CACHE_HOME:-${HOME}/.cache}/erplibre/build-tmp"
  mkdir -p "${cible}" || return 0
  libre_cible="$(df --output=avail -BG "${cible}" 2> /dev/null | tail -1 | tr -dc 0-9)"
  [ -n "${libre_cible}" ] && [ "${libre_cible}" -gt "${libre}" ] || return 0
  export TMPDIR="${cible}"
  echo "  ${courant} n'offre que ${libre} Gio : compilations dans ${TMPDIR} (${libre_cible} Gio)."
}

# Paquets que Poetry construit en même temps. Le budget d'el_build_jobs est
# PARTAGÉ entre eux : par défaut Poetry en lance nproc + 4 à la fois, chacun
# avec le parallélisme exporté plus bas, et leur somme dépasse la mémoire même
# quand chaque paquet seul y tient. Deux plutôt qu'un : la plupart se
# construisent par setuptools, qui compile un fichier à la fois ; le second
# paquet occupe les cœurs que le premier laisse, sans dépasser le budget.
EL_POETRY_BUILD_WORKERS="${EL_POETRY_BUILD_WORKERS:-2}"

# Exporte de quoi brider les moteurs de build. À appeler AVANT « poetry
# install », dans le shell qui le lance.
#
# Le budget d'el_build_jobs borne le TOTAL des compilations simultanées :
# paquets en parallèle × tâches par paquet ne le dépasse jamais. Un seul
# fichier de PyGLM demande 2,6 Gio à cc1plus, et Poetry le construit à côté
# de scipy, de scikit-learn et de rpds-py : borner les tâches sans borner les
# paquets laisse le tueur de mémoire frapper sur une VM de 10 Gio.
#
#   poetry POETRY_INSTALLER_MAX_WORKERS, paquets installés en parallèle.
#   make   MAKEFLAGS, lu par tout Makefile.
#   cmake  CMAKE_BUILD_PARALLEL_LEVEL, lu par « cmake --build » (manifold3d).
#   ninja  aucune variable de parallélisme n'existe — mais meson-python lit
#          « NINJA », le CHEMIN de l'exécutable (vérifié dans mesonpy 0.20 :
#          « env_ninja = os.environ.get('NINJA') »). On y met une enveloppe
#          qui ajoute le -j. C'est ce qui sauve matplotlib.
#   MAX_JOBS  convention de PyTorch et de quelques autres.
#
# Le répertoire temporaire est borné lui aussi, par el_build_tmpdir.
el_build_limit_jobs() {
  el_build_tmpdir
  local budget workers jobs real wrapper
  budget="$(el_build_jobs)"
  workers="${EL_POETRY_BUILD_WORKERS}"
  [ "${workers}" -ge 1 ] 2> /dev/null || workers=1
  [ "${workers}" -gt "${budget}" ] && workers="${budget}"
  jobs=$((budget / workers))
  export POETRY_INSTALLER_MAX_WORKERS="${workers}"
  export MAKEFLAGS="-j${jobs}"
  export CMAKE_BUILD_PARALLEL_LEVEL="${jobs}"
  export MAX_JOBS="${jobs}"
  real="$(command -v ninja || command -v ninja-build || true)"
  if [ -n "${real}" ]; then
    wrapper="${TMPDIR:-/tmp}/el-ninja-j${jobs}"
    printf '#!/bin/sh\nexec %s -j%s "$@"\n' "${real}" "${jobs}" > "${wrapper}"
    chmod +x "${wrapper}"
    export NINJA="${wrapper}"
  fi
  echo "  compilation bridee a ${workers} paquet(s) x ${jobs} tache(s) simultanee(s)."
}
