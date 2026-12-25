#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Une migration peut réussir et servir quand même des 500.

Mesuré sur une vraie migration 12 → 13 : tous les modules chargés, aucune
erreur au journal, et pourtant deux pages publiques sur trente-trois
répondaient 500 — un billet de blogue et /contactus. Rien ne les distinguait
avant de les demander.

La liste vient du sitemap, celle qu'Odoo publie pour les moteurs de
recherche. Elle ne se lit PAS depuis « odoo-bin shell » : enumerate_pages()
réclame http.root.get_db_router(request.db) et lève « object unbound » sans
requête réelle. D'où le serveur démarré, interrogé, arrêté.
"""

import os
import sys
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(REPO, "script", "odoo", "migration"))

import smoke_public_url as smoke  # noqa: E402


class TestTheUrlAreBroughtHome(unittest.TestCase):
    """Le sitemap porte le domaine du site ; on teste une base locale."""

    def test_the_host_is_replaced(self):
        # Garder le domaine ferait interroger la PRODUCTION depuis une
        # migration. C'est le genre d'erreur qui ne se voit qu'après.
        url = smoke.local_url(
            "http://127.0.0.1:8169", "https://technolibre.ca/blog/x-3/post/y-5"
        )
        self.assertEqual(url, "http://127.0.0.1:8169/blog/x-3/post/y-5")

    def test_a_query_string_survives(self):
        url = smoke.local_url("http://127.0.0.1:8169", "https://a.ca/p?x=1")
        self.assertEqual(url, "http://127.0.0.1:8169/p?x=1")

    def test_a_bare_domain_becomes_the_root(self):
        url = smoke.local_url("http://127.0.0.1:8169", "https://a.ca")
        self.assertEqual(url, "http://127.0.0.1:8169/")

    def test_a_trailing_slash_on_the_base_does_not_double(self):
        url = smoke.local_url("http://127.0.0.1:8169/", "https://a.ca/p")
        self.assertEqual(url, "http://127.0.0.1:8169/p")


class TestReadingTheSitemap(unittest.TestCase):
    def setUp(self):
        self.answers = {}
        self.original = smoke.fetch

        # `fetch` rend TROIS valeurs depuis qu'il porte l'URL finale.
        # Un faux resté à deux casse chaque appelant sur un « not enough
        # values to unpack » qui n'apprend rien de la panne réelle.
        def faux(url, timeout=30):
            statut, corps = self.answers.get(url, (404, ""))
            return statut, corps, url

        smoke.fetch = faux
        self.addCleanup(setattr, smoke, "fetch", self.original)

    def test_a_plain_sitemap(self):
        self.answers["http://h/sitemap.xml"] = (
            200,
            "<urlset><loc>https://a.ca/x</loc><loc>https://a.ca/y</loc></urlset>",
        )
        lst_url, status = smoke.sitemap_urls("http://h")
        self.assertEqual(status, 200)
        self.assertEqual(lst_url, ["http://h/x", "http://h/y"])

    def test_an_index_is_followed(self):
        # Odoo découpe le sitemap au-delà d'un certain nombre de pages : ne
        # pas descendre d'un cran ferait tester deux fichiers XML au lieu du
        # site, et conclure « tout va bien ».
        self.answers["http://h/sitemap.xml"] = (
            200,
            "<sitemapindex><loc>https://a.ca/sitemap-1-1.xml</loc></sitemapindex>",
        )
        self.answers["http://h/sitemap-1-1.xml"] = (
            200,
            "<urlset><loc>https://a.ca/deep</loc></urlset>",
        )
        lst_url, _status = smoke.sitemap_urls("http://h")
        self.assertEqual(lst_url, ["http://h/deep"])

    def test_duplicates_are_dropped(self):
        self.answers["http://h/sitemap.xml"] = (
            200,
            "<urlset><loc>https://a.ca/x</loc><loc>https://a.ca/x</loc></urlset>",
        )
        lst_url, _status = smoke.sitemap_urls("http://h")
        self.assertEqual(lst_url, ["http://h/x"])

    def test_an_unreachable_sitemap_is_reported_not_taken_as_empty(self):
        # Sans cela, un sitemap injoignable se lirait comme « aucune page à
        # tester », c'est-à-dire comme un succès.
        lst_url, status = smoke.sitemap_urls("http://h")
        self.assertEqual(lst_url, [])
        self.assertEqual(status, 404)


class TestWhatCountsAsAFailure(unittest.TestCase):
    def setUp(self):
        self.answers = {}
        self.original = smoke.fetch

        # `fetch` rend TROIS valeurs depuis qu'il porte l'URL finale.
        # Un faux resté à deux casse chaque appelant sur un « not enough
        # values to unpack » qui n'apprend rien de la panne réelle.
        def faux(url, timeout=30):
            statut, corps = self.answers.get(url, (200, ""))
            return statut, corps, url

        smoke.fetch = faux
        self.addCleanup(setattr, smoke, "fetch", self.original)

    def test_a_500_fails(self):
        self.answers["http://h/bad"] = (500, "")
        self.assertEqual(
            smoke.check_urls(["http://h/bad"]),
            [("http://h/bad", 500, [], "http://h/bad")],
        )

    def test_a_404_fails_too(self):
        # Le sitemap est la liste PUBLIQUE : une page qui y figure et répond
        # 404 est aussi fausse qu'un 500, juste plus discrète.
        self.answers["http://h/gone"] = (404, "")
        self.assertEqual(len(smoke.check_urls(["http://h/gone"])), 1)

    def test_no_answer_at_all_fails(self):
        self.answers["http://h/dead"] = (0, "")
        self.assertEqual(
            smoke.check_urls(["http://h/dead"]),
            [("http://h/dead", 0, [], "http://h/dead")],
        )

    def test_a_200_passes(self):
        self.assertEqual(smoke.check_urls(["http://h/ok"]), [])


class TestTheReport(unittest.TestCase):
    def setUp(self):
        from script.todo import todo_i18n

        self.addCleanup(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "en"

    def test_all_green_says_how_many(self):
        text = smoke.render(["a", "b"], [])
        self.assertIn("2", text)
        self.assertIn("✅", text)

    def test_a_failure_shows_the_status_and_the_url(self):
        text = smoke.render(["a"], [("http://h/blog/x", 500, [], "http://h/blog/x")])
        self.assertIn("500", text)
        self.assertIn("http://h/blog/x", text)

    def test_an_empty_sitemap_is_not_a_success(self):
        # « rien testé » ne doit pas se lire « rien de cassé ».
        text = smoke.render([], [])
        self.assertIn("⚠️", text)


class TestTheServerIsAlwaysStopped(unittest.TestCase):
    """Un serveur oublié tient le port et fait échouer le palier suivant."""

    def test_it_is_terminated_even_when_the_sitemap_fails(self):
        stopped = []

        class FakeServer:
            def terminate(self):
                stopped.append("terminate")

            def wait(self, timeout=None):
                return 0

            def kill(self):
                stopped.append("kill")

        original_start = smoke.start_server
        original_wait = smoke.wait_ready
        original_stop = smoke.stop_server
        original_port = smoke.port_is_taken
        smoke.start_server = lambda db, port, cfg="./config.conf", log_path=None: (
            FakeServer()
        )
        smoke.wait_ready = lambda base, timeout=180, **k: False
        smoke.stop_server = lambda server: stopped.append("terminate")
        smoke.port_is_taken = lambda port, host="127.0.0.1": False
        self.addCleanup(setattr, smoke, "start_server", original_start)
        self.addCleanup(setattr, smoke, "wait_ready", original_wait)
        self.addCleanup(setattr, smoke, "stop_server", original_stop)
        self.addCleanup(setattr, smoke, "port_is_taken", original_port)
        original_forget = smoke.forget_cached_sitemap
        smoke.forget_cached_sitemap = lambda db: stopped.append("forget")
        self.addCleanup(
            setattr, smoke, "forget_cached_sitemap", original_forget
        )
        with self.assertRaises(RuntimeError):
            smoke.run("db", 8169, "./config.conf")
        # Le cache part AVANT le démarrage : effacé après, le premier
        # /sitemap.xml aurait déjà été servi.
        self.assertEqual(stopped, ["forget", "terminate"])

    def test_a_distinct_port_by_default(self):
        # 8069 est souvent pris par l'instance de travail : le lui voler
        # ferait échouer le test pour une raison sans rapport.
        self.assertNotEqual(smoke.DEFAULT_PORT, 8069)


class TestAParallelMigrationGetsItsOwnPort(unittest.TestCase):
    """Deux migrations en parallèle démarrent chacune leur Odoo."""

    def test_the_usual_port_when_it_is_free(self):
        import socket

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            libre = sock.getsockname()[1]
        self.assertEqual(smoke.free_port(libre), libre)

    def test_another_one_when_it_is_taken(self):
        import socket

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            sock.listen()
            pris = sock.getsockname()[1]
            autre = smoke.free_port(pris)
            self.assertNotEqual(autre, pris)
            self.assertFalse(smoke.port_is_taken(autre))

    def test_every_tool_asks_for_one(self):
        dossier = os.path.join(
            os.path.dirname(__file__), "..", "script", "odoo", "migration"
        )
        for nom, attendu in (
            ("report_migration.py", 3),
            ("smoke_internal_ui.py", 1),
            ("smoke_public_url.py", 1),
        ):
            with open(os.path.join(dossier, nom), encoding="utf-8") as f:
                source = f.read()
            self.assertEqual(
                source.count("free_port(") - source.count("def free_port("),
                attendu,
                nom,
            )


class TestTheSitemapIsRecomputed(unittest.TestCase):
    """Une base dupliquée hérite du sitemap en cache de la version d'avant :
    le relire testait les URL de cette version-là, jamais les nouvelles."""

    def test_only_the_cached_sitemaps_are_deleted(self):
        sql = smoke.SQL_FORGET_SITEMAP
        self.assertTrue(sql.startswith("DELETE FROM ir_attachment"))
        self.assertIn("type = 'binary'", sql)
        self.assertIn("url LIKE '/sitemap%.xml'", sql)

    def test_both_names_odoo_gives_its_sitemap_match(self):
        # /sitemap-<site>.xml jusqu'à la 16, /sitemap-<site>-<hôte>.xml
        # depuis la 17 : le motif doit couvrir les deux.
        import fnmatch

        motif = "/sitemap*.xml"
        for nom in ("/sitemap-1.xml", "/sitemap-1-f7d765c7.xml"):
            self.assertTrue(fnmatch.fnmatch(nom, motif), nom)


class TestTheCulpritViewsAreNamed(unittest.TestCase):
    """Détecter sans nommer laisse relever des ids dans une trace à la main."""

    def test_the_parent_is_read_from_the_error_context(self):
        # C'est le PARENT le coupable : la copie figée dans laquelle
        # l'enfant ne trouve plus son xpath.
        line = "[view_id: 3282, xml_id: n/a, model: n/a, parent_id: 3281]"
        self.assertEqual(smoke.RE_CONTEXT.findall(line), [("3282", "3281")])

    def test_the_context_line_is_not_translated(self):
        # La phrase qui précède l'est, celle-ci non : la lire marche donc
        # sur un système français comme anglais.
        self.assertEqual(
            smoke.RE_CONTEXT.findall("[view_id: 1, parent_id: 2]"),
            [("1", "2")],
        )

    def test_a_late_context_is_still_attached(self):
        # Odoo vide son tampon à l'arrêt : le journal se lit APRÈS, et rien
        # ne doit dépendre du moment où la ligne est apparue.
        lst_failure = [("http://h/a", 500, [], "http://h/a")]
        log = ["[view_id: 3288, model: n/a, parent_id: 2841]"]
        rebuilt = smoke.attach_missing_parents(lst_failure, log)
        self.assertIn("2841", rebuilt[0][2])

    def test_both_the_parent_and_the_child_are_proposed(self):
        # LE défaut mesuré sur /contactus : le parent (3281) était IDENTIQUE
        # à sa vue module, et c'est l'enfant (3282) qui portait l'arch
        # périmée. Ne nommer que le parent envoyait réinitialiser une copie
        # qui allait déjà bien, et la page restait en 500.
        lst_failure = [("http://h/contactus", 500, [], "http://h/contactus")]
        log = ["[view_id: 3282, model: n/a, parent_id: 3281]"]
        rebuilt = smoke.attach_missing_parents(lst_failure, log)
        self.assertEqual(rebuilt[0][2], ["3281", "3282"])

    def test_the_parent_comes_first(self):
        # C'est le cas le plus fréquent — le blogue — donc en tête de liste.
        lst_failure = [("http://h/a", 500, [], "http://h/a")]
        log = ["[view_id: 3288, model: n/a, parent_id: 2841]"]
        rebuilt = smoke.attach_missing_parents(lst_failure, log)
        self.assertEqual(rebuilt[0][2][0], "2841")

    def test_an_already_attributed_id_is_not_duplicated(self):
        lst_failure = [("http://h/a", 500, ["2841"], "http://h/a")]
        log = ["[view_id: 3288, model: n/a, parent_id: 2841]"]
        rebuilt = smoke.attach_missing_parents(lst_failure, log)
        self.assertEqual(rebuilt[0][2].count("2841"), 1)


class TestARenderFailureNamesItsTemplate(unittest.TestCase):
    """Une QWebException ne porte pas de bloc [view_id …] : elle nomme le
    gabarit.

    Mesuré au palier 17 : une copie figée appelait `submenu.clean_url()`,
    méthode renommée `_clean_url()` par la version. 34 URL sur 37 rendaient
    500, et l'outil répondait « aucune vue parente nommée » — il ne lisait
    que le contexte d'héritage, absent ici.
    """

    def test_the_template_line_is_read(self):
        self.assertEqual(
            smoke.RE_TEMPLATE.findall("Template: website.submenu"),
            ["website.submenu"],
        )

    def test_prose_is_not_mistaken_for_a_key(self):
        # « Template: » suivi d'une phrase n'est pas un gabarit.
        self.assertEqual(
            smoke.RE_TEMPLATE.findall("Template: not a key, just words"), []
        )

    def test_only_keys_with_a_copy_are_proposed(self):
        # Proposer une clé sans copie COW enverrait réinitialiser une vue
        # module : la commande tournerait sans rien faire.
        seen = {}
        original = smoke.run_psql
        smoke.run_psql = lambda db, sql: (
            seen.update(sql=sql),
            [["website.submenu"]],
        )[1]
        self.addCleanup(setattr, smoke, "run_psql", original)
        got = smoke.template_keys(
            ["Template: website.submenu", "Template: website.layout"], "db"
        )
        self.assertEqual(got, ["website.submenu"])
        self.assertIn("website_id IS NOT NULL", seen["sql"])

    def test_no_template_line_asks_nothing_of_the_database(self):
        called = []
        original = smoke.run_psql
        smoke.run_psql = lambda db, sql: called.append(sql) or []
        self.addCleanup(setattr, smoke, "run_psql", original)
        self.assertEqual(smoke.template_keys(["rien ici"], "db"), [])
        self.assertEqual(called, [])

    def test_a_quote_in_a_key_is_escaped(self):
        seen = {}
        original = smoke.run_psql
        smoke.run_psql = lambda db, sql: (seen.update(sql=sql), [])[1]
        self.addCleanup(setattr, smoke, "run_psql", original)
        smoke.template_keys(["Template: a.b"], "db")
        self.assertIn("'a.b'", seen["sql"])

    def test_both_sources_feed_the_proposal(self):
        # Le contexte d'héritage quand il existe, le gabarit quand l'échec
        # vient du rendu : l'un ne remplace pas l'autre.
        import inspect

        source = inspect.getsource(smoke.run)
        self.assertIn("culprit_keys(", source)
        self.assertIn("template_keys(", source)


class TestTheServerIsKilledForReal(unittest.TestCase):
    """« ./run.sh » est un script bash : il ne transmet pas les signaux."""

    def test_it_starts_its_own_process_group(self):
        """Sans groupe propre, arrêter l'enveloppe laisse odoo-bin vivant,
        et l'essai suivant interroge ce serveur-là au lieu du sien."""
        lances = []
        original = smoke.lib_processus.lancer

        def lancer(cmd, **popen):
            lances.append((cmd, popen))
            return original(["true"], **popen)

        smoke.lib_processus.lancer = lancer
        self.addCleanup(setattr, smoke.lib_processus, "lancer", original)
        server = smoke.start_server("db", 18999)
        smoke.stop_server(server)
        self.assertEqual(lances[0][0][0], "./run.sh")
        self.assertEqual(lances[0][1]["grace"], smoke.GRACE)

    def test_it_kills_the_group_not_just_the_wrapper(self):
        """Un vrai groupe : l'enveloppe et son enfant meurent ensemble."""
        import shutil
        import tempfile

        dossier = tempfile.mkdtemp(prefix="test_smoke_groupe_")
        self.addCleanup(shutil.rmtree, dossier, True)
        temoin = os.path.join(dossier, "enfant.pid")
        server = smoke.lib_processus.lancer(
            ["sh", "-c", f"sleep 30 & echo $! > {temoin}; wait"], grace=5
        )
        for _ in range(200):
            if os.path.exists(temoin) and open(temoin).read().strip():
                break
            time.sleep(0.02)
        enfant = int(open(temoin).read())
        smoke.stop_server(server)
        self.assertFalse(server.vivant())
        for _ in range(100):
            try:
                with open(f"/proc/{enfant}/stat") as fh:
                    if fh.read().rsplit(")", 1)[1].split()[0] == "Z":
                        break
            except OSError:
                break
            time.sleep(0.05)
        else:
            self.fail("odoo-bin survivrait à son script")

    def test_a_taken_port_is_refused_not_tested(self):
        # Un serveur resté d'un essai précédent répond « prêt » : on
        # testerait sa base à lui en croyant tester la sienne.
        original = smoke.port_is_taken
        smoke.port_is_taken = lambda port, host="127.0.0.1": True
        self.addCleanup(setattr, smoke, "port_is_taken", original)
        with self.assertRaises(RuntimeError) as caught:
            smoke.run("db", 8169, "./config.conf")
        self.assertIn("8169", str(caught.exception))


