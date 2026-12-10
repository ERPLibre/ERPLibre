#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le nettoyage OCA, en ordre, jusqu'à ce que plus rien ne bouge.

Les huit purges ne sont pas indépendantes : purger un modèle libère les
colonnes qui le référençaient, purger une table libère les données qui la
visaient. Une seule passe ne suffit jamais, et l'ordre compte.

Les erreurs sont ATTENDUES — une clé étrangère tient encore, un module
refuse. Purger la liste d'un bloc perdrait tout au premier refus : chaque
entrée passe donc dans son propre point de reprise. Ce que la passe n'a pas
réparé, la suivante le peut, une fois les voisines parties.

Ces tests exécutent le script réellement poussé dans le shell, sur un `env`
simulé. C'est la seule façon de vérifier l'ordre, l'isolement des refus et
l'arrêt de la boucle sans lancer Odoo sur une vraie base.
"""

import ast
import itertools
import os
import sys
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "script", "odoo", "migration"))

import database_cleanup as cleanup  # noqa: E402

# Des id uniques : browse() choisit les lignes d'un paquet par leur id.
NEXT_ID = itertools.count(1)


class FakeLine:
    def __init__(self, name, fails=0, journal=None):
        self.name = name
        self.id = next(NEXT_ID)
        self.fails = fails  # nombre de refus avant de céder
        self.journal = journal if journal is not None else []
        self.purged = False

    def purge(self):
        # Comme le vrai : une ligne déjà purgée ne l'est pas deux fois.
        # `purge()` d'OCA filtre sur `not x.purged`, et sans cela le repli
        # ligne à ligne recompterait ce que le lot avait déjà fait.
        if self.purged:
            return True
        self.journal.append(("purge", self.name))
        if self.fails > 0:
            self.fails -= 1
            raise RuntimeError(f"refus sur {self.name}")
        self.purged = True
        return True


class FakeRecordset(list):
    """Un `purge_line_ids` qui se purge EN LOT, comme le vrai.

    C'est TOUT l'enjeu du correctif : `purge()` d'un module appelle
    button_immediate_uninstall(), qui recharge le registre entier. Un appel
    par ligne en faisait un rechargement par module — mesuré, dix secondes
    chacun. Un seul appel sur le lot, c'est un seul rechargement.
    """

    def __init__(self, lines, journal=None):
        super().__init__(lines)
        self.journal = journal if journal is not None else []

    def purge(self):
        self.journal.append(("purge_batch", len(self)))
        for line in self:
            line.purge()
        return True

    def browse(self, ids):
        # Comme un recordset Odoo : browse() rend le sous-ensemble demandé.
        return FakeRecordset([ln for ln in self if ln.id in ids], self.journal)

    def write(self, values):
        for line in self:
            line.purged = values.get("purged", line.purged)
        return True


class FakeWizard:
    def __init__(self, lines, journal=None):
        self.purge_line_ids = FakeRecordset(lines, journal)


class FakeModel:
    def __init__(self, lines, raise_on_create=None):
        self._lines = lines
        self._raise = raise_on_create

    def create(self, values):
        if self._raise:
            raise RuntimeError(self._raise)
        # Les lignes déjà purgées ne reviennent pas : find() les recalcule.
        reste = [ln for ln in self._lines if ln.fails >= 0 and not ln.purged]
        journal = reste[0].journal if reste else None
        return FakeWizard(reste, journal)


class FakeCursor:
    """Volontairement SANS `savepoint` : c'est l'invariant du correctif.

    Le module OCA valide de lui-même — `purge_modules.find()` purge (ligne
    91) et `purge_columns.purge()` appelle `cr.commit()` (ligne 57). Un
    COMMIT détruit tous les points de reprise. En reprendre un ici ferait
    revivre le défaut sans que rien ne le dise ; l'absence de la méthode
    le fait échouer tout de suite.
    """

    def __init__(self, journal, rows=None):
        self.journal = journal
        # Les réponses SQL de la lecture des propriétaires, par fragment de
        # requête : vide par défaut, aucun module de la base ne possède rien.
        self.rows = rows or {}
        self._last = []

    def execute(self, sql):
        self._last = []
        for fragment, rows in self.rows.items():
            if fragment in sql:
                self._last = list(rows)
                break

    def fetchall(self):
        return self._last

    def commit(self):
        self.journal.append(("commit", None))

    def rollback(self):
        self.journal.append(("rollback", None))


class AbortingCursor(FakeCursor):
    """Ce que PostgreSQL fait VRAIMENT après une erreur.

    La transaction reste avortée et refuse tout ordre jusqu'au rollback.
    C'est ce qui changeait une panne sur « modules » en sept catégories
    mortes, toutes sur « current transaction is aborted ».
    """

    def __init__(self, journal):
        super().__init__(journal)
        self.aborted = False

    def commit(self):
        if self.aborted:
            raise RuntimeError(
                "current transaction is aborted, commands ignored"
                " until end of transaction block"
            )
        super().commit()

    def rollback(self):
        super().rollback()
        self.aborted = False


class CommittingLine(FakeLine):
    """Une purge qui valide toute seule, comme `purge_columns` le fait.

    Le COMMIT emporte le point de reprise ; l'ordre suivant meurt sur
    « savepoint ... does not exist » et laisse la transaction avortée.
    """

    def __init__(self, name, cursor, journal=None):
        super().__init__(name, journal=journal)
        self.cursor = cursor

    def purge(self):
        self.journal.append(("purge", self.name))
        self.cursor.commit()
        self.cursor.aborted = True
        raise RuntimeError('savepoint "10eb69719a9211f1" does not exist')


class FakeEnv(dict):
    def __init__(self, mapping, journal, cursor=None):
        super().__init__(mapping)
        self.cr = cursor if cursor is not None else FakeCursor(journal)


class UserError(Exception):
    """Celle que le script poussé importera : on fournit odoo.exceptions.

    Refaire une classe de son côté ne servirait à rien — « except » compare
    des identités, pas des noms, et le test passerait à côté.
    """


def install_fake_odoo_exceptions(case):
    """Rendre `from odoo.exceptions import UserError` possible ici."""
    import types

    odoo = sys.modules.get("odoo") or types.ModuleType("odoo")
    exceptions = types.ModuleType("odoo.exceptions")
    exceptions.UserError = UserError
    avant_odoo = sys.modules.get("odoo")
    avant_exc = sys.modules.get("odoo.exceptions")
    sys.modules["odoo"] = odoo
    sys.modules["odoo.exceptions"] = exceptions

    def remettre():
        for nom, valeur in (
            ("odoo", avant_odoo),
            ("odoo.exceptions", avant_exc),
        ):
            if valeur is None:
                sys.modules.pop(nom, None)
            else:
                sys.modules[nom] = valeur

    case.addCleanup(remettre)


def run_script(models, max_round=10, dry_run=False, cursor=None):
    """Exécuter le script réellement poussé, et rendre (rapport, journal)."""
    import json

    journal = cursor.journal if cursor is not None else []
    env = FakeEnv(models, journal, cursor=cursor)
    namespace = {"env": env}
    exec(cleanup.build_script(max_round, dry_run), namespace)  # noqa: S102
    # Le script imprime le rapport entre deux sentinelles ; ici on le relit
    # dans son espace de noms, ce qui teste la MÊME structure.
    return json.loads(json.dumps(namespace["report"])), journal


class TestTheOrder(unittest.TestCase):
    def test_the_requested_order_is_kept(self):
        # Purger un modèle libère des colonnes : l'inverse ne marcherait pas.
        self.assertEqual(
            [kind for kind, _model in cleanup.ORDER],
            [
                "models",
                "modules",
                "columns",
                "tables",
                "data",
                "menus",
                "indexes",
                "properties",
            ],
        )

    def test_indexes_come_after_the_purges(self):
        kinds = [kind for kind, _ in cleanup.ORDER]
        self.assertGreater(kinds.index("indexes"), kinds.index("tables"))

    def test_a_pass_visits_the_kinds_in_that_order(self):
        models = {
            model: FakeModel([FakeLine(f"{kind}-1")]) for kind, model in cleanup.ORDER
        }
        report, _journal = run_script(models, max_round=1)
        self.assertEqual(
            [entry["kind"] for entry in report["rounds"][0]],
            [kind for kind, _ in cleanup.ORDER],
        )


class TestOneEntryCannotSinkThePass(unittest.TestCase):
    def test_a_healthy_category_is_purged_in_ONE_call(self):
        # `purge()` d'un module appelle button_immediate_uninstall(), qui
        # recharge le registre ENTIER. Purger ligne par ligne ferait un
        # rechargement PAR MODULE, chacun de plusieurs secondes sur une
        # base qui porte des milliers de modules, sans rien afficher.
        journal = []
        lines = [
            FakeLine("a", journal=journal),
            FakeLine("b", journal=journal),
            FakeLine("c", journal=journal),
        ]
        models = {cleanup.ORDER[0][1]: FakeModel(lines)}
        report, _got = run_script(models, max_round=1)
        # `journal` est celui des LIGNES : c'est là qu'atterrit la purge.
        self.assertEqual(journal.count(("purge_batch", 3)), 1)
        self.assertEqual(report["rounds"][0][0]["purged"], 3)

    def test_the_healthy_case_commits_once_for_the_batch(self):
        journal = []
        lines = [
            FakeLine("a", journal=journal),
            FakeLine("b", journal=journal),
        ]
        models = {cleanup.ORDER[0][1]: FakeModel(lines)}
        _report, got = run_script(models, max_round=1)
        # Une validation après la création — `find()` peut avoir purgé de
        # lui-même — et une pour le lot. Pas une par ligne.
        self.assertEqual(got.count(("commit", None)), 2)

    def test_a_refusal_gives_up_only_its_own(self):
        journal = []
        lines = [
            FakeLine("ok1", journal=journal),
            FakeLine("bad", fails=99, journal=journal),
            FakeLine("ok2", journal=journal),
        ]
        models = {cleanup.ORDER[0][1]: FakeModel(lines)}
        report, got = run_script(models, max_round=1)
        entry = report["rounds"][0][0]
        self.assertEqual(entry["purged"], 2)
        self.assertEqual([name for name, _msg in entry["errors"]], ["bad"])
        # Le lot a été tenté, a échoué, et SEULEMENT alors on isole. Le
        # coût du ligne-à-ligne n'est payé que là où il sert.
        self.assertEqual(journal.count(("purge_batch", 3)), 1)
        self.assertGreaterEqual(got.count(("rollback", None)), 1)

    def test_the_isolation_only_happens_after_a_refusal(self):
        # Une catégorie saine ne doit JAMAIS passer par le repli : c'est
        # lui qui coûtait dix secondes par module.
        journal = []
        models = {
            cleanup.ORDER[0][1]: FakeModel(
                [
                    FakeLine("a", journal=journal),
                    FakeLine("b", journal=journal),
                ]
            )
        }
        _report, got = run_script(models, max_round=1)
        self.assertEqual(got.count(("rollback", None)), 0)

    def test_the_script_never_takes_a_savepoint(self):
        # L'invariant du correctif, dit une fois pour toutes : le module OCA
        # valide de lui-même, et un COMMIT détruit le point de reprise
        # qu'on aurait pris. Le reprendre serait revenir au défaut.
        self.assertNotIn("env.cr.savepoint", cleanup.build_script(1, False))

    def test_a_wizard_that_cannot_even_be_created_is_recorded(self):
        models = {cleanup.ORDER[0][1]: FakeModel([], raise_on_create="boom")}
        report, _got = run_script(models, max_round=1)
        self.assertEqual(report["failed"][0][0], "models")
        self.assertIn("boom", report["failed"][0][2])


MODULES = dict(cleanup.ORDER)["modules"]


class FakeModuleTable:
    """`ir_module_module` et ce qui en dépend, assez pour le tri du script.

    `states` : nom -> état ; `deps` : [(module, dépendance)] ; `data` : les
    modules qui possèdent des lignes ir_model_data.
    """

    def __init__(self, states, deps=(), data=(), journal=None):
        self.states = dict(states)
        self.deps = list(deps)
        self.data = set(data)
        self.journal = journal if journal is not None else []


class SqlCursor(FakeCursor):
    """Répond aux trois requêtes du tri à partir d'une FakeModuleTable."""

    def __init__(self, table):
        super().__init__(table.journal)
        self.table = table
        self.rows = []

    def execute(self, query, params=None):
        # Sans paramètres : la lecture des propriétaires (ownership), qui
        # ne trouve ici aucun module à protéger.
        if not params:
            self.rows = []
            return
        names = set(params[0])
        table = self.table
        idle = ("uninstalled", "uninstallable")
        if "ir_module_module_dependency" in query:
            self.rows = [
                (dep,)
                for module, dep in table.deps
                if dep in names and table.states.get(module) not in idle
            ]
        elif "ir_model_data" in query:
            self.rows = [(name,) for name in names & table.data]
        else:
            self.rows = [(name,) for name in names if table.states.get(name) in idle]

    def fetchall(self):
        return self.rows


