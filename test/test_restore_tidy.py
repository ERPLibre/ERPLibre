#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le rangement proposé après une restauration, piloté par `auto_ask`.

La question vit dans un sous-processus de la migration. Elle doit donc
connaître le mode auto par l'environnement, prendre « oui » au bout du
compte à rebours, et s'inscrire au journal des réponses comme les autres.
"""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.append(
    os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
)

from script.analyse import check_filestore  # noqa: E402
from script.database import db_restore  # noqa: E402
from script.todo import auto_ask  # noqa: E402

VARIABLES = (
    auto_ask.ENV_ENABLED,
    auto_ask.ENV_DELAY,
    auto_ask.ENV_AUTO_FILE,
    auto_ask.ENV_PROMPT_FILE,
    auto_ask.ENV_ANSWERS_FILE,
)


class TestOfferTidy(unittest.TestCase):
    def setUp(self):
        self.racine = tempfile.mkdtemp()
        self.base = os.path.join(self.racine, "base_essai")
        self.rapport = {"root": self.base, "nested": True}
        for chemin in ("aa/deja", "filestore/aa/deja", "filestore/bb/absent"):
            complet = os.path.join(self.base, chemin)
            os.makedirs(os.path.dirname(complet), exist_ok=True)
            with open(complet, "w", encoding="utf-8") as handle:
                handle.write("x")
        self.env = mock.patch.dict(os.environ, {}, clear=False)
        self.env.start()
        for nom in VARIABLES:
            os.environ.pop(nom, None)
        # Un stdin qui n'est pas un terminal et dont la fin arrive tout
        # de suite : la situation d'une exécution sans personne devant.
        lecture, ecriture = os.pipe()
        os.close(ecriture)
        self.stdin = os.fdopen(lecture)

    def tearDown(self):
        self.stdin.close()
        self.env.stop()
        shutil.rmtree(self.racine)

    def offer(self, **kwargs):
        sortie = io.StringIO()
        with mock.patch.object(sys, "stdin", self.stdin), redirect_stdout(
            sortie
        ):
            fait = db_restore.offer_tidy(
                check_filestore, self.rapport, **kwargs
            )
        return fait, sortie.getvalue()

    def assert_tidied(self):
        self.assertTrue(
            os.path.isfile(os.path.join(self.base, "bb", "absent"))
        )
        self.assertTrue(os.path.isfile(os.path.join(self.base, "aa", "deja")))
        self.assertFalse(os.path.exists(os.path.join(self.base, "filestore")))

    def test_auto_mode_takes_yes_and_journals_it(self):
        journal = os.path.join(self.racine, "answers.jsonl")
        os.environ[auto_ask.ENV_ENABLED] = "1"
        os.environ[auto_ask.ENV_DELAY] = "1"
        os.environ[auto_ask.ENV_ANSWERS_FILE] = journal
        fait, sortie = self.offer()
        self.assertTrue(fait, sortie)
        self.assert_tidied()
        with open(journal, encoding="utf-8") as handle:
            ligne = json.loads(handle.readline())
        self.assertEqual(ligne["answer"], "y")
        self.assertEqual(ligne["how"], "auto")
        self.assertIn("(Y/n)", ligne["prompt"])

    def test_the_auto_file_flag_also_counts_as_auto_mode(self):
        drapeau = os.path.join(self.racine, "auto")
        auto_ask.set_auto(drapeau, True)
        os.environ[auto_ask.ENV_AUTO_FILE] = drapeau
        os.environ[auto_ask.ENV_DELAY] = "1"
        fait, _sortie = self.offer()
        self.assertTrue(fait)
        self.assert_tidied()

    def test_no_terminal_and_no_auto_mode_asks_nothing(self):
        with mock.patch.object(auto_ask, "ask") as demande:
            fait, _sortie = self.offer()
        self.assertFalse(fait)
        demande.assert_not_called()
        self.assertTrue(
            os.path.isfile(
                os.path.join(self.base, "filestore", "bb", "absent")
            )
        )

    def test_an_explicit_no_moves_nothing(self):
        fait, sortie = self.offer(ask=lambda question, defaut: "n")
        self.assertFalse(fait)
        self.assertTrue(
            os.path.isfile(os.path.join(self.base, "filestore", "aa", "deja"))
        )
        self.assertFalse(os.path.exists(os.path.join(self.base, "bb")))

    def test_enter_means_yes(self):
        fait, _sortie = self.offer(ask=lambda question, defaut: "")
        self.assertTrue(fait)
        self.assert_tidied()

    def test_an_io_error_warns_and_lets_the_restore_go_on(self):
        # La base est déjà restaurée : un fichier qu'on ne peut pas
        # déplacer avertit, il ne fait pas échouer l'étape. Le rangement
        # a été lancé : True appelle le second contrôle.
        with mock.patch.object(
            check_filestore.shutil, "move", side_effect=PermissionError(13)
        ):
            fait, sortie = self.offer(ask=lambda question, defaut: "y")
        self.assertTrue(fait)
        self.assertIn("⚠", sortie)
        self.assertTrue(
            os.path.isfile(
                os.path.join(self.base, "filestore", "bb", "absent")
            )
        )

    def test_a_tidy_is_followed_by_a_fresh_check(self):
        # Le journal doit finir sur l'état APRÈS rangement.
        avant = {"nested": 1, "root": self.base}
        apres = {"nested": 0, "root": self.base}
        faux = mock.Mock()
        faux.verify_restore.side_effect = [avant, apres]
        faux.render_verify.side_effect = lambda r: [f"etat {r['nested']}"]
        image = os.path.join(self.racine, "img.zip")
        open(image, "w").close()
        sortie = io.StringIO()
        with mock.patch.object(
            db_restore, "chemin_image", return_value=image
        ), mock.patch.dict(
            sys.modules, {"script.analyse.check_filestore": faux}
        ), mock.patch(
            "script.analyse.check_filestore", faux, create=True
        ), mock.patch.object(
            db_restore, "offer_tidy", return_value=True
        ), redirect_stdout(
            sortie
        ):
            db_restore.verify_filestore("base_essai", "img")
        self.assertEqual(faux.verify_restore.call_count, 2)
        self.assertTrue(sortie.getvalue().rstrip().endswith("etat 0"))


if __name__ == "__main__":
    unittest.main()