class TestOfferingTheFix(unittest.TestCase):
    def setUp(self):
        from script.todo import todo_i18n

        self.addCleanup(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "en"
        self.applied = []
        original = smoke.apply_reset
        smoke.apply_reset = lambda db, keys: (
            self.applied.append(keys),
            (0, "ok"),
        )[1]
        self.addCleanup(setattr, smoke, "apply_reset", original)

    def run_prompt(self, answer, lst_key=None):
        import contextlib
        import io

        if lst_key is None:
            lst_key = ["website_blog.blog_post_complete", "website_form.x"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            done = smoke.prompt(
                "db",
                [("http://h/a", 500, ["2841"], "http://h/a")],
                lst_key,
                ask=lambda prompt: answer,
            )
        return done, out.getvalue()

    def test_every_key_is_numbered(self):
        _done, text = self.run_prompt("")
        self.assertIn("[1] website_blog.blog_post_complete", text)
        self.assertIn("[a]", text)

    def test_a_number_applies_only_that_one(self):
        done, _text = self.run_prompt("1")
        self.assertEqual(done, ["website_blog.blog_post_complete"])
        self.assertEqual(self.applied, [["website_blog.blog_post_complete"]])

    def test_a_applies_them_all(self):
        done, _text = self.run_prompt("a")
        self.assertEqual(len(done), 2)

    def test_empty_applies_nothing(self):
        done, text = self.run_prompt("")
        self.assertEqual(done, [])
        self.assertEqual(self.applied, [])
        self.assertIn("Kept", text)

    def test_an_unknown_answer_applies_nothing(self):
        done, text = self.run_prompt("9")
        self.assertEqual(self.applied, [])
        self.assertIn("Unknown choice", text)

    def test_no_key_found_says_so(self):
        done, text = self.run_prompt("a", lst_key=[])
        self.assertEqual(done, [])
        self.assertIn("nothing to offer", text)


class TestTheMigrationOffersIt(unittest.TestCase):
    def setUp(self):
        from script.todo import todo_i18n

        self.addCleanup(setattr, todo_i18n, "_current_lang", todo_i18n._current_lang)
        todo_i18n._current_lang = "en"

    def run_prompt(self, answer):
        from script.todo.todo_upgrade import TodoUpgrade

        upgrade = TodoUpgrade.__new__(TodoUpgrade)
        upgrade.dct_progression = {}
        upgrade.lst_command_executed = []
        upgrade.write_config = lambda: None
        lst_cmd = []
        upgrade.run_captured = lambda cmd: lst_cmd.append(cmd) or 0
        # Le doublon HONORE le défaut, comme le vrai `ask_gate`.
        upgrade.ask_gate = lambda prompt, default="": answer or default
        upgrade.prompt_smoke_public_url("db_upgrade_13")
        return lst_cmd

    def test_the_default_runs_it(self):
        # Une page cassée qu'on ne demande pas reste cassée. Le coût est
        # quelques minutes de serveur ; le prix de l'ignorer est de
        # découvrir le 500 six paliers plus loin.
        lst_cmd = self.run_prompt("")
        self.assertEqual(len(lst_cmd), 1)
        self.assertIn("smoke_public_url.py", lst_cmd[0])

    def test_saying_no_still_skips_it(self):
        self.assertEqual(self.run_prompt("n"), [])

    def test_yes_runs_it_on_the_upgraded_database(self):
        lst_cmd = self.run_prompt("y")
        self.assertEqual(len(lst_cmd), 1)
        self.assertIn("smoke_public_url.py", lst_cmd[0])
        self.assertIn("-d db_upgrade_13", lst_cmd[0])

    def test_it_is_also_asked_before_the_first_bump(self):
        # LA mesure de départ : sans elle, une page qui rendait déjà 500
        # avant la migration se lit comme un dégât du palier, et l'on
        # cherche des heures du mauvais côté.
        import inspect

        from script.todo.todo_upgrade import TodoUpgrade

        source = inspect.getsource(TodoUpgrade.execute_odoo_upgrade)
        self.assertEqual(source.count("prompt_smoke_public_url"), 2)
        premier = source.index("prompt_smoke_public_url")
        self.assertLess(premier, source.index("4 - Upgrade version with OpenUpgrade"))

    def test_the_baseline_runs_on_the_database_before_the_bump(self):
        # Sur la base d'AVANT, pas sur une base de palier qui n'existe pas
        # encore : la mesurer après ne dirait plus d'où vient la panne.
        import inspect

        from script.todo.todo_upgrade import TodoUpgrade

        source = inspect.getsource(TodoUpgrade.execute_odoo_upgrade)
        premier = source.index("prompt_smoke_public_url")
        fenetre = source[premier : premier + 90]
        self.assertIn("database_name", fenetre)
        self.assertNotIn("database_name_upgrade", fenetre)
        self.assertIn("baseline=True", fenetre)

    def test_the_baseline_says_what_it_measures(self):
        # Un même écran à deux moments différents : sans un mot, on croit
        # que la migration a déjà eu lieu.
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
        upgrade.run_captured = lambda cmd: 0
        upgrade.ask_gate = lambda prompt, default="": "n"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            upgrade.prompt_smoke_public_url("db", baseline=True)
        self.assertIn("Before starting", out.getvalue())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            upgrade.prompt_smoke_public_url("db")
        self.assertNotIn("Before starting", out.getvalue())

    def test_it_is_asked_before_the_selenium_prompt(self):
        # Après, la question arriverait une fois le navigateur ouvert : on
        # aurait déjà cherché à la main ce que le test nomme.
        import inspect

        from script.todo.todo_upgrade import TodoUpgrade

        source = inspect.getsource(TodoUpgrade.execute_odoo_upgrade)
        self.assertLess(
            source.index("prompt_smoke_public_url"),
            source.index("Open the server with Selenium"),
        )


class TestLeServeurNeSertQueLaBaseTestee(unittest.TestCase):
    """-d ne restreint pas les bases servies quand la configuration porte un
    dbfilter, et Odoo 10 écrit « .* » par défaut : /web/login menait alors au
    sélecteur de bases, et le back-office n'était jamais parcouru."""

    def test_le_filtre_ne_laisse_passer_que_cette_base(self):
        import re

        vus = []

        class FauxGroupe:
            pass

        def lancer(args, **kwargs):
            vus.append(args)
            return FauxGroupe()

        original = smoke.lib_processus.lancer
        smoke.lib_processus.lancer = lancer
        self.addCleanup(setattr, smoke.lib_processus, "lancer", original)
        smoke.start_server("ma.base", 8169)
        filtre = [a for a in vus[0] if a.startswith("--db-filter=")]
        self.assertEqual(1, len(filtre), vus[0])
        motif = filtre[0].split("=", 1)[1]
        self.assertTrue(re.match(motif, "ma.base"))
        self.assertIsNone(re.match(motif, "maxbase"))
        self.assertIsNone(re.match(motif, "ma.base_upgrade_11"))


class TestTheTestUserIsRecreatedBeforeTheBackOffice(unittest.TestCase):
    """De 14.0 à 16.0, désinstaller `user_test` efface le compte test : la
    passe back-office d'une base neutralisée ne se faisait alors jamais."""

    def setUp(self):
        from unittest import mock

        import database_cleanup
        import report_migration

        self.created = []
        self.versions = []

        def ensure(version, database, settings, log, racine="."):
            self.created.append((version, database))
            return True

        def version_of(database):
            self.versions.append(database)
            return "15.0"

        for cible, nom, faux in (
            (report_migration, "ensure_test_user", ensure),
            (database_cleanup, "database_version", version_of),
        ):
            patcher = mock.patch.object(cible, nom, faux)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_neutralized_database_gets_it(self):
        self.assertTrue(smoke.prepare_test_user("x_db_neutralize_upgrade_15"))
        self.assertEqual(
            self.created, [("15.0", "x_db_neutralize_upgrade_15")]
        )

    def test_a_production_database_is_never_touched(self):
        self.assertFalse(smoke.prepare_test_user("test_db"))
        self.assertEqual(self.created, [])
        self.assertEqual(self.versions, [])

    def test_nothing_when_the_back_office_is_skipped(self):
        self.assertFalse(
            smoke.prepare_test_user("x_db_neutralize", enabled=False)
        )
        self.assertEqual(self.created, [])

    def test_run_prepares_it_before_starting_the_server(self):
        # Le shell qui crée le compte passe AVANT le serveur, et non pendant.
        ordre = []
        for nom, faux in (
            ("require_matching_version", lambda db: None),
            ("port_is_taken", lambda port, host="127.0.0.1": False),
            ("forget_cached_sitemap", lambda db: True),
            ("start_server", lambda *a, **k: ordre.append("start")),
            ("wait_ready", lambda base, timeout=180, **k: False),
            ("stop_server", lambda server: None),
            (
                "prepare_test_user",
                lambda db, cfg="./config.conf", enabled=True: ordre.append(
                    ("prepare", db, enabled)
                ),
            ),
        ):
            self.addCleanup(setattr, smoke, nom, getattr(smoke, nom))
            setattr(smoke, nom, faux)
        with self.assertRaises(RuntimeError):
            smoke.run("x_db_neutralize", 8169, "./config.conf")
        self.assertEqual(ordre, [("prepare", "x_db_neutralize", True), "start"])


class TestWaitingForTheServer(unittest.TestCase):
    """`wait_ready` : un seul GET à la fois, un serveur mort vu aussitôt."""

    def setUp(self):
        import socket
        import tempfile

        self.original_fetch = smoke.fetch
        self.addCleanup(setattr, smoke, "fetch", self.original_fetch)
        # Un port qui accepte la connexion TCP (la file d'attente du noyau
        # suffit) sans jamais rien répondre.
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.listen(8)
        self.addCleanup(self.listener.close)
        self.base_url = f"http://127.0.0.1:{self.listener.getsockname()[1]}"
        dossier = tempfile.mkdtemp(prefix="test_smoke_wait_")
        self.log_path = os.path.join(dossier, "server.log")
        self.addCleanup(__import__("shutil").rmtree, dossier, True)

    def test_a_slow_answer_is_waited_for_not_resent(self):
        import threading

        calls = []
        in_flight = []
        max_in_flight = []
        verrou = threading.Lock()

        # Le fil du GET ne remonte pas ses assertions : il note, le test
        # vérifie ensuite.
        def fetch(url, timeout=30):
            with verrou:
                in_flight.append(url)
                max_in_flight.append(len(in_flight))
            calls.append(timeout)
            time.sleep(0.4)
            with verrou:
                in_flight.pop()
            # Une réponse qui met 6 s : tout délai plus court l'abandonne,
            # comme urllib le ferait.
            if timeout < 6:
                return 0, "", url
            return 200, "", url

        smoke.fetch = fetch
        self.assertTrue(smoke.wait_ready(self.base_url, timeout=30, sleep=0.05))
        self.assertEqual(len(calls), 1)
        self.assertEqual(max(max_in_flight), 1)
        # Le délai du GET est le temps restant, et non plus un plafond de 5 s.
        self.assertGreater(calls[0], 5)
        self.assertLessEqual(calls[0], 30)

    def test_any_http_status_counts_as_an_answer(self):
        smoke.fetch = lambda url, timeout=30: (500, "", url)
        self.assertTrue(smoke.wait_ready(self.base_url, timeout=5, sleep=0.05))

    def test_a_dead_server_fails_at_once_with_its_log_tail(self):
        with open(self.log_path, "w", encoding="utf-8") as handle:
            handle.write("ligne 1\nImportError: module_invente_xyz\n")

        class Mort:
            def poll(self):
                return 1

        appels = []
        smoke.fetch = lambda url, timeout=30: appels.append(url) or (0, "", url)
        debut = time.monotonic()
        with self.assertRaises(RuntimeError) as ctx:
            smoke.wait_ready(
                self.base_url,
                timeout=60,
                server=Mort(),
                log_path=self.log_path,
            )
        self.assertLess(time.monotonic() - debut, 2)
        self.assertIn(self.log_path, str(ctx.exception))
        self.assertIn("module_invente_xyz", str(ctx.exception))
        self.assertEqual(appels, [])

    def test_a_server_dying_during_a_slow_get_is_seen_at_once(self):
        class Mourant:
            fin = time.monotonic() + 0.3

            def poll(self):
                return 1 if time.monotonic() >= self.fin else None

        def fetch(url, timeout=30):
            time.sleep(min(timeout, 10))
            return 0, "", url

        smoke.fetch = fetch
        debut = time.monotonic()
        with self.assertRaises(RuntimeError):
            smoke.wait_ready(
                self.base_url, timeout=60, server=Mourant(), sleep=0.05
            )
        self.assertLess(time.monotonic() - debut, 3)

    def test_a_dead_process_group_is_seen_too(self):
        groupe = smoke.lib_processus.lancer(["true"])
        groupe.attendre(timeout=10)
        with self.assertRaises(RuntimeError):
            smoke.wait_ready(self.base_url, timeout=60, server=groupe)

    def test_a_silent_server_still_times_out(self):
        # Le vrai `fetch`, contre un port qui accepte et ne répond jamais.
        debut = time.monotonic()
        self.assertFalse(
            smoke.wait_ready(self.base_url, timeout=1.5, sleep=0.1)
        )
        self.assertLess(time.monotonic() - debut, 5)

    def test_no_request_while_the_port_is_closed(self):
        import socket

        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        appels = []
        smoke.fetch = lambda url, timeout=30: appels.append(url) or (200, "", url)
        self.assertFalse(
            smoke.wait_ready(f"http://127.0.0.1:{port}", timeout=0.5, sleep=0.1)
        )
        self.assertEqual(appels, [])

    def test_the_message_names_the_log(self):
        with open(self.log_path, "w", encoding="utf-8") as handle:
            handle.write("derniere ligne inventee\n")
        message = smoke.not_ready_message(self.base_url, self.log_path)
        self.assertIn(self.base_url, message)
        self.assertIn(self.log_path, message)
        self.assertIn("derniere ligne inventee", message)


class TestTheWarmupIsLeftToWaitReady(unittest.TestCase):
    """run.sh lance sa propre sonde HTTP ; `start_server` la coupe."""

    def test_start_server_disables_the_run_sh_warmup(self):
        vus = []

        class FauxGroupe:
            pass

        def lancer(args, **kwargs):
            vus.append(args)
            return FauxGroupe()

        original = smoke.lib_processus.lancer
        smoke.lib_processus.lancer = lancer
        self.addCleanup(setattr, smoke.lib_processus, "lancer", original)
        smoke.start_server("base_inventee", 8169)
        self.assertEqual(vus[0][0], "./run.sh")
        self.assertIn("--erplibre-disable-warmup-http", vus[0])
        # L'option doit rester celle que run.sh retire avant Odoo.
        with open(os.path.join(REPO, "run.sh"), encoding="utf-8") as handle:
            self.assertIn("--erplibre-disable-warmup-http)", handle.read())


class TestASignalIsNotTakenForAMissingDependency(unittest.TestCase):
    """`edited_copies` prend un sys.exit() de reset_stale_cow_views pour
    « base illisible » et rend {}. Un SIGTERM reçu pendant sa lecture n'est
    pas cela : avalé, l'outil poursuivrait jusqu'à écrire en base, sourd
    aux signaux suivants."""

    def faux_module(self, erreur):
        import types

        module = types.ModuleType("reset_stale_cow_views")
        module.require_lxml = lambda: None

        def fetch_views(_database):
            raise erreur

        module.fetch_views = fetch_views
        return module

    def edited(self, erreur):
        from unittest import mock

        with mock.patch.dict(
            sys.modules, {"reset_stale_cow_views": self.faux_module(erreur)}
        ):
            return smoke.edited_copies("x_base", ["website.x"])

    def test_a_sys_exit_is_still_a_fallback(self):
        self.assertEqual(self.edited(SystemExit(2)), {})

    def test_a_signal_goes_through(self):
        with self.assertRaises(smoke.lib_processus.SortieSignal):
            self.edited(smoke.lib_processus.SortieSignal(143))


if __name__ == "__main__":
    unittest.main()