class FakeModuleRows:
    def __init__(self, table, names):
        self.table = table
        self.names = names

    def unlink(self):
        self.table.journal.append(("unlink", tuple(sorted(self.names))))
        for name in self.names:
            del self.table.states[name]
        return True


class FakeModuleModel:
    def __init__(self, table):
        self.table = table

    def search(self, domain):
        names = [name for name in domain[0][2] if name in self.table.states]
        return FakeModuleRows(self.table, names)


def run_modules(lines, table):
    cursor = SqlCursor(table)
    models = {
        MODULES: FakeModel(lines),
        "ir.module.module": FakeModuleModel(table),
    }
    return run_script(models, max_round=1, cursor=cursor)


def installed(lines, journal):
    return FakeModuleTable({ln.name: "installed" for ln in lines}, journal=journal)


class TestABigModuleBatchCannotRunOutTheClock(unittest.TestCase):
    """Des milliers de modules obsolètes purgés d'un seul appel dépassent le
    délai, et l'arrêt annule tout le lot. Le script les sépare : les lignes
    de modules désinstallés s'effacent sans rechargement du registre, le
    reste passe par purge() en paquets bornés, chacun validé.
    """

    def test_uninstalled_rows_are_dropped_without_purge(self):
        journal = []
        table = FakeModuleTable(
            {"x_gone": "uninstalled", "x_broken": "uninstallable"},
            journal=journal,
        )
        lines = [FakeLine(n, journal=journal) for n in ("x_gone", "x_broken")]
        report, got = run_modules(lines, table)
        self.assertEqual(report["rounds"][0][0]["purged"], 2)
        self.assertEqual(table.states, {})
        # Aucun appel à purge() : c'est lui qui recharge le registre.
        self.assertFalse([e for e in got if e[0] in ("purge", "purge_batch")])
        self.assertTrue(all(line.purged for line in lines))

    def test_what_uninstalling_would_touch_still_goes_through_purge(self):
        journal = []
        table = FakeModuleTable(
            {
                "x_gone": "uninstalled",
                "x_needed": "uninstalled",
                "x_owner": "uninstalled",
                "x_live": "installed",
                "x_user": "installed",
            },
            deps=[("x_user", "x_needed")],
            data=["x_owner"],
            journal=journal,
        )
        lines = [
            FakeLine(n, journal=journal)
            for n in ("x_gone", "x_needed", "x_owner", "x_live")
        ]
        report, got = run_modules(lines, table)
        self.assertIn(("unlink", ("x_gone",)), got)
        self.assertEqual(got.count(("purge_batch", 3)), 1)
        self.assertNotIn(("purge", "x_gone"), got)
        self.assertEqual(report["rounds"][0][0]["purged"], 4)

    def test_the_rest_is_purged_in_bounded_committed_chunks(self):
        journal = []
        total = cleanup.CHUNK * 2 + 3
        lines = [FakeLine(f"x_mod_{i}", journal=journal) for i in range(total)]
        report, got = run_modules(lines, installed(lines, journal))
        sizes = [size for kind, size in got if kind == "purge_batch"]
        self.assertEqual(sizes, [cleanup.CHUNK, cleanup.CHUNK, 3])
        self.assertEqual(report["rounds"][0][0]["purged"], total)
        # Un COMMIT suit chaque paquet : un arrêt garde ce qui est fait.
        # (La première validation suit la création de l'assistant.)
        kinds = [entry[0] for entry in got if entry[0] != "purge"]
        self.assertEqual(kinds, ["commit"] + ["purge_batch", "commit"] * 3)

    def test_a_refused_chunk_isolates_only_its_own_lines(self):
        journal = []
        total = cleanup.CHUNK + 2
        lines = [FakeLine(f"x_mod_{i}", journal=journal) for i in range(total)]
        lines[-1].fails = 99
        report, got = run_modules(lines, installed(lines, journal))
        entry = report["rounds"][0][0]
        self.assertEqual(entry["purged"], total - 1)
        self.assertEqual([name for name, _msg in entry["errors"]], [lines[-1].name])
        # Le premier paquet, sain, n'est jamais repassé ligne à ligne.
        self.assertEqual(got.count(("purge", lines[0].name)), 1)

    def test_the_progress_is_announced_per_chunk(self):
        import contextlib
        import io

        journal = []
        total = cleanup.CHUNK + 20
        lines = [FakeLine(f"x_mod_{i}", journal=journal) for i in range(total)]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            run_modules(lines, installed(lines, journal))
        steps = [
            line[len(cleanup.STEP) :].strip()
            for line in out.getvalue().splitlines()
            if line.startswith(cleanup.STEP)
        ]
        label = cleanup.BATCH_LABEL
        self.assertIn(f"modules {cleanup.CHUNK}/{total} {label}", steps)
        self.assertIn(f"modules {total}/{total} {label}", steps)

    def test_the_relay_translates_the_progress_label(self):
        import contextlib
        import io

        echo = cleanup.make_echo(time.monotonic())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            echo(f"modules 50/120 {cleanup.BATCH_LABEL}")
        self.assertIn(f"50/120 {cleanup.t(cleanup.BATCH_LABEL)}", out.getvalue())


