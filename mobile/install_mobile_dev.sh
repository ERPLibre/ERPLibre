#!/usr/bin/env bash

./script/install/install_erplibre.sh
./script/install/install_git_repo.sh
./script/manifest/update_manifest_local_mobile.sh

# Les outils hôtes de la compilation native (protoc, flatc), construits une
# fois par machine dans un cache partagé ; rien quand l'application n'en exige
# aucun.
. ./script/mobile/lib_host_tools.sh
el_host_tools_install ./mobile/erplibre_home_mobile
