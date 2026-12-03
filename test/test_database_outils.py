#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""Les outils de base de données de script/database, dans ce que leurs
tests voisins (test_pg_state, test_db_duplicate, test_database_tools)
laissent de côté.

- pg_state : interroger le serveur et l'exécutable sans qu'une erreur de
  lancement remonte, et chercher l'exécutable du système dans l'ordre
  Debian, pg_config, PATH ;
- db_duplicate : lire les fichiers de version du checkout, demander la
  liste des bases, refuser avant de lancer Odoo quand le venv ou la source
  manque, et le contrat de la ligne de commande (ce qui s'annonce, ce qui
  sort sur stderr) ;
- db_drop_all : filtrer les bases à détruire, et ne rien lancer quand
  aucune ne correspond ;
- process_backup_file : réécrire une sauvegarde sans altérer ce qui n'est
  pas visé, et sortir en code 1 sur une source absente ou illisible.

Aucun serveur, aucun Odoo : subprocess est remplacé par des doublures, et
tout fichier vit dans un répertoire temporaire. Les noms de base sont
inventés.
"""

import contextlib
import io
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)

from script.database import db_drop_all  # noqa: E402
from script.database import db_duplicate as dup  # noqa: E402
from script.database import pg_state  # noqa: E402
from script.database.migrate import process_backup_file as pbf  # noqa: E402
from script.todo import todo_i18n  # noqa: E402


def fini(code=0, sortie="", erreur=""):
    """Un CompletedProcess tel que subprocess.run le rendrait."""
    return subprocess.CompletedProcess([], code, sortie, erreur)


class AvecDossier(unittest.TestCase):
    """Un répertoire temporaire supprimé à la fin du test, et les messages
    traduits en anglais, la langue des clés."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.addCleanup(
            setattr, todo_i18n, "_current_lang", todo_i18n._current_lang
        )
        todo_i18n._current_lang = "en"

    def ecrire(self, relatif, contenu="", executable=False):
        chemin = os.path.join(self.tmp, relatif)
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "w", encoding="utf-8") as fh:
            fh.write(contenu)
        if executable:
            os.chmod(chemin, stat.S_IRWXU)
        return chemin


# --------------------------------------------------------------- pg_state


class VersionDuServeur(unittest.TestCase):
    """version_serveur rend None plutôt que de laisser remonter une erreur
    de lancement : un serveur qu'on ne sait pas interroger n'est qu'un
    avertissement pour `verifier`."""

    def test_psql_absent_ou_trop_lent_rend_none(self):
        for erreur in (
            FileNotFoundError("psql"),
            subprocess.TimeoutExpired(["psql"], 15),
        ):
            with self.subTest(erreur=type(erreur).__name__):
                lancer = mock.Mock(side_effect=erreur)
                self.assertIsNone(pg_state.version_serveur({}, lancer=lancer))

    def test_un_refus_de_psql_rend_none(self):
        lancer = mock.Mock(return_value=fini(2, "18.6\n"))
        self.assertIsNone(pg_state.version_serveur({}, lancer=lancer))

    def test_l_environnement_donne_joint_le_serveur(self):
        """L'environnement d'Odoo (PGHOST, PGPORT…) est celui que psql
        reçoit : sans lui, on interrogerait un autre serveur."""
        environ = {"PGHOST": "/run/demo_socket", "PGPORT": "5499"}
        lancer = mock.Mock(return_value=fini(0, "17.2 (Debian 17.2-1)\n"))
        self.assertEqual(
            "17.2", pg_state.version_serveur(environ, lancer=lancer)
        )
        self.assertIs(environ, lancer.call_args.kwargs["env"])
        self.assertIn("timeout", lancer.call_args.kwargs)


