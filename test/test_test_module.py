#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""test_module.py et son formulaire : la lecture des options, les
commandes de chaque étape, l'ordre de la chaîne, le chemin sans terminal
et le formulaire monté sans écran.

Rien n'est lancé : le lanceur des étapes est un double qui note chaque
commande, PostgreSQL est bouchonné, et la liste des modules vient d'un
dossier jetable. Les noms de modules et de bases sont inventés
(« demo_… »).
"""

import io
import os
import shutil
import signal
import sys
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from async_case import AsyncCase  # noqa: E402

from script.test import test_module as tm  # noqa: E402
from script.test import test_module_tui as tui  # noqa: E402
from script.todo import todo_i18n  # noqa: E402

PYTHON = "/demo/python"


class _Cas(unittest.TestCase):
    def setUp(self):
        self.poser(mock.patch.object(todo_i18n, "_current_lang", "en"))

    def poser(self, patch):
        valeur = patch.start()
        self.addCleanup(patch.stop)
        return valeur


class Lanceur:
    """Le double des étapes : note (argv, variables ajoutées) et rend le
    code prévu pour la commande dont argv contient la clé. Un code
    « interrompre » imite un Ctrl+C pendant l'attente, comme le rend
    « attendre_jusqu_au_bout » : l'enfant tué par SIGINT (-2), ou sorti en
    0 sur le second Ctrl+C d'Odoo (« interrompre_0 »)."""

    def __init__(self, codes=None, leve=None):
        self.appels = []
        self.codes = codes or {}
        self.leve = leve

    def __call__(self, argv, env):
        ajoutees = {k: v for k, v in env.items() if os.environ.get(k) != v}
        self.appels.append((list(argv), ajoutees))
        for cle, code in self.codes.items():
            if cle in argv:
                if code == "interrompre":
                    return SimpleNamespace(returncode=-2, interrompu=True)
                if code == "interrompre_0":
                    return SimpleNamespace(returncode=0, interrompu=True)
                return SimpleNamespace(returncode=code)
        return SimpleNamespace(returncode=0)

    def scripts(self):
        """Le nom de chaque commande lancée, dans l'ordre."""
        return [
            os.path.basename(argv[1] if argv[0] == PYTHON else argv[0])
            for argv, _env in self.appels
        ]


class TestLire(_Cas):
    def test_les_defauts(self):
        config = tm.lire(["demo_mod"])
        self.assertEqual(config.module, "demo_mod")
        self.assertEqual(tm.base_de(config), "test_demo_mod")
        self.assertEqual(config.mode, "update")
        self.assertEqual(config.log_level, "test")
        self.assertEqual(config.log_handler, [])
        self.assertEqual(config.odoo_args, [])
        self.assertFalse(config.keep or config.coverage)

    def test_ce_qui_suit_le_double_tiret_va_a_odoo(self):
        config = tm.lire(["demo_mod", "--keep", "--", "--dev", "xml", "--keep"])
        self.assertTrue(config.keep)
        self.assertEqual(config.odoo_args, ["--dev", "xml", "--keep"])

    def test_les_chemins_deviennent_absolus(self):
        config = tm.lire(
            ["demo_mod", "--test-file", "demo/t.py", "--screenshots", "demo_ecran"]
        )
        self.assertEqual(config.test_file, os.path.abspath("demo/t.py"))
        self.assertEqual(config.screenshots, os.path.abspath("demo_ecran"))

    def test_les_valeurs_invalides_sont_refusees(self):
        for argv in (
            ["demo mod"],
            ["demo_mod", "--db", "-demo"],
            ["demo_mod", "--extra", "demo_a,demo b"],
            ["demo_mod", "--failure-retries", "-1"],
            ["demo_mod", "--max-failed-tests", "deux"],
            ["demo_mod", "--log-level", "bavard"],
            ["demo_mod", "--mode", "demo"],
        ):
            with (
                self.subTest(argv=argv),
                mock.patch("sys.stderr", new_callable=io.StringIO),
                self.assertRaises(SystemExit),
            ):
                tm.lire(argv)

    def test_extra_est_nettoye(self):
        self.assertEqual(
            tm.lire(["demo_mod", "--extra", " demo_a, ,demo_b "]).extra,
            "demo_a,demo_b",
        )

    def test_argv_de_redonne_la_meme_configuration(self):
        argv = [
            "demo_mod",
            "--db",
            "demo_base",
            "--extra",
            "demo_a,demo_b",
            "--mode",
            "install",
            "--test-tags=-slow,/demo_mod",
            "--test-file",
            "/demo/t.py",
            "--log-level",
            "debug",
            "--log-handler",
            "odoo.sql_db:DEBUG",
            "--log-handler",
            ":WARNING",
            "--without-demo",
            "all",
            "--screenshots",
            "/demo/ecran",
            "--screencasts",
            "/demo/video",
            "--failure-retries",
            "2",
            "--max-failed-tests",
            "5",
            "--browser-bin",
            "/demo/chrome",
            "--http-port",
            "9001",
            "--coverage",
            "--keep",
            "--",
            "--dev",
            "xml",
        ]
        config = tm.lire(argv)
        self.assertEqual(vars(tm.lire(tm.argv_de(config))), vars(config))