class TestTheReportSurvivesAnything(unittest.TestCase):
    """Sans rapport, on ne sait même pas si la base a été touchée.

    Quand `create({})` échoue, l'erreur est notée mais la transaction reste
    AVORTÉE. Une lecture de nom faite hors de tout garde meurt alors dessus,
    et le script entier s'arrête — aucun rapport, juste une trace.
    """

    def test_reading_the_names_is_inside_the_guard(self):
        # C'est la lecture des noms qui déclenche la requête, pas la
        # création : la laisser hors du `try` était le défaut — elle mourait
        # sur une transaction déjà avortée, sans rien pour la rattraper.
        source = cleanup.build_script(1, False)
        creation = source.index("wizard = env[model].create({})")
        garde = source.rindex("try:", 0, creation)
        noms = source.index("line.name or str(line.id)")
        rattrapage = source.index("except UserError:", noms)
        self.assertLess(garde, creation)
        self.assertLess(creation, noms)
        self.assertLess(noms, rattrapage)

    def test_a_failure_on_create_does_not_kill_the_run(self):
        models = {
            cleanup.ORDER[0][1]: FakeModel([], raise_on_create="boom"),
            cleanup.ORDER[2][1]: FakeModel([FakeLine("colonne")]),
        }
        report, _got = run_script(models, max_round=1)
        # La catégorie suivante a bien travaillé malgré l'échec de la
        # première.
        purged = {e["kind"]: e["purged"] for e in report["rounds"][0]}
        self.assertEqual(purged.get("columns"), 1)
        self.assertEqual(report["failed"][0][0], "models")

    def test_an_unexpected_failure_still_yields_a_report(self):
        class Explosive(dict):
            def __init__(self, journal):
                super().__init__()
                self.cr = FakeCursor(journal)

            def __contains__(self, key):
                raise RuntimeError("registre en miettes")

        import json as _json

        journal = []
        namespace = {"env": Explosive(journal)}
        exec(cleanup.build_script(1, False), namespace)  # noqa: S102
        report = _json.loads(_json.dumps(namespace["report"]))
        self.assertEqual(report["failed"][0][:2], ["*", "fatal"])
        self.assertIn("miettes", report["failed"][0][2])