class VersionDuBinaire(AvecDossier):
    """version_binaire lit `postgres --version` d'un bindir, et rend None
    pour un exécutable absent, qui échoue ou qu'on ne peut lancer."""

    def test_un_fichier_non_executable_n_est_pas_lance(self):
        bindir = os.path.dirname(self.ecrire("bin/postgres", "x"))
        lancer = mock.Mock()
        self.assertIsNone(pg_state.version_binaire(bindir, lancer=lancer))
        lancer.assert_not_called()

    def test_l_executable_du_bindir_est_interroge(self):
        bindir = os.path.dirname(
            self.ecrire("bin/postgres", "", executable=True)
        )
        lancer = mock.Mock(
            return_value=fini(0, "postgres (PostgreSQL) 16.4\n")
        )
        self.assertEqual(
            "16.4", pg_state.version_binaire(bindir, lancer=lancer)
        )
        self.assertEqual(
            [os.path.join(bindir, "postgres"), "--version"],
            lancer.call_args.args[0],
        )

    def test_un_echec_ou_une_erreur_rend_none(self):
        bindir = os.path.dirname(
            self.ecrire("bin/postgres", "", executable=True)
        )
        for lancer in (
            mock.Mock(return_value=fini(1, "postgres (PostgreSQL) 16.4\n")),
            mock.Mock(side_effect=PermissionError("postgres")),
            mock.Mock(side_effect=subprocess.TimeoutExpired(["p"], 15)),
        ):
            with self.subTest(lancer=lancer):
                self.assertIsNone(
                    pg_state.version_binaire(bindir, lancer=lancer)
                )


class CandidatsBindir(AvecDossier):
    """candidats_bindir_systeme essaie Debian, puis le bindir de
    pg_config, puis le répertoire de postgres dans le PATH — sans
    doublon, et en lisant le PATH de l'environnement donné."""

    def outils(self, pg_config=True, postgres=True):
        """Un PATH jetable qui porte pg_config et postgres."""
        if pg_config:
            self.ecrire("chemin/pg_config", "", executable=True)
        if postgres:
            self.ecrire("chemin/postgres", "", executable=True)
        os.makedirs(os.path.join(self.tmp, "chemin"), exist_ok=True)
        return {"PATH": os.path.join(self.tmp, "chemin")}

    def test_l_ordre_d_essai(self):
        environ = self.outils()
        with mock.patch.object(
            pg_state.subprocess,
            "run",
            return_value=fini(0, "/opt/demo_pg/bin\n"),
        ) as run:
            candidats = pg_state.candidats_bindir_systeme(17, environ)
        self.assertEqual(
            [
                "/usr/lib/postgresql/17/bin",
                "/opt/demo_pg/bin",
                os.path.join(self.tmp, "chemin"),
            ],
            candidats,
        )
        self.assertEqual(
            [os.path.join(self.tmp, "chemin", "pg_config"), "--bindir"],
            run.call_args.args[0],
        )

    def test_un_meme_repertoire_ne_s_essaie_qu_une_fois(self):
        environ = self.outils()
        chemin = os.path.join(self.tmp, "chemin")
        with mock.patch.object(
            pg_state.subprocess, "run", return_value=fini(0, chemin + "\n")
        ):
            candidats = pg_state.candidats_bindir_systeme(17, environ)
        self.assertEqual(["/usr/lib/postgresql/17/bin", chemin], candidats)

    def test_pg_config_muet_ou_en_echec_est_ignore(self):
        environ = self.outils(postgres=False)
        for doublure in (
            {"return_value": fini(0, "  \n")},
            {"side_effect": OSError("pg_config")},
            {"side_effect": subprocess.TimeoutExpired(["pg_config"], 10)},
        ):
            with self.subTest(doublure=doublure):
                with mock.patch.object(pg_state.subprocess, "run", **doublure):
                    candidats = pg_state.candidats_bindir_systeme(15, environ)
                self.assertEqual(["/usr/lib/postgresql/15/bin"], candidats)

    def test_sans_outil_dans_le_path_seul_debian_reste(self):
        environ = self.outils(pg_config=False, postgres=False)
        with mock.patch.object(pg_state.subprocess, "run") as run:
            candidats = pg_state.candidats_bindir_systeme(14, environ)
        self.assertEqual(["/usr/lib/postgresql/14/bin"], candidats)
        run.assert_not_called()

    def test_sans_environnement_le_path_du_processus_sert(self):
        environ = self.outils(pg_config=False)
        with mock.patch.dict(os.environ, {"PATH": environ["PATH"]}):
            candidats = pg_state.candidats_bindir_systeme(16)
        self.assertEqual(
            ["/usr/lib/postgresql/16/bin", environ["PATH"]], candidats
        )


