#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""L'avertissement d'avant « repo sync » : les dépôts posés sur une branche
datée de mise à niveau, lus dans de vrais clones git locaux."""

import glob
import io
import os
import shutil
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest import mock

from script.git import manifest_repo, repo_apply, repo_sync_guard
from script.todo import todo_i18n

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HORODATAGE = "20000101T000000"
DATEE = repo_apply.nom_branche("X.0", HORODATAGE)
AVANT = repo_apply.nom_par_defaut_branche("X.0", HORODATAGE)
IDENTITE = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


def _git(chemin, *args):
    return subprocess.run(
        ["git", "-C", chemin, *args],
        check=True,
        capture_output=True,
        text=True,
        env=dict(os.environ, **IDENTITE),
    ).stdout.strip()


class TestMotif(unittest.TestCase):
    """Le motif suit les noms que la mise à niveau donne vraiment."""

    def test_les_deux_branches_de_la_passe(self):
        self.assertRegex(DATEE, repo_sync_guard.BRANCHE_DATEE)
        self.assertRegex(AVANT, repo_sync_guard.BRANCHE_DATEE)

    def test_une_branche_ordinaire_n_en_est_pas(self):
        for nom in (
            "X.0",
            "X.0_maj_correctif",
            "X.0_maj_2000",
            "maj_20000101_X.0",
        ):
            with self.subTest(nom=nom):
                self.assertNotRegex(nom, repo_sync_guard.BRANCHE_DATEE)


class TestBranchesDatees(unittest.TestCase):
    def setUp(self):
        self.racine = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.racine, ignore_errors=True)

    def clone(self, relatif, branche=None, detache=False):
        chemin = os.path.join(self.racine, relatif)
        os.makedirs(chemin)
        _git(chemin, "init", "-q", "-b", "X.0")
        _git(chemin, "commit", "-q", "--allow-empty", "-m", "un")
        if branche:
            _git(chemin, "switch", "-q", "-c", branche)
        if detache:
            _git(chemin, "switch", "-q", "--detach")

    def lister(self, *chemins):
        os.makedirs(os.path.join(self.racine, ".repo"), exist_ok=True)
        with open(
            os.path.join(self.racine, repo_sync_guard.LISTE_PROJETS), "w"
        ) as fh:
            fh.write("".join(f"{x}\n" for x in chemins))

    def test_seules_les_branches_datees_sont_nommees(self):
        self.clone("a/datee", DATEE)
        self.clone("a/ordinaire")
        self.clone("a/detachee", DATEE, detache=True)
        self.clone("a/avant", AVANT)
        self.lister(
            "a/datee", "a/ordinaire", "a/detachee", "a/absent", "a/avant"
        )
        self.assertEqual(
            repo_sync_guard.branches_datees(self.racine),
            [("a/datee", DATEE), ("a/avant", AVANT)],
        )

    def test_les_chemins_donnes_restreignent_la_lecture(self):
        self.clone("a/un", DATEE)
        self.clone("a/deux", DATEE)
        self.lister("a/un", "a/deux")
        self.assertEqual(
            repo_sync_guard.branches_datees(self.racine, ["a/deux"]),
            [("a/deux", DATEE)],
        )

    def test_sans_liste_de_projets_rien_a_dire(self):
        self.clone("a/datee", DATEE)
        self.assertEqual(repo_sync_guard.branches_datees(self.racine), [])

    def test_un_rebase_en_cours_n_est_pas_signale(self):
        """HEAD y est détachée : « repo sync » refuse ce dépôt de lui-même."""
        self.clone("a/conflit")
        chemin = os.path.join(self.racine, "a/conflit")

        def ecrire(texte):
            with open(os.path.join(chemin, "f"), "w") as fh:
                fh.write(texte)
            _git(chemin, "add", "f")
            _git(chemin, "commit", "-q", "-m", texte)

        ecrire("base")
        _git(chemin, "switch", "-q", "-c", DATEE)
        ecrire("nous")
        _git(chemin, "switch", "-q", "X.0")
        ecrire("amont")
        _git(chemin, "switch", "-q", DATEE)
        rebase = subprocess.run(
            ["git", "-C", chemin, "rebase", "X.0"],
            capture_output=True,
            env=dict(os.environ, **IDENTITE),
        )
        self.assertNotEqual(rebase.returncode, 0)
        self.lister("a/conflit")
        self.assertEqual(repo_sync_guard.branches_datees(self.racine), [])

    def manifeste(self, *projets):
        """Le manifeste local : un <project> par dict d'attributs."""
        chemin = os.path.join(self.racine, repo_sync_guard.MANIFESTE_LOCAL)
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        lignes = [
            "<project "
            + " ".join(f'{k}="{v}"' for k, v in attrs.items())
            + " />"
            for attrs in projets
        ]
        with open(chemin, "w") as fh:
            fh.write(
                '<manifest>\n<default revision="X.0" />\n'
                + "\n".join(lignes)
                + "\n</manifest>\n"
            )

    def test_une_branche_datee_que_le_manifeste_suit_est_tue(self):
        """Le sync vise cette même branche : rien à signaler. Gelé, le
        manifeste porte le commit et nomme la branche ailleurs."""
        self.clone("a/suivie", DATEE)
        self.clone("a/gelee", DATEE)
        self.clone("a/livree", DATEE)
        self.clone("a/autre", DATEE)
        self.clone("a/defaut", DATEE)
        self.lister("a/suivie", "a/gelee", "a/livree", "a/autre", "a/defaut")
        self.manifeste(
            {"name": "s", "path": "a/suivie", "revision": DATEE},
            {
                "name": "g",
                "path": "a/gelee",
                "revision": "0" * 40,
                "upstream": DATEE,
            },
            {"name": "l", "path": "a/livree", "dest-branch": DATEE},
            {"name": "o", "path": "a/autre", "revision": "X.0"},
            {"name": "d", "path": "a/defaut"},
        )
        self.assertEqual(
            repo_sync_guard.branches_datees(self.racine),
            [("a/autre", DATEE), ("a/defaut", DATEE)],
        )

    def test_un_manifeste_illisible_n_eteint_rien(self):
        self.clone("a/datee", DATEE)
        self.lister("a/datee")
        chemin = os.path.join(self.racine, repo_sync_guard.MANIFESTE_LOCAL)
        os.makedirs(os.path.dirname(chemin))
        with open(chemin, "w") as fh:
            fh.write("<manifest")
        self.assertEqual(
            repo_sync_guard.branches_datees(self.racine), [("a/datee", DATEE)]
        )

    def test_le_cli_avertit_sur_stderr_et_rend_zero(self):
        self.clone("a/datee", DATEE)
        self.lister("a/datee")
        erreur = io.StringIO()
        with redirect_stderr(erreur):
            code = repo_sync_guard.main(["--racine", self.racine])
        self.assertEqual(code, 0)
        self.assertIn(f"a/datee ({DATEE})", erreur.getvalue())
        self.assertIn(f"git -C a/datee switch {DATEE}", erreur.getvalue())

    def test_rien_a_dire_rien_d_ecrit(self):
        self.clone("a/ordinaire")
        self.lister("a/ordinaire")
        erreur = io.StringIO()
        with redirect_stderr(erreur):
            self.assertEqual(
                repo_sync_guard.main(["--racine", self.racine]), 0
            )
        self.assertEqual(erreur.getvalue(), "")


