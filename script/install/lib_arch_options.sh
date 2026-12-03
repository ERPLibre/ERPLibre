#!/usr/bin/env bash
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Bibliothèque SOURCÉE : les options Arch Linux de l'installation, toutes
# facultatives. EL_ARCH_OPTIONS en donne la liste, séparée par des
# virgules, parmi aur, zram, comfort, desktop, mirrors ; vide, rien n'est
# posé. EL_ARCH_MIRROR_COUNTRY donne le pays des miroirs, lu par l'option
# mirrors seulement. Le menu Installation de TODO et
# script/todo/install_non_interactif.py les écrivent ;
# install_arch_linux.sh les lit.
#
# Chaque fonction est idempotente — pacman --needed, un fichier présent
# n'est jamais réécrit, un service déjà activé ne l'est pas deux fois — et
# rend 0 quand l'option est en place, 1 sinon, après avoir dit pourquoi.
# Aucune ne termine le script qui la source : une option ratée ne fait pas
# échouer l'installation d'ERPLibre.
#
# EL_ARCH_ROOT préfixe chaque chemin du système lu ou écrit (/etc,
# /proc/swaps) ; vide en usage réel, il pointe un dossier temporaire dans
# les tests.

EL_ARCH_OPTIONS_CONNUES="aur zram comfort desktop mirrors"

# Les fichiers que ces fonctions posent, et la copie de la mirrorlist
# d'avant reflector.
_el_arch_etc() { echo "${EL_ARCH_ROOT:-}/etc"; }

# Lance la commande en root : directement si le compte l'est, sinon par
# sudo.
_el_arch_root() {
  if [ "$(id -u)" = "0" ]; then
    "$@"
  else
    sudo "$@"
  fi
}

_el_arch_pac() {
  _el_arch_root pacman -S --needed --noconfirm "$@"
}

# Écrit l'entrée standard dans le fichier $1, en root, en créant son
# dossier.
_el_arch_ecrire() {
  _el_arch_root mkdir -p "$(dirname "$1")" \
    && _el_arch_root tee "$1" > /dev/null
}

# Active et démarre l'unité $1, sauf si elle l'est déjà.
_el_arch_activer() {
  if systemctl is-enabled --quiet "$1" 2> /dev/null; then
    return 0
  fi
  _el_arch_root systemctl enable --now "$1"
}

# Rend 0 si l'option $1 figure dans EL_ARCH_OPTIONS.
el_arch_option() {
  case ",${EL_ARCH_OPTIONS// /}," in
    *",$1,"*) return 0 ;;
  esac
  return 1
}

# Nomme chaque valeur d'EL_ARCH_OPTIONS inconnue ; rend 1 s'il y en a une.
# Les valeurs connues restent appliquées.
el_arch_options_verifier() {
  local option inconnues=""
  for option in ${EL_ARCH_OPTIONS//,/ }; do
    case " ${EL_ARCH_OPTIONS_CONNUES} " in
      *" ${option} "*) ;;
      *) inconnues="${inconnues} ${option}" ;;
    esac
  done
  if [ -n "${inconnues}" ]; then
    echo "Options Arch inconnues, ignorées :${inconnues}" \
      "(connues : ${EL_ARCH_OPTIONS_CONNUES})"
    return 1
  fi
  return 0
}

