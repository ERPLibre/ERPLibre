#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Menu Code › formatage complet d'un dépôt du manifeste local.

Le formatage courant est progressif : « make format » ne touche que les
fichiers modifiés. Cette commande pose la norme sur un dépôt ENTIER, ou sur
tous ceux du manifeste local, en une fois. Elle ne décide d'aucune norme :
script/maintenance/format_addon.py lit celle que chaque dépôt déclare.

Rien ne s'écrit sans un aperçu d'abord (« --explain --check » : la règle,
l'outil et chaque fichier qui changerait), puis une confirmation dont le
défaut est NON. Un dépôt qui ne déclare aucune norme n'en reçoit pas : la
règle 4 de format_addon.py n'y juge que les lignes modifiées.

Mixin de la classe TODO : ses méthodes vivent sur la même instance que
celles des autres fichiers, elles s'appellent donc par « self. ».
"""

import glob
import os
import shlex
import sys
import xml.etree.ElementTree as ET

new_path = os.path.normpath(os.path.join(os.path.dirname(__file__), "..", ".."))
sys.path.append(new_path)

from script.todo.git_repo_menu import choix_numeros  # noqa: E402
from script.todo.todo_i18n import t  # noqa: E402

RACINE = new_path

# Les manifestes locaux de repo : celui que la fusion des manifestes écrit,
# erplibre_manifest.xml, et ceux qu'on y ajoute à la main.
MANIFESTES_LOCAUX = os.path.join(".repo", "local_manifests")
# Relatifs à la racine, où le TODO lance ses commandes : la ligne affichée
# se recopie telle quelle dans un terminal ouvert au même endroit.
PYTHON_ERPLIBRE = "./.venv.erplibre/bin/python"
FORMAT_ADDON = "script/maintenance/format_addon.py"
# Le code de format_addon.py en --check quand un fichier changerait ; 0 dit
# que tout est déjà conforme, 2 un refus ou l'échec d'un outil.
CODE_A_REFORMATER = 1


def depots_du_manifeste_local(racine=RACINE):
    """(chemins, illisibles) des projets des manifestes locaux.

    `chemins` : le chemin de chaque projet, relatif à `racine`, dont le
    dossier existe, dans l'ordre des fichiers puis de leurs entrées. Les
    *.xml de .repo/local_manifests se lisent dans l'ordre alphabétique,
    celui où repo les charge ; un chemin déclaré deux fois ne compte qu'une
    fois, à son premier rang. Un projet sans « path » prend son « name »,
    comme dans git-repo. Le parseur XML écarte une entrée en commentaire.

    `illisibles` : les manifestes que le parseur refuse, relatifs à
    `racine`. Ils sont sautés : les dépôts des autres restent proposés.
    """
    chemins = []
    illisibles = []
    motif = os.path.join(racine, MANIFESTES_LOCAUX, "*.xml")
    for fichier in sorted(glob.glob(motif)):
        try:
            arbre = ET.parse(fichier).getroot()
        except (ET.ParseError, OSError):
            illisibles.append(os.path.relpath(fichier, racine))
            continue
        for projet in arbre.findall("project"):
            chemin = projet.get("path") or projet.get("name")
            if not chemin or chemin in chemins:
                continue
            if os.path.isdir(os.path.join(racine, chemin)):
                chemins.append(chemin)
    return chemins, illisibles


def commande_format(chemins, apercu=False):
    """L'argv de format_addon.py sur `chemins`.

    `apercu` ajoute « --explain --check » : format_addon.py dit alors, par
    unité, la règle, l'outil et la configuration retenus, puis chaque
    fichier qui changerait, sans rien écrire.
    """
    argv = [PYTHON_ERPLIBRE, FORMAT_ADDON]
    if apercu:
        argv += ["--explain", "--check"]
    return argv + list(chemins)


class FormatMenuMixin:
    def _code_format_depots(self):
        """Formate en entier les dépôts choisis du manifeste local.

        Un aperçu par dépôt d'abord : format_addon.py refuse tout un appel
        dès qu'un de ses chemins est refusé, et un dépôt refusé ne doit pas
        empêcher les autres. Seuls les dépôts dont l'aperçu annonce un
        changement sont formatés, en un appel, si la réponse est oui ; un
        aperçu qui finit sur un refus ou l'échec d'un outil le dit, et son
        dépôt est laissé tel quel.

        Un dépôt qui ne déclare aucune norme n'est jamais formaté en
        entier : la règle 4 de format_addon.py n'y juge que les lignes
        modifiées, et son aperçu compte les autres fichiers non examinés.

        Rend le code du formatage ; sans formatage, 0, ou le pire code des
        aperçus en échec ; None quand rien n'est lancé.
        """
        depots, illisibles = depots_du_manifeste_local(RACINE)
        for fichier in illisibles:
            print(f"⚠️  {t('Unreadable local manifest, skipped:')} {fichier}")
        if not depots:
            print(f"↩️  {t('No repository of the local manifests exists on disk.')}")
            return None
        print(f"🧹 {t('Repositories of the local manifests:')}")
        for i, chemin in enumerate(depots, 1):
            print(f"  [{i}] {chemin}")
        saisie = input(
            t("Numbers separated by commas, all for every one, Enter for none: ")
        ).strip()
        if not saisie:
            return None
        choisis = choix_numeros(saisie, depots)
        if not choisis:
            print(t("Command not found !"))
            return None

        print(f"🔎 {t('Preview: what would change, nothing is written.')}")
        codes = {
            chemin: self.execute.exec_command_live(
                shlex.join(commande_format([chemin], apercu=True)),
                source_erplibre=False,
                recap=False,
            )
            for chemin in choisis
        }
        a_formater = [c for c in choisis if codes[c] == CODE_A_REFORMATER]
        en_echec = [c for c in choisis if codes[c] not in (0, CODE_A_REFORMATER)]
        for chemin in en_echec:
            print(
                f"⚠️  {t('Preview of {depot} ended with code {code}: see the refusal or the failed tool above; it is left as is.').format(depot=chemin, code=codes[chemin])}"
            )
        if not a_formater:
            if en_echec:
                return max(codes[c] for c in en_echec)
            print(
                f"✅ {t('Nothing to format in what the norm of these repositories judges.')}"
            )
            print(
                f"   {t('A repository that declares no norm is judged on its modified lines only, never formatted whole.')}"
            )
            return 0
        print(f"🧹 {t('Would change:')} {', '.join(a_formater)}")
        if not self._is_yes(input(f"💬 {t('Format these repositories now? (y/N): ')}")):
            print(f"↩️  {t('Cancelled: nothing was written.')}")
            return None
        return self.execute.exec_command_live(
            shlex.join(commande_format(a_formater)), source_erplibre=False
        )
