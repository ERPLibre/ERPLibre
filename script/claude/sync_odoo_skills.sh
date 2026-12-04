#!/usr/bin/env bash
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Installe localement les skills d'agent d'Odoo (« skills/ » du dépôt odoo/odoo)
# dans « .claude/skills/odoo-* », au commit noté dans conf/odoo_skills/UPSTREAM.
#
# Usage :
#   sync_odoo_skills.sh                 installe le commit noté
#   sync_odoo_skills.sh --if-needed     idem, seulement si une skill manque ou diffère
#   sync_odoo_skills.sh --hook          --if-needed pour le hook SessionStart
#   sync_odoo_skills.sh --status        l'état de la copie installée, sans réseau
#   sync_odoo_skills.sh --check         résumé de ce qui a changé en amont, renvois
#                                       des ERPLIBRE.md sans cible ; le diff complet
#                                       va dans un fichier du cache, rien d'autre
#                                       n'est écrit
#   sync_odoo_skills.sh --upgrade       note la tête de la branche suivie, et l'installe
#   sync_odoo_skills.sh --upgrade --ref <branche ou SHA complet>
#
# Le texte d'Odoo n'est jamais versionné dans ERPLibre : .gitignore exclut le
# contenu de .claude/skills/odoo-*, sauf les ERPLIBRE.md, écrits par ERPLibre,
# et chaque installation pose la même exclusion dans .git/info/exclude, qui
# vaut sur toutes les branches. Chaque installation ajoute deux textes
# d'ERPLibre (odoo_skills_encart.py) : l'encart conf/odoo_skills/encart.md,
# qui renvoie à ERPLIBRE.md, et la phrase de portée de
# conf/odoo_skills/portee.tsv au bout de la description.
#
# Un clone partiel (--filter=blob:none, sparse « /skills/ », profondeur 1) ne
# rapatrie que les arbres et les blobs de skills/ : environ 8 Mo, une seconde.
# Toutes les skills se montent à part avant de toucher à la copie installée.
# Le remplacement ne touche jamais un ERPLIBRE.md, ignore INT, TERM et HUP, et
# écrit le marqueur de chaque skill en dernier : une skill interrompue n'a pas
# de marqueur, et la prochaine installation la refait.
#
# Les renvois des ERPLIBRE.md aux sections d'Odoo se vérifient par
# odoo_skills_renvois.py : contre la copie installée pour --status, contre la
# cible pour --check et --upgrade.
#
# Codes de retour : 0 ; 1 pour un échec (réseau, verrou, UPSTREAM mal formé,
# skill absente en amont, SKILL.md de forme inattendue) ; 2 pour un usage
# invalide. --status rend 0 si tout est installé au commit noté et chaque
# renvoi a sa cible, 1 si une skill manque ou porte un autre commit, 3 si
# seuls des renvois sont sans cible. --hook rend toujours 0 et ne parle que s'il installe ou échoue,
# par un « systemMessage » JSON d'une ligne qui porte la cause.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CONF="${ROOT}/conf/odoo_skills"
DEST="${ROOT}/.claude/skills"
UPSTREAM_FILE="${CONF}/UPSTREAM"
ENCART="${CONF}/encart.md"
PORTEE="${CONF}/portee.tsv"
COMPLETER="${ROOT}/script/claude/odoo_skills_encart.py"
RENVOIS="${ROOT}/script/claude/odoo_skills_renvois.py"
# odoo-git y est : elle porte les conventions de commit des dépôts Odoo et OCA,
# et sa phrase de portée la limite à ces dépôts ; odoo-stable-policy aussi,
# dont l'ERPLIBRE.md applique la politique d'une version publiée selon la
# classe du dépôt. Une skill apparue en amont ne s'installe pas d'office : elle
# peut contredire une règle d'ERPLibre.
SKILLS=(odoo-guidelines odoo-web-guidelines odoo-review odoo-security odoo-stable-policy odoo-git)
# Fichier local de chaque skill installée : le commit d'Odoo qu'elle porte.
MARQUEUR=".erplibre_commit"
# Fichiers d'ERPLibre dans un répertoire de skill : le remplacement n'y touche pas.
LOCAL_FILES=(ERPLIBRE.md)
EXCLUSIONS=(".claude/skills/odoo-*/*" "!.claude/skills/odoo-*/ERPLIBRE.md")
# --hook borne tout le travail sous le délai de 90 s que .claude/settings.json
# lui donne, pour que son message sorte avant que Claude Code ne le coupe.
DELAI_HOOK=80
DELAI_VERROU="${ODOO_SKILLS_DELAI_VERROU:-30}"
DELAI_RESEAU="${ODOO_SKILLS_DELAI_RESEAU:-45}"

