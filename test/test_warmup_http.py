#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le réveil HTTP : il doit se taire, et ne jamais gêner.

Cette sonde tourne à côté du serveur, pas devant lui. Tout ce qu'elle
peut faire de mal, elle le ferait en parlant : un message d'erreur dans
le journal de `run.sh` ferait chercher une panne d'Odoo qui n'existe pas,
et un code de retour non nul ferait échouer un démarrage réussi.

D'où les deux propriétés que ce fichier épingle avant les autres : elle
rend TOUJOURS 0, et elle n'écrit qu'une ligne — l'adresse choisie, parce
que c'est la seule chose qui permette de comprendre après coup un réveil
qui n'a pas eu lieu.

Le troisième sujet est l'option elle-même. `--erplibre-disable-warmup-http`
doit être RETIRÉE avant `odoo_bin.sh` : Odoo meurt sur « no such option »,
et le démarrage entier tombe pour un confort.

Le mode profond (`--deep`) se joue sur un faux Odoo HTTP local
(`fake_odoo_http`, 127.0.0.1) : pages, sitemap, assets et /jsonrpc.
Aucun accès au réseau extérieur ; les URL du sitemap nomment un domaine
inventé, qui ne doit jamais être contacté.
"""

import argparse
import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake_odoo_http import FauxOdoo  # noqa: E402
from profil_isole import a_defaire, profil_isole, tearDownModule  # noqa: E402,F401

from script.lib_ops import profil  # noqa: E402
from script.odoo import health_check  # noqa: E402
from script.odoo import warmup_http as warmup  # noqa: E402

RUN_SH = Path(__file__).resolve().parent.parent / "run.sh"

# Dossier temporaire des profils, armé pour tout le module.
PROFILS = None


def setUpModule():
    global PROFILS
    PROFILS = profil_isole()
    # Les nouveaux essais sur 5xx, sans attendre entre deux.
    rustine = mock.patch.object(warmup, "PAUSE_ESSAI", 0)
    rustine.start()
    a_defaire(rustine.stop)


class TestWhereItKnocks(unittest.TestCase):
    """Le port, dans l'ordre de ce qui fait autorité."""

    def test_the_command_line_wins_over_everything(self):
        for argv in (
            ["-p", "8090"],
            ["--http-port", "8090"],
            ["--http-port=8090"],
        ):
            self.assertEqual(warmup.port_de_la_ligne(argv), 8090, argv)

    def test_a_port_that_is_not_a_number_is_ignored(self):
        self.assertIsNone(warmup.port_de_la_ligne(["-p", "huit-mille"]))
        self.assertIsNone(warmup.port_de_la_ligne(["-p"]))

    def test_without_anything_it_falls_back_on_the_default(self):
        vrai = warmup.lib_analyse.read_config
        warmup.lib_analyse.read_config = lambda *a, **k: {}
        try:
            self.assertEqual(
                warmup.adresse(),
                (warmup.HOTE_PAR_DEFAUT, warmup.PORT_PAR_DEFAUT),
            )
        finally:
            warmup.lib_analyse.read_config = vrai

    def test_an_empty_interface_means_ourselves(self):
        """`http_interface =` veut dire « toutes » ; 0.0.0.0 n'est pas une
        adresse de destination."""
        vrai = warmup.lib_analyse.read_config
        for valeur in ("", "False", "0.0.0.0", "::"):
            warmup.lib_analyse.read_config = lambda *a, v=valeur, **k: {
                "http_interface": v
            }
            try:
                self.assertEqual(warmup.adresse()[0], "127.0.0.1", valeur)
            finally:
                warmup.lib_analyse.read_config = vrai

    def test_a_real_interface_is_used_as_is(self):
        vrai = warmup.lib_analyse.read_config
        warmup.lib_analyse.read_config = lambda *a, **k: {
            "http_interface": "10.0.0.5",
            "http_port": "8071",
        }
        try:
            self.assertEqual(warmup.adresse(), ("10.0.0.5", 8071))
        finally:
            warmup.lib_analyse.read_config = vrai

    def test_the_old_xmlrpc_port_name_is_read_too(self):
        vrai = warmup.lib_analyse.read_config
        warmup.lib_analyse.read_config = lambda *a, **k: {
            "xmlrpc_port": "7069",
        }
        try:
            self.assertEqual(warmup.adresse(journal="/nonexistent")[1], 7069)
        finally:
            warmup.lib_analyse.read_config = vrai


class TestReadingTheExecutionLog(unittest.TestCase):
    """La seule source exacte quand le port demandé était déjà pris."""

    def _journal(self, contenu):
        import tempfile

        handle = tempfile.NamedTemporaryFile(
            mode="w", suffix=".log", delete=False, encoding="utf-8"
        )
        handle.write(contenu)
        handle.close()
        self.addCleanup(lambda: Path(handle.name).unlink(missing_ok=True))
        return handle.name

    def test_it_reads_the_address_odoo_announced(self):
        chemin = self._journal(
            "blah\nHTTP service (werkzeug) running on 127.0.0.1:8075\nblah\n"
        )
        self.assertEqual(warmup.adresse_du_journal(chemin), ("127.0.0.1", 8075))

    def test_the_last_line_wins(self):
        """Un redémarrage laisse les deux ; la dernière est la vraie."""
        chemin = self._journal(
            "HTTP service (werkzeug) running on 127.0.0.1:8069\n"
            "HTTP service (werkzeug) running on 127.0.0.1:8070\n"
        )
        self.assertEqual(warmup.adresse_du_journal(chemin)[1], 8070)

    def test_a_missing_or_silent_log_says_nothing(self):
        self.assertEqual(warmup.adresse_du_journal(None), (None, None))
        self.assertEqual(warmup.adresse_du_journal("/pas/la"), (None, None))
        self.assertEqual(
            warmup.adresse_du_journal(self._journal("rien\n")), (None, None)
        )

    def test_the_command_line_still_wins_over_the_log(self):
        chemin = self._journal("HTTP service (werkzeug) running on 127.0.0.1:8075\n")
        self.assertEqual(warmup.adresse(["-p", "8090"], journal=chemin)[1], 8090)


class TestWhichDatabase(unittest.TestCase):
    def test_the_one_run_sh_just_chose(self):
        self.assertEqual(warmup.base_a_reveiller(["-d", "ma_base"]), "ma_base")
        self.assertEqual(warmup.base_a_reveiller(["--database=ma_base"]), "ma_base")

    def test_otherwise_the_one_odoo_would_use(self):
        vrai = warmup.lib_analyse.read_config
        warmup.lib_analyse.read_config = lambda *a, **k: {"db_name": "prod"}
        try:
            self.assertEqual(warmup.base_a_reveiller([]), "prod")
        finally:
            warmup.lib_analyse.read_config = vrai

    def test_db_name_false_is_not_a_database(self):
        vrai = warmup.lib_analyse.read_config
        for valeur in ("False", "", "None"):
            warmup.lib_analyse.read_config = lambda *a, v=valeur, **k: {"db_name": v}
            try:
                self.assertIsNone(warmup.base_a_reveiller([]), valeur)
            finally:
                warmup.lib_analyse.read_config = vrai

    def test_the_name_is_escaped_in_the_url(self):
        self.assertIn("db=ma%20base", warmup.url("127.0.0.1", 8069, "ma base"))

    def test_without_a_database_the_url_carries_no_parameter(self):
        self.assertEqual(
            warmup.url("127.0.0.1", 8069), "http://127.0.0.1:8069/web/login"
        )


class TestWhenItStops(unittest.TestCase):
    """N'importe quelle réponse suffit ; seul le refus fait recommencer."""

    def _sonder(self, reponses, delai=10.0):
        essais = []
        temps = [0.0]

        def faux_urlopen(cible, timeout=None, **_options):
            essais.append(cible)
            resultat = reponses.pop(0) if reponses else ConnectionRefusedError()
            if isinstance(resultat, Exception):
                raise resultat
            return io.BytesIO(b"")

        with mock.patch.object(warmup, "ouvrir_sans_proxy", faux_urlopen):
            venu = warmup.sonder(
                "http://x",
                delai_total=delai,
                entre_essais=0,
                horloge=lambda: temps[0],
                dormir=lambda s: temps.__setitem__(0, temps[0] + 1),
            )
        return venu, essais

    def test_a_first_answer_ends_it(self):
        venu, essais = self._sonder([None])
        self.assertTrue(venu)
        self.assertEqual(len(essais), 1)

    def test_an_http_error_is_an_answer(self):
        """303, 404, 500 : tous prouvent que le registre est chargé."""
        import urllib.error

        erreur = urllib.error.HTTPError("u", 500, "boom", {}, None)
        venu, essais = self._sonder([erreur])
        self.assertTrue(venu)
        self.assertEqual(len(essais), 1)

    def test_a_refused_connection_makes_it_try_again(self):
        venu, essais = self._sonder([ConnectionRefusedError(), None])
        self.assertTrue(venu)
        self.assertEqual(len(essais), 2)

    def test_it_gives_up_at_the_deadline(self):
        venu, essais = self._sonder([], delai=5.0)
        self.assertFalse(venu)
        self.assertEqual(len(essais), 5)

    def test_the_first_code_is_returned(self):
        """`premier_code` rend le code de la première réponse, 0 sans
        réponse : 500 et 503 se distinguent d'un 200."""
        import urllib.error

        temps = [0.0]
        for reponse, attendu in (
            (None, 200),
            (urllib.error.HTTPError("u", 503, "boom", {}, None), 503),
            (ConnectionRefusedError(), 0),
        ):

            def faux_urlopen(cible, timeout=None, reponse=reponse, **_options):
                if isinstance(reponse, Exception):
                    raise reponse
                return io.BytesIO(b"")

            with self.subTest(attendu=attendu):
                with mock.patch.object(warmup, "ouvrir_sans_proxy", faux_urlopen):
                    code = warmup.premier_code(
                        "http://x",
                        delai_total=3,
                        entre_essais=0,
                        horloge=lambda: temps[0],
                        dormir=lambda s: temps.__setitem__(0, temps[0] + 1),
                    )
                self.assertEqual(code, attendu)
                temps[0] = 0.0

    def test_the_default_deadline_is_two_minutes(self):
        self.assertEqual(warmup.DELAI_TOTAL, 120.0)

    def test_the_environment_proxy_is_ignored(self):
        """Un proxy injoignable dans l'environnement, sans no_proxy : la
        sonde atteint quand même le serveur local, directement. Passée
        par le proxy, elle n'aurait aucune réponse ; et la sonde de
        chaque worker suit la même règle."""
        variables = {
            "http_proxy": "http://192.0.2.1:9",
            "HTTP_PROXY": "http://192.0.2.1:9",
            "no_proxy": "",
            "NO_PROXY": "",
        }
        with FauxOdoo({"/web/login": (303, {"Location": "/odoo"}, "")}) as s:
            cible = s.url + "/web/login?db=base1"
            with mock.patch.dict(os.environ, variables):
                venu = warmup.sonder(cible, delai_total=3, requete=2)
                reponses = warmup.sonder_tous(cible, 2, delai_total=3)
            chemins = s.chemins()
        self.assertTrue(venu)
        self.assertEqual(reponses, 2)
        self.assertIn("/web/login?db=base1", chemins)


