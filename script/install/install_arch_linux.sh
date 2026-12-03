#!/usr/bin/env bash
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Dépendances système ERPLibre pour Arch Linux (pacman). Tout passe par les
# dépôts officiels : un helper AUR est absent d'une image cloud et refuse de
# tourner en root, et « base-devel » fournit le compilateur C sans lequel
# pyenv ne compile pas Python. L'AUR (yay, wkhtmltopdf) n'est touché qu'avec
# l'option aur de lib_arch_options.sh, et ne bloque jamais.

. ./env_var.sh

EL_USER=${USER}

# Options facultatives : EL_ARCH_OPTIONS, EL_ARCH_MIRROR_COUNTRY.
. ./script/install/lib_arch_options.sh
el_arch_options_verifier

# pacman résilient : --needed saute ce qui est déjà là, --noconfirm en non
# interactif.
PAC="sudo pacman -S --needed --noconfirm"
# Deux miroirs ajoutés EN TÊTE de la mirrorlist : le miroir « géographique »
# officiel (geo.mirror.pkgbuild.com) n'est pas toujours le plus rapide pour
# la région que sert ce dépôt. Ils ne servent que x86_64 (Arch Linux ARM a
# ses propres miroirs), d'où la garde. Ils s'AJOUTENT sans effacer
# l'existant : les miroirs déjà configurés restent en repli. L'option
# mirrors avec un pays (lib_arch_options.sh) remplace ce bloc par la liste
# que reflector génère.
if [ "$(uname -m)" = "x86_64" ] \
  && ! { el_arch_option mirrors && [ -n "${EL_ARCH_MIRROR_COUNTRY}" ]; } \
  && ! grep -q "mirror.quantum5.ca" /etc/pacman.d/mirrorlist 2> /dev/null; then
  echo -e "\n---- Miroirs pacman ajoutés en tête ----"
  printf 'Server = https://mirror.quantum5.ca/archlinux/$repo/os/$arch\nServer = https://mirror.xenyth.net/archlinux/$repo/os/$arch\n' \
    | sudo tee /etc/pacman.d/mirrorlist.el > /dev/null
  sudo sh -c 'cat /etc/pacman.d/mirrorlist >> /etc/pacman.d/mirrorlist.el \
    && mv /etc/pacman.d/mirrorlist.el /etc/pacman.d/mirrorlist'
fi

# Avant la mise à jour complète : elle et tout le reste de l'installation
# téléchargent déjà depuis les miroirs choisis. reflector s'installe depuis
# la base de paquets déjà synchronisée ; la mise à jour qui suit force alors
# le rechargement des bases (-Syyu) depuis la nouvelle mirrorlist, sans
# « -Sy » à part qui laisserait une mise à jour partielle.
EL_ARCH_SYNC="-Syu"
if el_arch_option mirrors; then
  echo -e "\n---- Option Arch : miroirs ----"
  el_arch_mirrors "${EL_ARCH_MIRROR_COUNTRY}"
  EL_ARCH_SYNC="-Syyu"
fi

# Mise à jour COMPLÈTE obligatoire : Arch est en rolling release et NE SUPPORTE
# PAS les mises à jour partielles. Sur une image cloud dont la glibc est
# ancienne, un « pacman -S <paquet récent> » lie le binaire à une glibc plus
# récente que celle installée -> « /usr/bin/postgres: GLIBC_2.44 not found ».
# « -Syu » met à jour glibc (et tout le système) pour rester cohérent.
sudo pacman "${EL_ARCH_SYNC}" --noconfirm || true

#--------------------------------------------------
# Outils de compilation — CRITIQUE (build Python via pyenv, extensions Python)
# base-devel fournit gcc, make, patch, pkgconf, fakeroot, etc.
#--------------------------------------------------
echo -e "\n---- Groupe base-devel (compilateur C, make…) ----"
${PAC} base-devel
retVal=$?
if [[ $retVal -ne 0 ]]; then
  echo "pacman base-devel installation error."
  exit 1
fi

#--------------------------------------------------
# Dépendances de build pyenv (compilation de CPython) + outils de base
#--------------------------------------------------
echo -e "\n---- Dépendances pyenv (compilation Python) + outils ----"
# « less » est le PAGINATEUR, sans rapport avec le « less » npm posé plus bas
# (lessc, préprocesseur CSS). Il est dans core mais ni dans le groupe « base »
# ni une dépendance ferme de git, seulement optionnelle : sans lui, git appelle
# quand même son paginateur par défaut et log, diff, show, tag s'arrêtent sur
# « unable to execute pager 'less' ». Debian et Ubuntu l'obtiennent par les
# recommandations de leur paquet git, notion que pacman n'a pas.
${PAC} git wget curl less openssl zlib xz tk bzip2 readline sqlite libffi
retVal=$?
if [[ $retVal -ne 0 ]]; then
  echo "pacman pyenv dependencies installation error."
  exit 1