class VerifierAuxBornes(unittest.TestCase):
    """Les seuils de `verifier` : un dump de même version majeure que le
    serveur se restaure, et PostgreSQL 16 suffit à Odoo 20."""

    def lancer(self, serveur):
        return mock.Mock(return_value=fini(0, f"{serveur}\n"))

    def test_un_dump_de_meme_majeure_ne_dit_rien(self):
        defauts = pg_state.verifier(
            {"PGHOST": "db.demo.invalid"},
            version_dump=16,
            lancer=self.lancer("16.3"),
        )
        self.assertEqual([], defauts)

    def test_postgresql_16_suffit_a_odoo_20(self):
        defauts = pg_state.verifier(
            {"PGHOST": "db.demo.invalid"},
            cible=20,
            lancer=self.lancer("16.0"),
        )
        self.assertEqual([], defauts)

    def test_une_cible_anterieure_a_20_n_exige_rien(self):
        defauts = pg_state.verifier(
            {"PGHOST": "db.demo.invalid"},
            cible=18,
            lancer=self.lancer("12.9"),
        )
        self.assertEqual([], defauts)


class VersionDuDump(AvecDossier):
    """Une sauvegarde sans dump.sql, ou qui n'est pas un zip, ne donne pas
    de version au lieu de lever."""

    def test_une_sauvegarde_illisible_rend_none(self):
        sans_dump = os.path.join(self.tmp, "sans_dump.zip")
        with zipfile.ZipFile(sans_dump, "w") as archive:
            archive.writestr("manifest.json", "{}")
        pas_un_zip = self.ecrire("pas_un_zip.zip", "texte")
        sans_entete = os.path.join(self.tmp, "sans_entete.zip")
        with zipfile.ZipFile(sans_entete, "w") as archive:
            archive.writestr("dump.sql", "SET client_encoding = 'UTF8';\n")
        for chemin in (
            sans_dump,
            pas_un_zip,
            sans_entete,
            os.path.join(self.tmp, "absent.zip"),
        ):
            with self.subTest(chemin=os.path.basename(chemin)):
                self.assertIsNone(pg_state.version_du_dump(chemin))


# ----------------------------------------------------------- db_duplicate