class TestItNeverGetsInTheWay(unittest.TestCase):
    """La propriété qui compte le plus : elle ne peut pas nuire."""

    def test_it_always_returns_zero(self):
        vrai = warmup.sonder
        warmup.sonder = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("x"))
        try:
            self.assertEqual(warmup.main(["--quiet"]), 0)
        finally:
            warmup.sonder = vrai

    def test_a_broken_config_does_not_stop_it(self):
        vrai = warmup.lib_analyse.read_config
        warmup.lib_analyse.read_config = lambda *a, **k: (_ for _ in ()).throw(
            OSError("illisible")
        )
        try:
            self.assertEqual(warmup.main(["--quiet"]), 0)
        finally:
            warmup.lib_analyse.read_config = vrai

    def test_it_announces_the_address_it_chose(self):
        """La seule ligne qu'elle écrit, et celle qui rend le silence
        compréhensible plus tard."""
        import contextlib

        vrai = warmup.sonder
        warmup.sonder = lambda *a, **k: True
        sortie = io.StringIO()
        try:
            with contextlib.redirect_stdout(sortie):
                warmup.main(["-d", "ma_base", "--", "-p", "8090"])
        finally:
            warmup.sonder = vrai
        texte = sortie.getvalue()
        self.assertEqual(len(texte.strip().splitlines()), 1)
        self.assertIn("ma_base", texte)

    def test_an_option_it_does_not_know_cannot_kill_it(self):
        """Les arguments d'Odoo nous traversent : l'un d'eux ressemblera un
        jour à une option inconnue, et `parse_args` sortirait par SystemExit.
        """
        vrai = warmup.sonder
        warmup.sonder = lambda *a, **k: True
        try:
            self.assertEqual(warmup.main(["--quiet", "--option-a-odoo"]), 0)
        finally:
            warmup.sonder = vrai

    def test_quiet_says_nothing_at_all(self):
        import contextlib

        vrai = warmup.sonder
        warmup.sonder = lambda *a, **k: True
        sortie = io.StringIO()
        try:
            with contextlib.redirect_stdout(sortie):
                warmup.main(["--quiet"])
        finally:
            warmup.sonder = vrai
        self.assertEqual(sortie.getvalue(), "")


class TestHowRunShWiresIt(unittest.TestCase):
    """Une option qu'Odoo ne connaît pas le tue au démarrage."""

    @classmethod
    def setUpClass(cls):
        cls.source = RUN_SH.read_text(encoding="utf-8")

    def test_the_flag_is_stripped_and_never_forwarded(self):
        bloc = self.source[self.source.index("--erplibre-disable-warmup-http)") :][:120]
        self.assertNotIn("EL_ARGS+=", bloc)

    def test_no_http_disables_it_but_still_reaches_odoo(self):
        """Rien à réveiller, mais Odoo doit garder son option."""
        bloc = self.source[self.source.index("--no-http|--stop-after-init)") :][:200]
        self.assertIn("EL_WARMUP=0", bloc)
        self.assertIn('EL_ARGS+=("$1")', bloc)

    def test_it_runs_in_parallel(self):
        lancement = [
            texte
            for texte in self.source.splitlines()
            if texte.strip().endswith("&") and "2>/dev/null" in texte
        ]
        self.assertTrue(lancement, "le réveil ne part pas en arrière-plan")

    def test_it_does_not_survive_the_server(self):
        self.assertIn("trap", self.source)
        self.assertIn("EL_WARMUP_PID", self.source)

    def test_its_own_errors_are_swallowed(self):
        self.assertIn("2>/dev/null &", self.source)

    def test_odoo_arguments_are_separated_by_a_double_dash(self):
        """Sans `--`, un « -c » destiné à Odoo serait lu comme le nôtre."""
        self.assertIn('-- "${EL_ARGS[@]}" 2>/dev/null &', self.source)


class TestEveryWorker(unittest.TestCase):
    """En prefork, chaque worker charge son registre : une sonde chacun."""

    def _config(self, contenu):
        vrai = warmup.lib_analyse.read_config
        warmup.lib_analyse.read_config = lambda *a, **k: contenu
        self.addCleanup(setattr, warmup.lib_analyse, "read_config", vrai)

    def test_the_command_line_gives_the_count(self):
        self._config({"workers": "8"})
        self.assertEqual(warmup.nombre_de_workers(["--workers", "3"]), 3)
        self.assertEqual(warmup.nombre_de_workers(["--workers=4"]), 4)

    def test_otherwise_the_config_gives_it(self):
        self._config({"workers": "2"})
        self.assertEqual(warmup.nombre_de_workers([]), 2)

    def test_threaded_or_unreadable_means_one(self):
        for valeur in ("0", "", "False", "deux"):
            self._config({"workers": valeur})
            self.assertEqual(warmup.nombre_de_workers([]), 1, valeur)

    def test_the_probes_run_at_the_same_time(self):
        """Une sonde bloquée tant que toutes ne sont pas parties : en série,
        la première attendrait les autres pour toujours."""
        import threading

        toutes = threading.Barrier(3, timeout=5)

        def sonde(cible, delai_total):
            toutes.wait()
            return True

        self.assertEqual(warmup.sonder_tous("http://x", 3, sonde=sonde), 3)


