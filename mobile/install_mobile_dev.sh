#!/usr/bin/env bash

./script/install/install_erplibre.sh
./script/install/install_git_repo.sh
./script/manifest/update_manifest_local_mobile.sh

# Le JDK, le SDK Android, le NDK et les sources natives, par l'installateur
# de l'application, qui ne refait rien de ce qui est déjà là. Un installateur
# qui ignore --print-sdk-root (dépôt mobile antérieur, celui que le repo sync
# ci-dessus ramène tant que la branche suivie ne le porte pas) ne se relance
# pas sans erreur : il n'est pas lancé. Un SDK déjà posé suffit alors ; sans
# lui, l'installation s'arrête ici plutôt qu'après le bundle web.
. ./script/mobile/lib_android_sdk.sh
if INSTALLATEUR_ANDROID="$(el_android_installer ./mobile/erplibre_home_mobile)"; then
  "${INSTALLATEUR_ANDROID}" || exit 1
elif SDK_ANDROID="$(el_android_legacy_sdk)"; then
  echo "install-android.sh du dépôt mobile antérieur : non lancé, SDK existant gardé (${SDK_ANDROID})."
else
  el_android_legacy_message ./mobile/erplibre_home_mobile
  exit 1
fi

# Les outils hôtes de la compilation native (protoc, flatc), construits une
# fois par machine dans un cache partagé ; rien quand l'application n'en exige
# aucun.
. ./script/mobile/lib_host_tools.sh
el_host_tools_install ./mobile/erplibre_home_mobile