class TestBranchements(unittest.TestCase):
    """Chaque « repo sync » du dépôt passe d'abord par l'avertissement."""

    def test_chaque_script_de_manifeste_avertit_avant_le_sync(self):
        scripts = glob.glob(
            os.path.join(RACINE, "script", "manifest", "update_manifest_*.sh")
        )
        syncs = 0
        for script in scripts:
            with open(script, encoding="utf-8") as fh:
                lignes = [x.strip() for x in fh]
            for i, ligne in enumerate(lignes):
                if ligne.startswith(".venv.erplibre/bin/repo sync"):
                    syncs += 1
                    with self.subTest(script=os.path.basename(script)):
                        self.assertIn("repo_sync_guard.py", lignes[i - 1])
        self.assertGreater(syncs, 0)

    def test_la_synchro_de_manifest_repo_avertit_d_abord(self):
        ordre = []
        with mock.patch.object(
            repo_sync_guard,
            "avertir",
            side_effect=lambda *a, **k: ordre.append(("avertir", a)),
        ), mock.patch.object(
            manifest_repo,
            "executer",
            side_effect=lambda *a, **k: ordre.append(("executer", a)) or 0,
        ):
            manifest_repo.synchroniser("/r", "odooX.0/addons/R_web")
        self.assertEqual([x[0] for x in ordre], ["avertir", "executer"], ordre)
        self.assertEqual(ordre[0][1], ("/r", ["odooX.0/addons/R_web"]))


class TestCatalogue(unittest.TestCase):
    def test_les_messages_sont_traduits(self):
        for cle in (
            "repo sync will detach HEAD from these dated upgrade branches:",
            "The branches keep their commits. To return to one after the sync:",
        ):
            with self.subTest(cle=cle):
                entree = todo_i18n.TRANSLATIONS[cle]
                self.assertTrue(entree["fr"])
                self.assertEqual(entree["en"], cle)


if __name__ == "__main__":
    unittest.main()
