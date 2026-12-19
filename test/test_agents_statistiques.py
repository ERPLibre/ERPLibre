#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""L'agrégat d'une transcription : ce qui s'additionne, et ce qui ne peut pas.

Deux fautes d'arithmétique sont possibles ici, et elles mentiraient sans rien
casser — c'est pour ça que ces tests existent plutôt que pour vérifier des
additions.

**Additionner les `cost-state`.** Une transcription en porte plusieurs, non
monotones : une compaction remet le compteur à zéro. Sur une transcription
réelle mesurée, la durée d'horloge grandit d'un segment au suivant pendant que
les lignes de code ajoutées diminuent — donc les champs ne se composent pas,
et une somme donnerait un coût inventé. Le dernier segment est retenu, et
`segments` dit combien il y en a eu.

**Lever sur une ligne tronquée.** Une session écrit sa transcription pendant
qu'on la lit, donc la dernière ligne est régulièrement incomplète. Un agrégat
qui lèverait là rendrait l'écran noir sur la session la plus intéressante,
celle qui travaille.

Les fixtures reprennent la forme d'une vraie transcription — les noms de champ
viennent de là, pas d'une supposition. Une transcription synthétique les
assemble en un fichier entier ; une vraie ne se lit que si
ERPLIBRE_TEST_TRANSCRIPTION la nomme, et seulement ses premières lignes,
recopiées : aucun test ne fouille ~/.claude.
"""

import json
import os
import tempfile
import unittest
from unittest import mock

from script.todo.assistant.agents import statistiques as st


def _assistant(entree=0, sortie=0, lu=0, cree=0, reflexion=0):
    """Un message d'assistant, dans la forme que porte une transcription."""
    usage = {
        "input_tokens": entree,
        "output_tokens": sortie,
        "cache_read_input_tokens": lu,
        "cache_creation_input_tokens": cree,
        "output_tokens_details": {"thinking_tokens": reflexion},
    }
    return {"type": "assistant", "message": {"usage": usage}}


def _cout(dollars, horloge=0, api=0, outils=0, plus=0, moins=0, modeles=None):
    return {
        "type": "cost-state",
        "totalCostUSD": dollars,
        "totalDuration": horloge,
        "totalAPIDuration": api,
        "totalToolDuration": outils,
        "totalLinesAdded": plus,
        "totalLinesRemoved": moins,
        "modelUsage": modeles if modeles is not None else {},
    }


class TestLesJetonsSAdditionnent(unittest.TestCase):
    def test_two_turns_add_up(self):
        a = st.Agregat()
        a = st.replier(a, _assistant(entree=10, sortie=100, lu=500, cree=20))
        a = st.replier(a, _assistant(entree=2, sortie=50, lu=700, cree=5))
        self.assertEqual(a.tours, 2)
        self.assertEqual(a.entree, 12)
        self.assertEqual(a.sortie, 150)
        self.assertEqual(a.cache_lu, 1200)
        self.assertEqual(a.cache_cree, 25)
        self.assertEqual(a.total_jetons, 12 + 150 + 1200 + 25)

    def test_thinking_tokens_are_kept_apart(self):
        """Ils sont DANS la sortie ; les compter deux fois gonflerait le total."""
        a = st.replier(st.Agregat(), _assistant(sortie=100, reflexion=30))
        self.assertEqual(a.sortie, 100)
        self.assertEqual(a.reflexion, 30)

    def test_a_missing_usage_field_is_zero(self):
        a = st.replier(st.Agregat(), {"type": "assistant", "message": {"usage": {}}})
        self.assertEqual(a.tours, 1)
        self.assertEqual(a.total_jetons, 0)

    def test_a_null_field_does_not_raise(self):
        usage = {"input_tokens": None, "output_tokens": 5}
        a = st.replier(st.Agregat(), {"type": "assistant", "message": {"usage": usage}})
        self.assertEqual(a.entree, 0)
        self.assertEqual(a.sortie, 5)

    def test_a_boolean_is_not_a_count(self):
        """`True` est un entier en Python : le laisser passer compterait 1."""
        usage = {"input_tokens": True}
        a = st.replier(st.Agregat(), {"type": "assistant", "message": {"usage": usage}})
        self.assertEqual(a.entree, 0)