class FichiersDeVersion(AvecDossier):
    """lire_version et chemins_odoo lisent le checkout désigné par
    REPO_ROOT ; le venv porte la version ERPLibre, la source celle
    d'Odoo."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(dup, "REPO_ROOT", self.tmp)
        patch.start()
        self.addCleanup(patch.stop)

    def test_le_contenu_est_rendu_sans_blancs(self):
        self.ecrire(".odoo-version", "  17.0\n")
        self.assertEqual("17.0", dup.lire_version(".odoo-version"))

    def test_absent_ou_vide_rend_none(self):
        self.ecrire(".erplibre-version", " \n")
        self.assertIsNone(dup.lire_version(".erplibre-version"))
        self.assertIsNone(dup.lire_version(".odoo-version"))

    def test_les_chemins_composent_les_deux_versions(self):
        self.ecrire(".erplibre-version", "odoo17.0_python3.10.14\n")
        self.ecrire(".odoo-version", "17.0\n")
        python, racine = dup.chemins_odoo()
        self.assertEqual(
            os.path.join(
                self.tmp, ".venv.odoo17.0_python3.10.14", "bin", "python"
            ),
            python,
        )
        self.assertEqual(os.path.join(self.tmp, "odoo17.0", "odoo"), racine)

    def test_une_version_manquante_ne_compose_rien(self):
        self.ecrire(".erplibre-version", "odoo17.0_python3.10.14\n")
        self.assertEqual((None, None), dup.chemins_odoo())

    def test_sans_argument_la_version_du_checkout_decide(self):
        self.ecrire(".odoo-version", "15.0\n")
        self.assertFalse(dup.supporte_neutralisation())
        self.assertEqual(
            dup.NEUTRALISATION_SCRIPT, dup.technique_neutralisation()
        )
        self.ecrire(".odoo-version", "16.0\n")
        self.assertTrue(dup.supporte_neutralisation())

    def test_none_explicite_ne_retombe_pas_sur_le_checkout(self):
        """Une lecture échouée chez l'appelant n'est pas « la version du
        checkout » : elle ne sait pas neutraliser."""
        self.ecrire(".odoo-version", "18.0\n")
        self.assertFalse(dup.supporte_neutralisation(None))


class BasesExistantes(unittest.TestCase):
    """bases_existantes rend l'ensemble des bases, ou None quand psql ne
    répond pas — jamais un ensemble vide qui ferait croire la source
    absente."""

    def test_les_lignes_vides_et_les_blancs_sont_ecartes(self):
        with mock.patch.object(
            dup.subprocess,
            "run",
            return_value=fini(0, "demo_a\n  demo_b \n\n"),
        ) as run:
            self.assertEqual({"demo_a", "demo_b"}, dup.bases_existantes())
        commande = run.call_args.args[0]
        self.assertEqual("psql", commande[0])
        # -w : jamais d'invite de mot de passe, qui bloquerait le menu.
        self.assertIn("-w", commande)
        self.assertIn("NOT datistemplate", commande[-1])

    def test_psql_en_echec_rend_none(self):
        for doublure in (
            {"return_value": fini(2, "", "connection refused")},
            {"side_effect": FileNotFoundError("psql")},
            {"side_effect": subprocess.TimeoutExpired(["psql"], 60)},
        ):
            with self.subTest(doublure=doublure):
                with mock.patch.object(dup.subprocess, "run", **doublure):
                    self.assertIsNone(dup.bases_existantes())


class VerifierLaDuplication(AvecDossier):
    def test_un_nom_invalide_est_refuse_avec_son_role(self):
        with mock.patch.object(dup, "bases_existantes", return_value=None):
            refus = dup.verifier("demo_source", "9copie", False)
        self.assertEqual(1, len(refus))
        self.assertIn("'9copie'", refus[0])
        self.assertIn("(cible)", refus[0])

    def test_le_script_present_ne_refuse_pas_sous_odoo_15(self):
        self.ecrire(dup.SCRIPT_PROD_TO_DEV, "#!/bin/bash\n")
        with (
            mock.patch.object(dup, "REPO_ROOT", self.tmp),
            mock.patch.object(dup, "bases_existantes", return_value=None),
            mock.patch.object(
                dup, "technique_neutralisation", return_value="script"
            ),
        ):
            self.assertEqual(
                [], dup.verifier("demo_source", "demo_copie", True)
            )


class Dupliquer(AvecDossier):
    """dupliquer ne lance Odoo qu'avec le venv et la source du checkout,
    et rend le code et la sortie de ce qui a échoué."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(dup, "REPO_ROOT", self.tmp)
        patch.start()
        self.addCleanup(patch.stop)
        self.ecrire(".erplibre-version", "odoo18.0_python3.12.16\n")
        self.ecrire(".odoo-version", "18.0\n")
        self.python = os.path.join(
            self.tmp, ".venv.odoo18.0_python3.12.16", "bin", "python"
        )

    def complet(self):
        self.ecrire(".venv.odoo18.0_python3.12.16/bin/python", "")
        os.makedirs(os.path.join(self.tmp, "odoo18.0", "odoo"))

    def test_sans_venv_rien_n_est_lance(self):
        os.makedirs(os.path.join(self.tmp, "odoo18.0", "odoo"))
        with mock.patch.object(dup.subprocess, "run") as run:
            code, sortie = dup.dupliquer("demo_a", "demo_b")
        self.assertEqual(2, code)
        self.assertIn("virtualenv", sortie)
        run.assert_not_called()

    def test_sans_source_odoo_rien_n_est_lance(self):
        self.ecrire(".venv.odoo18.0_python3.12.16/bin/python", "")
        with mock.patch.object(dup.subprocess, "run") as run:
            code, sortie = dup.dupliquer("demo_a", "demo_b")
        self.assertEqual(2, code)
        self.assertIn("Odoo source", sortie)
        run.assert_not_called()

    def test_un_echec_rend_son_code_et_stderr_sinon_stdout(self):
        self.complet()
        cas = (
            (fini(3, "sortie", " trace stderr \n"), "trace stderr"),
            (fini(4, " seulement stdout\n", ""), "seulement stdout"),
        )
        for reponse, attendu in cas:
            with self.subTest(attendu=attendu):
                with mock.patch.object(
                    dup.subprocess, "run", return_value=reponse
                ):
                    code, sortie = dup.dupliquer("demo_a", "demo_b")
                self.assertEqual(reponse.returncode, code)
                self.assertEqual(attendu, sortie)

    def test_odoo_16_et_plus_neutralise_lui_meme(self):
        """Sous Odoo ≥ 16, la neutralisation passe par
        exp_duplicate_database(…, True) et le script du dépôt ne tourne
        pas."""
        self.complet()
        with mock.patch.object(
            dup.subprocess, "run", return_value=fini(0, " copie faite \n")
        ) as run:
            code, sortie = dup.dupliquer(
                "demo_a", "demo_b", neutraliser=True, config="demo.conf"
            )
        self.assertEqual((0, "copie faite"), (code, sortie))
        self.assertEqual(1, run.call_count)
        commande = run.call_args.args[0]
        self.assertEqual(self.python, commande[0])
        self.assertIn("'demo_a', 'demo_b', True", commande[2])
        self.assertIn("'demo.conf'", commande[2])
        self.assertEqual(self.tmp, run.call_args.kwargs["cwd"])


