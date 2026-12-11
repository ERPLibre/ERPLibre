#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Les bords de db_restore que les autres fichiers de test ne visitent pas.

Le mot de passe maître et sa sonde, le diagnostic d'une archive refusée,
le contrôle du filestore et son rangement, les mesures lues dans /proc,
et « main » lui-même : ses options, son image par défaut, sa lecture de
la configuration d'Odoo. Aucune commande n'est lancée : « odoo_bin.sh »,
« psql », « getpass » et le terminal sont bouchonnés, et tout fichier
écrit vit dans un dossier jetable.

Les noms de bases et d'images sont inventés (« demo_… »).
"""

import configparser
import getpass
import io
import logging
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from types import SimpleNamespace
from unittest import mock

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))

import script.analyse as paquet_analyse  # noqa: E402
from script.analyse import check_filestore as vrai_check_filestore  # noqa: E402
from script.database import db_restore  # noqa: E402

ARG_BASE = "./odoo_bin.sh db"
GIO = db_restore.GIO


class _Dossier(unittest.TestCase):
    """Un dossier jetable, et un outil pour poser un patch le temps du test."""

    def setUp(self):
        self.dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dossier, ignore_errors=True)

    def poser(self, patch):
        valeur = patch.start()
        self.addCleanup(patch.stop)
        return valeur

    def cache_jetable(self):
        """Les verrous et le repli sous le dossier jetable."""
        self.poser(
            mock.patch.dict(
                os.environ,
                {"XDG_CACHE_HOME": os.path.join(self.dossier, "cache")},
            )
        )

    def sortie_muette(self):
        return self.poser(mock.patch("sys.stdout", new_callable=io.StringIO))


class TestMotDePasseMaitre(unittest.TestCase):
    """La saisie, la sonde et la boucle du mot de passe maître."""

    def test_la_saisie_rend_ce_que_l_operateur_tape(self):
        with mock.patch.object(
            db_restore.getpass, "getpass", return_value="mdp_demo"
        ) as saisie:
            self.assertEqual(db_restore.get_master_password(), "mdp_demo")
        self.assertIn("master password", saisie.call_args.kwargs["prompt"])

    def test_une_saisie_en_clair_ne_rend_rien_et_le_dit(self):
        with (
            mock.patch.object(
                db_restore.getpass,
                "getpass",
                side_effect=getpass.GetPassWarning("echo"),
            ),
            self.assertLogs(db_restore._logger, logging.ERROR) as journal,
        ):
            self.assertIsNone(db_restore.get_master_password())
        self.assertIn("echoed", journal.output[0])

    def test_seul_access_denied_est_un_refus(self):
        self.assertTrue(db_restore.password_refused("odoo.exceptions.AccessDenied: x"))
        self.assertFalse(db_restore.password_refused("psycopg2.OperationalError"))
        self.assertFalse(db_restore.password_refused(None))

    def test_le_nom_de_sonde_est_unique_et_dit_d_ou_il_vient(self):
        un, deux = db_restore.probe_name(), db_restore.probe_name()
        self.assertNotEqual(un, deux)
        self.assertTrue(un.startswith("el_probe_"))
        self.assertEqual(len(un), len("el_probe_") + 32)

    def test_la_sonde_demande_un_drop_d_une_base_inventee(self):
        fait = SimpleNamespace(returncode=0, stdout="ok ", stderr="fin")
        with mock.patch.object(db_restore.subprocess, "run", return_value=fait) as run:
            accepte, sortie = db_restore.probe_master_password(ARG_BASE, "mdp_demo")
        self.assertTrue(accepte)
        self.assertEqual(sortie, "ok fin")
        args = run.call_args.args[0]
        self.assertEqual(args[:4], ["./odoo_bin.sh", "db", "drop", "--if-exists"])
        self.assertTrue(args[4].startswith("el_probe_"))
        self.assertEqual(len(args), 5)

    def test_le_secret_passe_par_l_environnement_jamais_par_argv(self):
        fait = SimpleNamespace(returncode=1, stdout=None, stderr="AccessDenied")
        with (
            mock.patch.dict(os.environ, {}, clear=False),
            mock.patch.object(db_restore.subprocess, "run", return_value=fait) as run,
        ):
            os.environ.pop("MASTER_PWD", None)
            accepte, sortie = db_restore.probe_master_password(ARG_BASE, "mdp_demo")
            # L'environnement du processus courant n'est pas touché.
            self.assertNotIn("MASTER_PWD", os.environ)
        self.assertFalse(accepte)
        self.assertEqual(sortie, "AccessDenied")
        self.assertNotIn("mdp_demo", " ".join(run.call_args.args[0]))
        self.assertEqual(run.call_args.kwargs["env"]["MASTER_PWD"], "mdp_demo")


class TestBoucleMotDePasse(unittest.TestCase):
    """Les messages de « ask_master_password » : combien d'essais restent,
    jamais « 0 », et l'abandon dit. Le parcours de la boucle lui-même est
    vérifié par test_master_password_retry.py."""

    def lancer(self, saisies, sondes, essais=3):
        with (
            mock.patch.object(
                db_restore, "get_master_password", side_effect=saisies
            ) as saisie,
            mock.patch.object(
                db_restore, "probe_master_password", side_effect=sondes
            ) as sonde,
        ):
            rendu = db_restore.ask_master_password(ARG_BASE, essais=essais)
        return rendu, saisie, sonde

    def test_un_refus_redemande_puis_accepte(self):
        with self.assertLogs(db_restore._logger, logging.WARNING) as journal:
            rendu, saisie, _sonde = self.lancer(
                ["faux", "bon"],
                [(False, "AccessDenied"), (True, "")],
            )
        self.assertEqual(rendu, "bon")
        self.assertEqual(saisie.call_count, 2)
        self.assertIn("2 attempt(s) left", journal.output[0])

    def test_les_essais_epuises_renoncent(self):
        with self.assertLogs(db_restore._logger, logging.WARNING) as journal:
            rendu, saisie, sonde = self.lancer(
                ["a", "b", "c"], [(False, "AccessDenied")] * 3
            )
        self.assertIsNone(rendu)
        self.assertEqual(sonde.call_count, 3)
        sortie = "\n".join(journal.output)
        self.assertIn("1 attempt(s) left", sortie)
        self.assertIn("too many times", sortie)
        # Le dernier refus n'annonce pas « 0 attempt(s) left ».
        self.assertNotIn("0 attempt(s) left", sortie)


class TestBaseExiste(unittest.TestCase):
    def test_psql_muet_donne_un_etat_inconnu(self):
        with mock.patch.object(db_restore, "interroger", return_value=None):
            self.assertIsNone(db_restore.base_existe("demo_base"))

    def test_zero_ligne_dit_que_la_base_n_existe_pas(self):
        with mock.patch.object(db_restore, "interroger", return_value="0"):
            self.assertIs(db_restore.base_existe("demo_base"), False)


class TestDiagnosticPermission(_Dossier):
    """Les noms et les droits que le message d'une archive refusée cite."""

    def test_un_uid_sans_compte_se_dit_en_chiffres(self):
        with mock.patch.object(db_restore.pwd, "getpwuid", side_effect=KeyError(4242)):
            self.assertEqual(db_restore._compte(4242), "4242")

    def test_un_gid_sans_groupe_se_dit_en_chiffres(self):
        with mock.patch.object(db_restore.grp, "getgrgid", side_effect=KeyError(4343)):
            self.assertEqual(db_restore._groupe(4343), "4343")

    def test_le_proprietaire_dit_compte_groupe_et_mode(self):
        chemin = os.path.join(self.dossier, "demo.zip")
        open(chemin, "w").close()
        os.chmod(chemin, 0o640)
        etat = os.stat(chemin)
        attendu = (
            f"{db_restore._compte(etat.st_uid)}:"
            f"{db_restore._groupe(etat.st_gid)}, mode 0640"
        )
        self.assertEqual(db_restore._proprietaire(chemin), attendu)

    def test_un_chemin_illisible_n_a_pas_de_proprietaire(self):
        absent = os.path.join(self.dossier, "absent")
        self.assertEqual(db_restore._proprietaire(absent), "?")
        self.assertFalse(db_restore._a_moi(absent))

    def test_le_premier_dossier_infranchissable_est_nomme(self):
        with mock.patch.object(
            db_restore.os, "access", lambda p, _m: p != "/demo_a/demo_b"
        ):
            self.assertEqual(
                db_restore._dossier_bloquant("/demo_a/demo_b/c/f"),
                "/demo_a/demo_b",
            )

    def test_la_feuille_compte_quand_c_est_un_dossier(self):
        with (
            mock.patch.object(
                db_restore.os, "access", lambda p, _m: p != "/demo_a/demo_b"
            ),
            mock.patch.object(db_restore.os.path, "isdir", return_value=True),
        ):
            self.assertEqual(
                db_restore._dossier_bloquant("/demo_a/demo_b"),
                "/demo_a/demo_b",
            )

    def test_une_feuille_fichier_ne_bloque_pas(self):
        with (
            mock.patch.object(db_restore.os, "access", lambda p, _m: p != "/demo_a/f"),
            mock.patch.object(db_restore.os.path, "isdir", return_value=False),
        ):
            self.assertIsNone(db_restore._dossier_bloquant("/demo_a/f"))

    def test_un_refus_sans_dossier_bloquant_reste_un_refus(self):
        chemin = os.path.join(self.dossier, "demo.zip")
        stat_reel = os.stat

        def stat(p, *a, **kw):
            if p == chemin:
                raise PermissionError(13, "refus")
            return stat_reel(p, *a, **kw)

        with (
            mock.patch.object(db_restore.os, "stat", stat),
            mock.patch.object(db_restore, "_dossier_bloquant", return_value=None),
        ):
            message = db_restore.acces_image(chemin)
        self.assertIn(f"{chemin} est inaccessible au compte", message)
        self.assertIn(db_restore._compte(os.geteuid()), message)