# Lance « $2… » sous une borne de $1 secondes quand timeout existe.
borne() {
    local secondes="$1"
    shift
    if command -v timeout >/dev/null 2>&1; then
        timeout "${secondes}" "$@"
    else
        "$@"
    fi
}

usage_invalide() {
    echo "$1" >&2
    exit 2
}

MODE="install"
REF=""
while [ $# -gt 0 ]; do
    case "$1" in
    --check) MODE="check" ;;
    --if-needed) MODE="if-needed" ;;
    --hook) MODE="hook" ;;
    --status) MODE="status" ;;
    --upgrade) MODE="upgrade" ;;
    --ref)
        [ $# -ge 2 ] && [ -n "$2" ] || usage_invalide "--ref attend une branche ou un SHA complet."
        REF="$2"
        shift
        ;;
    -h | --help)
        sed -n '5,18p' "$0" | sed 's/^# \{0,1\}//'
        exit 0
        ;;
    *) usage_invalide "Option inconnue : $1" ;;
    esac
    shift
done
if [ -n "${REF}" ]; then
    case "${MODE}" in
    upgrade | check) ;;
    *) usage_invalide "--ref ne vaut qu'avec --upgrade ou --check." ;;
    esac
    # Un serveur git ne résout pas un SHA abrégé dans un fetch.
    if [[ "${REF}" =~ ^[0-9a-f]{7,39}$ ]]; then
        usage_invalide "--ref ${REF} : donner le SHA complet (40 caractères)."
    fi
    if ! [[ "${REF}" =~ ^[0-9a-f]{40}$ ]] && ! git check-ref-format --branch "${REF}" >/dev/null 2>&1; then
        usage_invalide "--ref ${REF} : ni un SHA complet ni un nom de branche valide."
    fi
fi

# Le message du hook : un objet JSON d'une ligne, échappé à la main pour ne
# dépendre d'aucun interpréteur.
message_hook() {
    local texte="$1"
    texte="${texte//\\/\\\\}"
    texte="${texte//\"/\\\"}"
    texte="${texte//$'\n'/ }"
    texte="${texte//$'\r'/ }"
    texte="${texte//$'\t'/ }"
    printf '{"systemMessage": "%s"}\n' "${texte}"
}

# UPSTREAM : lignes « clé=valeur » (repository, branch, commit, date), une
# seule par clé, commit en SHA complet. Rend 1, la cause sur stderr, sinon.
upstream_get() {
    sed -n "s/^$1=//p" "${UPSTREAM_FILE}" | tr -d '\r'
}
lire_upstream() {
    if [ ! -r "${UPSTREAM_FILE}" ]; then
        echo "${UPSTREAM_FILE#"${ROOT}"/} est introuvable." >&2
        return 1
    fi
    local cle
    for cle in repository branch commit date; do
        if [ "$(upstream_get "${cle}" | wc -l)" -ne 1 ]; then
            echo "${UPSTREAM_FILE#"${ROOT}"/} mal formé : une ligne ${cle}= attendue." >&2
            return 1
        fi
    done
    REPOSITORY="$(upstream_get repository)"
    BRANCH="$(upstream_get branch)"
    PINNED="$(upstream_get commit)"
    DATE_NOTEE="$(upstream_get date)"
    if [ -z "${REPOSITORY}" ] || ! [[ "${PINNED}" =~ ^[0-9a-f]{40}$ ]]; then
        echo "${UPSTREAM_FILE#"${ROOT}"/} mal formé : repository= non vide et commit= en 40 hexadécimaux attendus." >&2
        return 1
    fi
}