class TestLeCoutNeSAdditionnePas(unittest.TestCase):
    def test_the_last_segment_wins(self):
        """Trois segments, dont un remis à zéro : le dernier est l'état."""
        a = st.Agregat()
        a = st.replier(a, _cout(115.89, horloge=91_000, plus=8723))
        a = st.replier(a, _cout(0.0))
        a = st.replier(a, _cout(120.85, horloge=159_000, plus=2446))
        self.assertAlmostEqual(a.cout, 120.85)
        self.assertEqual(a.duree_horloge, 159_000)
        self.assertEqual(a.lignes_ajoutees, 2446)

    def test_the_segments_are_counted(self):
        """Le compte dit à l'écran que ce chiffre n'est qu'un segment."""
        a = st.Agregat()
        for _ in range(3):
            a = st.replier(a, _cout(1.0))
        self.assertEqual(a.segments, 3)

    def test_the_models_come_from_the_last_segment_only(self):
        a = st.Agregat()
        a = st.replier(a, _cout(1.0, modeles={"un-modele": {"costUSD": 1.0}}))
        a = st.replier(a, _cout(2.0, modeles={"autre-modele": {"costUSD": 2}}))
        self.assertEqual(list(a.par_modele), ["autre-modele"])

    def test_a_cost_state_is_not_a_turn(self):
        """Il rapporte des totaux, il n'est pas un échange."""
        a = st.replier(st.Agregat(), _cout(1.0))
        self.assertEqual(a.tours, 0)


class TestLeContexte(unittest.TestCase):
    def test_the_series_follows_the_prompt_size(self):
        a = st.Agregat()
        a = st.replier(a, _assistant(entree=2, lu=1000, cree=100, sortie=999))
        a = st.replier(a, _assistant(entree=1, lu=2000, cree=50, sortie=999))
        self.assertEqual(a.serie, (1102, 2051))
        self.assertEqual(a.contexte, 2051)
        self.assertEqual(a.pointe, 2051)

    def test_the_output_is_not_part_of_the_prompt(self):
        """Ce qui SORT n'est pas dans ce qui a été envoyé."""
        a = st.replier(st.Agregat(), _assistant(entree=10, sortie=100_000))
        self.assertEqual(a.contexte, 10)

    def test_a_compaction_shows_as_a_drop(self):
        """La pointe reste au-dessus du courant : c'est le décrochement."""
        a = st.Agregat()
        a = st.replier(a, _assistant(lu=500_000))
        a = st.replier(a, _assistant(lu=20_000))
        self.assertEqual(a.contexte, 20_000)
        self.assertEqual(a.pointe, 500_000)

    def test_the_peak_outlives_the_window(self):
        """La pointe survit à la troncature de la série.

        Une session longue pousse hors fenêtre le tour où l'invite était la
        plus grosse. Le maximum de la série se refermait alors sur le
        courant, et l'écart qui signale une compaction disparaissait au bout
        de SERIE_MAX tours.
        """
        a = st.replier(st.Agregat(), _assistant(lu=500_000))
        for _ in range(st.SERIE_MAX + 10):
            a = st.replier(a, _assistant(lu=1_000))
        self.assertEqual(max(a.serie), 1_000)
        self.assertEqual(a.pointe, 500_000)

    def test_the_series_is_bounded(self):
        """Une TUI trace une pente, pas dix mille points."""
        a = st.Agregat()
        for i in range(st.SERIE_MAX + 50):
            a = st.replier(a, _assistant(entree=i))
        self.assertEqual(len(a.serie), st.SERIE_MAX)
        self.assertEqual(a.serie[-1], st.SERIE_MAX + 49)

    def test_the_cache_reuse(self):
        a = st.replier(st.Agregat(), _assistant(entree=100, lu=900))
        self.assertAlmostEqual(a.reutilisation, 0.9)

    def test_no_turn_means_no_reuse_and_not_zero(self):
        """Zéro dirait « aucune réutilisation » là où rien n'a été mesuré."""
        self.assertIsNone(st.Agregat().reutilisation)
        self.assertEqual(st.Agregat().contexte, 0)


