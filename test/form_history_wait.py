#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Attente du minuteur d'historique des formulaires, sans course à l'horloge.

Le minuteur d'historique tire SETTLE_DELAY après le dernier message du
formulaire. Sous charge, la boucle d'événements le sert plus tard, jamais
plus tôt : une pause fixe suivie d'une assertion échoue alors sans défaut du
code. attendre_silence garde la pause, puis attend que le minuteur ait tiré,
au plus LIMITE_S secondes.

Sans préfixe `test_`, le lanceur unitaire ne le prend pas pour un fichier
de tests.
"""

from script.todo.deploy_form_history import SETTLE_DELAY

LIMITE_S = 5.0
PAS_S = 0.05


async def attendre_silence(app, pilote, marge=0.3):
    """Pause de SETTLE_DELAY + `marge`, puis jusqu'à ce que le minuteur
    d'historique de `app` ait tiré ; AssertionError passé LIMITE_S.

    _hist_settle remet `_hist_timer` à None en tirant : tant qu'il vaut
    autre chose, un relevé est encore en attente."""
    await pilote.pause(SETTLE_DELAY + marge)
    attendu = 0.0
    while app._hist_timer is not None:
        if attendu >= LIMITE_S:
            raise AssertionError(
                f"le minuteur d'historique n'a pas tiré en {LIMITE_S} s"
            )
        await pilote.pause(PAS_S)
        attendu += PAS_S