class TestCommandes(_Cas):
    def options(self, *argv):
        return tm.options_odoo(tm.lire(["demo_mod", *argv]))

    def test_chaque_option_de_test_passe_a_odoo(self):
        self.assertEqual(self.options(), ["--log-level=test"])
        cas = (
            (["--test-tags", ":TestX.test_y"], ["--test-tags", ":TestX.test_y"]),
            (
                ["--test-file", "/demo/t.py"],
                ["--test-file", "/demo/t.py", "--test-tags=-*"],
            ),
            (
                ["--log-handler", "a:DEBUG", "--log-handler", "b:INFO"],
                ["--log-handler", "a:DEBUG", "--log-handler", "b:INFO"],
            ),
            (["--without-demo", "all"], ["--without-demo", "all"]),
            (["--screenshots", "/demo/e"], ["--screenshots", "/demo/e"]),
            (["--screencasts", "/demo/v"], ["--screencasts", "/demo/v"]),
        )
        for argv, attendu in cas:
            with self.subTest(argv=argv):
                self.assertEqual(self.options(*argv)[1:], attendu)
        self.assertEqual(self.options("--log-level", "info")[0], "--log-level=info")

    def test_un_fichier_de_test_ne_lance_que_lui(self):
        """test.sh ajoute --test-enable, qui vaut « +standard » : sans
        filtre, toute la suite du module tournerait en plus du fichier."""
        self.assertEqual(
            self.options("--test-file", "/demo/t.py")[-1], "--test-tags=-*"
        )
        options = self.options("--test-file", "/demo/t.py", "--test-tags", "/demo_mod")
        self.assertNotIn("--test-tags=-*", options)
        self.assertIn("/demo_mod", options)

    def test_les_options_libres_viennent_en_dernier(self):
        options = self.options("--test-tags", "/demo_mod", "--", "--log-level=debug")
        self.assertEqual(options[-1], "--log-level=debug")

    def test_les_options_d_environnement(self):
        config = tm.lire(["demo_mod"])
        self.assertEqual(tm.environnement_tests(config), {})
        config = tm.lire(
            [
                "demo_mod",
                "--coverage",
                "--failure-retries",
                "2",
                "--max-failed-tests",
                "3",
                "--browser-bin",
                "/demo/chrome",
            ]
        )
        self.assertEqual(
            tm.environnement_tests(config),
            {
                "ODOO_MODE_COVERAGE": "true",
                "ODOO_TEST_FAILURE_RETRIES": "2",
                "ODOO_TEST_MAX_FAILED_TESTS": "3",
                "ODOO_BROWSER_BIN": "/demo/chrome",
            },
        )

    def test_les_etapes_en_mode_update(self):
        config = tm.lire(["demo_mod", "--extra", "demo_a", "--test-tags", "/demo_mod"])
        argvs = [argv for _titre, argv, _env in tm.etapes(config, PYTHON)]
        self.assertEqual(
            argvs,
            [
                [
                    PYTHON,
                    "script/database/db_restore.py",
                    "--database",
                    "test_demo_mod",
                ],
                [
                    "./script/addons/install_addons.sh",
                    "test_demo_mod",
                    "demo_mod,demo_a",
                ],
                [
                    "./test.sh",
                    "-d",
                    "test_demo_mod",
                    "-u",
                    "demo_mod",
                    "--log-level=test",
                    "--test-tags",
                    "/demo_mod",
                ],
            ],
        )

    def test_le_mode_install_teste_pendant_l_installation(self):
        config = tm.lire(["demo_mod", "--mode", "install", "--db", "demo_base"])
        argvs = [argv for _titre, argv, _env in tm.etapes(config, PYTHON)]
        self.assertEqual(len(argvs), 2, "sans extra, rien à installer avant")
        self.assertEqual(
            argvs[1][:5], ["./test.sh", "-d", "demo_base", "-i", "demo_mod"]
        )
        config = tm.lire(["demo_mod", "--mode", "install", "--extra", "demo_a"])
        argvs = [argv for _titre, argv, _env in tm.etapes(config, PYTHON)]
        self.assertEqual(argvs[1][-1], "demo_a")

    def test_la_suppression_ne_demande_rien_et_accepte_l_absence(self):
        self.assertEqual(
            tm.commande_suppression(tm.lire(["demo_mod"]), PYTHON),
            [
                PYTHON,
                "script/database/db_drop.py",
                "--yes",
                "--if-exists",
                "test_demo_mod",
            ],
        )