# Vrai si chaque skill est installée au commit noté.
a_jour() {
    local skill
    for skill in "${SKILLS[@]}"; do
        [ -f "${DEST}/${skill}/SKILL.md" ] || return 1
        [ "$(cat "${DEST}/${skill}/${MARQUEUR}" 2>/dev/null)" = "${PINNED}" ] || return 1
    done
}

if [ "${MODE}" = "hook" ]; then
    set +e
    if ! erreur="$(lire_upstream 2>&1)"; then
        message_hook "Skills Odoo non installées : ${erreur}"
        exit 0
    fi
    lire_upstream
    a_jour && exit 0
    sortie="$(borne "${DELAI_HOOK}" bash "$0" --if-needed 2>&1)"
    code=$?
    if [ "${code}" -eq 0 ]; then
        message_hook "Skills Odoo installées au commit ${PINNED:0:8} (.claude/skills/odoo-*)."
    else
        cause="$(printf '%s\n' "${sortie}" | sed '/^[[:space:]]*$/d' | tail -n 1)"
        [ "${code}" -eq 124 ] && cause="délai de ${DELAI_HOOK} s dépassé (réseau lent ?)."
        message_hook "Skills Odoo non installées : ${cause} Relancer : script/claude/sync_odoo_skills.sh"
    fi
    exit 0
fi

lire_upstream || exit 1

if [ "${MODE}" = "status" ]; then
    manque=0
    for skill in "${SKILLS[@]}"; do
        porte="$(cat "${DEST}/${skill}/${MARQUEUR}" 2>/dev/null || true)"
        if [ ! -f "${DEST}/${skill}/SKILL.md" ] || [ -z "${porte}" ]; then
            echo "Non installée : ${skill}"
            manque=1
        elif [ "${porte}" != "${PINNED}" ]; then
            echo "Autre commit : ${skill} (${porte:0:8}, noté ${PINNED:0:8})"
            manque=1
        fi
    done
    if [ "${manque}" = 1 ]; then
        echo "Installer : script/claude/sync_odoo_skills.sh"
        exit 1
    fi
    if ! python3 "${RENVOIS}" "${DEST}" "${DEST}" "${SKILLS[@]}"; then
        echo "Renvois sans cible dans les ERPLIBRE.md : les accorder aux titres d'Odoo."
        exit 3
    fi
    echo "Skills Odoo installées au commit ${PINNED:0:8} (${DATE_NOTEE}) : ${SKILLS[*]}"
    exit 0
fi

SI_BESOIN=0
if [ "${MODE}" = "if-needed" ]; then
    a_jour && exit 0
    MODE="install"
    SI_BESOIN=1
fi

# Hors de /tmp, souvent un tmpfs à quota. Le verrou sert à tous les checkouts
# de l'utilisateur, l'installation étant brève : flock s'il connaît -w (pas
# celui de busybox), sinon un répertoire, dont la création est atomique (un verrou de plus de 10 min est
# celui d'un processus tué, et se reprend).
CACHE="${XDG_CACHE_HOME:-${HOME}/.cache}/erplibre"
mkdir -p "${CACHE}"
VERROU_REP=""
WORK=""
DIFF_COMPLET=""
nettoyer() {
    [ -n "${WORK}" ] && rm -rf "${WORK}"
    [ -n "${VERROU_REP}" ] && rmdir "${VERROU_REP}" 2>/dev/null
    return 0
}
trap nettoyer EXIT
if command -v flock >/dev/null 2>&1 && flock --help 2>&1 | grep -q -- "--timeout"; then
    exec 9>"${CACHE}/odoo_skills.lock"
    if ! flock -w "${DELAI_VERROU}" 9; then
        echo "Une autre installation des skills Odoo tient le verrou depuis plus de ${DELAI_VERROU} s." >&2
        exit 1
    fi
else
    attente=0
    until mkdir "${CACHE}/odoo_skills.lockdir" 2>/dev/null; do
        find "${CACHE}/odoo_skills.lockdir" -maxdepth 0 -mmin +10 -exec rmdir {} \; 2>/dev/null
        attente=$((attente + 1))
        if [ "${attente}" -gt "${DELAI_VERROU}" ]; then
            echo "Une autre installation des skills Odoo tient le verrou depuis plus de ${DELAI_VERROU} s." >&2
            exit 1
        fi
        sleep 1
    done
    VERROU_REP="${CACHE}/odoo_skills.lockdir"
