#!/usr/bin/env bash
# Le verrou d'installation du checkout (script/version/install_lock.py) :
# le script se relance par sa commande « exec », qui prend le verrou, ou le
# reprend sans attendre quand il est hérité, puis redevient ce script sous le
# même PID. EL_INSTALL_LOCK_PID égal à $$ dit que c'est fait ; un
# install_locally.sh enfant a un autre $$ et repasse par elle, qui reprend le
# verrou hérité. Sans Python 3 utilisable, le script continue sans verrou :
# une installation ne se bloque pas faute de verrou. Les options données à
# bash (« bash -x », « bash -e »…) passent à la relance ; « ${a[@]+…} » tient
# sous « set -u » avec le bash 3.2 de macOS, où un tableau vide y échoue.
if [[ "${EL_INSTALL_LOCK_PID:-}" != "$$" ]]; then
    if [[ -f ./script/version/install_lock.py ]] \
        && python3 -c 'import sys; sys.exit(sys.version_info < (3, 6))' 2>/dev/null; then
        el_bash_opts=()
        for el_opt in e u v x; do
            [[ $- == *${el_opt}* ]] && el_bash_opts+=("-${el_opt}")
        done
        exec python3 ./script/version/install_lock.py exec -- "${BASH:-bash}" \
            ${el_bash_opts[@]+"${el_bash_opts[@]}"} "$0" "$@"
    fi
    echo "WARNING: python3 3.6+ or install_lock.py unavailable, install without the install lock." >&2
fi
. ./env_var.sh
EL_USER=${USER}
EL_HOME=$PWD
EL_HOME_ODOO="${EL_HOME}/odoo${EL_ODOO_VERSION}/odoo"
#EL_INSTALL_WKHTMLTOPDF="True"
#EL_PORT="8069"
#EL_LONGPOLLING_PORT="8072"
#EL_SUPERADMIN="admin"
#EL_CONFIG_FILE="${EL_HOME}/config.conf"
#EL_CONFIG="${EL_USER}"
#EL_MINIMAL_ADDONS="False"
#EL_INSTALL_NGINX="True"
FILE_INSTALLATION_VERSION=".repo/installed_odoo_version.txt"

Red='\033[0;31m'         # Red
Color_Off='\033[0m'      # Text Reset

# example, 3.7.8 will be 3.7 into PYTHON_VERSION_MAJOR
PYTHON_VERSION_MAJOR=$(echo "$EL_PYTHON_ODOO_VERSION" | sed 's/\.[^\.]*$//')
VENV_ERPLIBRE_PATH=$(cat "conf/python-erplibre-venv" | xargs)
VENV_ODOO_PATH=".venv.${EL_ERPLIBRE_VERSION}"
# Poetry est installé dans le venv ODOO, pas dans celui des outils : le garde
# d'idempotence visait le mauvais chemin, donc il était TOUJOURS vrai. Sans
# conséquence visible — poetry se réinstallait pour rien — mais le jour où ce
# fichier aurait existé, « poetry install » aurait été purement sauté.
POETRY_ODOO_PATH=${VENV_ODOO_PATH}/bin/poetry

# Mode non interactif : git et pip ne demandent rien, poetry non plus
# (POETRY_INTERACTION ci-dessous). Voir lib_non_interactive.sh.
. ./script/install/lib_non_interactive.sh
el_non_interactive_env

# Choix pip/uv : un seul endroit décide, comme pour mise/pyenv.
# shellcheck source=script/install/lib_pip_provider.sh
. ./script/install/lib_pip_provider.sh
# Bornage des compilations : voir el_build_limit_jobs.
. ./script/install/S390x/lib_lowmem.sh
export WITH_POETRY_INSTALLATION=1

# Verbosité de l'installation Poetry. Le défaut ne passe pas « -q » : dans
# Cleo, le mode silencieux coupe AUSSI la sortie d'erreur — « poetry -q
# commande-inexistante » rend 1 sans imprimer un caractère, quand la même sans
# « -q » nomme le problème. Avec « -q », un échec serait parfaitement muet.
# La verbosité par défaut de Poetry tient en une ligne par paquet.
if [[ "${EL_VERBOSE:-0}" == "1" ]]; then
    POETRY_VERBOSE="-vvv"
else
    POETRY_VERBOSE=""
