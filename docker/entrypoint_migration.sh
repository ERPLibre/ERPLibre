#!/usr/bin/env bash
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
#
# Entrypoint de l'image de migration (docker/Dockerfile.migration).
#
# Démarre les clusters PostgreSQL du système — le 18 où se restaurent les
# bases — puis lance la commande demandée dans le checkout, « bash » par
# défaut. Aucun système d'init ne tourne dans le conteneur : sans ce
# démarrage, rien n'écoute sur le socket que lit Odoo. Le cluster 16 de la
# migration n'en fait pas partie : migration_cluster.py le monte lui-même,
# sous private/, quand une migration le demande.
#
# Au démarrage d'un shell interactif, il dit aussi si la coupure réseau de
# la migration est possible ici : elle dépend des options de sécurité du
# conteneur et de l'hôte, que rien dans l'image ne peut corriger.

set -e

# pg_lsclusters -h : « version nom port état propriétaire données journal ».
while read -r version nom _port etat _reste; do
  if [[ "${etat}" != online* ]]; then
    sudo pg_ctlcluster "${version}" "${nom}" start
  fi
done < <(pg_lsclusters -h)

cd "${EL_HOME}"

if [ -t 1 ] && [ "$#" -eq 1 ] && [ "$1" = "bash" ]; then
  echo "ERPLibre migration image. Installed versions:"
  sed 's/^/  /' "${HOME}/erplibre_migration_versions.txt"
  echo "Backups, read-only: /backups"
  echo "Migrate: ./todo.sh, then Update > Upgrade Odoo - Migration Database."
  echo "Results and reports: private/migration/"
  # La même sonde que la migration : un espace sans réseau se crée-t-il ?
  if ! raison="$(./.venv.erplibre/bin/python -c '
import sys
sys.path.insert(0, "script/odoo/outbound_guard")
import netns
ok, raison = netns.available()
print(raison)
sys.exit(0 if ok else 1)
' 2>&1)"; then
    echo "⚠ The migration cannot cut Odoo's network here: ${raison}"
    echo "  Run with seccomp=unconfined and apparmor=unconfined (the compose"
    echo "  file does). On Ubuntu 23.10 and later, the host also needs"
    echo "  sysctl kernel.apparmor_restrict_unprivileged_userns=0."
  fi
fi

exec "$@"