class NeutraliserParScript(unittest.TestCase):
    """update_prod_to_dev.sh tourne depuis la racine du dépôt, ses chemins
    étant relatifs, et son échec rend stderr, ou stdout à défaut."""

    def test_le_script_tourne_depuis_la_racine(self):
        with mock.patch.object(
            dup.subprocess, "run", return_value=fini(0, " fait \n")
        ) as run:
            self.assertEqual((0, "fait"), dup.neutraliser_par_script("demo_b"))
        self.assertEqual(
            ["bash", dup.SCRIPT_PROD_TO_DEV, "demo_b"], run.call_args.args[0]
        )
        self.assertEqual(dup.REPO_ROOT, run.call_args.kwargs["cwd"])

    def test_un_echec_sans_stderr_rend_stdout(self):
        with mock.patch.object(
            dup.subprocess, "run", return_value=fini(5, "module absent\n", "")
        ):
            self.assertEqual(
                (5, "module absent"), dup.neutraliser_par_script("demo_b")
            )


class LigneDeCommande(AvecDossier):
    """main annonce la technique de neutralisation employée, avertit
    d'une copie brute, et sort en 2 sur un échec avec la fin de la
    sortie."""

    def lancer(self, argv, technique="odoo", resultat=(0, "")):
        appels = []

        def faux_dupliquer(*args):
            appels.append(args)
            return resultat

        sortie, erreur = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(dup, "verifier", return_value=[]),
            mock.patch.object(dup, "dupliquer", side_effect=faux_dupliquer),
            mock.patch.object(
                dup, "technique_neutralisation", return_value=technique
            ),
            mock.patch.object(dup, "lire_version", return_value="14.0"),
            contextlib.redirect_stdout(sortie),
            contextlib.redirect_stderr(erreur),
        ):
            code = dup.main(argv)
        return code, appels, sortie.getvalue(), erreur.getvalue()

    def test_une_copie_brute_est_signalee(self):
        code, appels, sortie, _ = self.lancer(
            ["-s", "demo_a", "-d", "demo_b", "-c", "demo.conf"]
        )
        self.assertEqual(0, code)
        self.assertEqual([("demo_a", "demo_b", False, "demo.conf")], appels)
        self.assertIn("demo_a → demo_b", sortie)
        self.assertIn("NOT neutralised", sortie)

    def test_la_neutralisation_d_odoo_est_annoncee(self):
        code, appels, sortie, _ = self.lancer(
            ["-s", "demo_a", "-d", "demo_b", "--neutralize"]
        )
        self.assertEqual(0, code)
        self.assertEqual([("demo_a", "demo_b", True, "config.conf")], appels)
        self.assertIn("Odoo's own neutralisation", sortie)
        self.assertNotIn("NOT neutralised", sortie)
        self.assertNotIn("test / test", sortie)

    def test_le_chemin_du_script_et_ses_limites_sont_annonces(self):
        code, _, sortie, _ = self.lancer(
            ["-s", "demo_a", "-d", "demo_b", "--neutralize"],
            technique="script",
        )
        self.assertEqual(0, code)
        self.assertIn(f"{dup.SCRIPT_PROD_TO_DEV} (Odoo 14.0)", sortie)
        self.assertIn("does not set database.is_neutralized", sortie)
        self.assertIn("test / test", sortie)

    def test_un_echec_sort_en_2_avec_la_fin_de_la_sortie(self):
        longue = "D" * 500 + "F" * 2000
        code, _, sortie, erreur = self.lancer(
            ["-s", "demo_a", "-d", "demo_b"], resultat=(1, longue)
        )
        self.assertEqual(2, code)
        self.assertIn("The duplication failed.", erreur)
        self.assertIn("F" * 2000, erreur)
        self.assertNotIn("DF", erreur)
        self.assertNotIn("Done:", sortie)

    def test_un_echec_muet_ne_rend_que_le_message(self):
        code, _, _, erreur = self.lancer(
            ["-s", "demo_a", "-d", "demo_b"], resultat=(7, "")
        )
        self.assertEqual(2, code)
        self.assertEqual("❌ The duplication failed.\n", erreur)


