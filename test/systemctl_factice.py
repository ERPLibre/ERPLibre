#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Un systemctl d'hôte sans unité active, pour le shell destiné aux VM.

Certains tests jouent ici, dans un vrai shell, une commande écrite pour
tourner dans l'invité : elle interroge systemctl, qui répondrait alors pour
l'hôte. `env_systemctl_factice(dossier)` pose dans `dossier` un systemctl
où « is-active » rend 3 et « show » écrit « inactive », et rend un
environnement dont le PATH le place en tête :

    with tempfile.TemporaryDirectory() as dossier:
        subprocess.run(["sh", "-c", cmd], env=env_systemctl_factice(dossier))
"""

import os

SCRIPT = '#!/bin/sh\ncase "$1" in is-active) exit 3 ;; show) echo inactive ;; esac\n'


def env_systemctl_factice(dossier):
    chemin = os.path.join(dossier, "systemctl")
    with open(chemin, "w") as fichier:
        fichier.write(SCRIPT)
    os.chmod(chemin, 0o755)
    return dict(os.environ, PATH=dossier + os.pathsep + os.environ["PATH"])