class _FauxCheckFilestore:
    """« check_filestore » réduit à ce que db_restore lui demande.

    Le plan et le dossier niché sont imposés ; ce qui touche au disque
    après le rangement délègue aux vraies fonctions, prises par une
    référence directe parce que TestVerifyFilestore remplace le module
    dans sys.modules.
    """

    def __init__(self, rapport, lignes=(), plan=([], []), imbrique=""):
        self.rapport = rapport
        self.lignes = list(lignes)
        self.plan = plan
        self.imbrique = imbrique
        self.verifie = []
        self.planifie = 0

    def verify_restore(self, database, chemin):
        self.verifie.append((database, chemin))
        return self.rapport

    def render_verify(self, rapport):
        return self.lignes

    def tidy_nested_plan(self, rapport):
        self.planifie += 1
        return self.plan

    def nested_dir(self, rapport):
        return self.imbrique

    def tidy_nested_leftovers(self, dossier):
        return vrai_check_filestore.tidy_nested_leftovers(dossier)

    def drop_empty_tree(self, dossier):
        return vrai_check_filestore.drop_empty_tree(dossier)


class TestVerifyFilestore(_Dossier):
    """Le contrôle suit la restauration d'une archive présente."""

    def brancher(self, faux):
        self.poser(
            mock.patch.object(paquet_analyse, "check_filestore", faux, create=True)
        )
        self.poser(
            mock.patch.dict(sys.modules, {"script.analyse.check_filestore": faux})
        )
        self.rangement = self.poser(mock.patch.object(db_restore, "offer_tidy"))
        return self.sortie_muette()

    def archive(self):
        chemin = os.path.join(self.dossier, "demo_image.zip")
        open(chemin, "wb").close()
        return chemin

    def test_une_archive_absente_ne_controle_rien(self):
        faux = _FauxCheckFilestore({})
        self.brancher(faux)
        db_restore.verify_filestore("demo_base", os.path.join(self.dossier, "absente"))
        self.assertEqual(faux.verifie, [])

    def test_le_rapport_est_affiche_ligne_a_ligne(self):
        faux = _FauxCheckFilestore({"nested": 0}, lignes=["un", "deux"])
        sortie = self.brancher(faux)
        chemin = self.archive()
        db_restore.verify_filestore("demo_base", chemin)
        self.assertEqual(faux.verifie, [("demo_base", chemin)])
        self.assertEqual(sortie.getvalue(), "un\ndeux\n")
        self.rangement.assert_not_called()

    def test_un_filestore_niche_propose_le_rangement(self):
        rapport = {"nested": 3}
        faux = _FauxCheckFilestore(rapport)
        self.brancher(faux)
        db_restore.verify_filestore("demo_base", self.archive())
        self.rangement.assert_called_once_with(faux, rapport)