#--------------------------------------------------
# aur : l'assistant AUR yay, construit depuis le paquet yay-bin
#--------------------------------------------------
# makepkg refuse de tourner en root et ne passe jamais par sudo ici : il
# appelle lui-même sudo pacman pour installer ce qu'il a construit. En root,
# l'option est sautée. Un AUR injoignable la fait échouer sans plus.
el_arch_aur_helper() {
  local dossier code
  if command -v yay > /dev/null 2>&1; then
    echo "yay : déjà installé."
    return 0
  fi
  if [ "$(id -u)" = "0" ]; then
    echo "yay : makepkg refuse de tourner en root, option aur sautée."
    echo "  Relancez l'installation depuis un compte qui a sudo."
    return 1
  fi
  _el_arch_pac git base-devel \
    || { echo "yay : git ou base-devel non installé."; return 1; }
  if ! curl -fsS --max-time 20 -o /dev/null https://aur.archlinux.org/; then
    echo "yay : l'AUR ne répond pas, option aur sautée."
    return 1
  fi
  dossier="$(mktemp -d)"
  if git clone --depth 1 https://aur.archlinux.org/yay-bin.git \
    "${dossier}/yay-bin"; then
    (cd "${dossier}/yay-bin" && makepkg -si --needed --noconfirm)
    code=$?
  else
    code=1
  fi
  rm -rf "${dossier}"
  if [ "${code}" -ne 0 ] || ! command -v yay > /dev/null 2>&1; then
    echo "yay : l'installation a échoué (code ${code})."
    return 1
  fi
  echo "yay : installé."
  return 0
}

# Installe un paquet de l'AUR par yay, en utilisateur ; sauté s'il est déjà
# là, si yay manque ou si le compte est root.
el_arch_aur_install() {
  if pacman -Qi "$1" > /dev/null 2>&1; then
    echo "$1 : déjà installé."
    return 0
  fi
  if [ "$(id -u)" = "0" ] || ! command -v yay > /dev/null 2>&1; then
    echo "$1 : yay absent ou compte root, paquet AUR sauté."
    return 1
  fi
  yay -S --needed --noconfirm "$1" \
    || { echo "$1 : l'installation par yay a échoué."; return 1; }
}

#--------------------------------------------------
# zram : swap compressé en mémoire, prioritaire sur un swap disque
#--------------------------------------------------
# zram-generator crée /dev/zram0 au démarrage : au plus le quart de la RAM,
# plafonné à 32 Gio, compressé en zstd. Cette taille est un maximum non
# compressé, et non une réservation. Le swap disque, s'il existe, reste en
# place avec une priorité plus basse, donc l'hibernation n'en dépend pas.
# Une configuration zram-generator présente n'est jamais réécrite, et un
# zram déjà actif, posé par un autre outil, laisse l'option sans effet :
# deux générateurs se disputeraient /dev/zram0.
#
# Les réglages sysctl sont ceux que le wiki Arch conseille pour un swap
# aussi rapide : swapper tôt (swappiness au-dessus de 100), sans lecture
# anticipée de pages voisines (page-cluster 0).
el_arch_zram() {
  local etc conf reglages pose=0
  etc="$(_el_arch_etc)"
  conf="${etc}/systemd/zram-generator.conf"
  reglages="${etc}/sysctl.d/99-zram.conf"
  _el_arch_pac zram-generator \
    || { echo "zram : zram-generator non installé."; return 1; }
  if [ -e "${conf}" ]; then
    echo "zram : ${conf} existe déjà, laissé tel quel."
  elif grep -q '^/dev/zram' "${EL_ARCH_ROOT:-}/proc/swaps" 2> /dev/null; then
    echo "zram : un zram est déjà actif hors de zram-generator, rien n'est"
    echo "  écrit."
    return 0
  else
    printf '%s\n' '[zram0]' 'zram-size = min(ram / 4, 32768)' \
      'compression-algorithm = zstd' | _el_arch_ecrire "${conf}" \
      || { echo "zram : ${conf} non écrit."; return 1; }
    pose=1
  fi
  if [ ! -e "${reglages}" ]; then
    printf '%s\n' 'vm.swappiness = 180' 'vm.watermark_boost_factor = 0' \
      'vm.watermark_scale_factor = 125' 'vm.page-cluster = 0' \
      | _el_arch_ecrire "${reglages}" \
      && _el_arch_root sysctl -q -p "${reglages}" \
      || echo "zram : réglages sysctl non appliqués."
  fi
  if [ "${pose}" = "1" ]; then
    _el_arch_root systemctl daemon-reload \
      && _el_arch_root systemctl start systemd-zram-setup@zram0.service \
      || echo "zram : actif au prochain démarrage."
  fi
  return 0
}

