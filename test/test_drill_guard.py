#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La seule fonction qui puisse donner le feu vert à une destruction.

Elle arrive AVANT l'exercice de restauration qui s'en servira : une garde
écrite après le geste qu'elle garde n'a jamais gardé ce geste.

LE NOM N'EST JAMAIS INTERROGÉ, et c'est ce que tient l'épreuve centrale.
Deux bases aux noms opposés, répondant la même chose, reçoivent le même
verdict — sans quoi le prédicat ne serait qu'une liste de préfixes de plus,
comme celle qu'il vient remplacer.

AUCUN SERVEUR N'EST TOUCHÉ, et aucune épreuve n'est sautée. Le lecteur est
injecté : c'est ce qui rend la décision vérifiable depuis une station, et
une garde qu'on ne sait pas éprouver s'ouvre le jour où elle casse.

Les noms de base cités ici sont inventés.
"""

import os
import sys
import unittest

RACINE = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.append(RACINE)

from script.database import drill_guard as G  # noqa: E402

# Les fragments qui distinguent les quatre lectures dans une requête.
MOTIFS = {
    "odoo": "information_schema",
    "flag": "is_neutralized",
    "test_user": "res_users",
    "payment_live": "payment_provider",
    "cron_active": "ir_cron",
}


def lecteur(odoo=1, flag=0, test_user=0, payment_live=0, cron_active=0):
    """Un lecteur de banc. `None` simule une requête qui n'aboutit pas."""
    reponses = dict(
        odoo=odoo,
        flag=flag,
        test_user=test_user,
        payment_live=payment_live,
        cron_active=cron_active,
    )
    vues = []

    def run(database, sql):
        vues.append((database, sql))
        for cle, motif in MOTIFS.items():
            if motif in sql:
                valeur = reponses[cle]
                # Une requête refusée rend une liste VIDE, exactement comme
                # zéro ligne : c'est la confusion que le COUNT dénoue.
                return [] if valeur is None else [[valeur]]
        raise AssertionError(f"requête non reconnue : {sql}")

    run.vues = vues
    return run


class TestLeNomNeProuveRien(unittest.TestCase):
    def test_two_opposite_names_answering_alike_get_the_same_verdict(self):
        """L'épreuve centrale. Sans elle, le prédicat ne serait qu'une
        liste de préfixes de plus."""
        drill = lecteur(flag=1)
        self.assertEqual(
            G.inspect("production", run_psql=drill).verdict,
            G.inspect("essai_jetable", run_psql=lecteur(flag=1)).verdict,
        )

    def test_a_name_that_screams_test_is_not_enough(self):
        """Sept bases portaient la marque de neutralisation dans leur nom,
        et le drapeau était absent des sept."""
        vu = G.inspect("test_jetable_2026", run_psql=lecteur())
        self.assertEqual(G.REAL, vu.verdict)

    def test_the_name_is_never_looked_at_only_connected_to(self):
        """Il sert de POIGNÉE : aucune requête ne le mentionne."""
        run = lecteur(flag=1)
        G.inspect("base-de-banc", run_psql=run)
        self.assertTrue(run.vues, "aucune requête : rien n'est prouvé")
        for _base, sql in run.vues:
            with self.subTest(sql=sql[:40]):
                self.assertNotIn("base-de-banc", sql)


class TestLesDeuxTemoinsSontDisjoints(unittest.TestCase):
    """Les deux façons de fabriquer une copie laissent des traces
    différentes : exiger les deux déclarerait « réelle » la moitié des
    copies que l'outillage fabrique lui-même."""

    def test_the_flag_alone_is_enough(self):
        self.assertEqual(
            G.DRILL, G.inspect("x", run_psql=lecteur(flag=1)).verdict
        )

    def test_the_drill_account_alone_is_enough(self):
        self.assertEqual(
            G.DRILL, G.inspect("x", run_psql=lecteur(test_user=1)).verdict
        )

    def test_neither_trace_means_a_real_database(self):
        """Une copie qu'on n'a pas neutralisée n'est pas un exercice."""
        self.assertEqual(G.REAL, G.inspect("x", run_psql=lecteur()).verdict)

    def test_both_together_are_still_a_drill(self):
        self.assertEqual(
            G.DRILL,
            G.inspect("x", run_psql=lecteur(flag=1, test_user=1)).verdict,
        )


class TestLesVetos(unittest.TestCase):
    """Une copie qui encaisse ou qui envoie des courriels n'est pas un
    exercice, même marquée comme tel."""

    def test_an_active_scheduled_task_disqualifies(self):
        vu = G.inspect("x", run_psql=lecteur(flag=1, cron_active=33))
        self.assertEqual(G.REAL, vu.verdict)
        self.assertEqual(33, vu.cron_active)

    def test_a_live_payment_provider_disqualifies(self):
        vu = G.inspect("x", run_psql=lecteur(flag=1, payment_live=1))
        self.assertEqual(G.REAL, vu.verdict)

    def test_the_veto_beats_both_witnesses_at_once(self):
        vu = G.inspect(
            "x", run_psql=lecteur(flag=1, test_user=1, cron_active=1)
        )
        self.assertEqual(G.REAL, vu.verdict)