class TestOfferTidy(_Dossier):
    """Rien ne se range sans terminal ni sans « oui »."""

    def preparer(self):
        """Un filestore niché : un fichier à remonter, un doublon pur."""
        racine = os.path.join(self.dossier, "filestore", "demo_base")
        imbrique = os.path.join(racine, "filestore")
        os.makedirs(os.path.join(imbrique, "ab"))
        os.makedirs(os.path.join(racine, "cd"))
        a_remonter = os.path.join(imbrique, "ab", "f1")
        doublon = os.path.join(imbrique, "ab", "f2")
        for chemin in (a_remonter, doublon):
            with open(chemin, "w") as fichier:
                fichier.write(os.path.basename(chemin))
        cible = os.path.join(racine, "ab", "f1")
        plan = ([(a_remonter, cible)], [(doublon, os.path.join(racine, "cd"))])
        faux = _FauxCheckFilestore({}, plan=plan, imbrique=imbrique)
        return faux, a_remonter, doublon, cible, imbrique

    def terminal(self, tty=True):
        self.poser(mock.patch.object(sys, "stdin", SimpleNamespace(isatty=lambda: tty)))
        return self.sortie_muette()

    def test_sans_terminal_rien_n_est_demande(self):
        faux, a_remonter, *_ = self.preparer()
        self.terminal(tty=False)
        with mock.patch("builtins.input") as saisie:
            db_restore.offer_tidy(faux, {})
        saisie.assert_not_called()
        self.assertEqual(faux.planifie, 0)
        self.assertTrue(os.path.exists(a_remonter))

    def test_un_plan_vide_ne_pose_pas_de_question(self):
        faux = _FauxCheckFilestore({}, plan=([], []))
        self.terminal()
        with mock.patch("builtins.input") as saisie:
            db_restore.offer_tidy(faux, {})
        saisie.assert_not_called()

    def test_un_refus_ne_touche_rien(self):
        faux, a_remonter, doublon, cible, imbrique = self.preparer()
        self.terminal()
        with mock.patch("builtins.input", return_value="N"):
            db_restore.offer_tidy(faux, {})
        self.assertTrue(os.path.exists(a_remonter))
        self.assertTrue(os.path.exists(doublon))
        self.assertFalse(os.path.exists(cible))

    def test_une_entree_fermee_ne_touche_rien(self):
        faux, a_remonter, doublon, *_ = self.preparer()
        self.terminal()
        with mock.patch("builtins.input", side_effect=EOFError):
            db_restore.offer_tidy(faux, {})
        self.assertTrue(os.path.exists(a_remonter))
        self.assertTrue(os.path.exists(doublon))

    def test_oui_remonte_supprime_les_doublons_et_le_dossier_niche(self):
        faux, a_remonter, doublon, cible, imbrique = self.preparer()
        self.terminal()
        with mock.patch("builtins.input", return_value=" O "):
            db_restore.offer_tidy(faux, {})
        with open(cible) as fichier:
            self.assertEqual(fichier.read(), "f1")
        self.assertFalse(os.path.exists(doublon))
        self.assertFalse(os.path.exists(imbrique))

    def test_oui_laisse_en_place_ce_que_le_plan_ne_couvre_pas(self):
        """Un fichier hors plan sous le nid est nommé, et le nid reste."""
        faux, _a_remonter, _doublon, cible, imbrique = self.preparer()
        hors_plan = os.path.join(imbrique, "hors_plan.txt")
        with open(hors_plan, "w") as fichier:
            fichier.write("x")
        sortie = self.terminal()
        with mock.patch("builtins.input", return_value="o"):
            db_restore.offer_tidy(faux, {})
        self.assertTrue(os.path.exists(cible))
        self.assertIn("hors du plan, laissés en place", sortie.getvalue())
        self.assertIn("hors_plan.txt", sortie.getvalue())
        self.assertTrue(os.path.exists(hors_plan))
        self.assertTrue(os.path.isdir(imbrique))