fi

#--------------------------------------------------
# PostgreSQL (+ PostGIS) — Arch n'initialise pas le cluster automatiquement
#--------------------------------------------------
echo -e "\n---- Install PostgreSQL Server ----"
${PAC} postgresql
retVal=$?
if [[ $retVal -ne 0 ]]; then
  echo "pacman postgresql installation error."
  exit 1
fi
# Initialisation du cluster (chemin Arch : /var/lib/postgres/data).
if [ ! -f /var/lib/postgres/data/PG_VERSION ]; then
  echo -e "\n---- Initialisation du cluster PostgreSQL ----"
  sudo -u postgres initdb --locale=C.UTF-8 --encoding=UTF8 \
    -D /var/lib/postgres/data || true
fi
sudo systemctl enable --now postgresql 2>/dev/null || true
# PostGIS : optionnel (géospatial), ne bloque pas.
${PAC} postgis || echo "PostGIS non installé (optionnel)."

echo -e "\n---- Creating the ERPLibre PostgreSQL User ----"
. ./script/install/lib_postgres_role.sh
el_postgres_role "${EL_USER}" || exit 1

#--------------------------------------------------
# Dépendances Odoo / ERPLibre (extensions Python, bindings)
#--------------------------------------------------
echo -e "\n---- Installing arch dependency ----"
# best-effort paquet par paquet : pacman refuse TOUTE la transaction si UN
# seul nom est inconnu (pas de --skip-unavailable). Ces deps ne sont pas
# critiques pour le build Python -> on ne bloque pas sur un nom absent.
for _pkg in libxslt libzip libldap libsasl cmake parallel swig portaudio \
  cups xmlsec freetds libev mariadb-libs shfmt gettext; do
  ${PAC} "${_pkg}" || echo "  ${_pkg} : non installé (optionnel), on continue."
done
# libldap_r : Odoo/python-ldap cherche parfois libldap_r.so (supprimé des
# versions récentes d'OpenLDAP) -> lien vers libldap.so.
sudo ln -fs /usr/lib/libldap.so /usr/lib/libldap_r.so 2>/dev/null || true

#--------------------------------------------------
# Node.js + npm (rtlcss, less)
#--------------------------------------------------
echo -e "\n---- Installing nodeJS NPM and rtlcss ----"
${PAC} nodejs npm
retVal=$?
if [[ $retVal -ne 0 ]]; then
  echo "pacman nodejs installation error."
  exit 1
fi
sudo npm install -g rtlcss less || echo "npm rtlcss/less: erreur (optionnel)."

echo -e "\n---- Test tool ----"
npm install || echo "npm install (prettier/plugin-xml): erreur (optionnel)."

# Pour erplibre_devops.
${PAC} sshpass || echo "sshpass non installé (optionnel)."

#--------------------------------------------------
# nginx (optionnel)
#--------------------------------------------------
if [ "${EL_INSTALL_NGINX}" = "True" ]; then
  echo -e "\n---- Installing nginx ----"
  ${PAC} nginx || echo "nginx: erreur (optionnel)."
fi

#--------------------------------------------------
# Options Arch facultatives (lib_arch_options.sh) : aucune n'arrête
# l'installation.
#--------------------------------------------------
if el_arch_option aur; then
  echo -e "\n---- Option Arch : assistant AUR yay ----"
  el_arch_aur_helper
fi
if el_arch_option zram; then
  echo -e "\n---- Option Arch : zram ----"
  el_arch_zram
fi
if el_arch_option comfort; then
  echo -e "\n---- Option Arch : confort ----"
  el_arch_comfort
fi
if el_arch_option desktop; then
  echo -e "\n---- Option Arch : bureau, impression, langue ----"
  el_arch_desktop
fi

#--------------------------------------------------
# wkhtmltopdf (optionnel) — uniquement dans l'AUR sur Arch (pas de paquet
# officiel) : posé par yay avec l'option aur, sauté sans elle.
#--------------------------------------------------
if [ "${EL_INSTALL_WKHTMLTOPDF}" = "True" ]; then
  if command -v wkhtmltopdf >/dev/null 2>&1; then
    echo -e "\n---- Already installed wkhtml ----"
  elif el_arch_option aur; then
    el_arch_aur_install wkhtmltopdf-bin
  else
    echo "wkhtmltopdf : disponible seulement via l'AUR sur Arch, ignoré"
    echo "  (l'option Arch aur le pose par yay)."
  fi
fi

echo -e "\n---- Arch Linux dependency installation done ----"