fi
# Une installation concurrente a pu finir pendant l'attente.
if [ "${SI_BESOIN}" = 1 ] && a_jour; then
    exit 0
fi
WORK="$(mktemp -d "${CACHE}/odoo_skills.XXXXXX")"
SRC="${WORK}/odoo"

# Rapatrie <réf> dans SRC et l'extrait, réduit à skills/. Une branche comme un
# SHA complet passent par « fetch » : GitHub sert un commit par son SHA.
# L'extraction rapatrie les blobs en différé : elle a sa propre borne.
fetch_ref() {
    if ! borne "${DELAI_RESEAU}" git -C "${SRC}" fetch -q --depth 1 --filter=blob:none origin "$1" 2>"${WORK}/git.err" ||
        ! borne "${DELAI_RESEAU}" git -C "${SRC}" checkout -q FETCH_HEAD 2>>"${WORK}/git.err"; then
        sed 's/^/  /' "${WORK}/git.err" >&2
        echo "Le dépôt ${REPOSITORY} ne sert pas « $1 » dans les ${DELAI_RESEAU} s (réseau ?)." >&2
        exit 1
    fi
}
git init -q "${SRC}"
git -C "${SRC}" remote add origin "${REPOSITORY}"
git -C "${SRC}" sparse-checkout set --no-cone /skills/