class TestChaine(_Cas):
    def setUp(self):
        super().setUp()
        self.servie = self.poser(mock.patch.object(tm, "base_servie", return_value=0))
        self.mdp = self.poser(mock.patch.object(tm, "mot_de_passe", return_value=None))
        self.sortie = self.poser(mock.patch("sys.stdout", new_callable=io.StringIO))
        self.erreur = self.poser(mock.patch("sys.stderr", new_callable=io.StringIO))

    def executer(self, *argv, **codes):
        lanceur = Lanceur(codes.get("codes"))
        code = tm.executer(tm.lire(["demo_mod", *argv]), run=lanceur, python=PYTHON)
        return code, lanceur

    def test_un_port_http_libre_est_tire_sauf_s_il_est_donne(self):
        """Odoo ouvre HTTP pour ses tests : le port de config.conf peut être
        celui d'une instance qui tourne."""
        with mock.patch.object(tm, "port_libre", return_value=8123) as tirage:
            _code, lanceur = self.executer()
            self.assertIn("--http-port=8123", lanceur.appels[2][0])
            _code, lanceur = self.executer("--http-port", "9001")
            self.assertIn("--http-port=9001", lanceur.appels[2][0])
        tirage.assert_called_once_with()

    def test_le_port_tire_est_libre(self):
        port = tm.port_libre()
        self.assertGreater(port, 0)
        with tm.socket.socket() as sonde:
            sonde.bind(("127.0.0.1", port))

    def test_l_ordre_de_la_chaine(self):
        code, lanceur = self.executer("--coverage")
        self.assertEqual(code, 0)
        self.assertEqual(
            lanceur.scripts(),
            ["db_restore.py", "install_addons.sh", "test.sh", "db_drop.py"],
        )
        self.assertEqual(lanceur.appels[2][1], {"ODOO_MODE_COVERAGE": "true"})
        self.assertIn("completed successfully", self.sortie.getvalue())

    def test_le_code_de_sortie_est_celui_des_tests_et_la_base_part_quand_meme(self):
        code, lanceur = self.executer(codes={"./test.sh": 1})
        self.assertEqual(code, 1)
        self.assertEqual(lanceur.scripts()[-1], "db_drop.py")

    def test_une_etape_en_echec_arrete_la_chaine_avant_les_tests(self):
        code, lanceur = self.executer(codes={"--database": 3})
        self.assertEqual(code, 3)
        self.assertEqual(lanceur.scripts(), ["db_restore.py", "db_drop.py"])

    def test_keep_garde_la_base(self):
        code, lanceur = self.executer("--keep")
        self.assertEqual(code, 0)
        self.assertNotIn("db_drop.py", lanceur.scripts())
        self.assertIn("Database kept: test_demo_mod", self.sortie.getvalue())

    def test_un_ctrl_c_rend_130_et_supprime_la_base(self):
        code, lanceur = self.executer(codes={"./test.sh": "interrompre"})
        self.assertEqual(code, 130)
        self.assertEqual(lanceur.scripts()[-1], "db_drop.py")
        self.assertIn("Cancelled.", self.sortie.getvalue())

    def test_un_double_ctrl_c_sorti_en_zero_arrete_la_chaine(self):
        """Odoo 18 sort en 0 sur un second Ctrl+C : ni l'étape suivante ni
        un message de réussite."""
        code, lanceur = self.executer(
            codes={"./script/addons/install_addons.sh": "interrompre_0"}
        )
        self.assertEqual(code, 130)
        self.assertEqual(
            lanceur.scripts(), ["db_restore.py", "install_addons.sh", "db_drop.py"]
        )
        code, _lanceur = self.executer(codes={"./test.sh": "interrompre_0"})
        self.assertEqual(code, 130)
        self.assertNotIn("completed successfully", self.sortie.getvalue())

    def test_un_ctrl_c_pendant_la_suppression_rend_130(self):
        code, _lanceur = self.executer(codes={"--yes": "interrompre"})
        self.assertEqual(code, 130)
        self.assertIn("--yes --if-exists test_demo_mod", self.erreur.getvalue())

    def test_un_ctrl_c_au_mot_de_passe_ne_lance_rien(self):
        self.mdp.side_effect = KeyboardInterrupt
        code, lanceur = self.executer()
        self.assertEqual(code, 130)
        self.assertEqual(lanceur.appels, [])

    def test_un_mot_de_passe_refuse_ne_lance_rien(self):
        self.mdp.return_value = 2
        code, lanceur = self.executer()
        self.assertEqual(code, 2)
        self.assertEqual(lanceur.appels, [])

    def test_une_suppression_en_echec_est_dite_sans_changer_le_code(self):
        code, _lanceur = self.executer(codes={"--yes": 1})
        self.assertEqual(code, 0)
        self.assertIn("--yes --if-exists test_demo_mod", self.erreur.getvalue())

    def test_une_base_servie_est_refusee_avant_toute_etape(self):
        self.servie.return_value = 2
        code, lanceur = self.executer()
        self.assertEqual(code, 2)
        self.assertEqual(lanceur.appels, [])
        self.assertIn("2 session(s)", self.sortie.getvalue())

    def test_postgresql_muet_est_refuse_avant_toute_etape(self):
        """La restauration supprimerait la base par Odoo, sans psql : une
        base servie serait coupée sans que rien ne l'ait vu."""
        self.servie.return_value = None
        code, lanceur = self.executer()
        self.assertEqual(code, 2)
        self.assertEqual(lanceur.appels, [])
        self.mdp.assert_not_called()
        self.assertIn("PostgreSQL does not answer", self.sortie.getvalue())


