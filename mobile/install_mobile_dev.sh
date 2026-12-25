#!/usr/bin/env bash

./script/install/install_erplibre.sh
./script/install/install_git_repo.sh
./script/manifest/update_manifest_local_mobile.sh

# Le JDK, le SDK Android, le NDK et les sources natives, par l'installateur
# de l'application, qui ne refait rien de ce qui est déjà là. Un installateur
# qui ignore --print-sdk-root (dépôt mobile antérieur) ne se relance pas sans
# erreur : il n'est pas lancé.
. ./script/mobile/lib_android_sdk.sh
if INSTALLATEUR_ANDROID="$(el_android_installer ./mobile/erplibre_home_mobile)"; then
  "${INSTALLATEUR_ANDROID}" || exit 1
else
  echo "mobile/erplibre_home_mobile/install-android.sh absent ou antérieur à --print-sdk-root :"
  echo "SDK Android non installé. Mettez à jour le dépôt mobile, puis relancez."
fi

# Les outils hôtes de la compilation native (protoc, flatc), construits une
# fois par machine dans un cache partagé ; rien quand l'application n'en exige
# aucun.
. ./script/mobile/lib_host_tools.sh
el_host_tools_install ./mobile/erplibre_home_mobile
