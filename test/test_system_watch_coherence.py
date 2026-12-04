#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les quatre lecteurs de la surveillance disent la même chose : le menu
[14], le Bilan de santé, la ligne du Diagnostic et la question d'ouverture
de TODO appliquent system_watch_service.installe et perimee.

Chaque cas pose de vrais fichiers (copie, unités) sous un HOME temporaire ;
system_watch_copie.perimee lit le contenu de la copie (« périmée » ou non),
et toute commande rend un code 1 sans sortie. Rien ne se lance.
"""

import contextlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.argv = ["todo.py"]
from script.todo import healthcheck as h  # noqa: E402
from script.todo import system_diagnostic as sd  # noqa: E402
from script.todo import system_watch_copie as swc  # noqa: E402
from script.todo import system_watch_menu as swm  # noqa: E402
from script.todo import system_watch_service as sws  # noqa: E402
from script.todo import todo_etat, todo_i18n  # noqa: E402

_PILE = contextlib.ExitStack()


def setUpModule():
    global _PILE
    with contextlib.ExitStack() as pile:
        pile.callback(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "fr"
        _PILE = pile.pop_all()


def tearDownModule():
    _PILE.close()


def muet(cmd, **kw):
    return subprocess.CompletedProcess(cmd, 1, "", "")


# (nom, pièces posées, contenu de la copie) -> (installée, périmée).
CAS = (
    ("rien", (), None, False, True),
    ("copie seule, périmée", ("copie",), "périmée", False, True),
    ("copie seule, à jour", ("copie",), "à jour", False, False),
    ("unités sans copie", ("service", "timer"), None, True, True),
    ("tout, à jour", ("copie", "service", "timer"), "à jour", True, False),
    ("tout, périmée", ("copie", "service", "timer"), "périmée", True, True),
    ("service seul, à jour", ("copie", "service"), "à jour", True, False),
    ("minuteur seul, périmée", ("copie", "timer"), "périmée", True, True),
)


class TestCoherence(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="watch_coherence_")
        self.addCleanup(shutil.rmtree, self.tmp)
        self.env = {
            "HOME": self.tmp,
            "XDG_DATA_HOME": os.path.join(self.tmp, "data"),
            "XDG_CONFIG_HOME": os.path.join(self.tmp, "config"),
            "XDG_STATE_HOME": os.path.join(self.tmp, "state"),
        }
        self.chemins = sws.chemins(self.env)
        for patch in (
            mock.patch.dict(os.environ, self.env, clear=False),
            mock.patch("subprocess.run", side_effect=muet),
            mock.patch.object(
                swc, "perimee", side_effect=lambda texte: "périmée" in texte
            ),
        ):
            patch.start()
            self.addCleanup(patch.stop)

    def poser(self, pieces, contenu):
        for piece in pieces:
            chemin = self.chemins[piece]
            os.makedirs(os.path.dirname(chemin), exist_ok=True)
            with open(chemin, "w", encoding="utf-8") as fh:
                fh.write(contenu if piece == "copie" else "# unité\n")

    def lectures(self):
        """Ce que dit chacun des quatre lecteurs."""
        etat = sws.etat(lancer=muet, environ=self.env)
        menu = "\n".join(swm.lignes_etat(etat, "/usr/bin/python3"))
        bilan = h.executer(h.Contexte(self.tmp), h.verifier_surveillance)
        diagnostic = sd.surveillance(lancer=muet)
        return {
            "etat": etat,
            "menu": menu,
            "bilan": bilan,
            "diagnostic": diagnostic,
            "ouverture": todo_etat.surveillance_perimee(self.env),
        }

    def test_the_four_readers_agree(self):
        non_installee = todo_i18n.t("Not installed.")
        copie_perimee = todo_i18n.t(
            "Copy: out of date (code or language changed), Install or regenerate updates it."
        )
        for nom, pieces, contenu, installee, perimee in CAS:
            with self.subTest(nom):
                for piece in ("copie", "service", "timer"):
                    with contextlib.suppress(FileNotFoundError):
                        os.unlink(self.chemins[piece])
                self.poser(pieces, contenu)
                vu = self.lectures()
                self.assertIs(sws.installe(vu["etat"]), installee)
                self.assertIs(sws.perimee(vu["etat"]), perimee)
                # Le menu.
                self.assertIs(non_installee in vu["menu"], not installee)
                self.assertIs(
                    copie_perimee in vu["menu"],
                    perimee and "copie" in pieces,
                )
                # Le Diagnostic.
                self.assertEqual(
                    (
                        vu["diagnostic"]["installee"],
                        vu["diagnostic"]["perimee"],
                    ),
                    (installee, perimee),
                )
                # Le Bilan de santé : neutre sans installation, et une
                # copie à régénérer en est un écart.
                self.assertIs(vu["bilan"].statut == h.SAUTE, not installee)
                if installee:
                    self.assertIs(
                        any(
                            todo_i18n.t(cle) in vu["bilan"].resume
                            for cle in (
                                "copy missing",
                                "copy out of date (code or language changed)",
                            )
                        ),
                        perimee,
                    )
                # La question d'ouverture : la même définition, derrière le
                # test d'existence de la copie.
                self.assertIs(
                    vu["ouverture"],
                    "copie" in pieces and installee and perimee,
                )


if __name__ == "__main__":
    unittest.main()