#--------------------------------------------------
# comfort : complétion bash, outils pacman, nettoyage du cache
#--------------------------------------------------
# paccache.timer (pacman-contrib) garde chaque semaine les trois dernières
# versions de chaque paquet dans le cache et efface les autres.
el_arch_comfort() {
  _el_arch_pac bash-completion pacman-contrib \
    || { echo "comfort : paquets non installés."; return 1; }
  _el_arch_activer paccache.timer \
    || { echo "comfort : paccache.timer non activé."; return 1; }
  return 0
}

#--------------------------------------------------
# desktop : polices, impression, bureau si aucun, langue si non réglée
#--------------------------------------------------
# Rend 0 si un environnement graphique est déjà là : un gestionnaire de
# session activé, une session lancée par startx (xorg-xinit installé ou un
# ~/.xinitrc), ou la commande d'un bureau ou d'un gestionnaire de fenêtres
# répandu, ceux qu'on lance sans gestionnaire de session compris.
_el_arch_bureau_present() {
  local commande
  if [ -e "$(_el_arch_etc)/systemd/system/display-manager.service" ]; then
    return 0
  fi
  if [ -e "${HOME:-}/.xinitrc" ] \
    || pacman -Qi xorg-xinit > /dev/null 2>&1; then
    return 0
  fi
  for commande in gnome-shell plasmashell startplasma-wayland \
    xfce4-session xfwm4 cinnamon-session mate-session lxqt-session \
    lxsession budgie-desktop enlightenment_start \
    sway Hyprland niri river labwc wayfire hikari \
    i3 bspwm awesome openbox herbstluftwm qtile dwm fluxbox icewm \
    xmonad spectrwm; do
    command -v "${commande}" > /dev/null 2>&1 && return 0
  done
  return 1
}

# Polices et impression CUPS toujours ; GNOME (Wayland) et gdm seulement
# sans bureau présent, gdm activé pour le prochain démarrage et non démarré,
# pour ne pas couper une session en cours. Les pilotes d'imprimante d'un
# fabricant et les applications restent au choix de chacun.
#
# La langue : LANG s'écrit dans /etc/locale.conf seulement s'il n'y est pas,
# avec EL_ARCH_LOCALE (en_US.UTF-8 par défaut), décommentée dans
# /etc/locale.gen puis générée. KEYMAP s'écrit dans /etc/vconsole.conf
# seulement s'il n'y est pas ET si EL_ARCH_KEYMAP le donne : deviner une
# disposition de clavier fausserait la console.
el_arch_desktop() {
  local etc echec=0 locale
  etc="$(_el_arch_etc)"
  _el_arch_pac noto-fonts noto-fonts-emoji ttf-dejavu ttf-liberation \
    || { echo "desktop : polices non installées."; echec=1; }
  _el_arch_pac cups cups-pdf system-config-printer gutenprint foomatic-db \
    foomatic-db-ppds \
    && _el_arch_activer cups.socket \
    || { echo "desktop : impression CUPS non installée."; echec=1; }
  if _el_arch_bureau_present; then
    echo "desktop : un environnement de bureau est déjà là, gardé tel quel."
  else
    _el_arch_pac gnome gdm pipewire pipewire-pulse wireplumber \
      && { systemctl is-enabled --quiet gdm 2> /dev/null \
        || _el_arch_root systemctl enable gdm; } \
      && echo "desktop : GNOME installé, gdm s'ouvre au prochain démarrage." \
      || { echo "desktop : GNOME non installé."; echec=1; }
  fi
  if ! grep -q '^LANG=' "${etc}/locale.conf" 2> /dev/null; then
    locale="${EL_ARCH_LOCALE:-en_US.UTF-8}"
    if ! grep -q "^${locale} " "${etc}/locale.gen" 2> /dev/null; then
      _el_arch_root sed -i "s/^#\(${locale} \)/\1/" "${etc}/locale.gen"
    fi
    { grep -q "^${locale} " "${etc}/locale.gen" 2> /dev/null \
      && _el_arch_root locale-gen > /dev/null \
      && echo "LANG=${locale}" | _el_arch_root tee -a "${etc}/locale.conf" \
        > /dev/null; } \
      || { echo "desktop : langue ${locale} non réglée."; echec=1; }
  fi
  if [ -n "${EL_ARCH_KEYMAP:-}" ] \
    && ! grep -q '^KEYMAP=' "${etc}/vconsole.conf" 2> /dev/null; then
    echo "KEYMAP=${EL_ARCH_KEYMAP}" \
      | _el_arch_root tee -a "${etc}/vconsole.conf" > /dev/null \
      || { echo "desktop : clavier non réglé."; echec=1; }
  fi
  return "${echec}"
}