class TestTheSilenceThatLookedLikeAHang(unittest.TestCase):
    """Dix-sept minutes sans une ligne, et l'on croit à une boucle infinie.

    Un outil qui affiche « ⧖ Nettoyage de … » puis PLUS RIEN peut très bien
    travailler — aucun verrou en attente, des requêtes qui changent à chaque
    instantané — mais un travail qui avance et un blocage se ressemblent
    trait pour trait quand aucun des deux ne parle. On interrompt alors une réparation à moitié
    faite, ce qui est le pire des deux mondes.
    """

    def test_the_pushed_script_announces_what_it_does(self):
        source = cleanup.build_script(1, False)
        self.assertIn(cleanup.STEP, source)
        self.assertIn("sys.stdout.flush()", source)

    def test_the_pushed_script_stays_python_2(self):
        """Il est exécuté par le shell de la version active, Odoo 10 et son
        Python 2.7 compris : une f-string ou un print(..., flush=) y est une
        erreur de syntaxe, et le nettoyage meurt avant d'avoir commencé."""
        arbre = ast.parse(cleanup.build_script(1, False))
        self.assertFalse(
            [n for n in ast.walk(arbre) if isinstance(n, ast.JoinedStr)]
        )
        self.assertFalse(
            [
                k
                for n in ast.walk(arbre)
                if isinstance(n, ast.Call)
                for k in n.keywords
                if k.arg == "flush"
            ]
        )

    def test_it_announces_each_pass(self):
        source = cleanup.build_script(1, False)
        self.assertIn('step("pass"', source)

    def test_the_parent_relays_each_line_AS_IT_ARRIVES(self):
        """Le test comportemental, et non plus un mot cherché dans le code.

        `capture_output=True` ne rend la main qu'à la fin : c'était la cause
        du silence, pas la lenteur elle-même. On vérifie donc qu'une ligne
        de progression ressort AVANT que le processus n'ait fini de parler.
        """
        import io

        lignes = [
            f"{cleanup.STEP} modules 1/3 vieux_module\n",
            "un journal Odoo sans rapport\n",
            f"{cleanup.STEP} columns 2/3 res_partner.x\n",
            f"{cleanup.START}\n",
            '{"rounds": [], "missing": [], "failed": []}\n',
            f"{cleanup.END}\n",
        ]
        vu = []

        class FauxProcessus:
            def __init__(self, lst):
                self.stdin = io.StringIO()
                self.pid = -1
                self._lst = lst

            @property
            def stdout(self):
                # Un générateur : chaque ligne n'existe qu'au moment où on
                # la lit, comme un vrai tube. Rendre la liste entière
                # laisserait passer une lecture en bloc.
                for rang, ligne in enumerate(self._lst):
                    vu.append(("lu", rang))
                    yield ligne

            def wait(self, timeout=None):
                return 0

            def poll(self):
                return 0

        class FauxGroupe:
            """Le groupe de lib_processus autour du faux processus."""

            code = 0

            def __init__(self, processus):
                self.processus = processus

            def attendre(self, timeout=None):
                return 0

            def vivant(self):
                return False

            def tuer(self, grace=None):
                return 0

        original = cleanup.lib_processus.lancer
        cleanup.lib_processus.lancer = lambda *a, **kw: FauxGroupe(
            FauxProcessus(lignes)
        )
        self.addCleanup(setattr, cleanup.lib_processus, "lancer", original)
        report = cleanup.run_shell(
            "db",
            "./config.conf",
            "script",
            echo=lambda ligne: vu.append(("relayé", ligne)),
        )
        self.assertEqual(report["rounds"], [])
        relayes = [x for x in vu if x[0] == "relayé"]
        self.assertEqual(
            [x[1] for x in relayes],
            ["modules 1/3 vieux_module", "columns 2/3 res_partner.x"],
        )
        # ET au fil de l'eau : le relais suit IMMÉDIATEMENT la lecture de
        # sa ligne. « quelque part avant la fin » ne suffirait pas — une
        # lecture en bloc suivie d'une boucle de relais passerait aussi.
        self.assertEqual(vu[vu.index(("lu", 0)) + 1], relayes[0])
        self.assertEqual(vu[vu.index(("lu", 2)) + 1], relayes[1])

    def test_the_relay_shows_the_elapsed_time(self):
        # Ce qui distingue « ça avance lentement » de « ça ne bouge plus ».
        import io
        import time as _time
        from contextlib import redirect_stdout

        echo = cleanup.make_echo(_time.monotonic() - 42)
        out = io.StringIO()
        with redirect_stdout(out):
            echo("modules 2/9 stock_deposit")
        self.assertIn("42", out.getvalue())
        self.assertIn("stock_deposit", out.getvalue())

    def test_the_slowness_is_announced_up_front(self):
        import inspect

        source = inspect.getsource(cleanup.main)
        self.assertIn("reloads the whole registry", source)

    def test_the_timeout_cannot_be_starved_by_silence(self):
        # Un délai vérifié DANS la boucle de lecture ne se déclencherait
        # jamais : cette boucle bloque tant qu'aucune ligne n'arrive, et
        # c'est exactement le cas qu'il faut couvrir.
        import inspect

        source = inspect.getsource(cleanup.run_shell)
        self.assertIn("threading.Timer", source)

    def test_the_timeout_stops_the_whole_group(self):
        """« ./odoo_bin.sh » est un script bash : arrêter son seul
        processus laisserait odoo-bin vivant sur la base, avec ses verrous.
        Un vrai groupe ici, dont l'enfant vit bien plus longtemps que le
        délai : il doit être mort dès le retour, et le retour suivre le
        délai de près."""
        import shutil
        import tempfile

        from script import lib_processus

        dossier = tempfile.mkdtemp(prefix="test_cleanup_groupe_")
        self.addCleanup(shutil.rmtree, dossier, True)
        temoin = os.path.join(dossier, "enfant.pid")
        reel = lib_processus.lancer

        def lancer(_cmd, **popen):
            return reel(
                [
                    "sh",
                    "-c",
                    f"sleep 300 & echo $! > {temoin}; cat >/dev/null; wait",
                ],
                **popen,
            )

        original = cleanup.lib_processus.lancer
        cleanup.lib_processus.lancer = lancer
        self.addCleanup(setattr, cleanup.lib_processus, "lancer", original)
        debut = time.monotonic()
        with self.assertRaises(RuntimeError) as ctx:
            cleanup.run_shell("db", "./config.conf", "script", timeout=1)
        # SIGTERM suffit à sh et à sleep : bien en deçà de GRACE.
        self.assertLess(time.monotonic() - debut, 1 + cleanup.GRACE / 2)
        self.assertIn(
            cleanup.t("The cleanup was still running after"),
            str(ctx.exception),
        )
        enfant = int(open(temoin).read())
        try:
            with open(f"/proc/{enfant}/stat", "rb") as fh:
                etat = fh.read().rsplit(b")", 1)[1].split()[0]
        except OSError:
            etat = b"absent"
        self.assertIn(etat, (b"Z", b"absent"), "odoo-bin survit au délai")

    def test_a_timeout_is_reported_as_such(self):
        # Sans cela, un arrêt à l'expiration se lisait « le nettoyage n'a
        # produit aucun rapport » — un diagnostic faux.
        import inspect

        source = inspect.getsource(cleanup.run_shell)
        self.assertIn("was still running after", source)
        self.assertLess(
            source.index("was still running after"),
            source.index("produced no report"),
        )