class TestMesuresSysteme(_Dossier):
    """Ce que /proc et statvfs disent, et ce qu'on en fait quand ils se
    taisent."""

    def test_statvfs_en_echec_ne_borne_rien(self):
        with mock.patch.object(db_restore.os, "statvfs", side_effect=OSError):
            self.assertIsNone(db_restore.inodes_libres(self.dossier))

    def test_des_inodes_alloues_a_la_demande_ne_bornent_rien(self):
        etat = SimpleNamespace(f_files=0, f_favail=0)
        with mock.patch.object(db_restore.os, "statvfs", return_value=etat):
            self.assertIsNone(db_restore.inodes_libres(self.dossier))

    def test_les_inodes_libres_sont_ceux_de_l_utilisateur(self):
        etat = SimpleNamespace(f_files=1000, f_favail=7, f_ffree=9)
        with mock.patch.object(db_restore.os, "statvfs", return_value=etat):
            self.assertEqual(db_restore.inodes_libres(self.dossier), 7)

    def ecrire(self, nom, texte):
        chemin = os.path.join(self.dossier, nom)
        with open(chemin, "w") as fichier:
            fichier.write(texte)
        return chemin

    def test_une_ligne_de_montage_tronquee_est_ignoree(self):
        mounts = self.ecrire(
            "mounts",
            "rootfs / ext4 rw 0 0\n"
            "incomplet /demo_espace\n"
            "tmpfs /demo\\040espace tmpfs rw 0 0\n",
        )
        self.assertEqual(
            db_restore.type_systeme_fichiers("/demo espace/x", mounts),
            "tmpfs",
        )
        self.assertEqual(
            db_restore.type_systeme_fichiers("/demo_espace/x", mounts), "ext4"
        )

    def test_un_meminfo_illisible_ne_donne_rien(self):
        mal = self.ecrire("meminfo", "MemAvailable: beaucoup kB\n")
        self.assertIsNone(db_restore.memoire_disponible(mal))
        absent = os.path.join(self.dossier, "absent")
        self.assertIsNone(db_restore.memoire_disponible(absent))

    def test_meminfo_est_lu_en_kio(self):
        bon = self.ecrire("meminfo", "MemTotal: 9 kB\nMemAvailable: 2 kB\n")
        self.assertEqual(db_restore.memoire_disponible(bon), 2048)


