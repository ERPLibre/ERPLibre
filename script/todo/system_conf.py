#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Quels fichiers de configuration systemd fixent une clé, et dans quel ordre.

Le module lit sous une racine et ne modifie rien. Pour un fichier principal
(`systemd/user.conf`, `systemd/journald.conf`), il parcourt, dans l'ordre
d'application : `/etc/<principal>`, les drop-ins `<principal>.d/*.conf` de
`/usr/lib`, `/usr/local/lib`, `/etc` et `/run` triés par nom de fichier (à
nom égal, `/etc` masque `/run`, qui masque `/usr/local/lib`, qui masque
`/usr/lib`), puis, pour un utilisateur donné, `<utilisateur>/.config/
<principal>` et ses drop-ins. Le dernier fichier qui fixe la clé l'emporte.

Seules les lignes `Cle=valeur` non commentées de la section demandée comptent.
Le format est lu par un analyseur de lignes plutôt que par configparser : un
fichier peut porter une clé avant tout en-tête de section, et configparser
refuse alors le fichier entier. Une clé répétée dans un même fichier garde sa
dernière valeur.
"""

import os

# Du moins prioritaire au plus prioritaire : un nom présent dans plusieurs
# répertoires est lu dans le dernier.
_REPERTOIRES_DROPIN = ("/usr/lib", "/usr/local/lib", "/run", "/etc")


def _sous(racine, chemin):
    """`chemin` absolu, lu sous `racine`."""
    return os.path.join(racine, chemin.lstrip("/"))


def _lire_cle(chemin, section, cle):
    """La dernière valeur de `cle` sous `[section]` dans `chemin`, ou None
    si le fichier manque, est illisible ou ne fixe pas la clé."""
    try:
        with open(chemin, encoding="utf-8", errors="replace") as f:
            lignes = f.read().splitlines()
    except OSError:
        return None
    courante = None
    trouvee = None
    for brut in lignes:
        ligne = brut.strip()
        if not ligne or ligne[0] in "#;":
            continue
        if ligne.startswith("[") and ligne.endswith("]"):
            courante = ligne[1:-1].strip()
            continue
        nom, sep, valeur = ligne.partition("=")
        if sep and courante == section and nom.strip() == cle:
            trouvee = valeur.strip()
    return trouvee


def _dropins(repertoires):
    """Les fichiers `*.conf` des `repertoires` (du moins au plus prioritaire),
    triés par nom ; un nom déjà vu est remplacé par le plus prioritaire."""
    par_nom = {}
    for rep in repertoires:
        try:
            noms = os.listdir(rep)
        except OSError:
            continue
        for nom in noms:
            if nom.endswith(".conf"):
                par_nom[nom] = os.path.join(rep, nom)
    return [par_nom[nom] for nom in sorted(par_nom)]


def setters(racine, principal, section, cle, utilisateur=None):
    """Les fichiers qui fixent `cle` sous `[section]`, dans l'ordre
    d'application (le dernier l'emporte) : `[{"path", "value"}]`.

    `utilisateur` est le répertoire personnel dont `.config/<principal>` et
    ses drop-ins s'appliquent en dernier ; il est lu tel quel, hors `racine`.
    """
    fichiers = [_sous(racine, "/etc/" + principal)]
    fichiers += _dropins(
        [_sous(racine, r + "/" + principal + ".d") for r in _REPERTOIRES_DROPIN]
    )
    if utilisateur:
        base = os.path.join(utilisateur, ".config", principal)
        fichiers.append(base)
        fichiers += _dropins([base + ".d"])
    res = []
    for chemin in fichiers:
        valeur = _lire_cle(chemin, section, cle)
        if valeur is not None:
            res.append({"path": chemin, "value": valeur})
    return res


def valeur(setters):
    """La valeur du dernier fichier de `setters`, ou None s'il n'y en a pas.
    Une valeur vide, `Cle=`, remet la clé à son défaut : elle rend aussi
    None, comme une clé qu'aucun fichier ne fixe."""
    return (setters[-1]["value"] or None) if setters else None