class TestLancerInterrompu(_Cas):
    """Le vrai lanceur : un Ctrl+C pendant l'attente remonte une fois
    l'enfant sorti, même quand l'enfant sort en 0."""

    def test_un_ctrl_c_pendant_l_attente_leve_apres_la_sortie(self):
        ancien = signal.signal(signal.SIGINT, signal.default_int_handler)
        self.addCleanup(signal.signal, signal.SIGINT, ancien)
        principal = threading.get_ident()
        threading.Timer(0.1, signal.pthread_kill, (principal, signal.SIGINT)).start()
        with self.assertRaises(KeyboardInterrupt):
            tm.lancer(["sh", "-c", "sleep 0.5; exit 0"])

    def test_sans_ctrl_c_le_code_de_l_enfant(self):
        self.assertEqual(tm.lancer(["sh", "-c", "exit 3"]), 3)


class TestMotDePasse(_Cas):
    def test_l_annonce_et_la_commande_a_taper(self):
        from script.database import db_drop

        with mock.patch.object(db_drop, "mot_de_passe_maitre", return_value=None) as m:
            self.assertIsNone(
                tm.mot_de_passe(tm.lire(["demo_mod", "--extra", "demo_a"]))
            )
            annonce, commande = m.call_args.args
            self.assertIn("restore, then drop, test_demo_mod", annonce)
            self.assertEqual(
                commande,
                ".venv.erplibre/bin/python script/test/test_module.py demo_mod"
                " --extra=demo_a",
            )
            tm.mot_de_passe(tm.lire(["demo_mod", "--keep"]))
            self.assertIn("to restore test_demo_mod.", m.call_args.args[0])


