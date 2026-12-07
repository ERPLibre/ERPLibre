#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le rapport des usages Gradle dépréciés du projet Android de
l'application mobile, vu du TODO : sa ligne de commande et le décompte de
sa sortie.

`./gradlew help --warning-mode all`, lancé dans `android/` du dépôt de
l'application, ne fait que la phase de configuration : il évalue chaque
script de build, ceux des plugins sous `node_modules/` compris, et ne
compile rien. Chaque usage déprécié qu'il rencontre dans un script est
précédé d'une ligne qui le situe :

    Build file '<chemin>/build.gradle': line 12

`Settings file` et `Script` (un fichier tiré par `apply from:`) suivent la
même forme. Un usage venu du code compilé d'un plugin n'a pas cette ligne
et n'entre donc pas dans le décompte.

Le module ne contient aucune phrase affichée : le menu (mobile_menu)
traduit et affiche.
"""

import collections
import os
import re
from pathlib import Path

from script.todo import mobile_uia

#: Le projet Android, relatif au dépôt de l'application.
ANDROID = Path("android")

#: La commande, lancée depuis le projet Android.
ARGV = ("./gradlew", "help", "--warning-mode", "all")

#: La ligne qui situe un usage déprécié : le fichier, puis le numéro.
EMPLACEMENT = re.compile(
    r"^(?:Build file|Settings file|Script) '(?P<fichier>[^']+)': "
    r"line (?P<ligne>\d+)\s*$"
)


def android_dir(racine):
    """Le projet Android de l'application mobile sous `racine`."""
    return mobile_uia.app_dir(racine) / ANDROID


def gradlew(racine):
    """Le chemin de gradlew, ou None quand le projet Android ne le porte
    pas (application absente)."""
    chemin = android_dir(racine) / "gradlew"
    return chemin if chemin.is_file() else None


def by_file(lignes, base):
    """Les usages situés dans `lignes`, comptés par fichier : liste de
    (chemin, nombre), le plus fréquent d'abord, puis par chemin.

    Un chemin sous `base` est rendu relatif à `base` ; un autre reste tel
    que Gradle l'écrit, normalisé (`..` résolus). Les deux côtés sont
    comparés par leur chemin réel : Gradle écrit des chemins canoniques,
    et `base` peut passer par un lien symbolique."""
    base = os.path.realpath(str(base))
    compte = collections.Counter()
    for ligne in lignes:
        trouve = EMPLACEMENT.match(ligne.strip())
        if not trouve:
            continue
        fichier = os.path.normpath(trouve["fichier"])
        if os.path.isabs(fichier):
            fichier = os.path.realpath(fichier)
        if os.path.isabs(fichier) and (
            fichier == base or fichier.startswith(base + os.sep)
        ):
            fichier = os.path.relpath(fichier, base)
        compte[fichier] += 1
    return sorted(compte.items(), key=lambda paire: (-paire[1], paire[0]))