fi
# Mode non interactif : --no-interaction pour chaque poetry install, rejeu
# compris. Une option, et non POETRY_NO_INTERACTION : poetry ne lit pas
# cette variable.
POETRY_INTERACTION=""
el_non_interactive && POETRY_INTERACTION="--no-interaction"

# EL_PHASE controls which steps to execute.  Used by install_locally_dev.sh
# for parallel installation — do not set manually unless you know what you do.
#   all    (default) – full install: setup + poetry phases
#   setup             – prereqs only: venvs, pip-erplibre, git-repo
#   poetry            – python packages: poetry install + post-install
EL_PHASE=${EL_PHASE:-all}

# ── Setup phase (venvs + pip-erplibre + git-repo) ────────────────────────────
if [[ "${EL_PHASE}" != "poetry" ]]; then
    ./script/generate_config.sh

    # Generate empty addons if missing
    path_addons_addons="./odoo${EL_ODOO_VERSION}/addons/addons"
    if [[ ! -d "${path_addons_addons}" ]]; then
        mkdir -p "${path_addons_addons}"
    fi

    if [[ ! -n "${DOCKER_BUILD}" ]]; then
        # Sur s390x, pip compile ce qui n'a pas de roue : on vérifie qu'il en
        # a les moyens AVANT les venvs, comme install_erplibre.sh. Ce chemin
        # crée le même venv d'outillage sans passer par lui.
        if [ "$(uname -m)" = "s390x" ]; then
            . ./script/install/S390x/build_check.sh
        fi
        # Install ERPLibre venv
        echo -e "Install ${VENV_ERPLIBRE_PATH} with ${EL_PYTHON_ERPLIBRE_VERSION}"
        # Le code de retour n'était PAS regardé : quand l'interpréteur ne
        # pouvait pas être obtenu, le script continuait, et tout ce qui suit
        # échouait à son tour sur un venv inexistant. Le log devenait une
        # cascade de « No such file or directory » répartie sur trois fichiers,
        # où la cause réelle — pas de compilateur C — se perdait tout en haut.
        if ! ./script/install/install_venv.sh "ERPLibre" "${VENV_ERPLIBRE_PATH}" "${EL_PYTHON_ERPLIBRE_VERSION}"; then
            echo "Echec de creation de ${VENV_ERPLIBRE_PATH}, arret."
            exit 1
        fi
        # Install Odoo venv
        echo -e "Install ${VENV_ODOO_PATH} with ${EL_PYTHON_ODOO_VERSION}"
        if ! ./script/install/install_venv.sh "Odoo" "${VENV_ODOO_PATH}" "${EL_PYTHON_ODOO_VERSION}"; then
            echo "Echec de creation de ${VENV_ODOO_PATH}, arret."
            exit 1
        fi
    else
        mkdir .venv
    fi

    source ./${VENV_ERPLIBRE_PATH}/bin/activate
    echo -e "Upgrade pip to ${VENV_ERPLIBRE_PATH}"
    pip install --upgrade pip
    el_pip_install "${VENV_ERPLIBRE_PATH}" \
      -r requirement/erplibre_require-ments.txt

    ./script/install/install_git_repo.sh
fi