class TestBaseServie(_Cas):
    def test_absente_libre_ou_servie(self):
        from script.database import db_drop, db_restore

        for existe, connexions, attendu in (
            (False, 9, 0),
            (None, 9, None),
            (True, 0, 0),
            (True, 2, 2),
        ):
            with (
                mock.patch.object(db_restore, "base_existe", return_value=existe),
                mock.patch.object(
                    db_drop, "connexions_ouvertes", return_value=connexions
                ),
            ):
                self.assertEqual(tm.base_servie("demo_base"), attendu)


class TestMain(_Cas):
    def setUp(self):
        super().setUp()
        self.executer = self.poser(mock.patch.object(tm, "executer", return_value=0))
        self.poser(mock.patch.object(tm.os, "chdir"))
        self.sortie = self.poser(mock.patch("sys.stdout", new_callable=io.StringIO))
        self.erreur = self.poser(mock.patch("sys.stderr", new_callable=io.StringIO))

    def test_sans_module_ni_terminal_l_usage_et_un_exemple_sans_question(self):
        remplir = mock.Mock()
        self.assertEqual(tm.main([], terminal=False, remplir=remplir), 2)
        remplir.assert_not_called()
        self.executer.assert_not_called()
        texte = self.erreur.getvalue()
        self.assertIn("usage:", texte)
        self.assertIn(tm.EXEMPLE, texte)
        # L'exemple se lit lui-même : il doit être une commande valide.
        argv = tm.EXEMPLE.split()[2:]
        self.assertEqual(tm.lire(argv).module, "my_module")

    def test_le_main_par_defaut_lit_le_terminal(self):
        with mock.patch.object(tm, "est_terminal", return_value=False):
            self.assertEqual(tm.main([]), 2)

    def test_un_module_lance_la_chaine_sans_formulaire(self):
        remplir = mock.Mock()
        self.assertEqual(tm.main(["demo_mod"], terminal=True, remplir=remplir), 0)
        remplir.assert_not_called()
        self.assertEqual(self.executer.call_args.args[0].module, "demo_mod")

    def test_au_terminal_le_formulaire_recoit_les_options_donnees(self):
        rempli = tm.lire(["demo_mod", "--coverage"])
        remplir = mock.Mock(return_value=rempli)
        self.assertEqual(tm.main(["--coverage"], terminal=True, remplir=remplir), 0)
        self.assertTrue(remplir.call_args.args[0].coverage)
        self.assertIs(self.executer.call_args.args[0], rempli)
        self.assertIn(
            "script/test/test_module.py demo_mod --coverage", self.sortie.getvalue()
        )

    def test_un_formulaire_annule_ne_lance_rien(self):
        remplir = mock.Mock(return_value=None)
        self.assertEqual(tm.main([], terminal=True, remplir=remplir), 130)
        self.executer.assert_not_called()