class TestLesCompactions(unittest.TestCase):
    def test_a_compact_summary_is_counted(self):
        a = st.replier(
            st.Agregat(),
            {"type": "user", "message": {"isCompactSummary": True}},
        )
        self.assertEqual(a.compactions, 1)

    def test_the_marker_is_also_read_at_the_top_level(self):
        a = st.replier(
            st.Agregat(),
            {"type": "user", "isCompactSummary": True, "message": {}},
        )
        self.assertEqual(a.compactions, 1)


class TestCeQuiEstIgnoreSansBruit(unittest.TestCase):
    def test_the_twelve_other_line_types(self):
        """Une transcription porte quinze types ; le paquet en connaît trois."""
        a = st.Agregat()
        for genre in (
            "custom-title",
            "agent-name",
            "mode",
            "attachment",
            "file-history-delta",
            "queue-operation",
        ):
            a = st.replier(a, {"type": genre, "quoi": "que ce soit"})
        self.assertEqual(a, st.Agregat())

    def test_a_line_that_is_not_an_object(self):
        for objet in ([], "texte", 12, None):
            self.assertEqual(st.replier(st.Agregat(), objet), st.Agregat())

    def test_a_well_formed_line_of_the_wrong_type_is_skipped_too(self):
        """Le décodage JSON est entouré, le repliage ne l'est PAS.

        Une ligne bien formée dont un champ porte un autre type que prévu
        remonterait donc jusqu'à l'écran vivant et l'éteindrait. Le coût est
        le champ à surveiller : c'est le seul que le module convertissait
        sans filet, là où les entiers en avaient un.
        """
        for valeur in ({}, [], "gratuit", None, True):
            a = st.replier(st.Agregat(), {"type": "cost-state", "totalCostUSD": valeur})
            self.assertEqual(a.cout, 0.0, repr(valeur))
            self.assertEqual(a.segments, 1, repr(valeur))

    def test_a_cost_given_as_a_whole_number_still_counts(self):
        """Les transcriptions réelles le donnent en entier comme en réel."""
        a = st.replier(st.Agregat(), {"type": "cost-state", "totalCostUSD": 3})
        self.assertEqual(a.cout, 3.0)

    def test_a_broken_line_is_skipped(self):
        """Une transcription en cours d'écriture finit sur une ligne coupée."""
        texte = (
            json.dumps(_assistant(sortie=10))
            + "\n{ ceci n'est pas du JSON\n"
            + json.dumps(_assistant(sortie=5))
            + "\n"
        )
        a = st.replier_texte(st.Agregat(), texte)
        self.assertEqual(a.tours, 2)
        self.assertEqual(a.sortie, 15)


