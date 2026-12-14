#!/usr/bin/env bash
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Fragment à sourcer : la garde de rétrécissement de Google Repo, que
# partagent l'installateur d'ERPLibre Home et script/manifest/
# update_manifest_*.sh.
#
# Tout repo sync, même limité à un chemin, supprime, .git compris, chaque
# chemin de .repo/project.list que le manifeste ne retient plus (les
# groupes comptent). Ses branches locales et ses commits non poussés
# partent avec lui ; seuls leurs objets restent sous
# .repo/project-objects/. Un manifeste qui ne nomme plus
# script/stream_deck/games, fusionné depuis un commit d'ERPLibre antérieur
# à son manifeste ou initialisé sans le groupe streamdeck, supprimerait
# ainsi les jeux. Sans project.list, aucun sync n'a eu lieu, et rien ne
# peut être supprimé.

# repo_shrink_paths RACINE COMMANDE_REPO… écrit, un par ligne, chaque
# chemin de RACINE/.repo/project.list encore sur le disque (un .git
# dedans) que « COMMANDE_REPO list -p --all », lancée depuis RACINE, ne
# nomme plus. Rend 0, ou 2 quand repo list échoue, sa sortie d'erreur
# passée telle quelle. Sans project.list, repo n'est pas appelé.
repo_shrink_paths() {
  local racine="$1" liste retenus chemin
  shift
  liste="${racine}/.repo/project.list"
  [ -f "${liste}" ] || return 0
  retenus="$(cd "${racine}" && "$@" list -p --all </dev/null)" || return 2
  while IFS= read -r chemin; do
    [ -n "${chemin}" ] || continue
    [ -e "${racine}/${chemin}/.git" ] || continue
    grep -qxF -- "${chemin}" <<<"${retenus}" && continue
    printf '%s\n' "${chemin}"
  done <"${liste}"
}

# manifest_shrink_guard COMMANDE_REPO… : la garde des update_manifest_*.sh,
# lancée depuis la racine après repo init, quand le manifeste est celui
# que le sync lira, et avant repo sync. Rend 0 quand le sync ne supprime
# rien ; sinon 1, après avoir nommé sur stderr chaque chemin et le
# remède : le mettre de côté, ou le supprimer s'il n'a rien à garder. Un
# repo list qui échoue rend 1 aussi : sans la liste, rien ne dit ce que le
# sync supprimerait.
manifest_shrink_guard() {
  local chemins
  if ! chemins="$(repo_shrink_paths . "$@")"; then
    echo "repo list failed: no repo sync, nothing tells what it would delete" >&2
    return 1
  fi
  [ -n "${chemins}" ] || return 0
  {
    echo "repo sync would delete these projects, no longer in the manifest,"
    echo "with their local branches and unpushed commits:"
    printf '%s\n' "${chemins}" | sed 's/^/  /'
    echo "Move each one aside, or delete it if nothing in it is needed,"
    echo "then run again."
  } >&2
  return 1
}