if [ "${MODE}" = "check" ] || [ "${MODE}" = "upgrade" ]; then
    TARGET="${REF:-${BRANCH}}"
    if [ "${TARGET}" != "${PINNED}" ]; then
        fetch_ref "${PINNED}"
    fi
    fetch_ref "${TARGET}"
    NEW="$(git -C "${SRC}" rev-parse HEAD)"
    NEW_DATE="$(git -C "${SRC}" log -1 --format=%cs HEAD)"
    echo "Noté   : ${PINNED}"
    echo "Amont  : ${NEW} (${TARGET}, ${NEW_DATE})"
    for dir in "${SRC}"/skills/*/; do
        name="$(basename "${dir}")"
        case " ${SKILLS[*]} " in
        *" ${name} "*) ;;
        *) echo "Nouvelle skill en amont, non installée : ${name}" ;;
        esac
    done
    if [ "${NEW}" = "${PINNED}" ]; then
        echo "Aucun changement en amont depuis le commit noté."
    elif git -C "${SRC}" diff --quiet "${PINNED}" "${NEW}" -- skills/; then
        echo "La branche a avancé, mais skills/ n'a pas changé."
    else
        echo
        git -C "${SRC}" --no-pager diff --stat "${PINNED}" "${NEW}" -- skills/
        if [ "${MODE}" = "check" ]; then
            # Le diff complet compte des milliers de lignes : il va dans un
            # fichier qui survit à l'exécution, le seul de son espèce.
            # Sans couleur ni outil externe, quelle que soit la configuration
            # git de l'utilisateur : le fichier se lit et s'applique tel quel.
            rm -f "${CACHE}"/odoo_skills_*.diff
            DIFF_COMPLET="${CACHE}/odoo_skills_${PINNED:0:8}_${NEW:0:8}.diff"
            git -C "${SRC}" --no-pager diff --no-color --no-ext-diff \
                "${PINNED}" "${NEW}" -- skills/ >"${DIFF_COMPLET}"
        fi
    fi
    echo
    if python3 "${RENVOIS}" "${SRC}/skills" "${DEST}" "${SKILLS[@]}" >"${WORK}/renvois"; then
        echo "Chaque renvoi des ERPLIBRE.md a sa cible en ${NEW:0:8}."
    else
        echo "Renvois des ERPLIBRE.md sans cible en ${NEW:0:8} :"
        sed 's/^/  /' "${WORK}/renvois"
    fi
    if [ "${MODE}" = "check" ]; then
        if [ -n "${DIFF_COMPLET}" ]; then
            # La première ligne porte le chemin tel quel, pour TODO ; la
            # seconde, une commande qui se colle dans un shell.
            echo
            echo "Diff complet ($(wc -l <"${DIFF_COMPLET}" | tr -d ' ') lignes) : ${DIFF_COMPLET}"
            printf 'Le lire : less %q\n' "${DIFF_COMPLET}"
        fi
        exit 0
    fi
    INSTALL="${NEW}"
else
    INSTALL="${PINNED}"
    NEW_DATE="${DATE_NOTEE}"
    fetch_ref "${INSTALL}"
fi

# Monte chaque skill à part, complétée, sans son marqueur.
STAGE="${WORK}/stage"
mkdir -p "${STAGE}"
for skill in "${SKILLS[@]}"; do
    if [ ! -f "${SRC}/skills/${skill}/SKILL.md" ]; then
        echo "Absente en amont : ${skill}. Retirer de SKILLS ou suivre le renommage. Rien n'a été modifié." >&2
        exit 1
    fi
    cp -r "${SRC}/skills/${skill}" "${STAGE}/${skill}"
    if ! cause="$(python3 "${COMPLETER}" "${STAGE}/${skill}" "${ENCART}" "${PORTEE}" "${INSTALL}" 2>&1)"; then
        echo "${skill} : ${cause:-python3 introuvable ?} Rien n'a été modifié." >&2
        exit 1
    fi
done

# L'exclusion de .git/info/exclude ne dépend d'aucune branche : le texte
# d'Odoo installé reste ignoré sur une branche dont le .gitignore ne l'a pas.
if exclude="$(git -C "${ROOT}" rev-parse --git-path info/exclude 2>/dev/null)"; then
    case "${exclude}" in /*) ;; *) exclude="${ROOT}/${exclude}" ;; esac
    mkdir -p "$(dirname "${exclude}")"
    for ligne in "${EXCLUSIONS[@]}"; do
        grep -qxF -- "${ligne}" "${exclude}" 2>/dev/null || printf '%s\n' "${ligne}" >>"${exclude}"
    done
fi

# Remplace la copie installée, skill par skill : le marqueur part d'abord et
# revient en dernier, les fichiers d'ERPLibre restent en place, et un fichier
# retiré en amont disparaît.
trap '' INT TERM HUP
mkdir -p "${DEST}"
garder=()
for local_file in "${LOCAL_FILES[@]}"; do
    garder+=(! -name "${local_file}")
done
for skill in "${SKILLS[@]}"; do
    mkdir -p "${DEST}/${skill}"
    rm -f "${DEST}/${skill}/${MARQUEUR}"
    find "${DEST}/${skill}" -mindepth 1 -maxdepth 1 "${garder[@]}" -exec rm -rf {} +
    cp -r "${STAGE}/${skill}/." "${DEST}/${skill}/"
    echo "${INSTALL}" >"${DEST}/${skill}/${MARQUEUR}"
done
trap - INT TERM HUP

if [ "${MODE}" = "upgrade" ]; then
    # Une branche passée à --ref devient la branche suivie ; un SHA, non. Le
    # fichier se récrit en entier, sans passer de valeur par une expression sed.
    suivie="${BRANCH}"
    if [ -n "${REF}" ] && ! [[ "${REF}" =~ ^[0-9a-f]{40}$ ]]; then
        suivie="${REF}"
    fi
    printf 'repository=%s\nbranch=%s\ncommit=%s\ndate=%s\n' \
        "${REPOSITORY}" "${suivie}" "${INSTALL}" "${NEW_DATE}" >"${WORK}/UPSTREAM"
    cp "${WORK}/UPSTREAM" "${UPSTREAM_FILE}"
    echo
    echo "Installé et noté : ${INSTALL}. Accorder chaque ERPLIBRE.md au diff"
    echo "amont (une règle nouvelle peut ne pas valoir pour Odoo <= 18) jusqu'à"
    echo "ce que --status rende 0, mettre à jour la Provenance de"
    echo "conf/odoo_skills/README.md, puis committer le tout avec UPSTREAM."
else
    echo "Skills Odoo installées au commit ${INSTALL} : ${SKILLS[*]}"
fi
