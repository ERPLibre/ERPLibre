#!/usr/bin/env bash
# Le code de retour du script de distribution remonte a l'appelant : « set -e »
# arrete ce script a la premiere commande en echec, et install_system() de
# update_env_version.py lit ce code pour arreter l'installation au lieu
# d'enchainer sur un systeme sans compilateur.
set -e

# « $OSTYPE » ne decrit PAS le systeme : bash le fige au triplet avec lequel il
# a ete compile, « linux » pour un bash bati en « x86_64-suse-linux » la ou
# Debian et Fedora donnent « linux-gnu ». Un aiguillage sur OSTYPE qui ne
# reconnait pas le systeme ne pose aucune dependance et rend 0 : l'installation
# s'arrete alors bien plus loin, sur un compilateur absent. « uname -s »
# interroge le noyau et ne depend pas de la facon dont bash a ete bati.
# install_dev_extra_ubuntu.sh garde OSTYPE : il ne vise qu'Ubuntu.
OS_KERNEL="$(uname -s)"

# Les deux bibliothèques ne posent que des fonctions, et lib_arch_check.sh
# source à nouveau lib_non_interactive.sh : les sourcer ensemble, avant le
# premier appel, place chaque définition avant tout usage.
. ./script/install/lib_non_interactive.sh
. ./script/install/lib_arch_check.sh

# Mode non interactif : les outils ne posent plus de question, et un sudo qui
# demanderait un mot de passe arrête tout ici plutôt qu'au milieu.
el_non_interactive_env
el_sudo_preflight || exit 1
el_sudo_keepalive

# Architecture non supportée : question avant toute dépendance système ;
# EL_ALLOW_UNSUPPORTED_ARCH=1 y répond oui. Voir lib_arch_check.sh.
el_arch_check || exit 1

if [[ "${OS_KERNEL}" == "Linux" ]]; then
  source /etc/os-release
  if [[ "${ID}" == "ubuntu" ]]; then
    # 20.04 et 22.04 retirees : leur chaine d'outils ne suffit plus a ERPLibre
    # (pikepdf exige qpdf >= 12.2, en C++20, quand focal livre GCC 9). Les
    # versions intermediaires EOL (22.10, 23.04, 23.10, 25.04) partent avec.
    if [[ "${VERSION_ID}" == "24.04" || "${VERSION_ID}" == "25.10" || "${VERSION_ID}" == "26.04" ]]; then
      echo "\n---- linux-gnu installation process started ----"
      ./script/install/install_debian_dependency.sh
    else
      echo "Your version is not supported, only support 24.04, 25.10, 26.04 : ${VERSION_ID}"
      exit 1
    fi
  elif [[ "${ID}" == "linuxmint" ]]; then
    if [[ "${VERSION_ID}" == "22.3" ]]; then
      echo "\n---- linux-gnu installation process started ----"
      ./script/install/install_debian_dependency.sh
    else
      echo "Your version is not supported, only support 22.3 : ${VERSION_ID}"
    fi
  elif [[ "${ID}" == "debian" ]]; then
    ./script/install/install_debian_dependency.sh
  elif [[ "${ID}" == "arch" ]]; then
    ./script/install/install_arch_linux.sh
  elif [[ "${ID}" == "nixos" ]]; then
    # NixOS ne pose pas de paquets : il applique une declaration. Sans cette
    # branche, l'aiguillage tomberait dans le « else » et appellerait le
    # script Debian, qui sort en erreur des la detection du systeme -- avant
    # meme d'essayer apt-get, absent de toute facon.
    echo "\n---- NixOS installation process started ----"
    ./script/install/install_nixos_dependency.sh
  elif [[ "${ID}" == opensuse* || "${ID_LIKE}" == *"suse"* ]]; then
    # openSUSE Tumbleweed / Leap, SLES : gestionnaire zypper.
    echo "\n---- SUSE installation process started ----"
    ./script/install/install_suse_dependency.sh
  elif [[ "${ID}" == "fedora" || "${ID_LIKE}" == *"fedora"* || "${ID_LIKE}" == *"rhel"* ]]; then
    # AlmaLinux et Rocky declarent ID_LIKE="rhel centos fedora" : elles passent
    # donc par ce meme script, qui aiguille dnf.
    echo "\n---- Fedora/RHEL installation process started ----"
    ./script/install/install_fedora_dependency.sh
  else
    ./script/install/install_debian_dependency.sh
    echo "Your Linux system is not supported, only support Ubuntu 24.04, 25.10, 26.04, Linux Mint 22.3, Debian, Fedora, AlmaLinux, Rocky Linux, openSUSE, Arch, NixOS."
  fi
elif [[ "${OS_KERNEL}" == "Darwin" ]]; then
  echo "\n---- Darwin installation process started ----"
  ./script/install/install_OSX_dependency.sh
else
  # Un aiguillage muet qui rend 0 est le pire des cas : l'installation continue
  # sur un systeme depourvu de tout. Meme sans savoir quoi poser, on le dit et
  # on arrete.
  echo "Systeme non reconnu (uname -s = ${OS_KERNEL}) : aucune dependance installee."
  exit 1
fi
