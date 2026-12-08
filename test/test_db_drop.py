#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""db_drop.py : les contrôles avant la suppression, la confirmation, la
suppression par Odoo et sa vérification.

Rien n'est lancé : « interroger » (psql), « base_existe »,
« supprimer_base » (odoo_bin.sh), le mot de passe maître, le terminal et
la question sont bouchonnés. Les noms de bases sont inventés
(« demo_… »).
"""

import io
import os
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))

from script.database import db_drop  # noqa: E402
from script.todo import todo_i18n  # noqa: E402


def config(*noms, if_exists=False, yes=False, force=False):
    return SimpleNamespace(names=list(noms), if_exists=if_exists, yes=yes, force=force)


class _Cas(unittest.TestCase):
    def setUp(self):
        self.poser(mock.patch.object(todo_i18n, "_current_lang", "en"))
        self.sortie = self.poser(mock.patch("sys.stdout", new_callable=io.StringIO))

    def poser(self, patch):
        valeur = patch.start()
        self.addCleanup(patch.stop)
        return valeur

    def base(self, existe=True, connexions=0):
        """Chaque nom existe (ou non) et porte `connexions` sessions."""
        self.existe = self.poser(
            mock.patch.object(db_drop.db_restore, "base_existe", return_value=existe)
        )
        self.connexions = self.poser(
            mock.patch.object(db_drop, "connexions_ouvertes", return_value=connexions)
        )


class TestConnexionsOuvertes(_Cas):
    def test_le_nom_passe_en_variable_jamais_dans_la_requete(self):
        with mock.patch.object(
            db_drop.db_restore, "interroger", return_value="3"
        ) as interroger:
            self.assertEqual(db_drop.connexions_ouvertes("demo_x'; drop"), 3)
        base, sql = interroger.call_args.args
        self.assertEqual(base, "postgres")
        self.assertNotIn("demo_x", sql)
        self.assertIn(":'nom'", sql)
        self.assertIn("pg_backend_pid()", sql)
        self.assertEqual(interroger.call_args.kwargs, {"nom": "demo_x'; drop"})

    def test_sans_reponse_ou_reponse_illisible_rend_none(self):
        for reponse in (None, "", "oups"):
            with mock.patch.object(
                db_drop.db_restore, "interroger", return_value=reponse
            ):
                self.assertIsNone(db_drop.connexions_ouvertes("demo_x"))


class TestControler(_Cas):
    def test_une_base_libre_est_retenue(self):
        self.base()
        self.assertEqual(db_drop.controler(config("demo_a")), (["demo_a"], None))

    def test_une_base_absente_est_une_erreur_sans_if_exists(self):
        self.base(existe=False)
        self.assertEqual(db_drop.controler(config("demo_a")), ([], 1))
        self.assertIn("--if-exists", self.sortie.getvalue())

    def test_une_base_absente_est_sautee_avec_if_exists(self):
        self.base(existe=False)
        noms, code = db_drop.controler(config("demo_a", if_exists=True))
        self.assertEqual((noms, code), ([], None))
        self.assertIn("nothing to do", self.sortie.getvalue())
        self.connexions.assert_not_called()

    def test_postgresql_muet_est_un_echec(self):
        self.base(existe=None)
        self.assertEqual(db_drop.controler(config("demo_a")), ([], 1))
        self.base(connexions=None)
        self.assertEqual(db_drop.controler(config("demo_a")), ([], 1))

    def test_une_base_servie_est_refusee_et_le_refus_dit_quoi_faire(self):
        self.base(connexions=2)
        self.assertEqual(db_drop.controler(config("demo_a", "demo_b")), ([], 2))
        texte = self.sortie.getvalue()
        self.assertIn("2 session(s)", texte)
        self.assertIn("stop the instance", texte)
        self.assertIn("--force", texte)
        # Le premier refus arrête tout : le second nom n'est pas lu.
        self.assertEqual(self.existe.call_count, 1)

    def test_force_retient_une_base_servie_et_le_dit(self):
        self.base(connexions=2)
        noms, code = db_drop.controler(config("demo_a", force=True))
        self.assertEqual((noms, code), (["demo_a"], None))
        self.assertIn("terminated by --force", self.sortie.getvalue())


class TestConfirmer(_Cas):
    def test_yes_ne_demande_rien(self):
        with mock.patch.object(db_drop.auto_ask, "ask") as ask:
            self.assertTrue(db_drop.confirmer(config("demo_a", yes=True), ["demo_a"]))
        ask.assert_not_called()

    def test_sans_terminal_le_refus_imprime_la_commande_a_taper(self):
        with (
            mock.patch.object(db_drop, "est_terminal", return_value=False),
            mock.patch.object(db_drop.auto_ask, "ask") as ask,
        ):
            accepte = db_drop.confirmer(
                config("demo_a", "demo b", if_exists=True, force=True),
                ["demo_a"],
            )
        self.assertFalse(accepte)
        ask.assert_not_called()
        self.assertIn(
            "./script/database/db_drop.py demo_a 'demo b' --if-exists --force --yes",
            self.sortie.getvalue(),
        )

    def test_au_terminal_seul_un_oui_confirme_et_le_defaut_est_non(self):
        for reponse, attendu in (("y", True), ("oui", True), ("n", False), ("", False)):
            with (
                mock.patch.object(db_drop, "est_terminal", return_value=True),
                mock.patch.object(db_drop.auto_ask, "ask", return_value=reponse) as ask,
            ):
                self.assertEqual(
                    db_drop.confirmer(config("demo_a"), ["demo_a"]), attendu, reponse
                )
            self.assertEqual(ask.call_args.kwargs, {"default": "n"})
            self.assertIn("demo_a", ask.call_args.args[0])

    def test_une_entree_fermee_ne_confirme_pas(self):
        with (
            mock.patch.object(db_drop, "est_terminal", return_value=True),
            mock.patch.object(db_drop.auto_ask, "ask", side_effect=EOFError),
        ):
            self.assertFalse(db_drop.confirmer(config("demo_a"), ["demo_a"]))


class TestSupprimer(_Cas):
    def lancer(self, commande_ok=True, existe_apres=False):
        with (
            mock.patch.object(
                db_drop.db_restore, "supprimer_base", return_value=commande_ok
            ) as supprimer,
            mock.patch.object(
                db_drop.db_restore, "base_existe", return_value=existe_apres
            ),
        ):
            fait = db_drop.supprimer("demo_a")
        return fait, supprimer

    def test_la_suppression_passe_par_odoo_bin_et_est_verifiee(self):
        fait, supprimer = self.lancer()
        self.assertTrue(fait)
        supprimer.assert_called_once_with("./odoo_bin.sh db", "demo_a")
        self.assertIn("demo_a dropped", self.sortie.getvalue())

    def test_une_commande_en_echec_est_un_echec(self):
        self.assertFalse(self.lancer(commande_ok=False)[0])

    def test_une_base_restee_est_un_echec_malgre_le_code_zero(self):
        fait, _ = self.lancer(existe_apres=True)
        self.assertFalse(fait)
        self.assertIn("still exists", self.sortie.getvalue())

    def test_une_verification_sans_reponse_est_un_echec(self):
        fait, _ = self.lancer(existe_apres=None)
        self.assertFalse(fait)
        self.assertIn("not verified", self.sortie.getvalue())


class TestMotDePasseMaitre(_Cas):
    """MASTER_PWD exporté, question au terminal, refus sans terminal : le
    chemin qu'emprunte « db_drop.py --yes » lancé par un autre script."""

    def setUp(self):
        super().setUp()
        self.poser(mock.patch.dict(os.environ, {}))
        os.environ.pop("MASTER_PWD", None)
        self.requis = self.poser(
            mock.patch.object(
                db_drop.db_restore, "mot_de_passe_maitre_requis", return_value=True
            )
        )
        self.sonde = self.poser(
            mock.patch.object(
                db_drop.db_restore,
                "probe_master_password",
                return_value=(False, "AccessDenied"),
            )
        )
        self.demande = self.poser(
            mock.patch.object(db_drop.db_restore, "ask_master_password")
        )
        self.terminal = self.poser(
            mock.patch.object(db_drop, "est_terminal", return_value=True)
        )

    def obtenir(self):
        return db_drop.mot_de_passe_maitre("Annonce demo_a.", "demo commande --yes")

    def test_admin_ne_demande_rien(self):
        self.requis.return_value = False
        self.assertIsNone(self.obtenir())
        self.sonde.assert_not_called()
        self.demande.assert_not_called()

    def test_un_master_pwd_exporte_et_accepte_sert_sans_question(self):
        os.environ["MASTER_PWD"] = "mdp_demo_exporte"
        self.sonde.return_value = (True, "")
        self.terminal.return_value = False
        self.assertIsNone(self.obtenir())
        self.assertEqual(self.sonde.call_args.args[1], "mdp_demo_exporte")
        self.demande.assert_not_called()

    def test_sans_terminal_le_refus_imprime_les_commandes_sans_question(self):
        os.environ["MASTER_PWD"] = "mdp_demo_refuse"
        self.terminal.return_value = False
        with self.assertLogs(db_drop.db_restore._logger, "WARNING"):
            self.assertEqual(self.obtenir(), 2)
        self.demande.assert_not_called()
        texte = self.sortie.getvalue()
        self.assertIn("read -rs MASTER_PWD && export MASTER_PWD", texte)
        self.assertIn("demo commande --yes", texte)

    def test_au_terminal_l_annonce_precede_la_question(self):
        self.demande.return_value = "mdp_demo_saisi"
        self.assertIsNone(self.obtenir())
        self.assertIn("Annonce demo_a.", self.sortie.getvalue())
        self.assertEqual(os.environ["MASTER_PWD"], "mdp_demo_saisi")

    def test_une_question_sans_reponse_est_un_echec_sans_trace(self):
        for effet in (EOFError, [None]):
            with self.subTest(effet=effet):
                self.demande.side_effect = effet
                self.assertEqual(self.obtenir(), 1)
                self.assertNotIn("MASTER_PWD", os.environ)