class TestRestoreEnvRepliSuffisant(_Dossier):
    def test_un_repli_qui_a_la_place_ne_journalise_aucun_avertissement(self):
        self.cache_jetable()
        chemin = os.path.join(self.dossier, "demo_image.zip")
        with zipfile.ZipFile(chemin, "w") as archive:
            archive.writestr("dump.sql", "select 1;")
        self.poser(
            mock.patch.object(
                db_restore,
                "raison_d_extraire_ailleurs",
                return_value=("tmpfs", "trop gros"),
            )
        )
        self.poser(
            mock.patch.object(db_restore, "espace_utilisable", return_value=100 * GIO)
        )
        with self.assertLogs(db_restore._logger, logging.INFO) as journal:
            env = db_restore.restore_env(chemin)
        self.assertEqual(env["TMPDIR"], db_restore.dossier_travail())
        self.assertTrue(os.path.isdir(env["TMPDIR"]))
        self.assertEqual([r.levelno for r in journal.records], [logging.INFO])
        self.assertIn("tmpfs", journal.output[0])


class TestConseilTmpdirHorsMaison(_Dossier):
    def test_un_repli_hors_du_repertoire_personnel_reste_absolu(self):
        maison = os.path.join(self.dossier, "maison")
        ailleurs = os.path.join(self.dossier, "ailleurs")
        os.makedirs(maison)
        environ = {"HOME": maison, "XDG_CACHE_HOME": ailleurs}
        self.poser(mock.patch.dict(os.environ, environ))
        os.environ.pop("MAKELEVEL", None)
        self.poser(
            mock.patch.object(db_restore, "espace_utilisable", return_value=2 * GIO)
        )
        self.poser(
            mock.patch.object(sys, "argv", ["db_restore.py", "-d", "demo_cible"])
        )
        lignes = db_restore.conseil_tmpdir(os.path.join(self.dossier, "tmp"))
        repli = os.path.join(ailleurs, "erplibre_restore")
        self.assertEqual(len(lignes), 2)
        self.assertIn(f"{repli} a 2.0 Gio libres", lignes[0])
        self.assertEqual(
            lignes[1].strip(), f"TMPDIR={repli} db_restore.py -d demo_cible"
        )
        self.assertNotIn("~", "\n".join(lignes))


class TestEchecRestaurationInverifiable(unittest.TestCase):
    def test_une_suppression_inverifiable_donne_la_commande(self):
        with (
            mock.patch.object(db_restore, "base_existe", side_effect=[None, None]),
            mock.patch.object(
                db_restore, "supprimer_base", return_value=True
            ) as supprimer,
            self.assertRaises(SystemExit) as fin,
        ):
            db_restore.echec_restauration(
                ARG_BASE, "demo_image", "demo_cible", False, None, "panne"
            )
        supprimer.assert_called_once_with(ARG_BASE, "demo_cible")
        message = str(fin.exception.code)
        self.assertIn("Impossible de vérifier que demo_cible a disparu", message)
        self.assertIn("./odoo_bin.sh db drop demo_cible", message)


