#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Historique des installations QEMU d'un fichier de tests : temporaire.

Le moniteur d'installation lit et écrit son historique de durées dans le
`.venv.erplibre` du dépôt. Un test qui ouvre le moniteur y ajouterait ses
installations fictives, qui faussent les moyennes et l'ETA réelles.

Un fichier de tests qui ouvre le moniteur importe les deux points d'entrée
de module :

    from historique_qemu_isole import setUpModule, tearDownModule  # noqa

`setUpModule` crée un répertoire temporaire et y dirige
`EL_QEMU_STATS_FILE`, que le moniteur lit à chaque accès à l'historique :
la redirection vaut donc pour toute copie importée du module comme pour un
moniteur lancé en sous-processus. `tearDownModule` rend la variable telle
qu'elle était et supprime le répertoire.
"""

import os
import shutil
import tempfile

VARIABLE = "EL_QEMU_STATS_FILE"

_etat = {}


def setUpModule():
    repertoire = tempfile.mkdtemp(prefix="historique_qemu_")
    _etat["repertoire"] = repertoire
    _etat["avant"] = os.environ.get(VARIABLE)
    os.environ[VARIABLE] = os.path.join(repertoire, "qemu_install_stats.json")


def tearDownModule():
    avant = _etat.pop("avant", None)
    if avant is None:
        os.environ.pop(VARIABLE, None)
    else:
        os.environ[VARIABLE] = avant
    repertoire = _etat.pop("repertoire", None)
    if repertoire:
        shutil.rmtree(repertoire, ignore_errors=True)