class TestLaLectureIncrementale(unittest.TestCase):
    def _fichier(self, texte):
        fh = tempfile.NamedTemporaryFile(
            "w", suffix=".jsonl", delete=False, encoding="utf-8"
        )
        fh.write(texte)
        fh.close()
        self.addCleanup(os.unlink, fh.name)
        return fh.name

    def test_a_first_read_takes_everything(self):
        chemin = self._fichier(json.dumps(_assistant(sortie=7)) + "\n")
        lecture = st.lire(chemin)
        self.assertEqual(lecture.agregat.sortie, 7)
        self.assertEqual(lecture.offset, os.path.getsize(chemin))

    def test_a_second_read_adds_only_what_grew(self):
        """C'est ce qui rend une TUI à deux secondes tenable sur dix mégaoctets."""
        chemin = self._fichier(json.dumps(_assistant(sortie=7)) + "\n")
        lecture = st.lire(chemin)
        with open(chemin, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(_assistant(sortie=3)) + "\n")
        suite = st.lire(chemin, lecture)
        self.assertEqual(suite.agregat.sortie, 10)
        self.assertEqual(suite.agregat.tours, 2)

    def test_nothing_new_returns_the_same_reading(self):
        chemin = self._fichier(json.dumps(_assistant(sortie=7)) + "\n")
        lecture = st.lire(chemin)
        self.assertIs(st.lire(chemin, lecture), lecture)

    def test_a_shrunk_file_is_read_whole_again(self):
        """Ce n'est plus la même transcription : reprendre à l'ancien offset
        plierait le milieu d'une ligne."""
        chemin = self._fichier(json.dumps(_assistant(sortie=7)) * 3 + "\n")
        lecture = st.lire(chemin)
        with open(chemin, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(_assistant(sortie=1)) + "\n")
        suite = st.lire(chemin, lecture)
        self.assertEqual(suite.agregat.sortie, 1)
        self.assertEqual(suite.agregat.tours, 1)

    def test_an_incomplete_last_line_waits(self):
        """L'offset s'arrête au dernier saut de ligne VU."""
        moitie = json.dumps(_assistant(sortie=7))
        chemin = self._fichier(moitie + "\n" + '{"type": "assist')
        lecture = st.lire(chemin)
        self.assertEqual(lecture.agregat.tours, 1)
        self.assertEqual(lecture.offset, len(moitie) + 1)

    def test_a_file_without_any_newline_yields_nothing(self):
        chemin = self._fichier('{"type": "assist')
        self.assertEqual(st.lire(chemin), st.Lecture())

    def test_a_missing_file_is_not_a_crash(self):
        self.assertEqual(st.lire("/introuvable/nulle-part.jsonl"), st.Lecture())


class TestLaSomme(unittest.TestCase):
    def test_the_tokens_of_several_sessions_add_up(self):
        un = st.replier(st.Agregat(), _assistant(sortie=10, lu=100))
        deux = st.replier(st.Agregat(), _assistant(sortie=5, lu=50))
        total = st.somme([un, deux])
        self.assertEqual(total.sortie, 15)
        self.assertEqual(total.cache_lu, 150)
        self.assertEqual(total.tours, 2)

    def test_what_has_no_meaning_aggregated_does_not_come_out(self):
        """Ni série de contexte, ni compte de segments : un total de sessions
        n'a pas de « dernière invite » ni de « nombre de remises à zéro »."""
        un = st.replier(st.Agregat(), _assistant(lu=100))
        un = st.replier(un, _cout(5.0))
        total = st.somme([un, un])
        self.assertEqual(total.serie, ())
        self.assertEqual(total.segments, 0)
        self.assertEqual(total.par_modele, {})

    def test_an_empty_list_sums_to_nothing(self):
        self.assertEqual(st.somme([]), st.Agregat())


# Une transcription entière dans la forme réelle : une ligne utilisateur,
# des messages d'assistant porteurs d'un instant et d'un modèle, un résumé
# de compaction, deux `cost-state` dont le second remet le coût à un autre
# segment, des types que le paquet ignore, et une dernière ligne coupée,
# comme celle d'une session qui écrit pendant qu'on lit.
def _transcription_synthetique():
    def message(jour, sortie, **jetons):
        charge = _assistant(sortie=sortie, **jetons)
        charge["timestamp"] = f"{jour}T08:00:00.000Z"
        charge["message"]["model"] = "un-modele"
        return charge

    lignes = [
        {"type": "user", "message": {"content": "bonjour"}},
        message("2026-09-08", 40, entree=12, lu=3_000, cree=400),
        {"type": "attachment", "quoi": "que ce soit"},
        message("2026-09-08", 25, entree=3, lu=3_400, cree=60),
        _cout(0.42, horloge=60_000, plus=12),
        {"type": "user", "isCompactSummary": True, "message": {}},
        message("2026-09-09", 18, entree=5, lu=900, cree=30),
        _cout(0.11, horloge=20_000, plus=3),
    ]
    texte = "".join(json.dumps(ligne) + "\n" for ligne in lignes)
    return texte + '{"type": "assist'