class TestTheScriptDeclaresItsEncoding(unittest.TestCase):
    """Odoo 9 et 10 lisent l'entrée du shell comme un fichier Python 2.

    Un script non ASCII sans déclaration d'encodage y meurt en erreur de
    syntaxe avant sa première ligne, et le rapport manque.
    """

    def pousser(self, script):
        import io

        class FauxProcessus:
            def __init__(self):
                self.stdin = io.StringIO()
                self.stdin.close = lambda: None
                self.stdout = iter(
                    [f"{cleanup.START}\n", "{}\n", f"{cleanup.END}\n"]
                )
                self.pid = -1

            def wait(self, timeout=None):
                return 0

            def poll(self):
                return 0

        class FauxGroupe:
            """Le groupe de lib_processus autour du faux processus."""

            code = 0

            def __init__(self, processus):
                self.processus = processus

            def attendre(self, timeout=None):
                return 0

            def vivant(self):
                return False

            def tuer(self, grace=None):
                return 0

        faux = FauxProcessus()
        original = cleanup.lib_processus.lancer
        cleanup.lib_processus.lancer = lambda *a, **kw: FauxGroupe(faux)
        self.addCleanup(setattr, cleanup.lib_processus, "lancer", original)
        cleanup.run_shell("db", "./config.conf", script)
        return faux.stdin.getvalue()

    def test_un_script_sans_declaration_la_recoit(self):
        envoye = self.pousser("print('modèle')\n")
        self.assertEqual(envoye, "# -*- coding: utf-8 -*-\nprint('modèle')\n")

    def test_une_declaration_presente_n_est_pas_doublee(self):
        envoye = self.pousser(cleanup.SHELL_SCRIPT)
        self.assertEqual(envoye, cleanup.SHELL_SCRIPT)


class TestTheCascadeThatKilledEverything(unittest.TestCase):
    """Une catégorie en échec ne doit pas emporter les six autres.

    Une entrée qui échoue laisse la transaction avortée ; si rien ne la
    remet d'aplomb, chaque catégorie suivante meurt sur « savepoint does
    not exist » ou « current transaction is aborted », et le rapport
    annonce 0 purgé sur toute la ligne pour une seule panne.
    """

    def build(self):
        journal = []
        cursor = AbortingCursor(journal)
        coupable = CommittingLine("colonne_morte", cursor, journal=journal)
        models = {
            cleanup.ORDER[1][1]: FakeModel([coupable]),
            cleanup.ORDER[2][1]: FakeModel([FakeLine("suivante", journal=journal)]),
            cleanup.ORDER[3][1]: FakeModel([FakeLine("encore", journal=journal)]),
        }
        return run_script(models, max_round=1, cursor=cursor)

    def test_the_categories_after_it_still_work(self):
        report, _got = self.build()
        purged = {e["kind"]: e["purged"] for e in report["rounds"][0]}
        self.assertEqual(purged.get("columns"), 1)
        self.assertEqual(purged.get("tables"), 1)

    def test_nobody_else_reports_an_aborted_transaction(self):
        # C'est la SIGNATURE de la cascade : six lignes qui ne disent rien
        # de leur propre catégorie, seulement qu'une autre a échoué avant.
        report, _got = self.build()
        contamines = [
            entry
            for round_ in report["rounds"]
            for entry in round_
            for _name, message in entry["errors"]
            if "transaction is aborted" in message
        ]
        self.assertEqual(contamines, [])
        self.assertEqual(report["failed"], [])

    def test_the_real_failure_is_still_reported(self):
        # Rattraper ne veut pas dire taire : la colonne n'a PAS été purgée.
        report, _got = self.build()
        entry = [e for e in report["rounds"][0] if e["kind"] == "modules"][0]
        self.assertEqual(entry["purged"], 0)
        self.assertIn("savepoint", entry["errors"][0][1])

    def test_the_transaction_is_put_back_on_its_feet(self):
        _report, got = self.build()
        self.assertIn(("rollback", None), got)


class TestADeadCreateDoesNotContaminate(unittest.TestCase):
    def test_the_next_category_is_not_dragged_down(self):
        # `create({})` qui échoue laisse la transaction avortée : sans
        # rollback, la catégorie suivante mourait sur l'erreur d'une autre.
        journal = []
        cursor = AbortingCursor(journal)

        class MortAuDepart(FakeModel):
            def create(self, values):
                cursor.aborted = True
                raise RuntimeError("registre indisponible")

        models = {
            cleanup.ORDER[0][1]: MortAuDepart([]),
            cleanup.ORDER[2][1]: FakeModel([FakeLine("colonne", journal=journal)]),
        }
        report, _got = run_script(models, max_round=1, cursor=cursor)
        purged = {e["kind"]: e["purged"] for e in report["rounds"][0]}
        self.assertEqual(purged.get("columns"), 1)
        self.assertEqual(report["failed"][0][0], "models")
        self.assertIn("registre", report["failed"][0][2])


class TestGoingRoundAgain(unittest.TestCase):
    def test_an_entry_back_after_its_purge_is_a_leftover(self):
        # Un module laissé « to remove » : purge() rend la main sans
        # erreur, et find() le ramène à la passe suivante. Le recompter
        # faisait tourner toutes les passes pour annoncer « rien ne reste ».
        journal = []

        class Revenant(FakeLine):
            def purge(self):
                self.journal.append(("purge", self.name))
                return True

        modele = cleanup.ORDER[1][1]
        models = {
            modele: FakeModel(
                [
                    Revenant("coince", journal=journal),
                    FakeLine("sain", journal=journal),
                ]
            )
        }
        report, _got = run_script(models, max_round=10)
        self.assertEqual(len(report["rounds"]), 2)
        self.assertEqual(report["rounds"][0][0]["purged"], 2)
        self.assertEqual(report["rounds"][1][0]["purged"], 0)
        self.assertEqual(
            [nom for nom, _msg in report["rounds"][1][0]["errors"]],
            ["coince"],
        )
        self.assertEqual(journal.count(("purge", "coince")), 1)
        restes = cleanup.leftovers(report)
        self.assertEqual([nom for _k, nom, _m in restes], ["coince"])

    def test_what_one_pass_refused_the_next_may_take(self):
        # LE point, et la raison même de boucler : une entrée refuse TANT QUE
        # sa voisine est là. Une ligne qui guérirait toute seule n'existe pas
        # — ce qui existe, c'est une dépendance qui tombe.
        etat = {"table_partie": False}

        class Dependante(FakeLine):
            def purge(self):
                if not etat["table_partie"]:
                    raise RuntimeError("la table la retient encore")
                self.fails = -1

        class Liberatrice(FakeLine):
            def purge(self):
                etat["table_partie"] = True
                self.fails = -1

        modele_col, modele_tab = cleanup.ORDER[2][1], cleanup.ORDER[3][1]
        models = {
            modele_col: FakeModel([Dependante("colonne_liee")]),
            modele_tab: FakeModel([Liberatrice("vieille_table")]),
        }
        report, _got = run_script(models, max_round=5)
        # Passe 1 : la colonne refuse, la table part → du progrès, on continue.
        self.assertEqual(report["rounds"][0][0]["purged"], 0)
        self.assertEqual(report["rounds"][0][1]["purged"], 1)
        # Passe 2 : la colonne cède, sa dépendance étant partie.
        self.assertEqual(report["rounds"][1][0]["purged"], 1)

    def test_a_pass_that_repairs_nothing_ends_it(self):
        # Rien n'a changé dans la base : une passe de plus rendrait le même
        # refus. Boucler serait des minutes brûlées pour rien.
        models = {cleanup.ORDER[0][1]: FakeModel([FakeLine("never", fails=99)])}
        report, _got = run_script(models, max_round=8)
        self.assertEqual(len(report["rounds"]), 1)
        self.assertEqual(len(report["rounds"][0][0]["errors"]), 1)

    def test_the_loop_stops_when_a_pass_repairs_nothing(self):
        # Ce qui résistait au tour d'avant résistera encore : boucler
        # jusqu'à max_round brûlerait des minutes pour rien.
        models = {cleanup.ORDER[0][1]: FakeModel([FakeLine("never", fails=99)])}
        report, _got = run_script(models, max_round=8)
        self.assertEqual(len(report["rounds"]), 1)

    def test_nothing_to_do_is_one_pass(self):
        models = {cleanup.ORDER[0][1]: FakeModel([])}
        report, _got = run_script(models, max_round=8)
        self.assertEqual(len(report["rounds"]), 1)