# ------------------------------------------------------------ db_drop_all


class ExecuterShell(unittest.TestCase):
    def test_stdout_et_stderr_sont_reunis(self):
        with mock.patch.object(
            db_drop_all.subprocess,
            "run",
            return_value=fini(1, "demo_a\n", "avertissement\n"),
        ) as run:
            self.assertEqual(
                (1, "demo_a\navertissement"),
                db_drop_all.execute_shell("./odoo_bin.sh db list"),
            )
        self.assertTrue(run.call_args.kwargs["shell"])

    def test_une_sortie_absente_vaut_vide(self):
        with mock.patch.object(
            db_drop_all.subprocess, "run", return_value=fini(0, None, None)
        ):
            self.assertEqual((0, ""), db_drop_all.execute_shell("true"))


class DetruireLesBases(unittest.TestCase):
    """main ne détruit que les bases retenues par --database et
    --test_only, et ne lance rien quand aucune ne l'est."""

    def lancer(self, argv, liste, code_liste=0, code_drop=0):
        commandes = []

        def faux_shell(cmd):
            commandes.append(cmd)
            if cmd == "./odoo_bin.sh db list":
                return code_liste, liste
            return code_drop, ""

        sortie, erreur = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(sys, "argv", ["db_drop_all.py", *argv]),
            mock.patch.object(db_drop_all, "execute_shell", faux_shell),
            contextlib.redirect_stdout(sortie),
            contextlib.redirect_stderr(erreur),
        ):
            code = db_drop_all.main()
        drops = [c for c in commandes if c != "./odoo_bin.sh db list"]
        return code, drops, sortie.getvalue(), erreur.getvalue()

    def detruites(self, drops):
        self.assertLessEqual(len(drops), 1)
        if not drops:
            return []
        mots = shlex.split(drops[0])
        self.assertEqual(["parallel", ":::"], mots[:2])
        prefixe = "./odoo_bin.sh db drop "
        self.assertTrue(all(m.startswith(prefixe) for m in mots[2:]))
        return [m[len(prefixe) :] for m in mots[2:]]

    def test_la_liste_donnee_borne_la_destruction(self):
        code, drops, sortie, _ = self.lancer(
            ["--database", "demo_b , demo_c"], "demo_a\ndemo_b\ndemo_c"
        )
        self.assertEqual(0, code)
        self.assertEqual(["demo_b", "demo_c"], self.detruites(drops))
        self.assertEqual("Database deleted :\ndemo_b\ndemo_c\n", sortie)

    def test_test_only_ne_retient_que_les_bases_de_test(self):
        _, drops, _, _ = self.lancer(
            ["--test_only"],
            "test\ntest_demo\nnew_project_demo\ntesting\ndemo_test\ndemo",
        )
        self.assertEqual(
            ["test", "test_demo", "new_project_demo"],
            self.detruites(drops),
        )

    def test_les_deux_filtres_se_cumulent(self):
        _, drops, _, _ = self.lancer(
            ["--test_only", "--database", "demo,test_demo"],
            "test\ntest_demo\ndemo",
        )
        self.assertEqual(["test_demo"], self.detruites(drops))

    def test_aucune_base_retenue_ne_lance_rien(self):
        code, drops, sortie, erreur = self.lancer(
            ["--database", "demo_absente"], "demo_a\ndemo_b"
        )
        self.assertEqual(0, code)
        self.assertEqual([], drops)
        self.assertEqual("", sortie + erreur)

    def test_un_echec_muet_s_annonce_quand_meme(self):
        code, _, sortie, erreur = self.lancer(
            ["--database", "demo_a"], "demo_a", code_drop=2
        )
        self.assertEqual(2, code)
        self.assertEqual("Database NOT deleted :\n", erreur)
        self.assertEqual("", sortie)

    def test_une_liste_en_echec_ne_detruit_rien(self):
        """Une liste qu'on n'a pas obtenue arrête la destruction avec son
        code : les lignes du message d'erreur ne deviennent pas des noms de
        base passés à « db drop », et la cause part sur stderr."""
        code, drops, sortie, erreur = self.lancer(
            [], "Error: could not connect to server", code_liste=1
        )
        self.assertEqual([], drops)
        self.assertEqual(1, code)
        self.assertEqual("", sortie)
        self.assertIn("could not connect", erreur)

    def test_une_liste_vide_ne_detruit_rien(self):
        """Une liste vide ne vise aucune base : main ne lance pas
        « ./odoo_bin.sh db drop » avec un nom vide."""
        code, drops, sortie, erreur = self.lancer([], "")
        self.assertEqual(0, code)
        self.assertEqual([], drops)
        self.assertEqual("", sortie + erreur)

    def test_les_lignes_blanches_ne_sont_pas_des_bases(self):
        _, drops, _, _ = self.lancer([], "\ndemo_a\n  \ndemo_b\n")
        self.assertEqual(["demo_a", "demo_b"], self.detruites(drops))