class TestLAutovacuumNeComptePas(unittest.TestCase):
    """La neutralisation d'Odoo laisse active la seule tâche
    `base.autovacuum_job` : la compter comme veto déclarerait « réelle »
    toute copie neutralisée."""

    @staticmethod
    def compter(crons, references):
        """Rend `CRON_ACTIVE_SQL` exécutée sur une base SQLite en mémoire.

        `crons` : (id, active) ; `references` : (res_id, module, name) des
        identifiants XML de modèle `ir.cron`. SQLite suffit : la requête
        n'emploie que du SQL commun, et c'est son SENS qu'on éprouve ici,
        pas sa forme."""
        import sqlite3

        con = sqlite3.connect(":memory:")
        try:
            con.execute("CREATE TABLE ir_cron (id INTEGER, active INTEGER)")
            con.execute(
                "CREATE TABLE ir_model_data"
                " (model TEXT, res_id INTEGER, module TEXT, name TEXT)"
            )
            con.executemany("INSERT INTO ir_cron VALUES (?, ?)", crons)
            con.executemany(
                "INSERT INTO ir_model_data VALUES ('ir.cron', ?, ?, ?)",
                references,
            )
            return con.execute(G.CRON_ACTIVE_SQL).fetchone()[0]
        finally:
            con.close()

    def test_inspect_asks_the_query_that_leaves_the_autovacuum_out(self):
        run = lecteur(flag=1)
        G.inspect("x", run_psql=run)
        crons = [sql for _base, sql in run.vues if "ir_cron" in sql]
        self.assertEqual([G.CRON_ACTIVE_SQL], crons)

    def test_a_neutralized_copy_counts_no_active_task(self):
        """L'état que laisse la neutralisation : l'autovacuum seul actif."""
        self.assertEqual(
            0,
            self.compter(
                [(1, 1), (2, 0)],
                [(1, "base", "autovacuum_job"), (2, "mail", "mail_cron")],
            ),
        )

    def test_every_other_active_task_still_counts(self):
        """Le même nom dans un autre module, ou une tâche sans
        identifiant XML, reste un veto."""
        self.assertEqual(
            2,
            self.compter(
                [(1, 1), (2, 1), (3, 1)],
                [(1, "base", "autovacuum_job"), (2, "x", "autovacuum_job")],
            ),
        )

    def test_the_monitoring_report_still_counts_every_task(self):
        """Le rapport de neutralisation, lui, ne change pas de question."""
        from script.analyse.monitoring import NEUTRALIZE_SQL

        self.assertNotIn("autovacuum", NEUTRALIZE_SQL["cron_active"])


class TestCeQuOnNeSaitPasSeRefuse(unittest.TestCase):
    def test_one_unreadable_check_is_enough_to_refuse(self):
        """Se prononcer sur trois réponses quand la quatrième manque, c'est
        parier que la manquante allait dans le même sens."""
        vu = G.inspect("x", run_psql=lecteur(flag=1, test_user=None))
        self.assertEqual(G.UNREADABLE, vu.verdict)

    def test_it_names_what_it_could_not_read(self):
        """« illisible » sans dire quoi envoie chercher au hasard."""
        vu = G.inspect("x", run_psql=lecteur(test_user=None, cron_active=None))
        self.assertIn("cron_active", vu.detail)
        self.assertIn("test_user", vu.detail)

    def test_an_unreachable_database_is_unreadable_not_real(self):
        """Et le DIT : « illisible » tout court ne distingue pas un serveur
        muet d'un contrôle sur quatre qui n'a pas répondu, alors que le
        premier se corrige côté connexion et le second côté base."""
        vu = G.inspect("x", run_psql=lecteur(odoo=None))
        self.assertEqual(G.UNREADABLE, vu.verdict)
        self.assertTrue(vu.detail)
        self.assertNotEqual(
            vu.detail, G.inspect("x", run_psql=lecteur(flag=None)).detail
        )

    def test_something_that_is_not_an_odoo_database_says_so(self):
        """Sans cette question, une base vide rend « relation inexistante »
        sur chaque contrôle, et se lirait comme illisible."""
        self.assertEqual(
            G.NOT_ODOO, G.inspect("x", run_psql=lecteur(odoo=0)).verdict
        )

    def test_a_reader_that_raises_never_yields_a_drill(self):
        def casse(_db, _sql):
            raise RuntimeError("connexion refusée")

        self.assertEqual(G.UNREADABLE, G.inspect("x", run_psql=casse).verdict)

    def test_none_and_zero_are_not_the_same_thing(self):
        """L'un dit qu'on n'a pas pu regarder, l'autre qu'il n'y a rien."""
        illisible = G.inspect("x", run_psql=lecteur(flag=None))
        vide = G.inspect("x", run_psql=lecteur(flag=0))
        self.assertEqual(G.UNREADABLE, illisible.verdict)
        self.assertEqual(G.REAL, vide.verdict)