class TestMain(_Cas):
    def setUp(self):
        super().setUp()
        self.poser(mock.patch.object(db_drop.os, "chdir"))
        self.mdp = self.poser(
            mock.patch.object(db_drop, "mot_de_passe_maitre", return_value=None)
        )
        self.supprimer = self.poser(
            mock.patch.object(db_drop, "supprimer", return_value=True)
        )

    def test_tout_est_controle_avant_la_premiere_suppression(self):
        self.base()
        self.connexions.side_effect = [0, 1]
        code = db_drop.main(["demo_a", "demo_b", "--yes"])
        self.assertEqual(code, 2)
        self.supprimer.assert_not_called()
        self.mdp.assert_not_called()

    def test_le_chemin_heureux_supprime_chaque_nom(self):
        self.base()
        self.assertEqual(db_drop.main(["demo_a", "demo_b", "--yes"]), 0)
        self.assertEqual(
            [appel.args[0] for appel in self.supprimer.call_args_list],
            ["demo_a", "demo_b"],
        )
        annonce, commande = self.mdp.call_args.args
        self.assertIn("to drop demo_a, demo_b", annonce)
        self.assertEqual(commande, "./script/database/db_drop.py demo_a demo_b --yes")

    def test_un_refus_de_confirmation_ne_supprime_rien(self):
        self.base()
        with mock.patch.object(db_drop, "confirmer", return_value=False):
            self.assertEqual(db_drop.main(["demo_a"]), 2)
        self.supprimer.assert_not_called()
        self.assertIn("Nothing dropped", self.sortie.getvalue())

    def test_un_mot_de_passe_maitre_abandonne_ne_supprime_rien(self):
        self.base()
        for code in (1, 2):
            with self.subTest(code=code):
                self.mdp.return_value = code
                self.assertEqual(db_drop.main(["demo_a", "--yes"]), code)
        self.supprimer.assert_not_called()

    def test_un_echec_sur_un_nom_n_arrete_pas_les_suivants(self):
        self.base()
        self.supprimer.side_effect = [False, True]
        self.assertEqual(db_drop.main(["demo_a", "demo_b", "--yes"]), 1)
        self.assertEqual(self.supprimer.call_count, 2)

    def test_rien_a_supprimer_avec_if_exists_rend_zero_sans_question(self):
        self.base(existe=False)
        with mock.patch.object(db_drop, "confirmer") as confirmer:
            self.assertEqual(db_drop.main(["demo_a", "--if-exists"]), 0)
        confirmer.assert_not_called()
        self.supprimer.assert_not_called()


if __name__ == "__main__":
    unittest.main()
