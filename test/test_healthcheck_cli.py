#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Le healthcheck en JSON : contrat, état gardé, et aucune résolution."""

import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from script.todo import claude_commandes
from script.todo import healthcheck as h
from script.todo import healthcheck_cli as cli

ENV_GIT = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
}


def lancer_cli(argv, etat):
    """(code, JSON) de `cli.main` avec l'état gardé sous `etat`."""
    sortie = io.StringIO()
    with contextlib.redirect_stdout(sortie):
        code = cli.main(argv, environ={"XDG_STATE_HOME": etat})
    return code, json.loads(sortie.getvalue())


def interdit(*_args, **_kw):
    raise AssertionError("a resolution ran")


def fausse(nom, statut, resume="r", details=(), resolutions=(), leve=None):
    """Une vérification qui rend un Resultat fixe, ou lève `leve`."""

    def verification(ctx):
        if leve:
            raise leve
        return h.Resultat(
            h.titre(verification),
            statut,
            resume,
            list(details),
            resolutions=list(resolutions),
        )

    verification.__name__ = nom
    return verification


class CasEtat(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.etat = os.path.join(self.tmp, "state")
        self.racine = os.path.join(self.tmp, "checkout")
        subprocess.run(["git", "init", "-q", self.racine], check=True, env=ENV_GIT)

    def dossier(self):
        return cli.dossier_etat({"XDG_STATE_HOME": self.etat})


class TestJamaisDeResolution(CasEtat):
    """Les vraies vérifications, sur un dépôt vide : aucune résolution ne
    part, le checkout ne change pas, seules les deux fichiers d'état
    s'écrivent."""

    def courir_gardee(self):
        """(code, JSON, appels) des vraies vérifications avec les points
        d'entrée des résolutions remplacés par un enregistreur. Une
        exception y serait avalée par `healthcheck.executer`, qui en fait
        un ECHEC : seule la liste des appels prouve qu'aucun n'est parti."""
        appels = []

        def enregistrer(nom):
            def appel(*_args, **_kw):
                appels.append(nom)

            return appel

        with (
            mock.patch.object(h, "executer_resolution", enregistrer("resolution")),
            mock.patch.object(h, "_monter_epingles", enregistrer("epingles")),
            mock.patch.object(h, "ouvrir_terminaux", enregistrer("terminaux")),
            mock.patch.object(h, "_ouvrir_terminaux", enregistrer("terminaux")),
        ):
            code, donnees = lancer_cli(["--root", self.racine], self.etat)
        return code, donnees, appels

    def test_real_checks_run_no_resolution(self):
        avant = sorted(os.listdir(self.racine))
        code, donnees, appels = self.courir_gardee()
        self.assertEqual(appels, [])
        self.assertEqual(code, 0)
        self.assertEqual(donnees["format"], cli.FORMAT)
        self.assertEqual(donnees["command"], "run")
        self.assertEqual(len(donnees["checks"]), len(h.VERIFICATIONS))
        self.assertFalse(donnees["partial"])
        self.assertTrue(donnees["saved"])
        for check in donnees["checks"]:
            self.assertIn(check["verdict"], cli.ORDRE_VERDICTS)
            self.assertIn(check["section"], h.SECTIONS)
            self.assertIsInstance(check["duration_s"], float)
            for r in check["resolutions"]:
                self.assertEqual(set(r), {"id", "label"})
        self.assertEqual(sum(donnees["counts"].values()), len(h.VERIFICATIONS))
        self.assertEqual(sorted(os.listdir(self.racine)), avant)
        self.assertEqual(
            sorted(os.listdir(self.dossier())),
            [cli.FICHIER_HISTORIQUE, cli.FICHIER_DERNIER],
        )

    def test_guard_sees_a_check_that_runs_a_resolution(self):
        """Le garde voit une vérification qui lancerait une résolution,
        même quand sa passe se termine avec le code 0."""
        _section, premiere = h.VERIFICATIONS[0]

        def fautive(ctx):
            h.executer_resolution(ctx, None)
            return premiere(ctx)

        fautive.__name__ = premiere.__name__
        verifs = ((h.VERIFICATIONS[0][0], fautive),) + tuple(h.VERIFICATIONS[1:])
        with mock.patch.object(h, "VERIFICATIONS", verifs):
            code, _donnees, appels = self.courir_gardee()
        self.assertEqual(code, 0)
        self.assertEqual(appels, ["resolution"])

    def test_offered_resolutions_are_listed_not_run(self):
        resolution = h.Resolution("une_cle", "Réparer", ["ligne"])
        explication = h.Resolution(None, "À la main", ["ligne"])
        verifs = (
            (
                "code",
                fausse(
                    "verifier_essai_a", h.ALERTE, resolutions=[resolution, explication]
                ),
            ),
        )
        with (
            mock.patch.dict(h.TITRES, {"verifier_essai_a": "Essai A"}),
            mock.patch.dict(h.ICONES_VERIFICATIONS, {"verifier_essai_a": "A"}),
            mock.patch.object(h, "VERIFICATIONS", verifs),
            mock.patch.object(h, "executer_resolution", interdit),
        ):
            _code, donnees = lancer_cli(["--root", self.racine], self.etat)
        self.assertEqual(
            donnees["checks"][0]["resolutions"],
            [{"id": "une_cle", "label": "Réparer"}, {"id": None, "label": "À la main"}],
        )


class TestVerdicts(CasEtat):
    def courir(self, verifs, argv=()):
        noms = {f.__name__: f.__name__ for _s, f in verifs}
        with (
            mock.patch.dict(h.TITRES, noms),
            mock.patch.dict(h.ICONES_VERIFICATIONS, {n: "x" for n in noms}),
            mock.patch.object(h, "VERIFICATIONS", tuple(verifs)),
        ):
            return lancer_cli(["--root", self.racine, *argv], self.etat)

    def test_five_statuses_map_to_four_verdicts_and_worst(self):
        verifs = [
            ("code", fausse("verifier_a", h.OK)),
            ("code", fausse("verifier_b", h.INFO)),
            ("code", fausse("verifier_c", h.SAUTE)),
            ("environnement", fausse("verifier_d", h.ALERTE)),
        ]
        _code, donnees = self.courir(verifs)
        self.assertEqual(
            [(c["id"], c["verdict"], c["status"]) for c in donnees["checks"]],
            [
                ("a", "ok", "ok"),
                ("b", "ok", "info"),
                ("c", "unknown", "saute"),
                ("d", "alerte", "alerte"),
            ],
        )
        self.assertEqual(
            donnees["counts"], {"ok": 2, "unknown": 1, "alerte": 1, "echec": 0}
        )
        self.assertEqual(donnees["worst"], "alerte")

    def test_a_check_that_raises_is_a_failure(self):
        verifs = [("code", fausse("verifier_a", h.OK, leve=OSError("boom")))]
        _code, donnees = self.courir(verifs)
        self.assertEqual(donnees["checks"][0]["verdict"], "echec")
        self.assertIn("OSError", donnees["checks"][0]["summary"])
        self.assertEqual(donnees["worst"], "echec")

    def test_long_detail_lines_are_cut(self):
        verifs = [("code", fausse("verifier_a", h.ALERTE, details=["x" * 500]))]
        _code, donnees = self.courir(verifs)
        ligne = donnees["checks"][0]["details"][0]
        self.assertEqual(len(ligne), cli.DETAIL_MAX)
        self.assertTrue(ligne.endswith("…"))

    def test_checks_option_takes_ids_with_or_without_prefix(self):
        verifs = [
            ("code", fausse("verifier_a", h.OK)),
            ("code", fausse("verifier_b", h.ECHEC)),
            ("code", fausse("verifier_c", h.OK)),
        ]
        _code, donnees = self.courir(verifs, ["--checks", "c,verifier_a"])
        self.assertEqual([c["id"] for c in donnees["checks"]], ["a", "c"])
        self.assertTrue(donnees["partial"])

    def test_a_partial_run_is_never_kept(self):
        """« last » ne garde qu'une passe complète : un lecteur qui y prend
        le pire verdict ne voit pas disparaître une vérification qui n'a
        simplement pas tourné."""
        verifs = [
            ("code", fausse("verifier_a", h.OK)),
            ("code", fausse("verifier_b", h.ECHEC)),
        ]
        self.courir(verifs)
        _code, donnees = self.courir(verifs, ["--checks", "a"])
        self.assertTrue(donnees["partial"])
        self.assertFalse(donnees["saved"])
        self.assertNotIn("save_error", donnees)
        kept = cli.dernier(self.dossier())["result"]
        self.assertFalse(kept["partial"])
        self.assertEqual(kept["worst"], "echec")
        self.assertEqual(len(cli.historique(self.dossier())["runs"]), 1)

    def test_unknown_check_is_a_usage_error(self):
        verifs = [("code", fausse("verifier_a", h.OK))]
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                self.courir(verifs, ["--checks", "nope"])
        self.assertEqual(ctx.exception.code, 2)
        self.assertFalse(os.path.exists(self.dossier()))

    def test_no_save_writes_nothing(self):
        verifs = [("code", fausse("verifier_a", h.OK))]
        _code, donnees = self.courir(verifs, ["--no-save"])
        self.assertFalse(donnees["saved"])
        self.assertFalse(os.path.exists(self.dossier()))


class TestEtatGarde(CasEtat):
    def resultat(self, fin, verdict="ok"):
        return {
            "format": cli.FORMAT,
            "command": "run",
            "finished_at": cli._horodatage(fin),
            "finished_epoch": fin,
            "checks": [
                {
                    "id": "a",
                    "verdict": verdict,
                    "details": ["/chemin/x"],
                    "commands": ["c"],
                }
            ],
        }

    def test_last_without_a_run_is_null(self):
        _code, donnees = lancer_cli(["last"], self.etat)
        self.assertEqual(
            donnees,
            {"format": cli.FORMAT, "command": "last", "age_s": None, "result": None},
        )

    def test_last_gives_the_age_of_the_kept_run(self):
        cli.garder(self.resultat(1000.0), self.dossier())
        donnees = cli.dernier(self.dossier(), maintenant=1720.0)
        self.assertEqual(donnees["age_s"], 720.0)
        self.assertEqual(donnees["result"]["checks"][0]["id"], "a")

    def test_history_keeps_ids_verdicts_and_time_only(self):
        for i in range(cli.HISTORIQUE_MAX + 5):
            cli.garder(
                self.resultat(1000.0 + i, "echec" if i % 2 else "ok"), self.dossier()
            )
        runs = cli.historique(self.dossier())["runs"]
        self.assertEqual(len(runs), cli.HISTORIQUE_MAX)
        self.assertEqual(
            runs[-1]["at"], cli._horodatage(1000.0 + cli.HISTORIQUE_MAX + 4)
        )
        self.assertEqual(runs[0]["at"], cli._horodatage(1005.0))
        for run in runs:
            self.assertEqual(set(run), {"at", "checks"})
            self.assertEqual(set(run["checks"]), {"a"})

    def test_an_unreadable_history_starts_over(self):
        os.makedirs(self.dossier())
        with open(os.path.join(self.dossier(), cli.FICHIER_HISTORIQUE), "w") as fh:
            fh.write("{pas du json")
        cli.garder(self.resultat(1000.0), self.dossier())
        self.assertEqual(len(cli.historique(self.dossier())["runs"]), 1)

    def test_state_dir_falls_back_to_local_state(self):
        with mock.patch.dict(os.environ, {"HOME": "/home/essai"}):
            self.assertEqual(
                cli.dossier_etat({"XDG_STATE_HOME": ""}),
                "/home/essai/.local/state/erplibre/healthcheck",
            )

    def test_list_names_every_check(self):
        _code, donnees = lancer_cli(["list"], self.etat)
        self.assertEqual(
            [c["id"] for c in donnees["checks"]],
            [f.__name__[len("verifier_") :] for _s, f in h.VERIFICATIONS],
        )


class TestClaudeCommandes(unittest.TestCase):
    """L'état d'une copie déployée, que le TODO et la CLI partagent."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.gabarit = os.path.join(self.tmp, "gabarit.md")
        self.copie = os.path.join(self.tmp, "copie.md")
        with open(self.gabarit, "w") as fh:
            fh.write('a\ngit -c user.name="X" -c user.email="x@exemple.invalid"\nb\n')

    def test_identity_lines_are_ignored(self):
        with open(self.copie, "w") as fh:
            fh.write('a\ngit -c user.name="Y" -c user.email="y@exemple.invalid"\nb\n')
        self.assertEqual(
            claude_commandes.etat(self.copie, self.gabarit), h.t("up to date")
        )

    def test_other_states(self):
        self.assertEqual(
            claude_commandes.etat(self.copie, self.gabarit), h.t("missing")
        )
        with open(self.copie, "w") as fh:
            fh.write("a\nc\n")
        self.assertEqual(
            claude_commandes.etat(self.copie, self.gabarit), h.t("redeploy needed")
        )
        self.assertEqual(
            claude_commandes.etat(self.copie, os.path.join(self.tmp, "absent")),
            h.t("not in the repository"),
        )


if __name__ == "__main__":
    unittest.main()