class TestLeFeuVert(unittest.TestCase):
    def test_only_a_drill_opens_the_door(self):
        for verdict, run in (
            (G.DRILL, lecteur(flag=1)),
            (G.REAL, lecteur()),
            (G.UNREADABLE, lecteur(flag=None)),
            (G.NOT_ODOO, lecteur(odoo=0)),
        ):
            with self.subTest(verdict=verdict):
                self.assertEqual(
                    verdict == G.DRILL,
                    G.is_drill_database("x", run_psql=run),
                )

    def test_the_vocabulary_is_closed_and_pinned(self):
        """Un écran les affichera : un jeton renommé casse un consommateur
        sans qu'aucune constante bouge."""
        self.assertEqual(
            ("drill", "real", "unreadable", "not-odoo"), G.VERDICTS
        )

    def test_every_verdict_it_can_reach_is_in_the_vocabulary(self):
        for run in (
            lecteur(flag=1),
            lecteur(),
            lecteur(flag=None),
            lecteur(odoo=0),
        ):
            self.assertIn(G.inspect("x", run_psql=run).verdict, G.VERDICTS)


class TestElleNeFaitRienDAutre(unittest.TestCase):
    """Elle ne détruit rien, n'appelle rien, n'affiche rien."""

    def source(self):
        chemin = os.path.join(RACINE, "script", "database", "drill_guard.py")
        with open(chemin, encoding="utf-8") as fichier:
            return fichier.read()

    def test_it_neither_prints_nor_prompts_nor_runs(self):
        import ast

        arbre = ast.parse(self.source())
        appels = [
            noeud.func.id
            for noeud in ast.walk(arbre)
            if isinstance(noeud, ast.Call) and isinstance(noeud.func, ast.Name)
        ]
        self.assertTrue(appels, "aucun appel lu : rien n'est prouvé")
        for interdit in ("print", "input", "exec", "eval"):
            self.assertNotIn(interdit, appels)

    def test_it_is_a_library_and_does_not_run_itself(self):
        """Pas de « main », pas d'analyseur d'arguments : une garde qui se
        lance est une garde qu'on peut lancer au lieu de l'interroger."""
        source = self.source()
        self.assertNotIn("__main__", source)
        self.assertNotIn("argparse", source)

    def test_it_reads_only_counts(self):
        """Un rapport finit dans un billet : des COMPTES, jamais des
        valeurs."""
        run = lecteur(flag=1)
        G.inspect("x", run_psql=run)
        for _base, sql in run.vues:
            with self.subTest(sql=sql[:40]):
                self.assertIn("count(*)", sql)

    def test_it_never_writes(self):
        run = lecteur(flag=1)
        G.inspect("x", run_psql=run)
        for _base, sql in run.vues:
            for mot in ("DROP", "DELETE", "UPDATE", "INSERT", "TRUNCATE"):
                with self.subTest(mot=mot):
                    self.assertNotIn(mot, sql.upper())