#--------------------------------------------------
# mirrors : la mirrorlist générée par reflector pour un pays
#--------------------------------------------------
# Sans pays, reflector est installé et la mirrorlist gardée. Avec un pays,
# la mirrorlist telle qu'avant le premier passage de reflector est copiée
# une seule fois dans mirrorlist.erplibre-avant-reflector, puis remplacée
# par les miroirs https de ce pays synchronisés dans les 12 dernières
# heures, les plus rapides en tête.
# Sa première ligne nomme le pays : un second passage pour le même pays ne
# la régénère pas. reflector ne connaît que les miroirs x86_64 : ailleurs
# (Arch Linux ARM), l'option est sautée.
EL_ARCH_MIRROR_MARQUE="# ERPLibre reflector country:"

el_arch_mirrors() {
  local pays="$1" liste avant tmp
  liste="$(_el_arch_etc)/pacman.d/mirrorlist"
  avant="${liste}.erplibre-avant-reflector"
  _el_arch_pac reflector \
    || { echo "mirrors : reflector non installé."; return 1; }
  if [ -z "${pays}" ]; then
    echo "mirrors : aucun pays donné, mirrorlist gardée."
    return 0
  fi
  if [ "$(uname -m)" != "x86_64" ]; then
    echo "mirrors : reflector ne sert que x86_64, mirrorlist gardée."
    return 1
  fi
  if [ "$(head -n 1 "${liste}" 2> /dev/null)" \
    = "${EL_ARCH_MIRROR_MARQUE} ${pays}" ]; then
    echo "mirrors : mirrorlist déjà générée pour ${pays}."
    return 0
  fi
  tmp="$(mktemp)"
  if ! reflector --country "${pays}" --protocol https --age 12 \
    --sort rate --save "${tmp}" || ! grep -q '^Server' "${tmp}"; then
    rm -f "${tmp}"
    echo "mirrors : reflector n'a trouvé aucun miroir pour « ${pays} »,"
    echo "  mirrorlist gardée."
    return 1
  fi
  if [ -e "${liste}" ] && [ ! -e "${avant}" ]; then
    _el_arch_root cp -a "${liste}" "${avant}" \
      || { rm -f "${tmp}"; echo "mirrors : copie impossible."; return 1; }
    echo "mirrors : mirrorlist d'avant reflector copiée dans ${avant}."
  fi
  { echo "${EL_ARCH_MIRROR_MARQUE} ${pays}"; cat "${tmp}"; } \
    | _el_arch_ecrire "${liste}"
  local code=$?
  rm -f "${tmp}"
  [ "${code}" -eq 0 ] || { echo "mirrors : mirrorlist non écrite."; return 1; }
  echo "mirrors : mirrorlist générée pour ${pays}."
  return 0
}