# Le chemin d'une VRAIE transcription à confronter aux fixtures, donné
# explicitement : aucun test ne la cherche sous ~/.claude. Seules ses
# LIGNES_REELLES premières lignes sont lues, recopiées dans un fichier
# temporaire, au repos et de taille bornée.
ENV_TRANSCRIPTION = "ERPLIBRE_TEST_TRANSCRIPTION"
LIGNES_REELLES = 2_000


class TestUneTranscriptionEntiere(unittest.TestCase):
    """Les fixtures, repliées ensemble comme le fait la lecture d'un fichier.

    Les tests ci-dessus vérifient chaque champ isolément ; celui-ci vérifie
    qu'une transcription complète produit un agrégat cohérent. Une vraie
    transcription ne sert qu'à la demande (ENV_TRANSCRIPTION) : celle de la
    machine qui lance la suite est privée, sa taille et donc la durée du test
    dépendent du poste, et la session en cours, qui grandit pendant la
    lecture, ferait échouer la relecture.
    """

    def _ecrire(self, texte):
        fh = tempfile.NamedTemporaryFile(
            "w", suffix=".jsonl", delete=False, encoding="utf-8"
        )
        fh.write(texte)
        fh.close()
        self.addCleanup(os.unlink, fh.name)
        return fh.name

    def _transcription(self):
        """Le chemin du fichier lu : la copie bornée de la transcription
        demandée par ENV_TRANSCRIPTION, sinon la synthétique."""
        demandee = os.environ.get(ENV_TRANSCRIPTION, "").strip()
        if not demandee:
            return self._ecrire(_transcription_synthetique())
        with open(demandee, encoding="utf-8", errors="replace") as fh:
            lignes = [ligne for _, ligne in zip(range(LIGNES_REELLES), fh)]
        return self._ecrire("".join(lignes))

    def test_a_transcript_aggregates(self):
        agregat = st.lire(self._transcription()).agregat
        self.assertGreater(agregat.tours, 0, "aucun tour lu")
        self.assertGreater(agregat.sortie, 0, "aucun jeton de sortie")
        self.assertGreater(agregat.contexte, 0, "aucune taille de contexte")
        self.assertLessEqual(agregat.contexte, agregat.pointe)
        if agregat.reutilisation is not None:
            self.assertGreaterEqual(agregat.reutilisation, 0.0)
            self.assertLessEqual(agregat.reutilisation, 1.0)

    def test_the_synthetic_transcript_gives_its_known_totals(self):
        """La ligne coupée attend, la compaction se voit, et le coût est
        celui du dernier segment."""
        with mock.patch.dict(os.environ):
            os.environ.pop(ENV_TRANSCRIPTION, None)
            agregat = st.lire(self._transcription()).agregat
        self.assertEqual(agregat.tours, 3)
        self.assertEqual(agregat.sortie, 83)
        self.assertEqual(agregat.compactions, 1)
        self.assertEqual(agregat.segments, 2)
        self.assertAlmostEqual(agregat.cout, 0.11)
        self.assertEqual(agregat.contexte, 935)
        self.assertEqual(agregat.pointe, 3_463)

    def test_reading_it_twice_adds_nothing(self):
        """L'incrémental doit être idempotent sur un fichier au repos."""
        chemin = self._transcription()
        une = st.lire(chemin)
        deux = st.lire(chemin, une)
        self.assertEqual(une.agregat.tours, deux.agregat.tours)

    def test_no_test_here_reads_the_real_home(self):
        """Sans ENV_TRANSCRIPTION, rien n'est lu ni cherché sous ~/.claude."""
        import builtins
        import glob

        maison = os.path.expanduser("~/.claude")
        touches = []
        vrai_open, vrai_glob = builtins.open, glob.glob

        def guette_open(fichier, *a, **kw):
            if str(fichier).startswith(maison):
                touches.append(str(fichier))
            return vrai_open(fichier, *a, **kw)

        def guette_glob(motif, *a, **kw):
            if str(motif).startswith(maison):
                touches.append(str(motif))
            return vrai_glob(motif, *a, **kw)

        suite = unittest.TestSuite(
            TestUneTranscriptionEntiere(nom)
            for nom in (
                "test_a_transcript_aggregates",
                "test_reading_it_twice_adds_nothing",
            )
        )
        with (
            mock.patch.dict(os.environ),
            mock.patch.object(builtins, "open", guette_open),
            mock.patch.object(glob, "glob", guette_glob),
        ):
            os.environ.pop(ENV_TRANSCRIPTION, None)
            resultat = unittest.TestResult()
            suite.run(resultat)
        self.assertTrue(resultat.wasSuccessful(), resultat.failures)
        self.assertEqual([], touches)


