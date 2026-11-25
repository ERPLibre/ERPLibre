#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le tableau de bord de la démonstration SMS : une étape qui veut le
terminal tourne la TUI suspendue, puis la pause du port rend la main au
tableau de bord, qui relit l'état.

L'état se lit dans un répertoire jetable ; l'étape est un double qui note
son appel, rien n'est lancé.
"""

import contextlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RACINE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RACINE))
sys.path.insert(0, str(RACINE / "test"))

from async_case import AsyncCase  # noqa: E402
from scripted_pause import assert_paused, ctrl_d_at_the_pause  # noqa: E402

from script.todo import ui  # noqa: E402
from script.todo.sms import menu as menu_mod  # noqa: E402
from script.todo.sms import spec as spec_mod  # noqa: E402
from script.todo.sms import tui  # noqa: E402
from script.todo.sms.steps import STEPS  # noqa: E402

# Le texte de la pause qui rend la main au tableau de bord.
BACK = {"en": "Back to the dashboard", "fr": "Retour au tableau de bord"}


class TestLaPauseRendLeTableauDeBord(AsyncCase):
    def setUp(self):
        coin = self.enterContext(tempfile.TemporaryDirectory())
        # L'état se lit sous BASE, fixé à l'import : ici, un répertoire
        # jetable plutôt que celui du dépôt.
        self.enterContext(mock.patch.object(spec_mod, "BASE", Path(coin)))
        # Chaque temps est noté dans l'ordre : l'étape, la pause du port,
        # la relecture ; `suspend` note ses deux bouts.
        self.order = []
        load, pause = spec_mod.load, ui.pause
        step = lambda *_a: self.order.append("step")  # noqa: E731
        paused = lambda *a: self.order.append("pause") or pause(*a)  # noqa: E731
        reload = lambda m: self.order.append("load") or load(m)  # noqa: E731
        self.enterContext(mock.patch.object(menu_mod, "_run_one", step))
        self.enterContext(mock.patch.object(ui, "pause", paused))
        self.enterContext(mock.patch.object(spec_mod, "load", reload))

    @contextlib.contextmanager
    def suspend(self):
        """Le terminal rendu, puis repris : chaque bout est noté."""
        self.order.append("suspend")
        yield
        self.order.append("resume")

    async def test_ctrl_d_at_the_pause_reloads_the_state(self):
        step = next(s for s in STEPS if s.id == "mobile")
        for lang, text in BACK.items():
            app = tui.run_sms_tui(None, run_app=False)
            app.suspend = self.suspend
            with self.subTest(lang=lang), ctrl_d_at_the_pause(lang) as port:
                async with app.run_test():
                    self.order.clear()
                    app._run_suspended(step, False)
                assert_paused(self, port, lang, text)
            # La pause se pose terminal rendu, entre l'étape et la reprise.
            self.assertEqual(
                self.order, ["suspend", "step", "pause", "resume", "load"]
            )


if __name__ == "__main__":
    unittest.main()