class TestOdooSansTestTags(_Cas):
    """« --test-tags » n'existe que depuis Odoo 12 : le filtre ajouté devant
    --test-file serait refusé par un Odoo plus ancien."""

    def racine(self, version, declare):
        racine = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, racine, ignore_errors=True)
        with open(os.path.join(racine, ".odoo-version"), "w") as fichier:
            fichier.write(version)
        outils = os.path.join(racine, f"odoo{version}", "odoo", "odoo", "tools")
        os.makedirs(outils)
        with open(os.path.join(outils, "config.py"), "w") as fichier:
            fichier.write('add_option("--test-tags")\n' if declare else "x = 1\n")
        return racine

    def test_sans_l_option_aucun_filtre_n_est_ajoute(self):
        config = tm.lire(["demo_mod", "--test-file", "x.py"])
        options = tm.options_odoo(config, self.racine("11.0", False))
        self.assertNotIn(f"--test-tags={tm.AUCUN_TAG}", options)
        self.assertIn("--test-file", options)

    def test_avec_l_option_le_filtre_reste(self):
        config = tm.lire(["demo_mod", "--test-file", "x.py"])
        options = tm.options_odoo(config, self.racine("12.0", True))
        self.assertIn(f"--test-tags={tm.AUCUN_TAG}", options)

    def test_un_coeur_illisible_garde_l_option(self):
        racine = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, racine, ignore_errors=True)
        self.assertTrue(tm.option_connue("--test-tags", racine))


class TestModulesDisponibles(_Cas):
    def test_les_dossiers_a_manifeste_de_l_addons_path(self):
        racine = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, racine, ignore_errors=True)
        for chemin in ("a/demo_un", "a/demo_sans", "b/demo_deux", "b/demo_un"):
            os.makedirs(os.path.join(racine, chemin))
        for chemin in ("a/demo_un", "b/demo_deux", "b/demo_un"):
            open(os.path.join(racine, chemin, "__manifest__.py"), "w").close()
        config = os.path.join(racine, "config.conf")
        with open(config, "w") as fichier:
            fichier.write(f"[options]\naddons_path = a, {racine}/b,absent\n")
        with mock.patch.dict(os.environ, {"ODOO_RC": config}):
            self.assertEqual(tm.modules_disponibles(racine), ["demo_deux", "demo_un"])

    def test_un_module_d_odoo_8_ou_9_porte_openerp(self):
        racine = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, racine, ignore_errors=True)
        os.makedirs(os.path.join(racine, "a", "demo_ancien"))
        open(os.path.join(racine, "a", "demo_ancien", "__openerp__.py"), "w").close()
        config = os.path.join(racine, "config.conf")
        with open(config, "w") as fichier:
            fichier.write("[options]\naddons_path = a\n")
        with mock.patch.dict(os.environ, {"ODOO_RC": config}):
            self.assertEqual(tm.modules_disponibles(racine), ["demo_ancien"])

    def test_sans_configuration_aucun_module(self):
        racine = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, racine, ignore_errors=True)
        with mock.patch.dict(os.environ, {"ODOO_RC": ""}):
            self.assertEqual(tm.modules_disponibles(racine), [])