class TestRestaurerNeutralise(_Dossier):
    def lancer(self, neutralize, image="demo_image"):
        self.sortie_muette()
        for nom, valeur in (
            ("acces_image", None),
            ("bases_existantes", []),
            ("restore_env", None),
            ("est_chargee", True),
        ):
            self.poser(mock.patch.object(db_restore, nom, return_value=valeur))
        charger = self.poser(
            mock.patch.object(db_restore, "charger", return_value=(0, False))
        )
        db_restore.restaurer(ARG_BASE, image, "demo_cible", neutralize=neutralize)
        return charger.call_args.args[0]

    def test_neutralize_est_passe_au_chargement(self):
        self.assertEqual(
            self.lancer(True)[2:],
            ["load", "demo_cible", "--image", "demo_image", "--neutralize"],
        )

    def test_sans_neutralize_le_chargement_ne_l_a_pas(self):
        self.assertNotIn("--neutralize", self.lancer(False))

    def test_un_chemin_a_espaces_reste_un_seul_argument(self):
        chemin = "/sauvegardes/copie du jour/demo.zip"
        argv = self.lancer(False, image=chemin)
        self.assertEqual(argv[argv.index("--image") + 1], chemin)


class TestCacheUtilisable(unittest.TestCase):
    def test_un_cache_charge_ou_inverifiable_est_garde(self):
        for etat in (True, None):
            with (
                mock.patch.object(db_restore, "est_chargee", return_value=etat),
                mock.patch.object(db_restore, "supprimer_base") as supprimer,
            ):
                self.assertTrue(db_restore.cache_utilisable(ARG_BASE, "_cache_demo"))
            supprimer.assert_not_called()

    def test_un_cache_vide_qui_resiste_arrete_tout(self):
        with (
            mock.patch.object(db_restore, "est_chargee", return_value=False),
            mock.patch.object(db_restore, "supprimer_base", return_value=False),
            self.assertLogs(db_restore._logger, logging.WARNING),
            self.assertRaises(SystemExit) as fin,
        ):
            db_restore.cache_utilisable(ARG_BASE, "_cache_demo")
        self.assertIn("./odoo_bin.sh db drop _cache_demo", str(fin.exception.code))


class TestRestoreOrCloneEtVidage(_Dossier):
    """Ce qui se relit sous le verrou exclusif décide de l'action."""

    def setUp(self):
        super().setUp()
        self.cache_jetable()
        self.sortie_muette()

    def test_un_cache_charge_entre_les_deux_lectures_est_clone(self):
        # Vide à la lecture partagée, chargé une fois l'exclusif tenu : un
        # autre passage l'a restauré entre-temps.
        self.poser(
            mock.patch.object(
                db_restore,
                "get_list_db_cache",
                return_value=(["_cache_demo"], ["_cache_demo"]),
            )
        )
        self.poser(
            mock.patch.object(db_restore, "est_chargee", side_effect=[False, True])
        )
        restaurer = self.poser(mock.patch.object(db_restore, "restaurer"))
        sortie = self.poser(
            mock.patch.object(db_restore, "check_output", return_value=b"")
        )
        config = SimpleNamespace(
            ignore_cache=False,
            image="demo_image",
            database="demo_cible",
            neutralize=True,
        )
        db_restore.restore_or_clone(config, ARG_BASE, "_cache_demo")
        restaurer.assert_not_called()
        self.assertEqual(
            sortie.call_args.args[0][2:],
            ["duplicate", "_cache_demo", "demo_cible", "--neutralize"],
        )

    def test_un_cache_disparu_sous_le_verrou_n_est_pas_supprime(self):
        self.poser(
            mock.patch.object(
                db_restore,
                "get_list_db_cache",
                side_effect=[
                    ([], ["_cache_a", "_cache_b"]),
                    ([], ["_cache_b"]),
                    ([], ["_cache_b"]),
                ],
            )
        )
        drop = self.poser(mock.patch.object(db_restore, "drop_database"))
        db_restore.vider_caches(ARG_BASE)
        drop.assert_called_once_with(ARG_BASE, "_cache_b")

    def test_only_drop_supprime_sans_restaurer(self):
        self.poser(
            mock.patch.object(
                db_restore, "bases_existantes", return_value=["demo_cible"]
            )
        )
        drop = self.poser(mock.patch.object(db_restore, "drop_database"))
        suite = self.poser(mock.patch.object(db_restore, "restore_or_clone"))
        config = SimpleNamespace(
            image="demo_image",
            database="demo_cible",
            ignore_cache=False,
            only_drop=True,
        )
        db_restore.restaurer_cible(config, ARG_BASE)
        drop.assert_called_once_with(ARG_BASE, "demo_cible")
        suite.assert_not_called()


