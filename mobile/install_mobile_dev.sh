#!/usr/bin/env bash

./script/install/install_erplibre.sh
./script/install/install_git_repo.sh
./script/manifest/update_manifest_local_mobile.sh

# Le protoc hôte de la compilation native, construit une fois par machine
# dans un cache partagé ; rien quand l'application n'en exige aucun.
. ./script/mobile/lib_host_protoc.sh
el_host_protoc_install ./mobile/erplibre_home_mobile