class TestFormulairePur(_Cas):
    def test_les_valeurs_initiales_redonnent_la_configuration(self):
        config = tm.lire(
            [
                "demo_mod",
                "--log-handler",
                "a:DEBUG",
                "--failure-retries",
                "2",
                "--keep",
                "--",
                "--dev",
                "a b",
            ]
        )
        valeurs = tui.valeurs_de(config)
        self.assertEqual(valeurs["log_handler"], "a:DEBUG")
        self.assertEqual(valeurs["odoo_args"], "--dev 'a b'")
        self.assertEqual(valeurs["failure_retries"], "2")
        self.assertEqual(tui.erreurs(valeurs), [])
        self.assertEqual(vars(tm.lire(tui.argv_de(valeurs))), vars(config))

    def test_un_filtre_qui_commence_par_un_tiret_reste_une_valeur(self):
        """« -slow » exclut une étiquette ; écrit seul après « --test-tags »,
        argparse le prendrait pour une option."""
        valeurs = tui.valeurs_de(tm.lire(["demo_mod"]))
        valeurs.update(test_tags="-slow,/demo_mod", log_handler="-x:DEBUG")
        config = tm.lire(tui.argv_de(valeurs))
        self.assertEqual(config.test_tags, "-slow,/demo_mod")
        self.assertEqual(config.log_handler, ["-x:DEBUG"])
        self.assertEqual(vars(tm.lire(tm.argv_de(config))), vars(config))

    def test_une_configuration_sans_module_donne_un_formulaire_vide(self):
        valeurs = tui.valeurs_de(tm.lire(["--coverage"]))
        self.assertEqual(valeurs["module"], "")
        self.assertTrue(valeurs["coverage"])
        self.assertEqual(valeurs["mode"], "update")
        self.assertIn("required", tui.erreurs(valeurs)[0])

    def test_chaque_champ_invalide_est_nomme(self):
        valeurs = tui.valeurs_de(tm.lire(["demo_mod"]))
        valeurs.update(
            db="-x",
            extra="a b",
            failure_retries="deux",
            max_failed_tests="-3",
            without_demo="a b",
            odoo_args="'ouvert",
        )
        texte = "\n".join(tui.erreurs(valeurs))
        for libelle in (
            "Disposable database",
            "Extra modules",
            "Failure retries",
            "Max failed tests",
            "Without demo data",
            "Other Odoo options",
        ):
            self.assertIn(libelle, texte)
        valeurs.update(without_demo="all")
        self.assertNotIn("Without demo data", "\n".join(tui.erreurs(valeurs)))

    def test_l_apercu_montre_la_commande_ou_les_erreurs(self):
        valeurs = tui.valeurs_de(tm.lire(["demo_mod", "--keep"]))
        texte = tui.apercu(valeurs)
        self.assertIn("script/test/test_module.py demo_mod --keep", texte)
        self.assertIn("test_demo_mod, kept", texte)
        valeurs["module"] = ""
        self.assertTrue(tui.apercu(valeurs).startswith("❌"))

    def test_chaque_libelle_et_chaque_aide_sont_traduits(self):
        """`t()` reçoit ici des variables, que le contrôle des appels
        littéraux ne voit pas."""
        textes = [x for _c, libelle, aide in tui.CHAMPS_TEXTE for x in (libelle, aide)]
        textes += list(tui.LIBELLES_MODE.values())
        manquants = [x for x in textes if x not in todo_i18n.TRANSLATIONS]
        self.assertEqual(manquants, [])


class TestFormulaireMonte(AsyncCase):
    def setUp(self):
        patch = mock.patch.object(todo_i18n, "_current_lang", "en")
        patch.start()
        self.addCleanup(patch.stop)

    def app(self, *argv):
        return tui.run_tui(tm.lire(list(argv)), run_app=False, modules=["demo_mod"])

    async def test_lancer_rend_la_ligne_de_commande(self):
        app = self.app("--coverage", "--test-tags", "/demo_mod[x]")
        async with app.run_test(size=(120, 60)) as pilote:
            await pilote.pause()
            self.assertIn("required", str(app.query_one("#preview").render()))
            await pilote.press(*"demo_m", "right")
            await pilote.pause()
            self.assertEqual(app.query_one("#f_module").value, "demo_mod")
            self.assertIn(
                "demo_mod '--test-tags=/demo_mod[x]' --coverage",
                str(app.query_one("#preview").render()),
            )
            await pilote.press("f5")
            await pilote.pause()
        self.assertEqual(
            app._resultat["argv"],
            ["demo_mod", "--test-tags=/demo_mod[x]", "--coverage"],
        )

    async def test_lancer_refuse_un_formulaire_invalide(self):
        app = self.app()
        async with app.run_test(size=(120, 60)) as pilote:
            await pilote.press("f5")
            await pilote.pause()
            self.assertTrue(app.is_running)
        self.assertIsNone(app._resultat["argv"])

    async def test_echap_annule(self):
        app = self.app("demo_mod")
        async with app.run_test(size=(120, 60)) as pilote:
            await pilote.press("escape")
            await pilote.pause()
        self.assertIsNone(app._resultat["argv"])

    async def test_le_mode_et_les_cases_changent_l_apercu(self):
        app = self.app("demo_mod")
        async with app.run_test(size=(120, 60)) as pilote:
            app.query_one("#f_mode").value = "install"
            app.query_one("#f_keep").value = True
            await pilote.pause()
            texte = str(app.query_one("#preview").render())
            self.assertIn("--mode=install", texte)
            self.assertIn("--keep", texte)
            app.action_lancer()
            await pilote.pause()
        self.assertEqual(
            app._resultat["argv"], ["demo_mod", "--mode=install", "--keep"]
        )


if __name__ == "__main__":
    unittest.main()
