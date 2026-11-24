#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""`closed_after` : une aide des tests de questions, pas un fichier de tests.

Le lanceur unitaire ne collecte que `test/test_*.py` : sans ce préfixe, ce
module n'est qu'importé par les fichiers de tests qui en ont besoin.
"""

import contextlib


@contextlib.contextmanager
def closed_after(count):
    """Une entrée fermée bornée pour le port scripté : ses `count`
    premières questions lèvent EOFError, comme Ctrl+D, la suivante
    AssertionError. Une question qui revient sans fin fait échouer le test
    au lieu de le bloquer."""
    from unittest import mock

    from script.todo.ui.port import ScriptedPort

    original, asked = ScriptedPort._answer, []

    def answer(port, message):
        asked.append(message)
        if len(asked) > count:
            raise AssertionError("the question keeps coming back")
        return original(port, message)

    with mock.patch.object(ScriptedPort, "_answer", answer):
        yield