# ── Poetry phase (install python packages + post-install) ────────────────────
if [[ "${EL_PHASE}" != "setup" ]]; then
    source ${VENV_ODOO_PATH}/bin/activate
    echo -e "Upgrade pip to ${VENV_ODOO_PATH}"
    pip install --upgrade pip

    echo -e "\n---- Installing poetry dependency ----"

    if [[ -z "${EL_POETRY_VERSION}" ]]; then
        echo -e "${Red}Error${Color_Off} missing poetry version, please check file .poetry-version"
        cat .poetry-version
        ls -la
        exit 1
    fi

    # s390x UNIQUEMENT — la borne ci-dessous ne doit toucher aucune autre
    # architecture, et le test d'architecture vient donc en premier.
    #
    # Poetry tire keyring, donc SecretStorage, donc cryptography, dont la
    # DERNIÈRE version : rien ne la borne à cette étape. Partout ailleurs c'est
    # sans conséquence, pip y pose une roue manylinux qui embarque son propre
    # OpenSSL en statique — vérifié, la 50.0.0 en publie pour x86_64, aarch64,
    # ppc64le et armv7l. s390x est la SEULE sans roue : elle compile, contre
    # l'OpenSSL du système.
    #
    # Or cryptography 47 a retiré le support d'OpenSSL 1.1.1 — vérifié version
    # par version, les gardes « CRYPTOGRAPHY_OPENSSL_300_OR_GREATER » de
    # fips.rs disparaissent entre la 46 et la 47 — et Ubuntu 20.04 livre
    # 1.1.1f. D'où « EVP_default_properties_is_fips_enabled not found in ffi ».
    # Sur s390x en 22.04 et au-delà, OpenSSL est en 3.x : aucune borne.
    PIP_CONSTRAINT_CRYPTO=""
    if [[ "$(uname -m)" == "s390x" ]]; then
        OPENSSL_VER="$(pkg-config --modversion openssl 2>/dev/null \
            || openssl version 2>/dev/null | awk '{print $2}')"
        case "${OPENSSL_VER}" in
            3.* | 4.*) ;;
            "") echo "s390x : version d'OpenSSL indeterminee, aucune borne." ;;
            *)
                echo "s390x, OpenSSL ${OPENSSL_VER} < 3 : cryptography borne a <47 pour poetry."
                PIP_CONSTRAINT_CRYPTO="cryptography<47"
                ;;
        esac
    fi

    # Le garde ne couvre QUE l'amorçage de Poetry. « poetry install » doit
    # rejouer à chaque fois : c'est lui qui applique un lock régénéré par
    # « make poetry_update ». L'englober rendrait la mise à jour sans effet
    # dès la seconde installation.
    # Un venv bâti avant un changement de .poetry-version garde son Poetry :
    # la version installée doit être celle que le checkout demande, sinon
    # « poetry install » tourne avec l'ancien et réécrit le lock à sa façon.
    poetry_installe=""
    if [[ -x "${POETRY_ODOO_PATH}" ]]; then
        poetry_installe="$("${VENV_ODOO_PATH}/bin/python" -m pip show poetry \
            2> /dev/null | awk '/^Version:/ {print $2}')"
    fi
    if [[ "${poetry_installe}" != "${EL_POETRY_VERSION}" ]]; then
        echo -e "Install Poetry ${EL_POETRY_VERSION} ${POETRY_ODOO_PATH}${poetry_installe:+ (was ${poetry_installe})}"
        el_pip_install "${VENV_ODOO_PATH}" \
          ${PIP_CONSTRAINT_CRYPTO} "poetry==${EL_POETRY_VERSION}"
    fi
    # Chemin EXPLICITE, jamais le « poetry » du PATH. Le script active pourtant
    # le bon venv juste avant, mais poetry.toml porte « virtualenvs.create =
    # false » : hors activation, Poetry installe dans l'interpréteur de BASE.
    # Vérifié à la dure sur une VM — 772 paquets posés dans le CPython de mise,
    # invisibles du venv qui a « include-system-site-packages = false », et
    # promis à polluer tout autre venv bâti sur le même interpréteur.
    if [[ ! -x "${POETRY_ODOO_PATH}" ]]; then
        echo "Poetry introuvable a ${POETRY_ODOO_PATH}, arret."
        exit 1
    fi
    # Là où rien n'a de roue, « poetry install » COMPILE des centaines de
    # paquets, et le moteur de build de chacun lance nproc tâches en
    # parallèle. cc1plus demande jusqu'à 2,5 Gio pour un seul fichier de
    # matplotlib : six cœurs épuisent 8 Gio, et le noyau tue le compilateur
    # sans jamais nommer la mémoire. On borne d'après la mémoire disponible.
    if [[ "$(uname -m)" == "s390x" ]]; then
        el_build_limit_jobs
        # PyNaCl n'a pas de roue s390x : PyPI n'en publie que pour x86_64 et
        # aarch64. Son sdist compile donc une copie embarquée de libsodium
        # 1.0.20, et son setup.py enchaîne OBLIGATOIREMENT « make check »
        # dessus. Le test kdf_hkdf y sort en ERREUR sur cette architecture —
        # 80 tests, un seul fautif — make rend 1, et l'installation s'arrête.
        # SODIUM_INSTALL=system saute tout ce build et lie l'extension au
        # libsodium de la distribution, dont la 1.0.22 passe ses 101 tests.
        #
        # Conditionné à une bibliothèque d'au moins 1.0.19 : PyNaCl 1.6 appelle
        # les fonctions AEGIS, apparues dans cette version, et sa compilation
        # échoue contre une plus ancienne (« implicit declaration of function
        # crypto_aead_aegis256_* »). Sous ce seuil, ou sans bibliothèque, la
        # copie embarquée reste le repli ; son « make check » ne tombe pas sur
        # toutes les distributions s390x.
        if pkg-config --atleast-version=1.0.19 libsodium 2> /dev/null; then
            export SODIUM_INSTALL=system
            echo "  PyNaCl : lié au libsodium du système."
        else
            echo "  libsodium absent ou antérieur à 1.0.19 :" \
                "PyNaCl bâtira sa copie embarquée." >&2
        fi
        # grpcio n'a pas de roue s390x non plus, et la BoringSSL qu'il
        # embarque ne connaît pas cette architecture : sa compilation s'arrête
        # sur « #error "Unknown target CPU" ». Le lier à l'OpenSSL de la
        # distribution, dont les en-têtes viennent de libssl-dev, contourne
        # BoringSSL entièrement.
        export GRPC_PYTHON_BUILD_SYSTEM_OPENSSL=1
    fi
    "${POETRY_ODOO_PATH}" --version
    # To fix keyring problem when installation is blocked, use
    export PYTHON_KEYRING_BACKEND=keyring.backends.null.Keyring
    # pykcs11 — tiré par endesive, donc présent dans les locks 14, 15 et 17 —
    # ne livre AUCUN wrapper pré-généré dans son sdist : SWIG tourne à CHAQUE
    # installation. Et ce n'est pas le SWIG du système qui tourne : le
    # « requires = ["setuptools", "swig"] » de pykcs11 n'est pas borné, donc
    # Poetry télécharge la DERNIÈRE version publiée sur PyPI.
    #
    # Or SWIG a retiré en 4.3 les alias Python 2 que ses versions antérieures
    # écrivaient dans le code généré (PyInt_FromLong, PyString_Check…), et le
    # typemap CK_RV de pykcs11 en utilise un : « ‘PyInt_FromLong’ was not
    # declared in this scope », et l'installation s'arrête. Aucune sonde
    # locale ne peut le prévoir — le SWIG qui tourne est choisi au moment du
    # build, pas ici.
    #
    # swig_compat.h redonne l'alias, inclus de force dans chaque compilation.
    # Un fichier et non un « -D » : voir l'en-tête, qui dit pourquoi les
    # parenthèses d'un -D cassent tout paquet bâti par autotools.
    #
    # CPPFLAGS et non CFLAGS : un .cpp passe par « compiler_so_cxx », qui lit
    # CXXFLAGS et CPPFLAGS — CFLAGS ne l'atteint JAMAIS (setuptools 84).
    #
    # Les outils qui lisent CPPFLAGS le découpent aux espaces en honorant les
    # guillemets (setuptools, shlex, le shell d'un Makefile). Un chemin qui
    # porte une espace est donc entouré de guillemets simples ; sans espace,
    # il reste nu, pour l'outil qui ne retirerait pas les guillemets.
    swig_compat="${PWD}/script/install/swig_compat.h"
    case "${swig_compat}" in
        *[[:space:]]*) swig_compat="'${swig_compat}'" ;;
    esac
    export CPPFLAGS="${CPPFLAGS:+${CPPFLAGS} }-include ${swig_compat}"
    # « poetry install » reste à Poetry : uv ne lit pas poetry.lock
    # (astral-sh/uv#1804, « not planned ») et Poetry 2 n'a plus « export ».
    if [[ ${WITH_POETRY_INSTALLATION} -ne 0 ]]; then
        # Les dépendances que Poetry a amenées dans ce venv, alignées sur le
        # verrou AVANT l'installation : sans quoi Poetry les remplace pendant
        # qu'il s'en sert pour compiler. Voir script/poetry/poetry_lock_align.py.
        contraintes_verrou="$(mktemp)"
        a_aligner="$("${VENV_ODOO_PATH}/bin/python" -m pip list \
            --format=freeze 2> /dev/null \
            | "./${VENV_ERPLIBRE_PATH}/bin/python" \
                ./script/poetry/poetry_lock_align.py \
                --contraintes "${contraintes_verrou}" poetry.lock)"
        if [[ -n "${a_aligner}" ]]; then
            echo "Alignement sur poetry.lock :" ${a_aligner}
            # Les dépendances des paquets alignés suivent, contraintes aux
            # versions du verrou : virtualenv 21 réclame python-discovery,
            # que virtualenv 20 n'avait pas. Le verrou peut dépasser la borne
            # que Poetry déclare pour ses propres dépendances — virtualenv 21
            # contre « <21 » — et pip le signalerait en « ERROR », alors que
            # « poetry install » aboutit de toute façon à cet état.
            # shellcheck disable=SC2086
            "${VENV_ODOO_PATH}/bin/python" -m pip install -q \
                --no-warn-conflicts -c "${contraintes_verrou}" ${a_aligner} \
                || echo "Alignement incomplet : poetry install s'en chargera."
        fi
        # Une dépendance ABSENTE d'un paquet déjà aligné — venv laissé
        # incomplet par une installation interrompue — bloquerait Poetry dès
        # sa première compilation isolée. « pip check » la nomme ; seules
        # celles que le verrou épingle sont posées, à sa version.
        manquantes="$("${VENV_ODOO_PATH}/bin/python" -m pip check 2> /dev/null \
            | awk '/which is not installed/ {sub(/,$/, "", $4); print $4}' \
            | sort -u | grep -ixF -f <(cut -d= -f1 "${contraintes_verrou}"))"
        if [[ -n "${manquantes}" ]]; then
            echo "Dependances absentes, posees depuis poetry.lock :" ${manquantes}
            # shellcheck disable=SC2086
            "${VENV_ODOO_PATH}/bin/python" -m pip install -q \
                --no-warn-conflicts -c "${contraintes_verrou}" ${manquantes} \
                || echo "Dependances incompletes : poetry install s'en chargera."
        fi
        rm -f "${contraintes_verrou}"
        # shellcheck disable=SC2086
        "${POETRY_ODOO_PATH}" install --no-root ${POETRY_VERBOSE} ${POETRY_INTERACTION}
        retVal=$?
        if [[ $retVal -ne 0 ]]; then
            echo "Poetry installation error with status ${retVal}"
            # Un rejeu, parce qu'une partie des échecs sont des aléas de
            # téléchargement : le lock est figé, rien ne dépend de l'instant.
            # « -vvv » est le SEUL niveau où Poetry montre la sortie des
            # sous-processus (git clone, build pip), donc l'erreur réelle.
            #
            # Le « exit 1 » était INCONDITIONNEL : un rejeu réussi laissait une
            # installation complète... et la déclarait quand même en échec.
            # C'est ce qui a arrêté openSUSE Leap 16 sur un pdfminer-six posé
            # correctement au second essai.
            echo "---- Poetry: rejeu -vvv (diagnostic et seconde chance) ----"
            # shellcheck disable=SC2086
            if "${POETRY_ODOO_PATH}" install --no-root -vvv ${POETRY_INTERACTION} 2>&1; then
                echo "Le rejeu a REUSSI : le premier echec etait transitoire."
            else
                exit 1
            fi
        fi
    fi

    # Delete artifacts created by pip, cause error in next "poetry install"
    rm -rf artifacts

    # Link for dev tools into Odoo
    echo -e "\n---- Add link dependency in site-packages of Python ----"
    # TODO this link can break, the symbolic link is maybe not created
    ln -fs "${EL_HOME_ODOO}/odoo" "${EL_HOME}/${VENV_ODOO_PATH}/lib/python${PYTHON_VERSION_MAJOR}/site-packages/"

    # Force to return to erplibre source
    source ./${VENV_ERPLIBRE_PATH}/bin/activate

    # Add trace of installation
    LINE_TO_ADD="odoo${EL_ODOO_VERSION}"
    mkdir -p "$(dirname "$FILE_INSTALLATION_VERSION")"
    touch "$FILE_INSTALLATION_VERSION"
    if ! grep -qxF "$LINE_TO_ADD" "$FILE_INSTALLATION_VERSION"; then
        echo "$LINE_TO_ADD" >> "$FILE_INSTALLATION_VERSION"
    fi
fi