class TestDeepNeverChangesTheDefaultPath(unittest.TestCase):
    """`--deep` n'existe qu'avant `--` ; le mode par défaut garde sa
    promesse, même devant une option nouvelle tronquée ou invalide."""

    def setUp(self):
        for nom, valeur in (
            ("sonder", lambda *a, **k: True),
            ("prechauffer_profond", mock.Mock(side_effect=AssertionError)),
            ("principal_profond", mock.Mock(side_effect=AssertionError)),
        ):
            rustine = mock.patch.object(warmup, nom, valeur)
            rustine.start()
            self.addCleanup(rustine.stop)

    def jouer(self, argv):
        sortie = io.StringIO()
        with (
            contextlib.redirect_stdout(sortie),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            code = warmup.main(argv)
        return code, sortie.getvalue()

    def test_deep_after_the_double_dash_belongs_to_odoo(self):
        code, texte = self.jouer(["-c", "/nonexistent.conf", "--", "--deep"])
        self.assertEqual(code, 0)
        self.assertEqual(len(texte.strip().splitlines()), 1)
        self.assertIn("🔥 warmup: http://", texte)
        warmup.principal_profond.assert_not_called()

    def test_abbreviations_and_bad_values_return_zero(self):
        for argv in (
            ["--lo"],
            ["--quiet", "--de"],
            ["--quiet", "--timeout", "abc"],
            ["--quiet", "--repeat", "99"],
            ["--quiet", "--max-pages"],
            # `--deep` après `--` est à Odoo : une valeur invalide avant
            # lui ne doit pas donner le code d'usage du mode profond.
            ["--quiet", "--timeout", "abc", "--", "--deep"],
        ):
            with self.subTest(argv=argv):
                self.assertEqual(self.jouer(argv)[0], 0)


ASSET_JS = "/web/assets/u1/web.assets_frontend.min.js"
ASSET_CSS = "/web/assets/u1/web.assets_frontend.min.css?x=1&y=2"
ASSET_ANCIEN = "/web/content/12-ab/web.assets_common.js"
PAGE_LOGIN = (
    f'<html><script src="{ASSET_JS}"></script>'
    '<link rel="stylesheet" href="/web/assets/u1/'
    'web.assets_frontend.min.css?x=1&amp;y=2"/></html>'
)
PAGE_ACCUEIL = (
    f'<html><script src="{ASSET_JS}"></script>'
    f"<script src='{ASSET_ANCIEN}'></script>"
    '<a href="/web/content/99/attachment.pdf">pdf</a></html>'
)
SITEMAP = (
    "<urlset>"
    "<url><loc>https://www.example.org/page-a</loc></url>"
    "<url><loc>https://www.example.org/page-b</loc></url>"
    "<url><loc>https://www.example.org/logo.png</loc></url>"
    "<url><loc>https://www.example.org/page-a</loc></url>"
    "</urlset>"
)


def routes_publiques():
    """Les routes d'un site public. `/web/login?db=base1` ouvre chaque fois
    une NOUVELLE session (`session_id=s1`, `s2`…), comme Odoo quand la base
    demandée n'est pas celle de la session."""
    sessions = []
    verrou = threading.Lock()

    def connexion(requete):
        entetes = {}
        if "db=base1" in requete.chemin:
            with verrou:
                sessions.append(1)
                rang = len(sessions)
            entetes["Set-Cookie"] = f"session_id=s{rang}; Path=/"
        return 200, entetes, PAGE_LOGIN

    return {
        "/web/login": connexion,
        "/": (200, {}, PAGE_ACCUEIL),
        "/sitemap.xml": (200, {}, SITEMAP),
        "/page-a": (200, {}, "<html>a</html>"),
        "/page-b": (500, {}, "boom"),
        ASSET_JS: (200, {}, "js" * 100000),
        "/web/assets/u1/web.assets_frontend.min.css": (200, {}, "css"),
        ASSET_ANCIEN: (200, {}, "js"),
    }


class TestDeepPublicPart(unittest.TestCase):
    def prechauffer(self, routes=None, **options):
        with FauxOdoo(routes or routes_publiques()) as serveur:
            bilan = warmup.prechauffer_profond(
                serveur.url, "base1", delai=10, **options
            )
            self.requetes = serveur.requetes
            self.port = serveur.port
        self.chemins = [r.chemin for r in self.requetes]
        return bilan

    def test_pages_sitemap_and_assets(self):
        bilan = self.prechauffer(repeat=2)
        self.assertEqual(self.chemins[0], "/web/login?db=base1")
        self.assertEqual(self.chemins.count("/web/login?db=base1"), 2)
        self.assertEqual(self.chemins.count("/page-a"), 2)
        self.assertEqual(self.chemins.count("/web/login"), 2)
        self.assertNotIn("/logo.png", self.chemins)
        self.assertEqual(bilan.pages, 4)
        self.assertEqual(bilan.assets, 3)
        self.assertEqual(self.chemins.count(ASSET_JS), 2)
        self.assertEqual(self.chemins.count(ASSET_CSS), 2)
        self.assertNotIn("/web/content/99/attachment.pdf", self.chemins)
        self.assertEqual(bilan.echecs, [("/page-b", 500)])
        self.assertEqual(bilan.non_publics, [])

    def test_nothing_goes_to_the_sitemap_domain(self):
        """Les `<loc>` nomment un AUTRE serveur local (localhost) : seul
        leur chemin part, vers la cible ; l'autre ne reçoit rien."""
        with FauxOdoo() as autre:
            ailleurs = f"http://localhost:{autre.port}"
            routes = routes_publiques()
            routes["/sitemap.xml"] = (
                200,
                {},
                f"<urlset><url><loc>{ailleurs}/page-a</loc></url></urlset>",
            )
            bilan = self.prechauffer(routes=routes, repeat=1)
            self.assertEqual(autre.requetes, [])
        self.assertIn("/page-a", self.chemins)
        self.assertEqual(bilan.pages, 3)
        for requete in self.requetes:
            self.assertNotIn("authorization", requete.entetes)

    def test_a_malformed_loc_is_dropped(self):
        """Collé derrière l'adresse de la cible, un `<loc>` qui ne commence
        pas par « / » en changerait le port ou l'hôte."""
        for loc in (
            ":9999/x",
            ".other.example/x",
            "@other.example/x",
            "other.example/x",
            "//other.example/x",
            "mailto:a@example.org",
        ):
            with self.subTest(loc=loc):
                self.assertIsNone(warmup.chemin_local(loc))
        self.assertEqual(warmup.chemin_local("/rel/x"), "/rel/x")
        self.assertEqual(warmup.chemin_local("https://www.example.org"), "/")
        routes = routes_publiques()
        routes["/sitemap.xml"] = (
            200,
            {},
            "<urlset><url><loc>:9999/page-a</loc></url>"
            "<url><loc>.other.example/page-a</loc></url>"
            "<url><loc>https://www.example.org/page-a</loc></url></urlset>",
        )
        bilan = self.prechauffer(routes=routes, repeat=1)
        self.assertEqual(bilan.pages, 3)
        self.assertEqual(self.chemins.count("/page-a"), 1)

    def test_a_redirection_to_another_host_is_not_followed(self):
        """La cible est locale et la clé d'API passe par ce client : une
        redirection vers un autre hôte est rendue (3xx), jamais suivie ;
        une redirection sur le même hôte l'est."""
        with FauxOdoo() as autre:
            routes = routes_publiques()
            routes["/page-a"] = (
                302,
                {"Location": f"http://localhost:{autre.port}/page-a"},
                "",
            )
            routes["/"] = (302, {"Location": "/fr/"}, "")
            routes["/fr/"] = (200, {}, PAGE_ACCUEIL)
            debut = time.monotonic()
            bilan = self.prechauffer(routes=routes, repeat=2)
            self.assertLess(time.monotonic() - debut, 5)
            with FauxOdoo(routes) as serveur:
                client = warmup.Client(serveur.url, 5)
                self.assertEqual(client.obtenir("/page-a"), (302, ""))
            self.assertEqual(autre.requetes, [])
        self.assertEqual(self.chemins.count("/page-a"), 2)
        self.assertIn("/fr/", self.chemins)
        self.assertEqual(bilan.echecs, [("/page-b", 500)])
        self.assertEqual(bilan.non_publics, [])
        # /fr/ cite l'asset ancien : la redirection a bien été suivie.
        self.assertIn(ASSET_ANCIEN, self.chemins)

    def test_repeats_run_at_the_same_time(self):
        """`--repeat` vise plusieurs workers : les répétitions d'une page
        et d'un asset, après leur premier rendu seul, arrivent ensemble.
        Une barrière qui casse au bout de 2 s rend 500 : servies l'une
        après l'autre, elles échoueraient toutes."""
        repeat = 3

        def barriere(nombre):
            mur = threading.Barrier(nombre, timeout=2)

            def route(_requete):
                try:
                    mur.wait()
                except threading.BrokenBarrierError:
                    return 500, {}, "seule"
                return 200, {}, "<html></html>"

            return route

        verrou = threading.Lock()

        def premier_seul(suite):
            servis = []

            def route(requete):
                with verrou:
                    premier = not servis
                    servis.append(requete.chemin)
                if premier:
                    return 200, {}, "<html></html>"
                return suite(requete)

            route.servis = servis
            return route

        page = premier_seul(barriere(repeat - 1))
        asset = premier_seul(barriere(repeat - 1))
        routes = routes_publiques()
        routes["/page-a"] = page
        routes["/page-b"] = (200, {}, "b")
        routes[ASSET_JS] = asset
        bilan = self.prechauffer(routes=routes, repeat=repeat)
        self.assertEqual(bilan.echecs, [])
        self.assertEqual(self.chemins.count("/page-a"), repeat)
        self.assertEqual(len(page.servis), repeat)
        self.assertEqual(len(asset.servis), repeat)

    def test_a_failure_wins_over_an_earlier_success(self):
        self.assertEqual(warmup._pire([200, 500]), 500)
        self.assertEqual(warmup._pire([200, 0]), 0)
        self.assertEqual(warmup._pire([200, 404]), 404)
        self.assertEqual(warmup._pire([404, 502]), 502)
        self.assertEqual(warmup._pire([302, 200]), 302)
        compte = []
        verrou = threading.Lock()

        def seule_la_premiere(_requete):
            with verrou:
                compte.append(1)
                rang = len(compte)
            return (200 if rang == 1 else 500), {}, "a"

        routes = routes_publiques()
        routes["/page-a"] = seule_la_premiere
        routes["/page-b"] = (200, {}, "b")
        bilan = self.prechauffer(routes=routes, repeat=2)
        self.assertEqual(bilan.echecs, [("/page-a", 500)])

    def test_an_absent_sitemap(self):
        routes = routes_publiques()
        routes["/sitemap.xml"] = (404, {}, "<loc>/page-a</loc>")
        bilan = self.prechauffer(routes=routes, repeat=1)
        self.assertEqual(bilan.pages, 2)
        self.assertNotIn("/page-a", self.chemins)

    def session(self, requete):
        cookie = requete.entetes.get("cookie", "")
        for morceau in cookie.split(";"):
            nom, _egal, valeur = morceau.strip().partition("=")
            if nom == "session_id":
                return valeur
        return ""

    def test_each_lane_has_its_own_session_on_the_database(self):
        """Une session par voie, ouverte par `/web/login?db=base1` : les
        `repeat` requêtes d'une page portent des sessions distinctes, et
        chacune vient d'une ouverture sur la base. Odoo upserterait sinon
        en concurrence la même ligne `website_visitor`."""
        repeat = 4
        self.prechauffer(repeat=repeat)
        ouvertures = [r for r in self.requetes if r.chemin == "/web/login?db=base1"]
        self.assertEqual(len(ouvertures), repeat)
        for ouverture in ouvertures:
            self.assertEqual(self.session(ouverture), "")
        servies = {f"s{rang}" for rang in range(1, repeat + 1)}
        for chemin in ("/web/login", "/", "/page-a", ASSET_JS):
            with self.subTest(chemin=chemin):
                sessions = [
                    self.session(r) for r in self.requetes if r.chemin == chemin
                ]
                self.assertEqual(len(sessions), repeat)
                self.assertEqual(set(sessions), servies)
        for requete in self.requetes:
            if requete not in ouvertures:
                self.assertIn(self.session(requete), servies)

    def test_the_first_lane_keeps_its_session(self):
        """La première voie garde la session de sa première requête : le
        sitemap et le premier rendu de chaque page la portent."""
        self.prechauffer(repeat=3)
        self.assertEqual(self.chemins[0], "/web/login?db=base1")
        sitemap = [r for r in self.requetes if r.chemin == "/sitemap.xml"]
        self.assertEqual([self.session(r) for r in sitemap], ["s1"])
        for chemin in ("/", "/page-a"):
            premiere = next(r for r in self.requetes if r.chemin == chemin)
            self.assertEqual(self.session(premiere), "s1")

    def test_each_page_is_loaded_alone_first(self):
        """Le premier rendu d'une page se fait sans concurrence : les
        autres voies ne la demandent qu'une fois la première réponse
        venue."""
        moments = []
        verrou = threading.Lock()

        def page(_requete):
            debut = time.monotonic()
            with verrou:
                premier = not moments
            if premier:
                time.sleep(0.2)
            with verrou:
                moments.append((debut, time.monotonic()))
            return 200, {}, "<html>a</html>"

        routes = routes_publiques()
        routes["/page-a"] = page
        self.prechauffer(routes=routes, repeat=4)
        self.assertEqual(len(moments), 4)
        moments.sort()
        fin_du_premier = moments[0][1]
        for debut, _fin in moments[1:]:
            self.assertGreaterEqual(debut, fin_du_premier)

    def test_a_first_failure_is_not_repeated(self):
        """Une page dont la première requête rend 5xx n'est pas redemandée
        aux autres voies : l'échec est noté une fois."""
        bilan = self.prechauffer(repeat=3)
        self.assertEqual(self.chemins.count("/page-b"), warmup.ESSAIS_5XX)
        self.assertEqual(bilan.echecs, [("/page-b", 500)])
        self.assertEqual(bilan.essais, warmup.ESSAIS_5XX - 1)
        self.assertEqual(self.chemins.count("/page-a"), 3)

    def ouvertures(self, codes):
        """Une route `/web/login` dont la n-ième ouverture sur la base rend
        `codes[n]` (200 au-delà) ; la page de connexion sans base rend
        200."""
        rangs = []
        verrou = threading.Lock()

        def connexion(requete):
            if "db=base1" not in requete.chemin:
                return 200, {}, PAGE_LOGIN
            with verrou:
                rangs.append(1)
                rang = len(rangs)
            code = codes[rang - 1] if rang <= len(codes) else 200
            entetes = {"Set-Cookie": f"session_id=s{rang}; Path=/"}
            return code, entetes, PAGE_LOGIN if code < 500 else "boom"

        routes = routes_publiques()
        routes["/web/login"] = connexion
        return routes

    def test_a_failed_first_opening_opens_no_other_lane(self):
        """Une première ouverture en 5xx n'ouvre aucune autre voie : la
        première poursuit seule, et l'échec est noté une fois."""
        premiere = "/web/login?db=base1"
        bilan = self.prechauffer(
            routes=self.ouvertures([500] * warmup.ESSAIS_5XX), repeat=3
        )
        self.assertEqual(self.chemins.count(premiere), warmup.ESSAIS_5XX)
        self.assertEqual(self.chemins.count("/page-a"), 1)
        self.assertEqual(
            [e for e in bilan.echecs if e[0] == premiere], [(premiere, 500)]
        )

    def test_a_failed_extra_opening_is_recorded(self):
        """L'ouverture en 5xx d'une voie de plus est notée sur le chemin
        d'ouverture, une fois."""
        premiere = "/web/login?db=base1"
        bilan = self.prechauffer(routes=self.ouvertures([200, 500]), repeat=3)
        self.assertEqual(self.chemins.count(premiere), 3)
        self.assertEqual(
            [e for e in bilan.echecs if e[0] == premiere], [(premiere, 500)]
        )

    def test_max_pages(self):
        bilan = self.prechauffer(max_pages=1, repeat=1)
        self.assertIn("/page-a", self.chemins)
        self.assertNotIn("/page-b", self.chemins)
        self.assertEqual(bilan.pages, 3)

    def test_a_404_is_not_public_not_a_failure(self):
        routes = routes_publiques()
        routes["/page-b"] = (404, {}, "")
        bilan = self.prechauffer(routes=routes, repeat=1)
        self.assertEqual(bilan.echecs, [])
        self.assertEqual(bilan.non_publics, [("/page-b", 404)])

    def test_sitemap_index(self):
        routes = routes_publiques()
        routes["/sitemap.xml"] = (
            200,
            {},
            "<sitemapindex><sitemap><loc>https://www.example.org/"
            "sitemap-1.xml</loc></sitemap></sitemapindex>",
        )
        routes["/sitemap-1.xml"] = (
            200,
            {},
            "<urlset><url><loc>https://www.example.org/page-c?x=1&amp;y=2"
            "</loc></url></urlset>",
        )
        routes["/page-c"] = (200, {}, "c")
        self.prechauffer(routes=routes, repeat=1)
        self.assertIn("/sitemap-1.xml", self.chemins)
        self.assertIn("/page-c?x=1&y=2", self.chemins)

    def test_each_asset_is_built_alone_first(self):
        moments = []
        verrou = threading.Lock()

        def asset(_requete):
            debut = time.monotonic()
            with verrou:
                premier = not moments
            if premier:
                time.sleep(0.2)
            with verrou:
                moments.append((debut, time.monotonic()))
            return 200, {}, "js"

        routes = routes_publiques()
        routes[ASSET_JS] = asset
        self.prechauffer(routes=routes, repeat=4)
        self.assertEqual(len(moments), 4)
        moments.sort()
        fin_du_premier = moments[0][1]
        for debut, _fin in moments[1:]:
            self.assertGreaterEqual(debut, fin_du_premier)

    def test_the_environment_proxy_is_ignored(self):
        variables = {
            "http_proxy": "http://127.0.0.1:9",
            "HTTP_PROXY": "http://127.0.0.1:9",
            "no_proxy": "",
            "NO_PROXY": "",
        }
        with mock.patch.dict(os.environ, variables):
            bilan = self.prechauffer(repeat=1)
        self.assertEqual(bilan.pages, 4)
        self.assertIn("/page-a", self.chemins)

    def test_asset_extraction(self):
        self.assertEqual(
            warmup.assets_de(PAGE_LOGIN + PAGE_LOGIN), [ASSET_JS, ASSET_CSS]
        )
        self.assertEqual(warmup.assets_de(PAGE_ACCUEIL), [ASSET_JS, ASSET_ANCIEN])
        self.assertEqual(
            warmup.chemin_local("https://www.example.org/a?b=1&amp;c=2"),
            "/a?b=1&c=2",
        )
        self.assertEqual(
            warmup.chemin_local("https://www.example.org/été page?q=a b"),
            "/%C3%A9t%C3%A9%20page?q=a%20b",
        )
        self.assertEqual(
            warmup.chemin_local("https://www.example.org/caf%C3%A9"),
            "/caf%C3%A9",
        )
        self.assertTrue(warmup.est_html("/shop/page"))
        self.assertFalse(warmup.est_html("/web/image/logo.PNG"))


class FauxRpc:
    """Le point /jsonrpc d'un faux Odoo : `version` majeure servie,
    `login` qui accepte ou non, appels `execute_kw` retenus."""

    def __init__(self, version=18, uid=2, cle="cle-secrete-1234"):
        self.version = version
        self.uid = uid
        self.cle = cle
        self.appels = []
        self.verrou = threading.Lock()

    def __call__(self, requete):
        params = json.loads(requete.corps)["params"]
        service, methode, args = (
            params["service"],
            params["method"],
            params["args"],
        )
        if (service, methode) == ("common", "version"):
            resultat = {"server_version_info": [self.version, 0, 0]}
        elif (service, methode) == ("common", "login"):
            resultat = self.uid if args[2] == self.cle else False
        else:
            _db, _uid, _cle, modele, meth, margs, kwargs = args
            with self.verrou:
                self.appels.append((modele, meth, margs, kwargs))
            if modele == "res.broken":
                erreur = {
                    "message": "Odoo Server Error",
                    "data": {"message": f"boom with {self.cle}"},
                }
                return 200, {}, json.dumps({"id": 1, "error": erreur})
            resultat = {"lang": "fr_FR"} if meth == "context_get" else {}
        return (
            200,
            {},
            json.dumps({"jsonrpc": "2.0", "id": 1, "result": resultat}),
        )


class TestDeepAuthenticatedPart(unittest.TestCase):
    def prechauffer(self, rpc, modeles=("res.partner",), repeat=2):
        routes = routes_publiques()
        routes["/page-b"] = (200, {}, "b")
        routes["/jsonrpc"] = rpc
        with FauxOdoo(routes) as serveur:
            return warmup.prechauffer_profond(
                serveur.url,
                "base1",
                repeat=repeat,
                login="admin",
                cle="cle-secrete-1234",
                modeles=modeles,
                delai=10,
            )

    def test_views_by_version(self):
        for version, methode, liste in (
            (18, "get_views", "list"),
            (17, "get_views", "tree"),
            (16, "get_views", "tree"),
            (15, "load_views", "tree"),
        ):
            with self.subTest(version=version):
                rpc = FauxRpc(version)
                bilan = self.prechauffer(rpc)
                self.assertEqual(bilan.version, version)
                vues = [a for a in rpc.appels if a[0] == "res.partner"]
                self.assertEqual({a[1] for a in vues}, {methode})
                self.assertEqual(vues[0][2][0][0], [False, liste])

    def test_only_whitelisted_calls_each_repeated(self):
        rpc = FauxRpc()
        bilan = self.prechauffer(rpc, ("res.partner", "res.users"), repeat=3)
        paires = [(a[0], a[1]) for a in rpc.appels]
        permis = {
            ("res.users", "context_get"),
            ("ir.ui.menu", "load_menus"),
            ("res.partner", "get_views"),
            ("res.users", "get_views"),
        }
        self.assertLessEqual(set(paires), permis)
        for paire in permis:
            self.assertEqual(paires.count(paire), 3, paire)
        self.assertEqual(bilan.connexion, "ok")
        self.assertEqual(bilan.echecs, [])
        menus = [a for a in rpc.appels if a[1] == "load_menus"]
        self.assertEqual(menus[0][3]["context"], {"lang": "fr_FR"})

    def test_each_repeated_call_goes_through_its_own_lane(self):
        """Les `repeat` appels d'une lecture partent ensemble, chacun par sa
        voie : des sessions distinctes, toutes ouvertes sur la base. Aucune
        voie n'ouvre de session authentifiée : l'uid et la clé suffisent à
        `execute_kw`."""
        rpc = FauxRpc()
        sessions = {}

        def route(requete):
            params = json.loads(requete.corps)["params"]
            if params["method"] == "execute_kw":
                appel = tuple(params["args"][3:5])
                cookie = requete.entetes.get("cookie", "")
                with rpc.verrou:
                    sessions.setdefault(appel, []).append(cookie)
            return rpc(requete)

        bilan = self.prechauffer(route, repeat=3)
        self.assertEqual(bilan.echecs, [])
        self.assertEqual(len(sessions), 3)
        for appel, cookies in sessions.items():
            with self.subTest(appel=appel):
                self.assertEqual(
                    sorted(cookies),
                    ["session_id=s1", "session_id=s2", "session_id=s3"],
                )

    def test_login_refused(self):
        bilan = self.prechauffer(FauxRpc(uid=False))
        self.assertEqual(bilan.connexion, "refused")
        self.assertEqual(len(bilan.echecs), 1)

    def test_the_key_never_appears_in_an_error(self):
        bilan = self.prechauffer(FauxRpc(), ("res.broken",), repeat=1)
        texte = repr(bilan.echecs)
        self.assertIn("boom with ***", texte)
        self.assertNotIn("cle-secrete-1234", texte)

    def test_the_whitelist_is_enforced_in_the_callee(self):
        for modele, methode in (
            ("res.partner", "write"),
            ("res.partner", "unlink"),
            ("res.partner", "load_menus"),
            ("ir.ui.menu", "context_get"),
            ("Bad Model", "get_views"),
        ):
            with self.subTest(methode=methode):
                with self.assertRaises(ValueError):
                    warmup.executer_lecture(None, "b", 2, "k", modele, methode, [], {})

    def test_vues_a_charger(self):
        self.assertEqual(warmup.vues_a_charger(None)[0], "get_views")
        self.assertEqual(warmup.vues_a_charger(None)[1][0], [False, "list"])
        self.assertEqual(warmup.vues_a_charger(14)[0], "load_views")


class TestDeepCommandLine(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dossier = d.name
        self.cle = os.path.join(self.dossier, "cle")
        with open(self.cle, "w") as f:
            f.write("cle-secrete-1234\n")
        os.chmod(self.cle, 0o600)

    def jouer(self, argv, routes=None, systeme=None, serveur=None):
        routes = routes or routes_publiques()
        sortie, erreurs = io.StringIO(), io.StringIO()
        with serveur or FauxOdoo(routes) as serveur:
            argv = [a.replace("URL", serveur.url) for a in argv]
            with (
                contextlib.redirect_stdout(sortie),
                contextlib.redirect_stderr(erreurs),
            ):
                code = warmup.main(argv, systeme=systeme)
            self.requetes = serveur.requetes
            self.chemins = serveur.chemins()
        self.sortie, self.erreurs = sortie.getvalue(), erreurs.getvalue()
        return code

    def test_summary_and_exit_codes(self):
        argv = ["--deep", "--url", "URL", "-d", "base1", "--repeat", "1"]
        self.assertEqual(self.jouer(argv), 0)
        self.assertIn("🔥 warmup --deep:", self.sortie)
        resume = warmup.t(
            "Pages: {pages} · assets: {assets} · RPC calls: {rpc} ·"
            " failures: {failures} · not public: {private} · {seconds} s"
        ).split("{")[0]
        self.assertIn(resume, self.sortie)
        self.assertIn("/page-b: 500", self.sortie)
        self.assertEqual(self.jouer(argv + ["--strict"]), 1)

    def test_authenticated_with_a_key_file(self):
        routes = routes_publiques()
        routes["/jsonrpc"] = FauxRpc()
        argv = [
            "--deep",
            "--url",
            "URL",
            "-d",
            "base1",
            "--login",
            "admin",
            "--api-key-file",
            self.cle,
            "--repeat",
            "1",
        ]
        self.assertEqual(self.jouer(argv, routes), 0)
        self.assertNotIn("cle-secrete-1234", self.sortie + self.erreurs)
        self.assertIn("/jsonrpc", self.chemins)
        # La clé ne part que dans le corps des appels /jsonrpc : ni dans un
        # chemin, ni dans un en-tête, ni ailleurs.
        for requete in self.requetes:
            visible = requete.chemin + repr(requete.entetes)
            self.assertNotIn("cle-secrete-1234", visible)
            if requete.chemin != "/jsonrpc":
                self.assertNotIn(b"cle-secrete-1234", requete.corps)

    def test_login_refused_is_attn_and_strict_fails(self):
        routes = routes_publiques()
        routes["/jsonrpc"] = FauxRpc(uid=False)
        routes["/page-b"] = (200, {}, "b")
        argv = [
            "--deep",
            "--url",
            "URL",
            "-d",
            "base1",
            "--login",
            "admin",
            "--api-key-file",
            self.cle,
            "--repeat",
            "1",
        ]
        self.assertEqual(self.jouer(argv, routes), 0)
        self.assertIn("[ATTN]", self.sortie)
        self.assertEqual(self.jouer(argv + ["--strict"], routes), 1)

    def test_usage_errors_return_2(self):
        absent = os.path.join(self.dossier, "absent")
        lien = os.path.join(self.dossier, "lien")
        os.symlink(self.cle, lien)
        vide = os.path.join(self.dossier, "vide")
        open(vide, "w").close()
        base = ["--deep", "--url", "URL", "-d", "base1"]
        for options in (
            ["--login", "admin", "--api-key-file", absent],
            ["--login", "admin", "--api-key-file", lien],
            ["--login", "admin", "--api-key-file", vide],
            ["--login", "admin"],
            ["--api-key-file", self.cle],
            ["--models", "Bad Model"],
            ["--repeat", "99"],
            ["--unknown-option"],
            ["--service", "x"],
        ):
            with self.subTest(options=options):
                self.assertEqual(self.jouer(base + options), 2)
                self.assertNotIn("cle-secrete-1234", self.erreurs)
        sans_base = ["--deep", "--url", "URL", "--login", "admin"]
        self.assertEqual(self.jouer(sans_base + ["--api-key-file", self.cle]), 2)
        self.assertEqual(self.jouer(["--deep", "--url", "ftp://example.org"]), 2)

    def test_a_key_readable_by_others_is_flagged(self):
        os.chmod(self.cle, 0o644)
        routes = routes_publiques()
        routes["/jsonrpc"] = FauxRpc()
        argv = [
            "--deep",
            "--url",
            "URL",
            "-d",
            "base1",
            "--login",
            "admin",
            "--api-key-file",
            self.cle,
            "--repeat",
            "1",
        ]
        self.assertEqual(self.jouer(argv, routes), 0)
        self.assertIn("chmod 600", self.sortie)

    def avec_cle(self, url):
        return [
            "--deep",
            "--url",
            url,
            "-d",
            "base1",
            "--login",
            "admin",
            "--api-key-file",
            self.cle,
        ]

    def test_the_key_never_crosses_plain_http_to_another_host(self):
        with mock.patch.object(warmup, "sonder", side_effect=AssertionError) as sonde:
            code = self.jouer(self.avec_cle("http://www.example.org"))
        self.assertEqual(code, 2)
        sonde.assert_not_called()
        self.assertEqual(self.chemins, [])
        self.assertIn("https://", self.erreurs)
        self.assertNotIn("cle-secrete-1234", self.sortie + self.erreurs)
        # https, ou http vers la boucle locale, passent la garde.
        with mock.patch.object(warmup, "sonder", return_value=False):
            self.assertEqual(self.jouer(self.avec_cle("https://www.example.org")), 0)
        for url, permise in (
            ("https://www.example.org", True),
            ("http://127.0.0.1:8069", True),
            ("http://127.1.2.3:8069", True),
            ("http://[::1]:8069", True),
            ("http://localhost:8069", True),
            ("http://www.example.org", False),
            ("http://192.0.2.10:8069", False),
            ("http://localhost.example.org", False),
        ):
            with self.subTest(url=url):
                self.assertEqual(warmup.chiffree_ou_locale(url), permise)

    def test_the_key_never_crosses_plain_http_through_a_detour(self):
        # `--connect-to` décide où part la connexion : une URL http au nom
        # local détournée vers un autre hôte enverrait la clé en clair.
        with mock.patch.object(warmup, "sonder", side_effect=AssertionError) as sonde:
            argv = self.avec_cle("http://localhost:8069")
            code = self.jouer(argv + ["--connect-to", "198.51.100.7"])
        self.assertEqual(code, 2)
        sonde.assert_not_called()
        self.assertNotIn("cle-secrete-1234", self.sortie + self.erreurs)
        from script.lib_ops import connect_to

        for url, hote, permise in (
            ("http://localhost:8069", "198.51.100.7", False),
            ("http://odoo.example.org", "127.0.0.1", True),
            ("http://odoo.example.org", "::1", True),
            ("https://odoo.example.org", "198.51.100.7", True),
            ("http://127.0.0.1:8069", "odoo.example.org", False),
        ):
            with self.subTest(url=url, hote=hote):
                detour = connect_to.Detour(hote, None, {"x": 80})
                self.assertEqual(warmup.chiffree_ou_locale(url, detour), permise)

    def test_ctrl_c_returns_130(self):
        with mock.patch.object(warmup, "sonder", side_effect=KeyboardInterrupt):
            self.assertEqual(self.jouer(["--deep", "--url", "URL"]), 130)
        with mock.patch.object(warmup, "sonder_tous", side_effect=KeyboardInterrupt):
            argv = ["--deep", "--url", "URL", "--workers", "4"]
            self.assertEqual(self.jouer(argv), 130)

    def test_no_answer(self):
        with mock.patch.object(warmup, "sonder", return_value=False):
            argv = ["--deep", "--url", "URL", "--timeout", "1"]
            self.assertEqual(self.jouer(argv), 0)
            self.assertEqual(self.jouer(argv + ["--strict"]), 1)

    def passerelle(self, refus):
        """Les routes publiques dont `/web/login?db=base1` répond d'abord
        `refus` (une liste de codes de proxy inverse), puis normalement ;
        `self.servis` note chaque code rendu."""
        routes = routes_publiques()
        connexion = routes["/web/login"]
        self.servis = []

        def login(requete):
            if "db=base1" in requete.chemin and refus:
                reponse = (refus.pop(0), {}, "proxy")
            else:
                reponse = connexion(requete)
            self.servis.append(reponse[0])
            return reponse

        routes["/web/login"] = login
        return routes

    def sans_pause(self):
        """`sonder` sans l'attente d'une seconde entre deux essais ; les
        options que passe le mode profond sont gardées."""
        sonder = warmup.sonder

        def rapide(*args, **kwargs):
            kwargs["entre_essais"] = 0.05
            return sonder(*args, **kwargs)

        return mock.patch.object(warmup, "sonder", rapide)

    def test_deep_waits_past_the_gateway_codes(self):
        # Un proxy inverse rend 502 tant qu'Odoo démarre : le
        # préchauffage attend la réponse d'Odoo avant de commencer.
        routes = self.passerelle([502, 502])
        servis_au_depart = []
        prechauffer = warmup.prechauffer_profond

        def noter(*args, **kwargs):
            servis_au_depart.extend(self.servis)
            return prechauffer(*args, **kwargs)

        argv = ["--deep", "--url", "URL", "-d", "base1", "--repeat", "1"]
        with (
            self.sans_pause(),
            mock.patch.object(warmup, "PAUSE_ESSAI", 0),
            mock.patch.object(warmup, "prechauffer_profond", noter),
        ):
            self.assertEqual(self.jouer(argv, routes), 0, self.erreurs)
        self.assertEqual(servis_au_depart, [502, 502, 200])
        self.assertIn("/page-a", self.chemins)

    def test_only_gateway_codes_until_the_deadline(self):
        routes = self.passerelle([503] * 1000)
        argv = ["--deep", "--url", "URL", "-d", "base1", "--timeout", "1"]
        with (
            self.sans_pause(),
            mock.patch.object(
                warmup, "prechauffer_profond", side_effect=AssertionError
            ) as prechauffer,
        ):
            code = self.jouer(argv + ["--strict"], routes)
        self.assertEqual(code, warmup.CODE_STRICT)
        prechauffer.assert_not_called()
        self.assertIn(
            warmup.t("No answer within {seconds} s.").format(seconds=1),
            self.sortie,
        )
        self.assertNotIn("/page-a", self.chemins)
        self.assertTrue(self.servis)
        self.assertEqual(set(self.servis), {503})


class FauxSystemeLocal(health_check.Systeme):
    """Une unité systemd de théâtre, dont le dossier de travail porte
    `config.conf` : seule `systemctl show` répond."""

    def __init__(self, wd, argv_unite="", euid=None):
        super().__init__()
        self.wd = wd
        self.appels = []
        # Arguments ajoutés après run.sh dans l'ExecStart ; `euid` remplace
        # celui du compte qui lance les tests.
        self.argv_unite = argv_unite
        self.euid_valeur = euid

    def euid(self):
        if self.euid_valeur is None:
            return super().euid()
        return self.euid_valeur

    def lanceur(self, argv, timeout=60):
        self.appels.append(list(argv))
        if argv[:2] == ["systemctl", "show"]:
            return 0, (
                "LoadState=loaded\nActiveState=active\nUser=demo\n"
                f"WorkingDirectory={self.wd}\n"
                "ExecStart={ path=/bin/bash ; argv[]=/bin/bash"
                f" {self.wd}/run.sh {self.argv_unite} ; ignore_errors=no }}\n"
                "Environment=\n"
            )
        return 1, "commande inattendue"


class TestDeepTargets(unittest.TestCase):
    """`--deep --local` (l'entrée du menu Production) et `--deep` sans
    `--url` (l'adresse du mode par défaut) : le port et la base viennent
    de la configuration, et la première requête porte `?db=`."""

    setUp = TestDeepCommandLine.setUp
    jouer = TestDeepCommandLine.jouer

    def config(self, port):
        with open(os.path.join(self.dossier, "run.sh"), "w") as f:
            f.write("#!/bin/bash\n")
        chemin = os.path.join(self.dossier, "config.conf")
        with open(chemin, "w") as f:
            f.write(f"[options]\nhttp_port = {port}\ndb_name = base1\n")
        return chemin

    def test_local_uses_the_unit_configuration(self):
        serveur = FauxOdoo(routes_publiques())
        self.config(serveur.port)
        systeme = FauxSystemeLocal(self.dossier)
        argv = ["--deep", "--local", "--service", "erplibre_demo"]
        code = self.jouer(argv + ["--repeat", "1"], None, systeme, serveur)
        self.assertEqual(code, 0, self.erreurs)
        # La sonde, son fichier statique, puis le préchauffage.
        self.assertEqual(
            self.chemins[:3],
            ["/web/login?db=base1", warmup.STATIQUE, "/web/login?db=base1"],
        )
        self.assertIn("/page-a", self.chemins)
        self.assertEqual(systeme.appels[0][:2], ["systemctl", "show"])
        self.assertIn("erplibre_demo.service", systeme.appels[0])

    def test_local_preloaded_one_control_request(self):
        serveur = FauxOdoo(routes_publiques())
        chemin = self.config(serveur.port)
        with open(chemin, "a") as f:
            f.write(
                "workers = 2\nserver_wide_modules = base,web,erplibre_preload_statics\n"
            )
        systeme = FauxSystemeLocal(self.dossier)
        argv = ["--deep", "--local", "--service", "erplibre_demo"]
        code = self.jouer(argv + ["--repeat", "1"], None, systeme, serveur)
        self.assertEqual(code, 0, self.erreurs)
        self.assertEqual(self.chemins.count(warmup.STATIQUE), 1)
        self.assertEqual(self.chemins.index(warmup.STATIQUE), 2)

    def test_local_unreadable_configuration_refuses(self):
        """Hors root, une configuration illisible refuse le préchauffage,
        même quand l'ExecStart nomme le port : le nombre de workers et le
        préchargement se lisent dans le fichier."""
        self.config(1)
        systeme = FauxSystemeLocal(
            self.dossier, argv_unite="--http-port 8070 -d base1", euid=1000
        )
        args = argparse.Namespace(
            url=None,
            local=True,
            service="erplibre_demo",
            workers=None,
            profil=None,
        )
        with mock.patch.object(
            health_check.odoo_instance,
            "lire_config",
            side_effect=PermissionError(13, "Permission denied"),
        ):
            with self.assertRaises(ValueError) as contexte:
                warmup.cible_et_workers(args, systeme)
        self.assertIn("sudo", str(contexte.exception))

    def test_without_url_the_default_address(self):
        serveur = FauxOdoo(routes_publiques())
        chemin = self.config(serveur.port)
        argv = ["--deep", "-c", chemin, "--repeat", "1"]
        self.assertEqual(self.jouer(argv, serveur=serveur), 0, self.erreurs)
        self.assertEqual(
            self.chemins[:3],
            ["/web/login?db=base1", warmup.STATIQUE, "/web/login?db=base1"],
        )
        self.assertIn("/page-a", self.chemins)


def ecrire_profil(nom, doc, dossier=None):
    """Écrit le profil `doc` sous `<dossier>/<nom>.json` (le dossier des
    profils du module par défaut) et rend son chemin absolu."""
    chemin = os.path.join(dossier or PROFILS, f"{nom}.json")
    with open(chemin, "w", encoding="utf-8") as f:
        json.dump(doc, f)
    os.chmod(chemin, 0o644)
    return chemin


def profil_warmup(**reglages):
    instance = reglages.pop("instance", None)
    doc = {"version": 1, "service": "odoo-exemple.service"}
    if instance is not None:
        doc["instance"] = instance
    doc["warmup"] = reglages
    return doc


class TestDeepProfile(unittest.TestCase):
    """Le profil de l'instance, groupe `warmup`, dans le mode profond
    seulement : la ligne de commande gagne, les options du mode par défaut
    et de la cible n'en viennent jamais, et la ligne `🔧 profile:` dit ce
    qui en vient."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dossier = d.name
        self.cle = os.path.join(self.dossier, "cle")
        with open(self.cle, "w") as f:
            f.write("cle-secrete-1234\n")
        os.chmod(self.cle, 0o600)
        self.addCleanup(self.retirer_profils)

    def retirer_profils(self):
        for nom in os.listdir(PROFILS):
            os.unlink(os.path.join(PROFILS, nom))

    def analyser(self, argv, lanceur=None):
        """`analyser_profond` silencieux : (args, restes), ou le code de
        sortie et stderr sur un refus."""
        erreurs = io.StringIO()
        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(erreurs),
        ):
            try:
                return warmup.analyser_profond(argv, lanceur=lanceur)
            except SystemExit as sortie:
                self.erreurs = erreurs.getvalue()
                return sortie.code

    jouer = TestDeepCommandLine.jouer

    def test_a_profile_value_is_applied(self):
        chemin = ecrire_profil(
            "odoo-exemple.service",
            profil_warmup(
                instance={"db": "base1"},
                repeat=1,
                max_pages=3,
                models="res.partner,res.users",
                strict=True,
                timeout=7,
            ),
        )
        args, restes = self.analyser(
            ["--deep", "--url", "https://www.example.org", "--profile", chemin]
        )
        self.assertEqual(restes, [])
        self.assertEqual(args.repeat, 1)
        self.assertEqual(args.max_pages, 3)
        self.assertEqual(args.models, ("res.partner", "res.users"))
        self.assertIs(args.strict, True)
        self.assertEqual(args.timeout, 7.0)
        self.assertEqual(args.database, "base1")
        self.assertEqual(args.profil.origine("repeat"), "profil")
        self.assertEqual(args.profil.origine("database"), "profil")
        self.assertEqual(args.profil.origine("login"), "defaut")
        # `--url` ne vise aucune unité : le service du profil n'est pas posé.
        self.assertIsNone(args.service)

    def test_the_profile_drives_the_run_and_is_shown(self):
        chemin = ecrire_profil(
            "odoo-exemple.service",
            profil_warmup(instance={"db": "base1"}, repeat=1),
        )
        code = self.jouer(["--deep", "--url", "URL", "--profile", chemin])
        self.assertEqual(code, 0, self.erreurs)
        self.assertEqual(self.chemins[0], "/web/login?db=base1")
        # La sonde, puis une seule voie : `--repeat 1` vient du profil (4
        # voies par défaut ouvriraient cinq fois la page de connexion).
        self.assertEqual(self.chemins.count("/web/login?db=base1"), 2)
        self.assertIn(f"🔧 profile: {chemin} (2)", self.sortie)
        ligne = warmup.t("{option} {value} (profile)")
        self.assertIn(ligne.format(option="--repeat", value=1), self.sortie)
        self.assertIn(ligne.format(option="--database", value="base1"), self.sortie)
        self.assertLess(
            self.sortie.index("🔧 profile:"),
            self.sortie.index("🔥 warmup --deep:"),
        )

    def test_the_command_line_wins(self):
        chemin = ecrire_profil(
            "odoo-exemple.service",
            profil_warmup(instance={"db": "base1"}, repeat=1),
        )
        args, _restes = self.analyser(
            [
                "--deep",
                "--url",
                "https://www.example.org",
                "--profile",
                chemin,
                "--repeat",
                "3",
                "-d",
                "exemple_db",
            ]
        )
        self.assertEqual(args.repeat, 3)
        self.assertEqual(args.database, "exemple_db")
        self.assertEqual(args.profil.origine("repeat"), "cli")
        self.assertEqual({e.dest for e in args.profil.ecartees}, {"repeat", "database"})
        self.assertEqual(args.profil.valeurs, {})

    def test_excluded_and_unknown_keys_are_ignored(self):
        """La cible (`url`, `local`), l'unité (`service`) et les options du
        mode par défaut ne viennent jamais du profil : écartées avec un
        ATTN, comme une clé inconnue."""
        chemin = ecrire_profil(
            "odoo-exemple.service",
            profil_warmup(
                url="https://www.example.org",
                local=True,
                service="odoo-autre.service",
                quiet=True,
                config="/srv/exemple/config.conf",
                deep=False,
                cle_inventee=1,
            ),
        )
        args, _restes = self.analyser(["--deep", "--profile", chemin])
        self.assertIsNone(args.url)
        self.assertIs(args.local, False)
        self.assertIsNone(args.service)
        self.assertIs(args.quiet, False)
        self.assertIsNone(args.config)
        self.assertIs(args.deep, True)
        self.assertEqual(args.profil.valeurs, {})
        self.assertEqual(
            {e.dest for e in args.profil.ecartees},
            {"url", "local", "service", "quiet", "config", "deep"},
        )
        self.assertEqual(args.profil.inconnues, ["warmup.cle_inventee"])
        with mock.patch.object(warmup, "sonder", return_value=False):
            code = self.jouer(["--deep", "--url", "URL", "--profile", chemin])
        self.assertEqual(code, 0, self.erreurs)
        self.assertEqual(self.sortie.count("[ATTN]"), 7, self.sortie)
        self.assertIn(f"🔧 profile: {chemin} (0)", self.sortie)

    def test_no_profile_and_discovery(self):
        """Découvert par `--service` (normalisé) avec `--local`, coupé par
        `--no-profile`, retiré clé par clé par `--profile-unset`."""
        ecrire_profil("odoo-exemple.service", profil_warmup(repeat=1))
        base = ["--deep", "--local", "--service", "odoo-exemple"]
        args, _restes = self.analyser(base)
        self.assertTrue(args.profil.actif)
        self.assertEqual(args.repeat, 1)
        args, _restes = self.analyser(base + ["--no-profile"])
        self.assertFalse(args.profil.actif)
        self.assertIsNone(args.repeat)
        args, _restes = self.analyser(base + ["--profile-unset", "repeat"])
        self.assertIsNone(args.repeat)
        self.assertEqual(args.profil.origine("repeat"), "defaut")
        # Aucun profil pour cette unité : rien, sans message ni erreur.
        args, _restes = self.analyser(["--deep", "--local", "--service", "odoo-autre"])
        self.assertFalse(args.profil.actif)
        self.assertEqual(
            self.analyser(
                ["--deep", "--local", "--service", "odoo-autre"]
                + ["--profile-required"]
            ),
            2,
        )

    def test_the_unit_is_guessed_with_local_only(self):
        """Sans `--service`, le profil n'est cherché par l'unité devinée
        qu'avec `--local` et un lanceur ; `--url` n'appelle rien."""
        lanceur = mock.Mock(side_effect=AssertionError("systemctl"))
        args, _restes = self.analyser(
            ["--deep", "--url", "https://www.example.org"], lanceur
        )
        self.assertFalse(args.profil.actif)
        lanceur.assert_not_called()
        args, _restes = self.analyser(["--deep", "--local"])
        self.assertFalse(args.profil.actif)
        ecrire_profil("odoo-exemple.service", profil_warmup(repeat=1))
        with mock.patch.object(
            profil.systemd,
            "deviner_unite",
            return_value=("odoo-exemple.service", "workdir"),
        ) as deviner:
            args, _restes = self.analyser(["--deep", "--local"], lanceur)
        deviner.assert_called_once()
        self.assertEqual(args.profil.unite_devinee, ("odoo-exemple.service", "workdir"))
        self.assertEqual(args.repeat, 1)

    def test_the_guessed_unit_is_not_guessed_twice(self):
        systeme = FauxSystemeLocal(self.dossier)
        with open(os.path.join(self.dossier, "config.conf"), "w") as f:
            f.write("[options]\nhttp_port = 8069\ndb_name = base1\n")
        args, _restes = self.analyser(["--deep", "--local"])
        args.profil.unite_devinee = ("odoo-exemple.service", "workdir")
        self.assertEqual(
            warmup._cible_profonde(args, systeme),
            ("http://127.0.0.1:8069", "base1"),
        )
        self.assertEqual(len(systeme.appels), 1)
        self.assertEqual(systeme.appels[0][:2], ["systemctl", "show"])
        self.assertIn("odoo-exemple.service", systeme.appels[0])

    def test_local_takes_the_service_of_an_explicit_profile(self):
        chemin = ecrire_profil("odoo-exemple.service", profil_warmup(repeat=1))
        args, _restes = self.analyser(["--deep", "--local", "--profile", chemin])
        self.assertEqual(args.service, "odoo-exemple.service")
        # Sans `--local`, le service n'est pas posé : `valider` refuserait
        # « --service requires --local ».
        args, _restes = self.analyser(["--deep", "--profile", chemin])
        self.assertIsNone(args.service)
        # Un `--service` qui diverge du profil est refusé.
        self.assertEqual(
            self.analyser(
                ["--deep", "--local", "--service", "odoo-autre"] + ["--profile", chemin]
            ),
            2,
        )

    def test_login_needs_a_reachable_key(self):
        """`login` dépend de `api_key_file` : sans clé joignable ici (absente
        du profil, ou dans KeePass), il est écarté, sans refus."""
        for reglages in (
            {"login": "warmup-bot"},
            {
                "login": "warmup-bot",
                "api_key_file": {"kdbx": "ERPLibre/Production/x/y"},
            },
        ):
            with self.subTest(reglages=reglages):
                chemin = ecrire_profil(
                    "odoo-exemple.service", profil_warmup(**reglages)
                )
                with mock.patch.dict(os.environ):
                    os.environ.pop("CREDENTIALS_DIRECTORY", None)
                    args, _restes = self.analyser(["--deep", "--profile", chemin])
                self.assertIsNone(args.login)
                self.assertIsNone(args.api_key_file)
                self.assertIn("login", {e.dest for e in args.profil.ecartees})
        chemin = ecrire_profil(
            "odoo-exemple.service",
            profil_warmup(login="warmup-bot", api_key_file=self.cle),
        )
        args, _restes = self.analyser(["--deep", "--profile", chemin])
        self.assertEqual(args.login, "warmup-bot")
        self.assertEqual(args.api_key_file, self.cle)

    def test_invalid_profile_values_are_refused_without_echo(self):
        for reglages in (
            {"api_key_file": "relatif/cle"},
            {"repeat": 99},
            {"models": "Bad Model"},
            {"strict": "oui"},
        ):
            with self.subTest(reglages=reglages):
                chemin = ecrire_profil(
                    "odoo-exemple.service", profil_warmup(**reglages)
                )
                self.assertEqual(self.analyser(["--deep", "--profile", chemin]), 2)
                self.assertIn(chemin, self.erreurs)
        self.assertNotIn("relatif/cle", self.erreurs)

    def test_valider_refuses_with_code_2(self):
        """Les refus d'appariement sortent de `valider`, avant tout
        réseau : `analyser_profond` seul les voit."""
        base = ["--deep", "--url", "https://www.example.org"]
        for options in (
            ["--login", "admin"],
            ["--api-key-file", "/nonexistent/cle"],
            ["--service", "odoo-exemple"],
        ):
            with self.subTest(options=options):
                self.assertEqual(self.analyser(base + options), 2)
        with mock.patch.object(warmup, "valider") as valider:
            self.analyser(base)
        valider.assert_called_once()

    def test_the_default_mode_never_reads_a_profile(self):
        """Un profil invalide à côté ne change rien au mode de `run.sh` :
        muet, code 0, la bibliothèque du profil jamais appelée."""
        chemin = os.path.join(PROFILS, "odoo-exemple.service.json")
        with open(chemin, "w") as f:
            f.write("{pas du json")
        refus = mock.Mock(side_effect=AssertionError("profile read"))
        sortie, erreurs = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(warmup, "sonder", lambda *a, **k: True),
            mock.patch.object(profil, "analyser", refus),
            mock.patch.object(profil, "lire", refus),
            mock.patch.object(warmup, "analyser_profond", refus),
            contextlib.redirect_stdout(sortie),
            contextlib.redirect_stderr(erreurs),
        ):
            for argv in (
                ["--quiet"],
                ["--quiet", "--service", "odoo-exemple"],
                ["--quiet", "--profile", chemin, "--profile-required"],
                ["--quiet", "--", "--deep", "--profile", chemin],
            ):
                with self.subTest(argv=argv):
                    self.assertEqual(warmup.main(argv), 0)
        self.assertEqual(sortie.getvalue() + erreurs.getvalue(), "")
        refus.assert_not_called()

    def test_the_default_mode_does_not_import_the_library(self):
        import subprocess

        racine = str(Path(__file__).resolve().parent.parent)
        code = (
            "import sys\n"
            "from script.odoo import warmup_http as w\n"
            "w.sonder = lambda *a, **k: True\n"
            "assert w.main(['--quiet']) == 0\n"
            "print('script.lib_ops.profil' in sys.modules)\n"
        )
        fin = subprocess.run(
            [sys.executable, "-c", code],
            cwd=racine,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(fin.returncode, 0, fin.stderr)
        self.assertEqual(fin.stdout.strip(), "False")

    def test_the_parser_is_built_without_side_effect(self):
        """`construire_parseur` ne lance rien ; chaque option a son aide et
        sa place dans les tables du profil."""
        import subprocess

        interdit = mock.Mock(side_effect=AssertionError("process"))
        with (
            mock.patch.object(subprocess, "Popen", interdit),
            mock.patch.object(subprocess, "run", interdit),
            mock.patch.object(os, "system", interdit),
        ):
            parser = warmup.construire_parseur()
        for action in parser._actions:
            with self.subTest(dest=action.dest):
                self.assertTrue(action.help)
                self.assertIsNotNone(profil.classer("warmup", action.dest))
        self.assertFalse(parser.allow_abbrev)
        self.assertEqual(profil.outil("warmup").entree, "analyser_profond")


class TestDeepCredential(unittest.TestCase):
    """Dans une unité, le credential `warmup.api_key`
    (`$CREDENTIALS_DIRECTORY`) est la clé d'API : il passe avant
    `--api-key-file` et le chemin du profil, rend le `login` du profil
    effectif, et son origine est affichée sans l'avertissement des droits.
    Le dossier des credentials est un dossier temporaire."""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.dossier = d.name
        self.credentials = os.path.join(self.dossier, "creds")
        os.mkdir(self.credentials, 0o700)
        self.credential = os.path.join(self.credentials, "warmup.api_key")
        with open(self.credential, "w") as f:
            f.write("cle-du-credential-5678\n")
        # Les droits d'un credential sont ceux que systemd pose : aucun
        # avertissement, même ouvert au groupe.
        os.chmod(self.credential, 0o640)
        self.cle = os.path.join(self.dossier, "cle")
        with open(self.cle, "w") as f:
            f.write("cle-du-fichier-1234\n")
        os.chmod(self.cle, 0o600)
        self.addCleanup(TestDeepProfile.retirer_profils, self)

    analyser = TestDeepProfile.analyser
    jouer = TestDeepCommandLine.jouer

    def dans_l_unite(self):
        return mock.patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": self.credentials})

    def test_the_credential_wins_over_the_file_option(self):
        argv = [
            "--deep",
            "--url",
            "https://www.example.org",
            "-d",
            "base1",
            "--login",
            "admin",
            "--api-key-file",
            self.cle,
        ]
        with self.dans_l_unite():
            args, _restes = self.analyser(argv)
        self.assertEqual(args.api_key_file, self.credential)
        self.assertEqual(args.profil.origine("api_key_file"), "systemd")
        # Hors unité, l'option reprend la main.
        args, _restes = self.analyser(argv)
        self.assertEqual(args.api_key_file, self.cle)
        self.assertEqual(args.profil.origine("api_key_file"), "cli")

    def test_the_credential_wins_over_the_profile_path(self):
        chemin = ecrire_profil(
            "odoo-exemple.service",
            profil_warmup(login="warmup-bot", api_key_file=self.cle),
        )
        argv = ["--deep", "--url", "https://www.example.org"]
        with self.dans_l_unite():
            args, _restes = self.analyser(argv + ["--profile", chemin])
        self.assertEqual(args.api_key_file, self.credential)
        self.assertEqual(args.login, "warmup-bot")
        self.assertEqual(
            [(e.dest, e.raison) for e in args.profil.ecartees],
            [("api_key_file", "systemd")],
        )
        args, _restes = self.analyser(argv + ["--profile", chemin])
        self.assertEqual(args.api_key_file, self.cle)
        self.assertEqual(args.profil.origine("api_key_file"), "profil")

    def test_a_keepass_reference_is_resolved_only_by_the_credential(self):
        """Le profil ne porte qu'une référence KeePass : dans l'unité, le
        credential la remplace et `login` est gardé ; hors unité, le login
        est écarté avec la clé, et warmup part en anonyme."""
        chemin = ecrire_profil(
            "odoo-exemple.service",
            profil_warmup(
                login="warmup-bot",
                api_key_file={
                    "kdbx": "ERPLibre/Production/odoo-exemple.service/warmup.api_key"
                },
            ),
        )
        argv = ["--deep", "--url", "https://www.example.org"]
        with self.dans_l_unite():
            args, _restes = self.analyser(argv + ["--profile", chemin])
        self.assertEqual(args.login, "warmup-bot")
        self.assertEqual(args.api_key_file, self.credential)
        args, _restes = self.analyser(argv + ["--profile", chemin])
        self.assertIsNone(args.login)
        self.assertIsNone(args.api_key_file)
        self.assertEqual(
            sorted((e.dest, e.raison) for e in args.profil.ecartees),
            [("api_key_file", "secret"), ("login", "dependance")],
        )

    def test_the_origin_is_shown_without_the_permission_warning(self):
        routes = routes_publiques()
        routes["/jsonrpc"] = FauxRpc()
        argv = [
            "--deep",
            "--url",
            "URL",
            "-d",
            "base1",
            "--login",
            "admin",
            "--repeat",
            "1",
        ]
        with self.dans_l_unite():
            code = self.jouer(argv, routes)
        self.assertEqual(code, 0, self.erreurs)
        self.assertIn(
            warmup.t("API key file: {path} ({origin})").format(
                path=self.credential,
                origin=warmup.t("systemd credential"),
            ),
            self.sortie,
        )
        self.assertNotIn("chmod 600", self.sortie)
        visible = self.sortie + self.erreurs
        self.assertNotIn("cle-du-credential-5678", visible)
        # Le même fichier passé par l'option est signalé.
        code = self.jouer(argv + ["--api-key-file", self.credential], routes)
        self.assertEqual(code, 0, self.erreurs)
        self.assertIn("chmod 600", self.sortie)
        self.assertIn(warmup.t("command line"), self.sortie)

    def test_without_the_credential_the_pairing_is_still_refused(self):
        code = self.analyser(
            ["--deep", "--url", "https://www.example.org", "--login", "a"]
        )
        self.assertEqual(code, warmup.CODE_USAGE)
        with self.dans_l_unite():
            args, _restes = self.analyser(
                ["--deep", "--url", "https://www.example.org", "--login", "a"]
            )
        self.assertEqual(args.api_key_file, self.credential)


class TestLanesFollowTheWorkers(unittest.TestCase):
    """Le nombre de voies du mode profond suit les workers prefork : la
    moitié, au moins 2, au plus les workers ; une seule en mode threadé ou
    sans nombre connu."""

    def test_default_lanes(self):
        for workers, voies in (
            (None, 1),
            (0, 1),
            (1, 1),
            (2, 2),
            (3, 2),
            (8, 4),
            (12, 6),
            (100, warmup.REPETITIONS_MAX),
        ):
            with self.subTest(workers=workers):
                self.assertEqual(warmup.voies_par_defaut(workers), voies)

    def test_the_library_reads_the_workers(self):
        from script.lib_ops import odoo_instance

        lire = odoo_instance.nombre_de_workers
        self.assertEqual(lire(["--workers", "3"], {"workers": "8"}), 3)
        self.assertEqual(lire(["--workers=5"], {}), 5)
        self.assertEqual(lire([], {"workers": "2"}), 2)
        for valeur in ("0", "", "False", "deux", None):
            self.assertEqual(lire([], {"workers": valeur}), 0, valeur)

    def test_m10_readers_are_delegated(self):
        """Port, interface et base passent par `odoo_instance` : l'ancien
        `--xmlrpc-port`, `--http-interface` de la ligne de commande, et une
        liste de bases qui n'en désigne aucune."""
        vrai = warmup.lib_analyse.read_config
        warmup.lib_analyse.read_config = lambda *a, **k: {
            "db_name": "base_a,base_b",
            "http_port": "8070",
        }
        self.addCleanup(setattr, warmup.lib_analyse, "read_config", vrai)
        self.assertEqual(warmup.port_de_la_ligne(["--xmlrpc-port=8091"]), 8091)
        self.assertEqual(
            warmup.adresse(["--http-interface", "198.51.100.4"]),
            ("198.51.100.4", 8070),
        )
        self.assertIsNone(warmup.base_a_reveiller([]))

    def jouer_profond(self, workers):
        """`--deep --url … --workers N` sur un faux Odoo : la sortie, et le
        nombre de sessions ouvertes sur la base par le préchauffage."""
        sortie = io.StringIO()
        with FauxOdoo(routes_publiques()) as serveur:
            argv = ["--deep", "--url", serveur.url, "-d", "base1"]
            argv += ["--workers", str(workers)]
            with (
                contextlib.redirect_stdout(sortie),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                code = warmup.main(argv)
            chemins = serveur.chemins()
        self.assertEqual(code, 0)
        return sortie.getvalue(), chemins

    def test_zero_two_and_eight_workers(self):
        """Une sonde par worker (au moins une), puis autant de sessions que
        de voies ; ×N n'est affiché qu'avec plusieurs voies. Derrière une
        URL, aucun fichier statique n'est demandé."""
        for workers, voies in ((0, 1), (2, 2), (8, 4)):
            with self.subTest(workers=workers):
                texte, chemins = self.jouer_profond(workers)
                ouvertures = chemins.count("/web/login?db=base1")
                self.assertEqual(ouvertures, max(1, workers) + voies)
                if voies > 1:
                    self.assertIn(f"×{voies}", texte)
                else:
                    self.assertNotIn("×", texte)
                self.assertNotIn(warmup.STATIQUE, chemins)


class TestGatewayCodes(unittest.TestCase):
    """En mode profond, 502, 503 et 504 veulent dire « pas encore » ; 500
    reste une réponse. Le mode par défaut garde « toute réponse »."""

    def sonder(self, reponses, delai=5.0):
        import urllib.error

        essais = []
        temps = [0.0]

        def faux(cible, timeout=None, **_options):
            essais.append(cible)
            code = reponses.pop(0) if reponses else 0
            if not code:
                raise ConnectionRefusedError()
            if code >= 400:
                raise urllib.error.HTTPError("u", code, "x", {}, None)
            return io.BytesIO(b"")

        avance = lambda s: temps.__setitem__(0, temps[0] + 1)  # noqa: E731
        with mock.patch.object(warmup, "ouvrir_sans_proxy", faux):
            venu = warmup.sonder(
                "http://x",
                delai_total=delai,
                entre_essais=0,
                horloge=lambda: temps[0],
                dormir=avance,
                pas_prets=warmup.CODES_PASSERELLE,
            )
        return venu, essais

    def test_a_gateway_code_waits_for_odoo(self):
        for code in warmup.CODES_PASSERELLE:
            with self.subTest(code=code):
                venu, essais = self.sonder([code, code, 200])
                self.assertTrue(venu)
                self.assertEqual(len(essais), 3)

    def test_a_500_is_an_answer(self):
        venu, essais = self.sonder([500])
        self.assertTrue(venu)
        self.assertEqual(len(essais), 1)

    def test_only_gateway_codes_until_the_deadline(self):
        venu, essais = self.sonder([502] * 10, delai=4.0)
        self.assertFalse(venu)
        self.assertEqual(len(essais), 4)

    def test_the_last_gateway_code_is_returned(self):
        import urllib.error

        temps = [0.0]

        def faux(cible, timeout=None, **_options):
            raise urllib.error.HTTPError("u", 504, "x", {}, None)

        with mock.patch.object(warmup, "ouvrir_sans_proxy", faux):
            code = warmup.premier_code(
                "http://x",
                delai_total=2,
                entre_essais=0,
                horloge=lambda: temps[0],
                dormir=lambda s: temps.__setitem__(0, temps[0] + 1),
                pas_prets=warmup.CODES_PASSERELLE,
            )
        self.assertEqual(code, 504)

    def test_the_default_mode_takes_any_answer(self):
        import urllib.error

        def faux(cible, timeout=None, **_options):
            raise urllib.error.HTTPError("u", 502, "x", {}, None)

        with mock.patch.object(warmup, "ouvrir_sans_proxy", faux):
            self.assertTrue(warmup.sonder("http://x", delai_total=1))


class TestRetryOn5xx(unittest.TestCase):
    """Un 5xx est redemandé (ESSAIS_5XX fois au plus), jamais un 4xx."""

    def prechauffer(self, routes, **options):
        with FauxOdoo(routes) as serveur:
            bilan = warmup.prechauffer_profond(
                serveur.url, "base1", delai=10, **options
            )
            self.chemins = serveur.chemins()
        return bilan

    def test_a_5xx_then_a_200(self):
        rangs = []
        verrou = threading.Lock()

        def puis_prete(_requete):
            with verrou:
                rangs.append(1)
                rang = len(rangs)
            return (503 if rang == 1 else 200), {}, "<html>a</html>"

        routes = routes_publiques()
        routes["/page-a"] = puis_prete
        routes["/page-b"] = (200, {}, "b")
        bilan = self.prechauffer(routes, repeat=2)
        self.assertEqual(bilan.echecs, [])
        self.assertEqual(bilan.essais, 1)
        # Le premier essai, le second, puis l'autre voie.
        self.assertEqual(self.chemins.count("/page-a"), 3)

    def test_a_4xx_is_never_retried(self):
        routes = routes_publiques()
        routes["/page-a"] = (404, {}, "absent")
        routes["/page-b"] = (200, {}, "b")
        bilan = self.prechauffer(routes, repeat=1)
        self.assertEqual(self.chemins.count("/page-a"), 1)
        self.assertEqual(bilan.essais, 0)
        self.assertIn(("/page-a", 404), bilan.non_publics)


PAGE_MULTILINGUE = (
    "<html><head>"
    '<link rel="alternate" hreflang="fr" href="https://www.example.org/"/>'
    '<link rel="alternate" hreflang="en" href="https://www.example.org/en"/>'
    "<link rel='alternate' hreflang='es' href='/es'/>"
    '<link rel="alternate" hreflang="de" href="https://autre.example.net/de"/>'
    '<link rel="alternate" hreflang="x-default"'
    ' href="https://www.example.org/"/>'
    '<link rel="canonical" href="https://www.example.org/"/>'
    f'</head><script src="{ASSET_JS}"></script></html>'
)


class TestLanguageVariants(unittest.TestCase):
    """Les variantes de langue que les pages annoncent sont préchauffées,
    du même site seulement, dans la limite de `--max-pages`."""

    def test_variants_of_a_page(self):
        self.assertEqual(
            warmup.variantes_de(PAGE_MULTILINGUE, "127.0.0.1"), ["/en", "/es"]
        )

    def test_without_canonical_only_the_target_host(self):
        page = PAGE_MULTILINGUE.replace('rel="canonical"', 'rel="other"')
        self.assertEqual(warmup.variantes_de(page, "127.0.0.1"), ["/es"])
        self.assertEqual(
            warmup.variantes_de(page, "www.example.org"), ["/", "/en", "/es"]
        )

    def test_variants_are_warmed_up(self):
        routes = routes_publiques()
        routes["/"] = (200, {}, PAGE_MULTILINGUE)
        routes["/en"] = (200, {}, "<html>en</html>")
        routes["/es"] = (200, {}, "<html>es</html>")
        with FauxOdoo(routes) as serveur:
            bilan = warmup.prechauffer_profond(serveur.url, "base1", delai=10, repeat=1)
            chemins = serveur.chemins()
        self.assertEqual(bilan.variantes, 2)
        self.assertIn("/en", chemins)
        self.assertIn("/es", chemins)
        self.assertNotIn("/de", chemins)
        with FauxOdoo(routes) as serveur:
            bilan = warmup.prechauffer_profond(
                serveur.url, "base1", delai=10, repeat=1, max_pages=1
            )
            chemins = serveur.chemins()
        self.assertEqual(bilan.variantes, 1)
        self.assertNotIn("/es", chemins)


class TestStaticRequestPerProbe(unittest.TestCase):
    """Une requête statique par sonde, vers le port d'Odoo seulement."""

    def config(self, dossier, port, workers):
        chemin = os.path.join(dossier, "config.conf")
        with open(chemin, "w") as f:
            f.write(
                f"[options]\nhttp_port = {port}\nworkers = {workers}\ndb_name = base1\n"
            )
        return chemin

    def test_default_mode(self):
        with tempfile.TemporaryDirectory() as dossier:
            with FauxOdoo({"/web/login": (200, {}, "ok")}) as serveur:
                chemin = self.config(dossier, serveur.port, 3)
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(warmup.main(["-c", chemin]), 0)
                chemins = serveur.chemins()
        self.assertEqual(chemins.count("/web/login?db=base1"), 3)
        self.assertEqual(chemins.count(warmup.STATIQUE), 3)

    def test_deep_mode_on_the_local_port(self):
        with tempfile.TemporaryDirectory() as dossier:
            with FauxOdoo(routes_publiques()) as serveur:
                chemin = self.config(dossier, serveur.port, 2)
                with (
                    contextlib.redirect_stdout(io.StringIO()),
                    contextlib.redirect_stderr(io.StringIO()),
                ):
                    code = warmup.main(["--deep", "-c", chemin])
                chemins = serveur.chemins()
        self.assertEqual(code, 0)
        self.assertEqual(chemins.count(warmup.STATIQUE), 2)
        # Les deux sondes et leur statique précèdent le préchauffage.
        self.assertEqual(chemins.index(warmup.STATIQUE) < 4, True)


class TestPreloadedStatics(unittest.TestCase):
    """Avec le module server-wide de préchargement, le processus maître a
    déjà bâti la liste des dossiers statiques : une seule requête
    statique, comme contrôle, après les sondes."""

    MODULE = "erplibre_preload_statics"

    def config(self, dossier, port, workers, server_wide):
        chemin = os.path.join(dossier, "config.conf")
        with open(chemin, "w") as f:
            f.write(
                f"[options]\nhttp_port = {port}\nworkers = {workers}\n"
                f"db_name = base1\nserver_wide_modules = {server_wide}\n"
            )
        return chemin

    def test_detection(self):
        cas = (
            ([], {}, False),
            ([], {"server_wide_modules": f"base,web,{self.MODULE}"}, True),
            ([f"--load=base,{self.MODULE}"], {}, True),
            (
                ["--load", "base,web"],
                {"server_wide_modules": f"base,web,{self.MODULE}"},
                False,
            ),
        )
        for argv, config, attendu in cas:
            with self.subTest(argv=argv, config=config):
                self.assertIs(warmup.prechargement_actif(argv, config), attendu)

    def test_default_mode_one_static_request(self):
        with tempfile.TemporaryDirectory() as dossier:
            with FauxOdoo({"/web/login": (200, {}, "ok")}) as serveur:
                chemin = self.config(
                    dossier, serveur.port, 3, f"base,web,{self.MODULE}"
                )
                sortie = io.StringIO()
                with contextlib.redirect_stdout(sortie):
                    self.assertEqual(warmup.main(["-c", chemin]), 0)
                chemins = serveur.chemins()
        self.assertEqual(chemins.count("/web/login?db=base1"), 3)
        self.assertEqual(chemins.count(warmup.STATIQUE), 1)
        self.assertEqual(chemins[-1], warmup.STATIQUE)
        # Le mode par défaut se tait : sa seule ligne reste l'adresse.
        self.assertEqual(len(sortie.getvalue().splitlines()), 1)

    def test_deep_mode_one_control_request(self):
        with tempfile.TemporaryDirectory() as dossier:
            with FauxOdoo(routes_publiques()) as serveur:
                chemin = self.config(
                    dossier, serveur.port, 2, f"base,web,{self.MODULE}"
                )
                sortie = io.StringIO()
                with (
                    contextlib.redirect_stdout(sortie),
                    contextlib.redirect_stderr(io.StringIO()),
                ):
                    code = warmup.main(["--deep", "-c", chemin])
                chemins = serveur.chemins()
        self.assertEqual(code, 0)
        self.assertEqual(chemins.count(warmup.STATIQUE), 1)
        self.assertEqual(chemins.index(warmup.STATIQUE), 2)
        debut = warmup.t(
            "Static folders listed once by {module} before the workers"
            " start; control request: {code} in {seconds} s"
        ).split("{code}")[0]
        self.assertIn(debut.format(module=self.MODULE), sortie.getvalue())

    def test_slow_control_request_attn(self):
        modele = (
            "The static control request took {seconds} s: {module} did"
            " not list the static folders (see the Odoo log at its"
            " start)."
        )
        for code, secondes, attn in (
            (200, 0.3, False),
            (200, warmup.LENTEUR_STATIQUE, True),
            (0, 0.1, True),
        ):
            with self.subTest(code=code, secondes=secondes):
                sortie = io.StringIO()
                with contextlib.redirect_stdout(sortie):
                    warmup.afficher_controle(code, secondes)
                attendu = warmup.t(modele).format(
                    module=self.MODULE, seconds=f"{secondes:.1f}"
                )
                self.assertEqual(attendu in sortie.getvalue(), attn)

    def test_control_request_measured(self):
        instants = iter([10.0, 12.5])
        with mock.patch.object(warmup, "demander_statique", return_value=200):
            self.assertEqual(
                warmup.controler_statique(
                    "http://x" + warmup.STATIQUE, lambda: next(instants)
                ),
                (200, 2.5),
            )


class TestExtraPagesAndVerbose(unittest.TestCase):
    def jouer(self, argv, routes=None):
        sortie, erreurs = io.StringIO(), io.StringIO()
        with FauxOdoo(routes or routes_publiques()) as serveur:
            argv = [a.replace("URL", serveur.url) for a in argv]
            with (
                contextlib.redirect_stdout(sortie),
                contextlib.redirect_stderr(erreurs),
            ):
                code = warmup.main(argv)
            self.chemins = serveur.chemins()
        self.sortie, self.erreurs = sortie.getvalue(), erreurs.getvalue()
        return code

    def test_page_after_the_root_before_the_sitemap(self):
        routes = routes_publiques()
        routes["/lourde"] = (200, {}, "<html>l</html>")
        argv = ["--deep", "--url", "URL", "-d", "base1", "--page", "/lourde"]
        self.assertEqual(self.jouer(argv, routes), 0, self.erreurs)
        racine = self.chemins.index("/")
        self.assertLess(racine, self.chemins.index("/lourde"))
        self.assertLess(self.chemins.index("/lourde"), self.chemins.index("/page-a"))

    def test_a_page_must_be_a_local_path(self):
        for page in ("lourde", "//autre.example.org/x", "https://x/y"):
            with self.subTest(page=page):
                argv = ["--deep", "--url", "URL", "--page", page]
                self.assertEqual(self.jouer(argv), warmup.CODE_USAGE)

    def test_verbose_lists_each_request_and_the_slowest(self):
        argv = ["--deep", "--url", "URL", "-d", "base1", "--verbose"]
        self.assertEqual(self.jouer(argv), 0, self.erreurs)
        self.assertIn("  · 200", self.sortie)
        self.assertIn(" /page-a", self.sortie)
        lente = warmup.t("Slowest request: {what} ({seconds} s)").split("{")[0]
        self.assertIn(lente, self.sortie)
        self.assertEqual(self.jouer(argv[:-1]), 0)
        self.assertNotIn("  · 200", self.sortie)


class TestBackendBundles(unittest.TestCase):
    """Dès Odoo 17, les paquets du client web par la route publique ;
    avant, aucune route ne les construit sans session web."""

    def test_bundles_by_version(self):
        for version in range(12, 17):
            self.assertIsNone(warmup.paquets_backend(version))
        self.assertIsNone(warmup.paquets_backend(None))
        for version in (17, 18):
            self.assertEqual(
                warmup.paquets_backend(version),
                [
                    "/web/assets/pxwrmup/web.assets_web.min.js",
                    "/web/assets/pxwrmup/web.assets_web.min.css",
                ],
            )

    def test_unique_matches_no_stored_bundle(self):
        # `any`, `%`, `_` et `debug` servent un paquet déjà enregistré,
        # même périmé, ou n'en construisent aucun ; un chiffre hexadécimal
        # pourrait égaler la version d'un paquet.
        unique = warmup.UNIQUE_BACKEND
        self.assertEqual(len(unique), 7)
        self.assertNotIn(unique, ("any", "debug"))
        self.assertFalse(set(unique) & set("0123456789abcdefABCDEF_%"))
        for paquet in warmup.paquets_backend(18):
            self.assertEqual(paquet.split("/")[3], unique)

    def prechauffer(self, version):
        routes = routes_publiques()
        routes["/web/webclient/version_info"] = (
            200,
            {"Content-Type": "application/json"},
            json.dumps({"result": {"server_version_info": [version, 0, 0, "final"]}}),
        )
        for paquet in warmup.paquets_backend(18):
            routes[paquet] = (200, {}, "paquet")
        with FauxOdoo(routes) as serveur:
            bilan = warmup.prechauffer_profond(serveur.url, "base1", delai=10, repeat=2)
            chemins = serveur.chemins()
        return bilan, chemins

    def test_backend_bundles_from_17(self):
        bilan, chemins = self.prechauffer(18)
        self.assertEqual(bilan.version, 18)
        self.assertEqual(bilan.backend, 2)
        paquet = "/web/assets/pxwrmup/web.assets_web.min.js"
        # Construit seul, puis par l'autre voie.
        self.assertEqual(chemins.count(paquet), 2)

    def test_no_backend_bundle_before_17(self):
        bilan, chemins = self.prechauffer(16)
        self.assertIsNone(bilan.backend)
        self.assertFalse(any("assets_web" in c for c in chemins))
        sortie = io.StringIO()
        with contextlib.redirect_stdout(sortie):
            warmup.afficher_bilan(bilan)
        self.assertIn(
            warmup.t(
                "Backend bundles: not built before Odoo {version} (they need"
                " a web session)."
            ).format(version=warmup.VERSION_BACKEND),
            sortie.getvalue(),
        )


class TestConnectTo(unittest.TestCase):
    """`--connect-to` : la connexion part vers l'adresse donnée, l'en-tête
    Host garde le nom de l'URL ; refusé sans `--url`."""

    def jouer(self, argv):
        erreurs = io.StringIO()
        with (
            contextlib.redirect_stdout(io.StringIO()),
            contextlib.redirect_stderr(erreurs),
        ):
            return warmup.main(argv), erreurs.getvalue()

    def test_requires_url_and_a_valid_value(self):
        code, erreurs = self.jouer(["--deep", "--connect-to", "127.0.0.1"])
        self.assertEqual(code, warmup.CODE_USAGE)
        self.assertIn(warmup.t("--connect-to requires --url."), erreurs)
        for valeur in ("hote invalide", "127.0.0.1:0", "[::1", "a:b"):
            with self.subTest(valeur=valeur):
                argv = ["--deep", "--url", "https://www.example.org"]
                code, _ = self.jouer(argv + ["--connect-to", valeur])
                self.assertEqual(code, warmup.CODE_USAGE)

    def test_host_kept_connection_moved(self):
        with FauxOdoo(routes_publiques()) as serveur:
            url = f"http://odoo.example.org:{serveur.port}"
            argv = ["--deep", "--url", url, "-d", "base1"]
            code, erreurs = self.jouer(argv + ["--connect-to", "127.0.0.1"])
            requetes = serveur.requetes
        self.assertEqual(code, 0, erreurs)
        self.assertTrue(requetes)
        hotes = {r.entetes.get("host") for r in requetes}
        self.assertEqual(hotes, {f"odoo.example.org:{serveur.port}"})
        self.assertIn("/page-a", [r.chemin for r in requetes])

    def test_the_port_replaces_the_url_port(self):
        with FauxOdoo(routes_publiques()) as serveur:
            argv = ["--deep", "--url", "http://odoo.example.org:9", "-d"]
            argv += ["base1", "--connect-to", f"127.0.0.1:{serveur.port}"]
            code, erreurs = self.jouer(argv)
            requetes = serveur.requetes
        self.assertEqual(code, 0, erreurs)
        self.assertEqual(
            {r.entetes.get("host") for r in requetes}, {"odoo.example.org:9"}
        )


if __name__ == "__main__":
    unittest.main()