class TestLesSeriesQueLeDisquePortait(unittest.TestCase):
    """Deux séries qui étaient sur le disque sans que rien ne les lise.

    Chaque message d'assistant porte son instant et son modèle — vérifié sur
    dix mille messages, présents sur tous. Ces deux séries ne viennent donc
    PAS d'un `cost-state` : aucune compaction ne les remet à zéro, aucun
    segment ne s'y perd, et elles s'additionnent d'une session à l'autre sans
    la réserve qui pèse sur le coût.
    """

    def _message(self, jour, modele, sortie):
        charge = _assistant(sortie=sortie)
        charge["timestamp"] = f"{jour}T12:34:56.789Z"
        charge["message"]["model"] = modele
        return charge

    def test_the_days_add_up(self):
        a = st.Agregat()
        for charge in (
            self._message("2026-09-08", "un-modele", 10),
            self._message("2026-09-08", "un-modele", 5),
            self._message("2026-09-09", "un-modele", 7),
        ):
            a = st.replier(a, charge)
        self.assertEqual(sorted(a.jetons_par_jour), ["2026-09-08", "2026-09-09"])
        self.assertEqual(a.jetons_par_jour["2026-09-08"], 15)
        self.assertEqual(a.jetons_par_jour["2026-09-09"], 7)

    def test_the_models_add_up(self):
        a = st.Agregat()
        for charge in (
            self._message("2026-09-08", "un-modele", 10),
            self._message("2026-09-08", "un-autre", 4),
        ):
            a = st.replier(a, charge)
        self.assertEqual(a.jetons_par_modele, {"un-modele": 10, "un-autre": 4})

    def test_the_day_is_read_in_utc_and_never_converted(self):
        """Convertir en heure locale déplacerait des messages d'un jour à
        l'autre selon le fuseau de qui regarde, et deux machines ne liraient
        plus la même série."""
        a = st.replier(st.Agregat(), self._message("2026-09-08", "un-modele", 1))
        self.assertIn("2026-09-08", a.jetons_par_jour)

    def test_a_message_without_the_fields_is_not_counted_under_an_empty_name(
        self,
    ):
        """Une transcription d'une version antérieure ne les porte pas, et une
        ligne « ” : 4 M » à l'écran ne veut rien dire."""
        a = st.replier(st.Agregat(), _assistant(sortie=9))
        self.assertEqual(a.jetons_par_jour, {})
        self.assertEqual(a.jetons_par_modele, {})
        self.assertEqual(a.sortie, 9)

    def test_the_whole_machine_folds_into_one_series(self):
        une = st.replier(st.Agregat(), self._message("2026-09-08", "un-modele", 10))
        deux = st.replier(st.Agregat(), self._message("2026-09-08", "un-autre", 4))
        total = st.somme([une, deux])
        self.assertEqual(total.jetons_par_jour["2026-09-08"], 14)
        self.assertEqual(total.jetons_par_modele, {"un-modele": 10, "un-autre": 4})

    def test_summing_nothing_yields_empty_series(self):
        total = st.somme([])
        self.assertEqual(total.jetons_par_jour, {})
        self.assertEqual(total.jetons_par_modele, {})


if __name__ == "__main__":
    unittest.main()