class TestWhatIsAbsentIsSkipped(unittest.TestCase):
    def test_a_missing_wizard_is_noted_not_fatal(self):
        # `property` n'existe plus en 18.0 : Odoo y a remplacé ir.property
        # par une colonne jsonb. Échouer dessus arrêterait le nettoyage sur
        # une version où il n'a plus lieu d'être.
        models = {cleanup.ORDER[0][1]: FakeModel([])}
        report, _got = run_script(models, max_round=1)
        self.assertIn("properties", report["missing"])
        self.assertIn("indexes", report["missing"])

    def test_a_kind_is_noted_once(self):
        models = {cleanup.ORDER[0][1]: FakeModel([FakeLine("x", fails=1)])}
        report, _got = run_script(models, max_round=5)
        self.assertEqual(report["missing"].count("properties"), 1)


class TestTheDryRun(unittest.TestCase):
    def test_it_purges_nothing(self):
        journal = []
        lines = [FakeLine("a", journal=journal)]
        models = {cleanup.ORDER[0][1]: FakeModel(lines)}
        report, got = run_script(models, max_round=5, dry_run=True)
        self.assertEqual(journal, [])
        self.assertNotIn(("commit", None), got)
        self.assertEqual(report["rounds"][0][0]["would"], ["a"])

    def test_it_undoes_what_merely_looking_caused(self):
        # `purge_modules.find()` PURGE de lui-même : une simulation écrivait
        # donc pour de bon, ce qui lui retire tout son sens. On défait ce
        # que la lecture a provoqué — possible ici, justement parce qu'on
        # n'a validé aucune entrée.
        journal = []
        models = {cleanup.ORDER[0][1]: FakeModel([FakeLine("a", journal=journal)])}
        _report, got = run_script(models, max_round=5, dry_run=True)
        self.assertIn(("rollback", None), got)
        self.assertNotIn(("commit", None), got)

    def test_it_does_a_single_pass(self):
        # Rien ne change, donc rien ne se libère : boucler serait du vent.
        models = {cleanup.ORDER[0][1]: FakeModel([FakeLine("a")])}
        report, _got = run_script(models, max_round=9, dry_run=True)
        self.assertEqual(len(report["rounds"]), 1)