# ---------------------------------------------------- process_backup_file


class ReecrireLaSauvegarde(AvecDossier):
    """process_zip ne retire que les lignes visées du fichier visé, et
    garde le reste octet pour octet, métadonnées comprises."""

    def zip_source(self, entrees):
        chemin = os.path.join(self.tmp, "demo_source.zip")
        with zipfile.ZipFile(chemin, "w") as archive:
            for info, donnees in entrees:
                archive.writestr(info, donnees)
        return chemin

    def test_les_fins_de_ligne_et_la_derniere_ligne_sont_gardees(self):
        source = self.zip_source(
            [
                (
                    zipfile.ZipInfo("dump.sql"),
                    b"garder 1\r\nretirer demo_cle\r\ngarder 2",
                )
            ]
        )
        sortie = os.path.join(self.tmp, "sortie.zip")
        pbf.process_zip(source, sortie, "demo_cle", "dump.sql")
        with zipfile.ZipFile(sortie) as archive:
            self.assertEqual(b"garder 1\r\ngarder 2", archive.read("dump.sql"))

    def test_les_metadonnees_des_entrees_sont_conservees(self):
        visee = zipfile.ZipInfo("dump.sql", date_time=(2001, 2, 3, 4, 5, 6))
        visee.compress_type = zipfile.ZIP_DEFLATED
        autre = zipfile.ZipInfo(
            "filestore/ab/demo", date_time=(2002, 3, 4, 5, 6, 8)
        )
        binaire = bytes(range(256))
        source = self.zip_source(
            [(visee, "a\nb demo_cle\n"), (autre, binaire)]
        )
        sortie = os.path.join(self.tmp, "sortie.zip")
        pbf.process_zip(source, sortie, "demo_cle", "dump.sql")
        with zipfile.ZipFile(sortie) as archive:
            infos = {i.filename: i for i in archive.infolist()}
            self.assertEqual(
                ["dump.sql", "filestore/ab/demo"],
                [i.filename for i in archive.infolist()],
            )
            self.assertEqual(binaire, archive.read("filestore/ab/demo"))
        self.assertEqual((2001, 2, 3, 4, 5, 6), infos["dump.sql"].date_time)
        self.assertEqual(zipfile.ZIP_DEFLATED, infos["dump.sql"].compress_type)
        self.assertEqual(
            (2002, 3, 4, 5, 6, 8), infos["filestore/ab/demo"].date_time
        )

    def test_un_fichier_vise_absent_recopie_tout(self):
        source = self.zip_source(
            [(zipfile.ZipInfo("manifest.json"), "{demo_cle}")]
        )
        sortie = os.path.join(self.tmp, "sortie.zip")
        pbf.process_zip(source, sortie, "demo_cle", "dump.sql")
        with zipfile.ZipFile(sortie) as archive:
            self.assertEqual(b"{demo_cle}", archive.read("manifest.json"))

    def test_une_source_absente_sort_en_1_sans_creer_la_sortie(self):
        source = os.path.join(self.tmp, "absente.zip")
        sortie = os.path.join(self.tmp, "sortie.zip")
        erreur = io.StringIO()
        with contextlib.redirect_stderr(erreur):
            with self.assertRaises(SystemExit) as sortie_code:
                pbf.process_zip(source, sortie, "demo_cle", "dump.sql")
        self.assertEqual(1, sortie_code.exception.code)
        self.assertIn(source, erreur.getvalue())
        self.assertFalse(os.path.exists(sortie))

    def test_une_sortie_impossible_a_ecrire_se_nomme(self):
        """Un dossier de sortie absent : l'erreur nomme la SORTIE, et non la
        source, qui existe."""
        source = self.zip_source([(zipfile.ZipInfo("dump.sql"), "a\n")])
        sortie = os.path.join(self.tmp, "absent", "sortie.zip")
        erreur = io.StringIO()
        with contextlib.redirect_stderr(erreur):
            with self.assertRaises(SystemExit) as sortie_code:
                pbf.process_zip(source, sortie, "demo_cle", "dump.sql")
        self.assertEqual(1, sortie_code.exception.code)
        self.assertIn(sortie, erreur.getvalue())
        self.assertNotIn("source introuvable", erreur.getvalue())

    def test_un_fichier_vise_non_utf8_sort_en_1(self):
        source = self.zip_source(
            [(zipfile.ZipInfo("dump.sql"), b"caf\xe9 demo\n")]
        )
        erreur = io.StringIO()
        with contextlib.redirect_stderr(erreur):
            with self.assertRaises(SystemExit) as sortie_code:
                pbf.process_zip(
                    source,
                    os.path.join(self.tmp, "sortie.zip"),
                    "demo_cle",
                    "dump.sql",
                )
        self.assertEqual(1, sortie_code.exception.code)
        self.assertIn("dump.sql", erreur.getvalue())
        self.assertIn("UTF-8", erreur.getvalue())

    def test_une_reecriture_interrompue_ne_laisse_pas_de_sortie(self):
        """Le fichier visé se décode avant que la sortie soit ouverte :
        quand il n'est pas en UTF-8, aucun zip n'est écrit. Un zip valide
        d'où manquerait le dump.sql, avec les entrées qui le précèdent, se
        prendrait pour une sauvegarde bonne."""
        source = self.zip_source(
            [
                (zipfile.ZipInfo("manifest.json"), "{}"),
                (zipfile.ZipInfo("dump.sql"), b"caf\xe9\n"),
            ]
        )
        sortie = os.path.join(self.tmp, "sortie.zip")
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                pbf.process_zip(source, sortie, "demo_cle", "dump.sql")
        self.assertFalse(os.path.exists(sortie))


