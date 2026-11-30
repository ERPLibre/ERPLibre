#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les quatre lectures ajoutées au Diagnostic : processus proche de sa
limite, plantages des 7 derniers jours, journal persistant, surveillance. Chaque lecture
est injectée : aucun test ne dépend de la machine."""

import subprocess
import sys
import threading
import unittest

sys.argv = ["todo.py"]
from script.todo import (
    system_aide,  # noqa: E402
    todo_i18n,  # noqa: E402
)
from script.todo import system_diagnostic as sd  # noqa: E402
from script.todo import system_menu as sm  # noqa: E402


def lever(*_args, **_kw):
    raise RuntimeError("boom")


class TestProcessusProche(unittest.TestCase):
    def test_the_first_with_a_percentage_wins(self):
        faux = {
            "processus": [
                {"nom": "sans", "pourcentage": None},
                {"nom": "appli", "pourcentage": 91.5},
                {"nom": "demon", "pourcentage": 10.0},
            ]
        }
        r = sd.processus_proche_limite(lister=lambda **kw: faux)
        self.assertEqual(r, {"nom": "appli", "pourcentage": 91.5})

    def test_nothing_readable_is_none(self):
        r = sd.processus_proche_limite(lister=lambda **kw: {"processus": []})
        self.assertIsNone(r)

    def test_a_failure_is_none(self):
        self.assertIsNone(sd.processus_proche_limite(lister=lever))


class TestPlantages(unittest.TestCase):
    def test_counts_the_list(self):
        vus = []

        def lister(depuis, jusqua=None, lancer=None):
            vus.append(depuis)
            return [{}, {}, {}]

        self.assertEqual(sd.plantages_7_jours(lister=lister), 3)
        self.assertEqual(vus, ["-7d"])

    def test_none_and_failure_are_none(self):
        self.assertIsNone(sd.plantages_7_jours(lister=lambda *a, **k: None))
        self.assertIsNone(sd.plantages_7_jours(lister=lever))

    def test_the_probe_runner_caps_its_timeout(self):
        recus = []

        def lancer(cmd, **kw):
            recus.append(kw["timeout"])
            return subprocess.CompletedProcess(cmd, 1, "", "")

        from script.todo import system_crash

        sd.plantages_7_jours(
            lister=lambda d, lancer=None: system_crash.lister(d, None, lancer),
            lancer=lancer,
        )
        self.assertTrue(recus)
        self.assertTrue(all(x <= 5 for x in recus))


class TestJournalPersistant(unittest.TestCase):
    def test_true_false_and_failure(self):
        self.assertTrue(
            sd.journal_persistant(
                etat_persistance=lambda **kw: {"x": 1},
                persistant=lambda e: True,
            )
        )
        self.assertFalse(
            sd.journal_persistant(
                etat_persistance=lambda **kw: {"x": 1},
                persistant=lambda e: False,
            )
        )
        self.assertIsNone(sd.journal_persistant(etat_persistance=lever))


class TestSurveillance(unittest.TestCase):
    def etat(self, **valeurs):
        etat = {
            "service_present": True,
            "timer_present": True,
            "copie_presente": True,
            "actif": True,
            "copie_perimee": False,
        }
        etat.update(valeurs)
        return lambda **kw: etat

    def test_active_up_to_date_stale_and_absent(self):
        self.assertEqual(
            sd.surveillance(lire_etat=self.etat()),
            {"installee": True, "active": True, "perimee": False},
        )
        self.assertEqual(
            sd.surveillance(lire_etat=self.etat(copie_perimee=True)),
            {"installee": True, "active": True, "perimee": True},
        )
        self.assertEqual(
            sd.surveillance(
                lire_etat=self.etat(copie_presente=False, copie_perimee=None)
            ),
            {"installee": True, "active": True, "perimee": True},
        )
        absente = self.etat(
            service_present=False,
            timer_present=False,
            copie_presente=False,
            actif=False,
            copie_perimee=None,
        )
        self.assertEqual(sd.surveillance(lire_etat=absente)["installee"], False)
        copie_seule = self.etat(service_present=False, timer_present=False, actif=False)
        self.assertEqual(sd.surveillance(lire_etat=copie_seule)["installee"], False)

    def test_a_failure_is_none(self):
        self.assertIsNone(sd.surveillance(lire_etat=lever))

    def test_the_state_reader_has_its_timeout_capped(self):
        vus = []

        def lancer(cmd, **kw):
            vus.append(kw["timeout"])
            return subprocess.CompletedProcess(cmd, 0, stdout="")

        def lire_etat(lancer):
            lancer(["journalctl"], timeout=30)
            return self.etat()()

        sd.surveillance(lire_etat=lire_etat, lancer=lancer)
        self.assertEqual(vus, [sd.DELAI_LECTURE])


class TestLeDelai(unittest.TestCase):
    def test_a_slow_reader_gives_none(self):
        stop = threading.Event()
        try:
            r = sd.avec_delai(lambda: stop.wait(5) or 1, delai=0.05)
        finally:
            stop.set()
        self.assertIsNone(r)

    def test_a_fast_reader_gives_its_value(self):
        self.assertEqual(sd.avec_delai(lambda: 7, delai=1), 7)


def faits(**en_plus):
    from test.test_system_menu import faits_absents

    f = faits_absents()
    f.update(en_plus)
    return f


class TestLesLignes(unittest.TestCase):
    def setUp(self):
        self.ancienne = todo_i18n._current_lang
        todo_i18n._current_lang = "fr"
        self.addCleanup(setattr, todo_i18n, "_current_lang", self.ancienne)

    def test_unknown_reads_unavailable(self):
        connus = faits(
            fd_proche={"nom": "appli", "pourcentage": 1.0},
            crashes_7j=0,
            journal_persistant=True,
            surveillance={
                "installee": False,
                "active": False,
                "perimee": True,
            },
        )
        base = "\n".join(sm.lignes_diagnostic(connus)).count("indisponible")
        texte = "\n".join(
            sm.lignes_diagnostic(
                faits(
                    fd_proche=None,
                    crashes_7j=None,
                    journal_persistant=None,
                    surveillance=None,
                )
            )
        )
        self.assertNotIn("None", texte)
        self.assertEqual(texte.count("indisponible"), base + 4)

    def test_values_are_shown(self):
        texte = "\n".join(
            sm.lignes_diagnostic(
                faits(
                    fd_proche={"nom": "appli", "pourcentage": 91.5},
                    crashes_7j=2,
                    journal_persistant=False,
                )
            )
        )
        self.assertIn("appli", texte)
        self.assertIn("91.5", texte)
        self.assertIn("2", texte)

    def test_the_watch_line(self):
        cas = (
            (
                {"installee": True, "active": True, "perimee": False},
                "active and up to date",
            ),
            (
                {"installee": True, "active": True, "perimee": True},
                "active but out of date",
            ),
            (
                {"installee": True, "active": False, "perimee": False},
                "installed but not active",
            ),
            (
                {"installee": True, "active": False, "perimee": True},
                "installed, not active and out of date",
            ),
            (
                {"installee": False, "active": False, "perimee": False},
                "not installed on this account",
            ),
        )
        for valeur, cle in cas:
            with self.subTest(cle):
                lignes = sm.lignes_diagnostic(faits(surveillance=valeur))
                ligne = next(
                    x
                    for x in lignes
                    if x.startswith(f"  {todo_i18n.t('Background watch service')}")
                )
                self.assertTrue(ligne.endswith(todo_i18n.t(cle)), ligne)

    def test_old_facts_without_the_keys_still_render(self):
        texte = "\n".join(sm.lignes_diagnostic(faits()))
        self.assertNotIn("None", texte)

    def test_the_cheat_sheet_lines_cover_every_theme(self):
        lignes = sm.lignes_aide()
        texte = "\n".join(lignes)
        for theme, commandes in system_aide.THEMES.items():
            self.assertIn(todo_i18n.t(theme), texte)
            for commande, _cle in commandes:
                self.assertIn(commande, texte)


if __name__ == "__main__":
    unittest.main()