class TestLaFormeDeLaSortie(unittest.TestCase):
    """Le lecteur du dépôt et le lecteur de banc ne rendaient pas la même
    chose, et seule la seconde forme était éprouvée.

    `run_psql` lance psql en « -tAc » et rend sa sortie BRUTE : une
    CHAÎNE. Le banc rendait des listes de lignes. Un `sortie[0][0]` qui
    convient aux listes lit, sur une chaîne, le premier CARACTÈRE — et
    tout compte à deux chiffres était amputé sur le SEUL chemin
    réellement emprunté.
    """

    @staticmethod
    def chaine(valeur):
        """Ce que rend psql en « -tAc » : la valeur, puis un saut."""
        return lambda _base, _sql: f"{valeur}\n"

    def test_the_repository_reader_returns_a_string(self):
        """Contrôle du banc : si le lecteur réel rendait des lignes, tout
        ce fichier mesurerait une forme qui n'existe pas."""
        import inspect as inspection

        from script.analyse import lib_analyse

        source = inspection.getsource(lib_analyse.run_psql)
        self.assertIn("-tAc", source)
        self.assertIn("return result.stdout", source)

    def test_a_two_digit_count_survives_the_string_form(self):
        self.assertEqual(33, G._compte(self.chaine(33), "x", "sql"))

    def test_a_three_digit_count_survives_too(self):
        """250 tâches planifiées actives se lisaient « 2 »."""
        self.assertEqual(250, G._compte(self.chaine(250), "x", "sql"))

    def test_the_row_form_still_works(self):
        """Le banc existant ne doit pas changer de contrat pour autant."""
        self.assertEqual(33, G._compte(lambda _b, _s: [[33]], "x", "sql"))

    def test_a_row_of_strings_works_as_well(self):
        """Un lecteur qui rend des chaînes par ligne est une forme
        plausible, et la deviner vaut mieux que la refuser."""
        self.assertEqual(33, G._compte(lambda _b, _s: ["33"], "x", "sql"))

    def test_zero_is_read_as_zero_and_not_as_nothing(self):
        self.assertEqual(0, G._compte(self.chaine(0), "x", "sql"))

    def test_an_empty_string_is_nothing_read(self):
        """Rien lu n'est pas zéro : l'un dit qu'on n'a pas pu regarder."""
        self.assertIsNone(G._compte(lambda _b, _s: "", "x", "sql"))

    def test_an_empty_list_is_nothing_read(self):
        self.assertIsNone(G._compte(lambda _b, _s: [], "x", "sql"))

    def test_a_reader_that_returns_nothing_at_all_is_nothing_read(self):
        """LA BRANCHE QUI N'ÉTAIT TENUE PAR PERSONNE. Un lecteur qui rend
        None dit qu'il n'a pas pu regarder ; rendre zéro à sa place dirait
        qu'il a regardé et qu'il n'y a rien — et une base illisible
        passerait pour une base propre, donc pour une base d'exercice.

        Le lecteur du dépôt ne rend jamais None aujourd'hui : la garde
        n'est donc pas atteignable par lui, et c'est précisément pourquoi
        seule une épreuve peut la tenir."""
        self.assertIsNone(G._compte(lambda _b, _s: None, "x", "sql"))

    def test_a_word_is_nothing_read(self):
        """Une sortie qui n'est pas un nombre ne se devine pas."""
        self.assertIsNone(G._compte(lambda _b, _s: "ERROR\n", "x", "sql"))

    def test_the_counts_that_travel_are_the_real_ones(self):
        """L'inspection promet de faire voyager les comptes « pour ne pas
        envoyer chercher au hasard » : un compte faux tient la promesse
        à l'envers."""

        def run(_base, sql):
            return "250\n" if "ir_cron" in sql else "1\n"

        constat = G.inspect("x", run_psql=run)
        self.assertEqual(G.REAL, constat.verdict)
        self.assertEqual(250, constat.cron_active)


class TestElleNeLevePas(unittest.TestCase):
    """La docstring promet « ne lève pas », et deux imports tardifs la
    démentaient.

    Ils s'exécutent à chaque appel, hors de tout garde-fou. Un appelant
    qui charge ce fichier autrement que par le paquet « script » recevait
    une trace d'exception là où un verdict était promis — et un appelant
    qui croit la promesse n'enveloppe rien, donc ouvre la porte que la
    garde existe pour tenir.
    """

    def _sans_module(self, prefixe):
        """Rend tout import commençant par `prefixe` introuvable."""
        import builtins

        vrai = builtins.__import__

        def faux(nom, *args, **kwargs):
            if nom.startswith(prefixe):
                raise ModuleNotFoundError(f"No module named {prefixe!r}")
            return vrai(nom, *args, **kwargs)

        builtins.__import__ = faux
        self.addCleanup(setattr, builtins, "__import__", vrai)

    def test_a_missing_monitoring_gives_a_verdict_not_a_traceback(self):
        self._sans_module("script.analyse")
        constat = G.inspect("x", run_psql=lambda _b, _s: "1\n")
        self.assertEqual(G.UNREADABLE, constat.verdict)

    def test_that_verdict_says_what_could_not_be_read(self):
        """Un « illisible » sans motif envoie chercher au hasard."""
        self._sans_module("script.analyse")
        constat = G.inspect("x", run_psql=lambda _b, _s: "1\n")
        self.assertIn("monitoring", constat.detail)

    def test_the_green_light_stays_shut(self):
        """Le point qui compte : une lecture qui n'a pas eu lieu n'est
        pas un feu vert."""
        self._sans_module("script.analyse")
        self.assertFalse(
            G.is_drill_database("x", run_psql=lambda _b, _s: "1\n")
        )

    def test_a_reader_that_blows_up_is_a_verdict_too(self):
        """Le lecteur par défaut n'est cherché que faute de lecteur
        injecté, et son absence se dit de la même façon."""

        def explose(*_a, **_k):
            raise RuntimeError("pas de psql")

        constat = G.inspect("x", run_psql=explose)
        self.assertEqual(G.UNREADABLE, constat.verdict)


if __name__ == "__main__":
    unittest.main()