class TestTheReport(unittest.TestCase):
    def setUp(self):
        from script.todo import todo_i18n

        self.addCleanup(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "en"

    def test_leftovers_are_a_warning_not_a_failure(self):
        report = {
            "rounds": [
                [
                    {
                        "kind": "models",
                        "purged": 3,
                        "errors": [["x", "held"]],
                        "would": [],
                    }
                ]
            ],
            "missing": [],
            "failed": [],
        }
        text = cleanup.render(report, "db")
        self.assertIn("⚠️", text)
        self.assertIn("not a failure", text)

    def test_all_clean_says_so(self):
        report = {
            "rounds": [[{"kind": "models", "purged": 3, "errors": [], "would": []}]],
            "missing": [],
            "failed": [],
        }
        self.assertIn("✅", cleanup.render(report, "db"))

    def test_a_dry_run_is_not_read_as_refusals(self):
        # 586 candidats ne sont pas 586 refus : la première version les
        # affichait comme des échecs.
        report = {
            "rounds": [
                [
                    {
                        "kind": "columns",
                        "purged": 0,
                        "errors": [],
                        "would": ["a", "b"],
                    }
                ]
            ],
            "missing": [],
            "failed": [],
        }
        text = cleanup.render(report, "db")
        self.assertIn("would be purged", text)
        self.assertNotIn("⚠️", text)


class TestTheMigrationRunsItBeforeTheSmokeTest(unittest.TestCase):
    """Interroger les pages sur une base encombrée fait chercher à côté."""

    def source(self):
        import inspect

        from script.todo.todo_upgrade import TodoUpgrade

        return inspect.getsource(TodoUpgrade.execute_odoo_upgrade)

    def test_it_runs_before_both_smoke_tests(self):
        source = self.source()
        self.assertEqual(source.count("prompt_database_cleanup"), 2)
        for _ in range(2):
            nettoyage = source.index("prompt_database_cleanup")
            mesure = source.index("prompt_smoke_public_url")
            self.assertLess(nettoyage, mesure)
            source = source[mesure + 1 :]

    def test_it_gets_a_real_terminal(self):
        import inspect

        from script.todo.todo_upgrade import TodoUpgrade

        source = inspect.getsource(TodoUpgrade.prompt_database_cleanup)
        self.assertIn("run_tool(", source)
        self.assertNotIn("todo_upgrade_execute", source)
        capture = inspect.getsource(TodoUpgrade.run_captured)
        self.assertIn("run_captured", inspect.getsource(TodoUpgrade.run_tool))
        # Un pseudo-terminal, jamais un tube : derrière un tube
        # `can_ask()` rend False et l'outil cesse de poser sa question.
        self.assertIn("pty.spawn", capture)
        self.assertNotIn("subprocess.PIPE", capture)

    def test_saying_no_cleans_nothing(self):
        # Le défaut ne retire pas le choix : il ne fait qu'en proposer un.
        import contextlib
        import io

        from script.todo import todo_i18n
        from script.todo.todo_upgrade import TodoUpgrade

        self.addCleanup(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "en"
        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        upgrade.dct_progression = {}
        upgrade.lst_command_executed = []
        upgrade.write_config = lambda: None
        lst_cmd = []
        upgrade.run_captured = lambda cmd: lst_cmd.append(cmd) or 0
        upgrade.ask_gate = lambda prompt, default="": "n" or default
        with contextlib.redirect_stdout(io.StringIO()):
            upgrade.prompt_database_cleanup("db")
        self.assertEqual(lst_cmd, [])

    def test_the_default_cleans(self):
        # Entrée nettoie : le nettoyage précède les tests de fumée, et une
        # base encombrée de tables mortes fait échouer des pages pour une
        # raison qui n'a rien à voir avec la migration.
        import contextlib
        import io

        from script.todo.todo_upgrade import TodoUpgrade

        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        upgrade.dct_progression = {}
        upgrade.lst_command_executed = []
        upgrade.write_config = lambda: None
        lst_cmd = []
        upgrade.run_captured = lambda cmd: lst_cmd.append(cmd) or 0
        upgrade.ask_gate = lambda prompt, default="": "" or default
        with contextlib.redirect_stdout(io.StringIO()):
            upgrade.prompt_database_cleanup("db")
        self.assertEqual(len(lst_cmd), 1)
        self.assertIn("database_cleanup.py", lst_cmd[0])

    def test_yes_runs_it_on_that_database(self):
        from script.todo.todo_upgrade import TodoUpgrade

        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        upgrade.dct_progression = {}
        upgrade.lst_command_executed = []
        upgrade.write_config = lambda: None
        lst_cmd = []
        upgrade.run_captured = lambda cmd: lst_cmd.append(cmd) or 0
        upgrade.ask_gate = lambda prompt, default="": "y" or default
        upgrade.prompt_database_cleanup("db_upgrade_18")
        self.assertEqual(len(lst_cmd), 1)
        self.assertIn("database_cleanup.py", lst_cmd[0])
        self.assertIn("-d db_upgrade_18", lst_cmd[0])


class TestNothingToPurgeIsNotAFailure(unittest.TestCase):
    """Le module signale le VIDE par une exception.

    `raise UserError("No orphaned models found")` : le compter comme un
    échec faisait passer une base saine pour une base cassée, avec quatre
    avertissements sur cinq catégories.
    """

    def test_the_pushed_script_separates_it(self):
        source = cleanup.build_script(1, False)
        self.assertIn("except UserError:", source)
        vide = source.index("except UserError:")
        echec = source.index('note(label, "-", exc)')
        self.assertLess(vide, echec, "l'ordre des except décide")

    def test_it_is_reported_as_zero_not_as_an_error(self):
        install_fake_odoo_exceptions(self)

        class Empty(FakeModel):
            def create(self, values):
                raise UserError("No orphaned models found")

        models = {cleanup.ORDER[0][1]: Empty([])}
        report, _got = run_script(models, max_round=1)
        entry = report["rounds"][0][0]
        self.assertEqual(entry["purged"], 0)
        self.assertEqual(entry["errors"], [])
        self.assertEqual(report["failed"], [])


class TestTheModuleIsInstalledFirst(unittest.TestCase):
    """Sans le module, aucun assistant n'existe et l'outil dit « rien ».

    Ce silence se lit comme un succès. La migration l'installait à l'étape
    3, donc APRÈS le nettoyage de l'étape 2 : l'ordre rendait l'outil
    inutile au premier passage.
    """

    def test_it_checks_the_state_before_cleaning(self):
        import inspect

        source = inspect.getsource(cleanup.main)
        self.assertIn("module_state(", source)
        self.assertLess(source.index("module_state("), source.index("run_shell("))

    def test_it_installs_when_absent(self):
        import inspect

        source = inspect.getsource(cleanup.main)
        self.assertIn('state != "installed"', source)
        self.assertIn("install_module(", source)

    def test_a_failed_install_stops_there(self):
        # Nettoyer sans le module rendrait « rien à faire » sur une base qui
        # en avait besoin.
        import inspect

        source = inspect.getsource(cleanup.main)
        install = source.index("install_module(")
        self.assertIn("return 2", source[install : install + 400])


class TestTheMigrationNoLongerAsksTwice(unittest.TestCase):
    def test_the_manual_cleanup_prompt_is_gone(self):
        # Le faire à la main après l'avoir fait automatiquement.
        import inspect

        from script.todo.todo_upgrade import TodoUpgrade

        source = inspect.getsource(TodoUpgrade.execute_odoo_upgrade)
        self.assertNotIn("Did you finish to clean database", source)
        self.assertNotIn("Go to Settings / Technical / Cleanup", source)

    def test_the_late_install_is_gone_too(self):
        # Elle arrivait à l'étape 3, après l'usage de l'étape 2 : l'outil
        # pose désormais le module lui-même, au bon moment.
        import inspect

        from script.todo.todo_upgrade import TodoUpgrade

        source = inspect.getsource(TodoUpgrade.execute_odoo_upgrade)
        self.assertNotIn("install_addons.sh {database_name} database_cleanup", source)


class TestItRefusesTheWrongOdooVersion(unittest.TestCase):
    """Un Odoo plus ancien sur une base plus récente ÉCRIT avant d'échouer."""

    def test_a_mismatch_is_refused(self):
        original_checkout = cleanup.checkout_version
        original_db = cleanup.database_version
        cleanup.checkout_version = lambda: "14.0"
        cleanup.database_version = lambda database: "17.0"
        self.addCleanup(setattr, cleanup, "checkout_version", original_checkout)
        self.addCleanup(setattr, cleanup, "database_version", original_db)
        message = cleanup.require_matching_version("db")
        self.assertIsNotNone(message)
        self.assertIn("14.0", message)
        self.assertIn("17.0", message)

    def test_a_match_passes(self):
        original_checkout = cleanup.checkout_version
        original_db = cleanup.database_version
        cleanup.checkout_version = lambda: "17.0"
        cleanup.database_version = lambda database: "17.0"
        self.addCleanup(setattr, cleanup, "checkout_version", original_checkout)
        self.addCleanup(setattr, cleanup, "database_version", original_db)
        self.assertIsNone(cleanup.require_matching_version("db"))

    def test_not_knowing_does_not_block(self):
        # Refuser sur une supposition empêcherait de nettoyer là où c'est
        # possible.
        original_checkout = cleanup.checkout_version
        cleanup.checkout_version = lambda: None
        self.addCleanup(setattr, cleanup, "checkout_version", original_checkout)
        self.assertIsNone(cleanup.require_matching_version("db"))


def ligne_de(nom, **attributs):
    """Une ligne d'assistant avec les champs que lit la protection."""
    import types

    line = FakeLine(nom)
    for cle, valeur in attributs.items():
        setattr(line, cle, types.SimpleNamespace(**valeur))
    return line


# Un module installé que le registre ne charge pas (x_lot_edit) et un
# module chargé (x_dossier_lot) qui ajoute une colonne à un modèle tiers.
PROPRIETAIRES = {
    "SELECT name FROM ir_module_module": [("x_lot_edit",), ("x_dossier_lot",)],
    "FROM ir_model m": [("x.lot.edit", "x_lot_edit")],
    "information_schema.columns": [(1,)],
    "FROM ir_model_fields f": [
        ("x.dossier", "lot_edit_id", "x_dossier_lot", None),
        ("x.lot.edit", "group_ids", "x_lot_edit", "x_lot_edit_group_rel"),
    ],
    "FROM ir_model_relation r": [("x_lot_edit_field_rel", "x_lot_edit")],
}


class TestWhatAModuleOfTheDatabaseOwnsStays(unittest.TestCase):
    """Un module installé mais non chargé garde ses modèles, ses tables,
    ses colonnes et ses xmlid : les purger détruit les données que sa
    propre migration attend au palier suivant."""

    def lancer(self, models, rows=PROPRIETAIRES, dry_run=False):
        import json

        journal = []
        cursor = FakeCursor(journal, rows=rows)
        env = FakeEnv(models, journal, cursor=cursor)
        env.registry = type("R", (), {"_init_modules": {"x_dossier_lot"}})()
        namespace = {"env": env}
        exec(cleanup.build_script(1, dry_run), namespace)  # noqa: S102
        return json.loads(json.dumps(namespace["report"]))

    def test_models_tables_columns_and_data_of_owned_modules_stay(self):
        lignes = {
            "models": [ligne_de("x.lot.edit"), ligne_de("x.orphelin")],
            "tables": [
                ligne_de("x_lot_edit"),
                ligne_de("x_lot_edit_field_rel"),
                ligne_de("x_lot_edit_group_rel"),
                ligne_de("x_table_morte"),
            ],
            "columns": [
                ligne_de("lot_edit_id", model_id={"model": "x.dossier"}),
                # Même nom de colonne, autre modèle : elle part.
                ligne_de("lot_edit_id", model_id={"model": "x.autre"}),
            ],
            "data": [
                ligne_de(
                    "x_lot_edit.action", data_id={"module": "x_lot_edit"}
                ),
                ligne_de("x_parti.vue", data_id={"module": "x_parti"}),
            ],
        }
        models = {
            model: FakeModel(lignes[kind])
            for kind, model in cleanup.ORDER
            if kind in lignes
        }
        report = self.lancer(models)
        purge = {
            kind: [line.name for line in lignes[kind] if line.purged]
            for kind in lignes
        }
        self.assertEqual(purge["models"], ["x.orphelin"])
        self.assertEqual(purge["tables"], ["x_table_morte"])
        self.assertEqual(purge["columns"], ["lot_edit_id"])
        self.assertFalse(lignes["columns"][0].purged)
        self.assertTrue(lignes["columns"][1].purged)
        self.assertEqual(purge["data"], ["x_parti.vue"])
        gardes = {(k, n): (m, charge) for k, n, m, charge in report["kept"]}
        self.assertEqual(
            gardes[("models", "x.lot.edit")], ("x_lot_edit", False)
        )
        self.assertEqual(
            gardes[("columns", "lot_edit_id")], ("x_dossier_lot", True)
        )
        self.assertIn(("tables", "x_lot_edit_group_rel"), gardes)
        self.assertIn(("tables", "x_lot_edit_field_rel"), gardes)
        self.assertEqual(len(report["kept"]), 6)

    def test_kept_entries_are_not_announced_in_a_dry_run(self):
        models = {
            "cleanup.purge.wizard.table": FakeModel(
                [ligne_de("x_lot_edit"), ligne_de("x_table_morte")]
            )
        }
        report = self.lancer(models, dry_run=True)
        would = [n for e in report["rounds"][0] for n in e["would"]]
        self.assertEqual(would, ["x_table_morte"])

    def test_unreadable_ownership_purges_nothing_it_protects(self):
        class Muet(FakeCursor):
            def execute(self, sql):
                raise RuntimeError("relation absente")

        lignes = [ligne_de("x_table_morte")]
        journal = []
        env = FakeEnv(
            {"cleanup.purge.wizard.table": FakeModel(lignes)},
            journal,
            cursor=Muet(journal),
        )
        namespace = {"env": env}
        exec(cleanup.build_script(1, False), namespace)  # noqa: S102
        self.assertFalse(lignes[0].purged)
        self.assertTrue(namespace["report"]["failed"])

    def test_an_installed_module_without_code_is_not_uninstalled(self):
        # La purge OCA des modules désinstalle un module installé sans
        # code ; ses tables partaient alors à la passe suivante.
        lignes = [ligne_de("x_lot_edit"), ligne_de("x_parti")]
        report = self.lancer(
            {"cleanup.purge.wizard.module": FakeModel(lignes)}
        )
        self.assertFalse(lignes[0].purged)
        self.assertTrue(lignes[1].purged)
        self.assertEqual(
            report["kept"], [["modules", "x_lot_edit", "x_lot_edit", False]]
        )

    def test_the_kept_list_is_the_one_of_the_last_pass(self):
        # Une entrée gardée à une passe puis purgée à la suivante ne reste
        # pas annoncée comme gardée.
        import json

        class Changeant(FakeCursor):
            passes = 0

            def execute(self, sql):
                if "SELECT name FROM ir_module_module" in sql:
                    Changeant.passes += 1
                rows = self.rows if Changeant.passes < 2 else {}
                self._last = []
                for fragment, valeur in rows.items():
                    if fragment in sql:
                        self._last = list(valeur)
                        break

        lignes = [ligne_de("x_lot_edit"), ligne_de("x_table_morte")]
        journal = []
        env = FakeEnv(
            {"cleanup.purge.wizard.table": FakeModel(lignes)},
            journal,
            cursor=Changeant(journal, rows=PROPRIETAIRES),
        )
        env.registry = type("R", (), {"_init_modules": set()})()
        namespace = {"env": env}
        exec(cleanup.build_script(3, False), namespace)  # noqa: S102
        report = json.loads(json.dumps(namespace["report"]))
        self.assertTrue(lignes[0].purged)
        self.assertEqual(report["kept"], [])

    def test_a_table_with_its_own_name_is_known_by_its_columns(self):
        # Un modèle protégé dont la table ne porte pas le nom deviné : la
        # table se reconnaît à ses colonnes, toutes des champs du modèle.
        rows = dict(PROPRIETAIRES)
        rows["FROM ir_model_fields f"] = [
            ("x.lot.edit", "name", "x_lot_edit", None),
            ("x.lot.edit", "lot_id", "x_lot_edit", None),
        ]
        rows["information_schema.columns"] = [
            ("id",),
            ("name",),
            ("lot_id",),
            ("create_uid",),
        ]
        lignes = [ligne_de("x_ancien_nom")]
        report = self.lancer(
            {"cleanup.purge.wizard.table": FakeModel(lignes)}, rows=rows
        )
        self.assertFalse(lignes[0].purged)
        self.assertEqual(
            report["kept"],
            [["tables", "x_ancien_nom", "x_lot_edit", False]],
        )

    def test_the_render_names_the_module_not_loaded(self):
        report = {
            "rounds": [[]],
            "missing": [],
            "failed": [],
            "kept": [["tables", "x_lot_edit", "x_lot_edit", False]],
        }
        texte = cleanup.render(report, "db")
        self.assertIn("x_lot_edit", texte)
        self.assertIn(cleanup.t("installed module not loaded"), texte)


if __name__ == "__main__":
    unittest.main()