class TestMain(_Dossier):
    """« main » : l'image par défaut, l'archive vérifiée tôt, le mot de
    passe maître lu dans la configuration d'Odoo, et le « rien à faire »."""

    def setUp(self):
        super().setUp()
        ancien = os.getcwd()
        os.chdir(self.dossier)
        self.addCleanup(os.chdir, ancien)
        self.ecrire(".odoo-version", "18.0")
        self.poser(mock.patch.dict(os.environ, {}))
        os.environ.pop("MASTER_PWD", None)
        self.config_odoo = None
        self.poser(
            mock.patch.object(db_restore, "chemin_config", lambda: self.config_odoo)
        )
        self.cible = self.poser(mock.patch.object(db_restore, "restaurer_cible"))
        self.vider = self.poser(mock.patch.object(db_restore, "vider_caches"))
        self.acces = self.poser(
            mock.patch.object(db_restore, "acces_image", return_value=None)
        )
        self.demande = self.poser(mock.patch.object(db_restore, "ask_master_password"))
        self.sortie = self.sortie_muette()

    def ecrire(self, nom, texte):
        chemin = os.path.join(self.dossier, nom)
        with open(chemin, "w") as fichier:
            fichier.write(texte)
        return chemin

    def configurer(self, texte):
        self.config_odoo = self.ecrire("config.conf", texte)

    def lancer(self, *options):
        with mock.patch.object(sys, "argv", ["db_restore.py", *options]):
            db_restore.main()

    def config_passee(self):
        return self.cible.call_args.args[0]

    def test_l_image_par_defaut_suit_la_version_d_odoo(self):
        self.lancer("-d", "demo_cible")
        self.cible.assert_called_once()
        config, arg_base = self.cible.call_args.args
        self.assertEqual(config.image, "odoo18.0_base")
        self.assertEqual(config.database, "demo_cible")
        self.assertEqual(arg_base, ARG_BASE)

    def test_une_version_terminee_par_un_saut_de_ligne_donne_la_meme_image(
        self,
    ):
        """« main » retire le saut de ligne de « .odoo-version ». Un fichier
        qui se termine par « \\n » — ce qu'écrit un éditeur — donnerait sinon
        l'image « odoo18.0\\n_base », qu'aucune archive ne porte.
        « lire_version » d'odoo_db_legacy fait le même « strip »."""
        self.ecrire(".odoo-version", "18.0\n")
        self.lancer("-d", "demo_cible")
        self.assertEqual(self.config_passee().image, "odoo18.0_base")

    def test_une_image_donnee_n_est_pas_remplacee(self):
        os.remove(".odoo-version")
        self.lancer("-d", "demo_cible", "--image", "demo_image")
        self.assertEqual(self.config_passee().image, "demo_image")

    def test_sans_cache_l_archive_refusee_arrete_avant_le_mot_de_passe(self):
        self.acces.return_value = "❌ refus de démonstration"
        self.configurer("[options]\nadmin_passwd = secret_demo\n")
        with self.assertRaises(SystemExit) as fin:
            self.lancer("-d", "demo_cible", "--ignore_cache")
        self.assertEqual(fin.exception.code, 1)
        self.assertIn("refus de démonstration", self.sortie.getvalue())
        self.acces.assert_called_once_with("odoo18.0_base")
        self.demande.assert_not_called()
        self.cible.assert_not_called()

    def test_une_image_par_chemin_est_verifiee_aussi(self):
        self.lancer("-d", "demo_cible", "--image", "demo_dossier/demo_image")
        self.acces.assert_called_once_with("demo_dossier/demo_image")

    def test_avec_cache_l_archive_n_est_pas_verifiee_d_avance(self):
        self.lancer("-d", "demo_cible", "--image", "demo_image")
        self.acces.assert_not_called()
        self.cible.assert_called_once()

    def test_un_mot_de_passe_maitre_passe_aux_enfants_par_l_environnement(
        self,
    ):
        self.configurer("[options]\nadmin_passwd = secret_demo\n")
        self.demande.return_value = "mdp_demo"
        self.lancer("-d", "demo_cible")
        self.demande.assert_called_once_with(ARG_BASE)
        self.assertEqual(os.environ["MASTER_PWD"], "mdp_demo")
        # Jamais dans la commande de base que reçoivent les appels suivants.
        self.assertEqual(self.cible.call_args.args[1], ARG_BASE)

    def test_un_mot_de_passe_abandonne_annule_tout(self):
        self.configurer("[options]\nadmin_passwd = secret_demo\n")
        self.demande.return_value = None
        with (
            self.assertLogs(db_restore._logger, logging.ERROR),
            self.assertRaises(SystemExit) as fin,
        ):
            self.lancer("-d", "demo_cible")
        self.assertEqual(fin.exception.code, 1)
        self.assertNotIn("MASTER_PWD", os.environ)
        self.cible.assert_not_called()

    def test_un_master_pwd_exporte_et_accepte_n_est_pas_redemande(self):
        """Un script parent qui a déjà le mot de passe le passe par
        l'environnement ; refusé, la question revient comme sans lui."""
        self.configurer("[options]\nadmin_passwd = secret_demo\n")
        os.environ["MASTER_PWD"] = "mdp_demo_exporte"
        with mock.patch.object(
            db_restore, "probe_master_password", return_value=(True, "")
        ) as sonde:
            self.lancer("-d", "demo_cible")
        self.assertEqual(sonde.call_args.args, (ARG_BASE, "mdp_demo_exporte"))
        self.demande.assert_not_called()
        self.cible.assert_called_once()
        self.demande.return_value = "mdp_demo_saisi"
        with (
            mock.patch.object(
                db_restore,
                "probe_master_password",
                return_value=(False, "AccessDenied"),
            ),
            self.assertLogs(db_restore._logger, logging.WARNING),
        ):
            self.lancer("-d", "demo_cible")
        self.demande.assert_called_once_with(ARG_BASE)
        self.assertEqual(os.environ["MASTER_PWD"], "mdp_demo_saisi")

    def test_le_mot_de_passe_par_defaut_n_est_pas_demande(self):
        self.configurer("[options]\nadmin_passwd = admin\n")
        with self.assertLogs(db_restore._logger, logging.INFO) as journal:
            self.lancer("-d", "demo_cible")
        self.demande.assert_not_called()
        self.assertIn("No master password needed", journal.output[0])
        self.cible.assert_called_once()

    def test_une_configuration_sans_admin_passwd_n_arrete_pas_main(self):
        """Une configuration qui ne porte pas « admin_passwd » — Odoo prend
        alors « admin » — ne demande pas de mot de passe maître et ne lève
        pas « NoOptionError » avant la restauration. « pg_connexion.options »
        traite de même l'absence comme une valeur vide."""
        self.configurer("[options]\ndb_host = demo.invalid\n")
        try:
            self.lancer("-d", "demo_cible")
        except configparser.Error as erreur:
            self.fail(f"main lève {type(erreur).__name__}")
        self.demande.assert_not_called()
        self.cible.assert_called_once()

    def test_une_configuration_sans_section_options_n_arrete_pas_main(self):
        self.configurer("[autre]\ndemo = 1\n")
        try:
            self.lancer("-d", "demo_cible")
        except configparser.Error as erreur:
            self.fail(f"main lève {type(erreur).__name__}")
        self.demande.assert_not_called()
        self.cible.assert_called_once()

    def test_clean_cache_seul_vide_les_caches_sans_cible(self):
        self.lancer("--clean_cache")
        self.vider.assert_called_once_with(ARG_BASE)
        self.cible.assert_not_called()
        self.assertNotIn("Nothing to do", self.sortie.getvalue())

    def test_sans_option_rien_n_est_fait_et_c_est_dit(self):
        self.lancer()
        self.vider.assert_not_called()
        self.cible.assert_not_called()
        self.assertIn("Nothing to do.", self.sortie.getvalue())

    def test_les_options_arrivent_a_la_cible(self):
        self.lancer("-d", "demo_cible", "--only_drop", "--neutralize", "--ignore_cache")
        config = self.config_passee()
        self.assertTrue(config.only_drop)
        self.assertTrue(config.neutralize)
        self.assertTrue(config.ignore_cache)
        self.assertFalse(config.clean_cache)


if __name__ == "__main__":
    unittest.main()