class LigneDeCommandeSauvegarde(AvecDossier):
    def test_le_fichier_vise_par_defaut_est_dump_sql(self):
        source = os.path.join(self.tmp, "demo_source.zip")
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("dump.sql", "a\nb demo_cle\n")
            archive.writestr("autre.sql", "c demo_cle\n")
        sortie = os.path.join(self.tmp, "sortie.zip")
        argv = [
            "process_backup_file.py",
            "--path_backup_zip",
            source,
            "--path_output_zip",
            sortie,
            "--word_to_delete",
            "demo_cle",
        ]
        with mock.patch.object(sys, "argv", argv):
            pbf.main()
        with zipfile.ZipFile(sortie) as archive:
            self.assertEqual(b"a\n", archive.read("dump.sql"))
            self.assertEqual(b"c demo_cle\n", archive.read("autre.sql"))

    def test_un_argument_manquant_est_une_erreur_d_usage(self):
        """--path_backup_zip, --path_output_zip et --word_to_delete sont
        obligatoires : sans l'un d'eux, argparse sort en 2 avant toute
        lecture ou écriture, au lieu d'un TypeError levé en pleine
        réécriture."""
        source = os.path.join(self.tmp, "demo_source.zip")
        with zipfile.ZipFile(source, "w") as archive:
            archive.writestr("dump.sql", "a\n")
        sortie = os.path.join(self.tmp, "sortie.zip")
        complet = {
            "--path_backup_zip": source,
            "--path_output_zip": sortie,
            "--word_to_delete": "demo_cle",
        }
        for manquant in complet:
            with self.subTest(manquant=manquant):
                argv = ["process_backup_file.py"]
                for option, valeur in complet.items():
                    if option != manquant:
                        argv += [option, valeur]
                erreur = io.StringIO()
                with (
                    mock.patch.object(sys, "argv", argv),
                    contextlib.redirect_stderr(erreur),
                ):
                    with self.assertRaises(SystemExit) as sortie_code:
                        pbf.main()
                self.assertEqual(2, sortie_code.exception.code)
                self.assertIn(manquant, erreur.getvalue())
                self.assertFalse(os.path.exists(sortie))


if __name__ == "__main__":
    unittest.main()
