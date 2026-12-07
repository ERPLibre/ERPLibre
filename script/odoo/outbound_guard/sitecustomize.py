# -*- coding: utf-8 -*-
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Importé par Python au démarrage quand ce dossier est sur PYTHONPATH.

Le pilote de migration y place ce dossier et pose ERPLIBRE_OUTBOUND_GUARD :
chaque processus Python qu'il lance arme alors le verrou des envois (voir
erplibre_outbound_guard.py). Sans la variable, rien ne se passe. Une
erreur ici ne doit jamais empêcher un processus de démarrer.
"""

try:
    import erplibre_outbound_guard

    erplibre_outbound_guard.install()
except Exception:  # pragma: no cover - ne jamais bloquer le démarrage
    pass
