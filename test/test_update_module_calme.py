#!/usr/bin/env python3
# © 2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""update_module : attente d'un site calme avant l'arrêt, `--check-activity`.

Le théâtre est celui de `test_update_module.py` (`FauxSysteme`, `Base`) :
aucun systemctl ni psql réel. La lecture de l'activité
(`postgres.REQUETE_ACTIVITE`) y rend, dans l'ordre, les réponses de
`activite_lectures` : un dict servi en JSON, ou une chaîne, l'erreur d'un
psql en échec ; épuisées, un site calme. `dormir` avance l'horloge du
théâtre : l'attente maximale se joue sans attendre.

Les messages attendus passent par `t()` : les tests valent dans les deux
langues. Les noms sont inventés.
"""

import contextlib
import io
import json
import os
import sys
import unittest
from unittest import mock

sys.path.append(os.path.normpath(os.path.join(os.path.dirname(__file__), "..")))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from profil_isole import profil_isole, tearDownModule  # noqa: E402,F401
from test_update_module import (  # noqa: E402
    ACTIVITE_CALME,
    ACTIVITE_RECENTE,
    ACTIVITE_REQUETE,
    Base,
    ecrire,
)

from script.lib_ops import postgres, profil, report  # noqa: E402
from script.odoo import update_module as um  # noqa: E402

t = um.t

# Une erreur de psql inventée.
REFUS_PSQL = "psql: error: connection refused"


def setUpModule():
    profil_isole()


def occupe_requete():
    return t(
        "{count} session(s) on {database} running a query or holding a transaction open"
    ).format(count=1, database="demo_db")


def occupe_recent():
    return t(
        "{count} session(s) of the role {role} ended a transaction in the"
        " last {seconds} s"
    ).format(count=2, role="demo", seconds=postgres.FENETRE_ACTIVITE)


def occupe_cachees(nombre):
    return t(
        "{count} session(s) of other roles whose state this role cannot"
        " read: counted as busy"
    ).format(count=nombre)


class BaseCalme(Base):
    def lancer_sans_module(self, *options):
        """`main` sans `--module` : `--check-activity` ou un geste."""
        argv = ["--log-dir", self.journaux]
        argv += ["--backup-dest", self.dest, "--state-dir", self.etat]
        argv += ["--service", "erplibre_demo"] + list(options)
        sortie, erreurs = io.StringIO(), io.StringIO()
        rapport = report.Rapport(flux=sortie, erreurs=erreurs, couleur=False)
        with (
            contextlib.redirect_stdout(sortie),
            contextlib.redirect_stderr(erreurs),
        ):
            code = um.main(argv, self.systeme, rapport)
        self.sortie, self.erreurs = sortie.getvalue(), erreurs.getvalue()
        return code

    def assertRienArrete(self):
        self.assertFalse(self.a_appele("systemctl stop"))
        self.assertFalse(self.a_appele("backup "))
        self.assertFalse(self.a_appele("odoo "))
        self.assertEqual(self.systeme.etat, "active")


class TestAttenteAvantArret(BaseCalme):
    def test_site_calme_une_lecture_avant_l_arret(self):
        self.assertEqual(self.lancer(), um.CODE_OK, self.sortie)
        self.assertEqual(self.systeme.lectures_activite, 1)
        self.assertLess(self.rang("activite"), self.rang("systemctl stop"))
        self.assertNotIn(um.INTERVALLE_CALME, self.systeme.dormi)
        self.assertIn(
            t(
                "Quiet site: no query, open transaction or recent"
                " transaction on {database}."
            ).format(database="demo_db"),
            self.sortie,
        )

    def test_lecture_seule_sous_le_compte_de_l_unite(self):
        self.systeme.proprietes["User"] = "svc"
        vus = []
        requete = self.systeme.requete

        def noter(argv, env, delai=60):
            if argv[-1] == postgres.REQUETE_ACTIVITE:
                vus.append((list(argv), dict(env)))
            return requete(argv, env, delai)

        with mock.patch.object(self.systeme, "requete", noter):
            self.assertEqual(self.lancer("--no-backup"), um.CODE_OK)
        self.assertEqual(len(vus), 1)
        argv, env = vus[0]
        self.assertEqual(argv[:4], ["runuser", "-u", "svc", "--"])
        self.assertIn("default_transaction_read_only=on", env["PGOPTIONS"])

    def test_occupe_puis_calme(self):
        self.systeme.activite_lectures = [
            ACTIVITE_REQUETE,
            ACTIVITE_RECENTE,
            ACTIVITE_CALME,
        ]
        self.assertEqual(self.lancer(), um.CODE_OK, self.sortie)
        self.assertEqual(self.systeme.lectures_activite, 3)
        self.assertEqual(
            self.systeme.dormi[:2], [um.INTERVALLE_CALME, um.INTERVALLE_CALME]
        )
        self.assertLess(self.rang("activite"), self.rang("systemctl stop"))
        self.assertIn(occupe_requete(), self.sortie)
        self.assertIn(occupe_recent(), self.sortie)
        # La durée de l'attente rejoint celles des phases.
        self.assertIn(
            t("quiet wait {duration}").format(
                duration=um.duree_lisible(2 * um.INTERVALLE_CALME)
            ),
            self.sortie,
        )

    def test_raisons_inchangees_ecrites_une_fois(self):
        self.systeme.activite_lectures = [ACTIVITE_REQUETE] * 3
        self.assertEqual(self.lancer(), um.CODE_OK)
        self.assertEqual(self.sortie.count(occupe_requete()), 1)

    def test_toujours_occupe_refuse_sans_rien_arreter(self):
        self.systeme.activite_lectures = [ACTIVITE_REQUETE] * 20
        self.assertEqual(self.lancer("--wait-quiet", "30"), um.CODE_REFUS)
        self.assertRienArrete()
        # Lectures à 0, 10, 20 et 30 s : la dernière tombe sur la limite.
        self.assertEqual(self.systeme.lectures_activite, 4)
        self.assertEqual(sum(self.systeme.dormi), 30)
        self.assertIn(
            t(
                "The site is still busy after {seconds} s: nothing was"
                " stopped. Run again later, raise --wait-quiet, or --force."
            ).format(seconds=30),
            self.sortie,
        )
        self.assertIn(
            t("Busy site: {reason}").format(reason=occupe_requete()),
            self.sortie,
        )
        self.assertIn("pid 4242", self.sortie)
        # Le verrou de la base est rendu.
        self.assertTrue(self.systeme._verrou_libre())

    def test_derniere_attente_raccourcie_a_la_limite(self):
        self.systeme.activite_lectures = [ACTIVITE_REQUETE] * 20
        self.assertEqual(self.lancer("--wait-quiet", "25"), um.CODE_REFUS)
        self.assertEqual(self.systeme.dormi, [10, 10, 5])

    def test_zero_une_seule_lecture(self):
        self.systeme.activite_lectures = [ACTIVITE_RECENTE]
        self.assertEqual(self.lancer("--wait-quiet", "0"), um.CODE_REFUS)
        self.assertEqual(self.systeme.lectures_activite, 1)
        self.assertEqual(self.systeme.dormi, [])
        self.assertRienArrete()

    def test_illisible_compte_occupe(self):
        self.systeme.activite_lectures = [REFUS_PSQL] * 20
        self.assertEqual(self.lancer("--wait-quiet", "20"), um.CODE_REFUS)
        self.assertRienArrete()
        self.assertEqual(self.systeme.lectures_activite, 3)
        self.assertIn(
            t(
                "PostgreSQL activity of {database} unreadable ({reason}):"
                " counted as busy."
            ).format(database="demo_db", reason=REFUS_PSQL),
            self.sortie,
        )

    def test_illisible_puis_calme(self):
        self.systeme.activite_lectures = [REFUS_PSQL, ACTIVITE_CALME]
        self.assertEqual(self.lancer(), um.CODE_OK)
        self.assertEqual(self.systeme.lectures_activite, 2)

    def test_reponse_d_une_autre_forme_compte_occupee(self):
        for reponse in (
            {"role": "demo"},
            # Un seul compte manquant suffit : il ne vaut pas 0.
            {"role": "demo", "active": None, "hidden": 0},
            {"role": "demo", "active": None, "recent": 0},
            {"role": "demo", "active": "x", "recent": 0, "hidden": 0},
            {"role": "demo", "active": None, "recent": "2", "hidden": 0},
            {"role": "demo", "active": None, "recent": True, "hidden": 0},
            {"role": "demo", "active": None, "recent": -1, "hidden": 0},
            {"role": "demo", "active": [1], "recent": 0, "hidden": 0},
        ):
            with self.subTest(reponse=reponse):
                self.systeme = type(self.systeme)(self.wd, self.verrous)
                self.systeme.activite_lectures = [reponse]
                self.assertEqual(self.lancer("--wait-quiet", "0"), um.CODE_REFUS)
                self.assertIn(
                    t(
                        "PostgreSQL activity of {database} unreadable"
                        " ({reason}): counted as busy."
                    ).format(database="demo_db", reason=t("unexpected answer")),
                    self.sortie,
                )
                self.assertRienArrete()

    def test_force_passe_outre_a_la_fin_de_l_attente(self):
        self.systeme.activite_lectures = [ACTIVITE_REQUETE] * 20
        self.assertEqual(self.lancer("--wait-quiet", "10", "--force"), um.CODE_OK)
        self.assertEqual(self.systeme.lectures_activite, 2)
        self.assertLess(self.rang("activite"), self.rang("systemctl stop"))
        self.assertIn(
            t("--force: the site is still busy after {seconds} s; going on.").format(
                seconds=10
            ),
            self.sortie,
        )

    def test_sessions_cachees_comptent_occupees(self):
        # L'état d'une session d'un autre rôle ne se lit pas : occupé.
        self.systeme.activite_lectures = [dict(ACTIVITE_CALME, hidden=3)] * 5
        self.assertEqual(self.lancer("--wait-quiet", "0"), um.CODE_REFUS)
        self.assertRienArrete()
        self.assertIn(
            t("Busy site: {reason}").format(reason=occupe_cachees(3)),
            self.sortie,
        )

    def test_sessions_cachees_puis_calme(self):
        self.systeme.activite_lectures = [
            dict(ACTIVITE_CALME, hidden=1),
            ACTIVITE_CALME,
        ]
        self.assertEqual(self.lancer(), um.CODE_OK, self.sortie)
        self.assertEqual(self.systeme.lectures_activite, 2)
        self.assertLess(self.rang("activite"), self.rang("systemctl stop"))

    def test_unite_arretee_pendant_l_attente_rien_n_est_relance(self):
        self.systeme.activite_lectures = [ACTIVITE_REQUETE, ACTIVITE_CALME]
        systeme = self.systeme

        def arreter_par_un_autre(secondes):
            systeme.dormi.append(secondes)
            systeme.etat = "inactive"

        with mock.patch.object(systeme, "dormir", arreter_par_un_autre):
            self.assertEqual(self.lancer(), um.CODE_REFUS)
        self.assertFalse(self.a_appele("systemctl stop"))
        self.assertFalse(self.a_appele("systemctl start"))
        self.assertFalse(self.a_appele("odoo "))
        self.assertEqual(systeme.etat, "inactive")
        self.assertIn(
            t(
                "{unit} changed state during the wait ({state}): nothing was stopped."
            ).format(unit="erplibre_demo.service", state="inactive"),
            self.erreurs,
        )
        self.assertTrue(systeme._verrou_libre())

    def test_etat_illisible_apres_l_attente_rien_n_est_arrete(self):
        self.systeme.reponses_etat = [
            (0, "ActiveState=active\n"),
            (124, "timeout"),
        ]
        self.assertEqual(self.lancer(), um.CODE_REFUS)
        self.assertEqual(self.systeme.lectures_activite, 1)
        self.assertRienArrete()
        self.assertFalse(self.a_appele("systemctl start"))

    def test_unite_arretee_sans_attente(self):
        self.systeme.etat = "inactive"
        self.systeme.activite_lectures = [ACTIVITE_REQUETE] * 5
        self.assertEqual(self.lancer(), um.CODE_OK)
        self.assertEqual(self.systeme.lectures_activite, 0)

    def test_relance_seule_attend_aussi(self):
        self.systeme.activite_lectures = [ACTIVITE_REQUETE] * 5
        ecrire(os.path.join(self.wd, "odoo_bin.sh"), "#!/bin/bash\n")
        self.assertEqual(
            self.lancer_sans_module("--restart-only", "--wait-quiet", "0"),
            um.CODE_REFUS,
        )
        self.assertFalse(self.a_appele("systemctl stop"))
        self.assertEqual(self.systeme.etat, "active")

    def test_liste_des_applications_sans_lecture(self):
        ecrire(os.path.join(self.wd, "odoo_bin.sh"), "#!/bin/bash\n")
        self.systeme.activite_lectures = [ACTIVITE_REQUETE] * 5
        self.assertEqual(
            self.lancer_sans_module("--update-list"), um.CODE_OK, self.sortie
        )
        self.assertEqual(self.systeme.lectures_activite, 0)

    def test_simulation_de_la_liste_sans_lecture(self):
        self.systeme.euid_valeur = 1000
        ecrire(os.path.join(self.wd, "odoo_bin.sh"), "#!/bin/bash\n")
        self.systeme.activite_lectures = [ACTIVITE_REQUETE] * 5
        self.assertEqual(
            self.lancer_sans_module("--update-list", "--dry-run"),
            um.CODE_OK,
            self.sortie,
        )
        self.assertEqual(self.systeme.lectures_activite, 0)
        self.assertNotIn(t("Busy site: {reason}").format(reason=""), self.sortie)
        self.assertRienArrete()

    def test_ctrl_c_pendant_l_attente(self):
        self.systeme.activite_lectures = [ACTIVITE_REQUETE] * 5
        with mock.patch.object(self.systeme, "dormir", side_effect=KeyboardInterrupt):
            self.assertEqual(self.lancer(), um.CODE_INTERROMPU)
        self.assertRienArrete()
        self.assertIn(t("Interrupted while waiting: nothing was stopped."), self.sortie)
        self.assertTrue(self.systeme._verrou_libre())

    def test_simulation_montre_une_lecture_sans_attendre(self):
        self.systeme.euid_valeur = 1000
        self.systeme.activite_lectures = [ACTIVITE_REQUETE] * 5
        self.assertEqual(self.lancer("--dry-run"), um.CODE_OK)
        self.assertEqual(self.systeme.lectures_activite, 1)
        self.assertEqual(self.systeme.dormi, [])
        self.assertRienArrete()
        self.assertIn(
            t("Busy site: {reason}").format(reason=occupe_requete()),
            self.sortie,
        )
        self.assertIn(
            t("wait for a quiet site on {database}, {seconds} s at most").format(
                database="demo_db", seconds=um.DELAI_CALME
            ),
            self.sortie,
        )

    def test_simulation_d_un_autre_compte_ne_dit_pas_occupe(self):
        # Le menu simule sous le compte courant, ni root ni celui de
        # l'unité : rien ne se lit, et rien n'est dit occupé.
        self.systeme.euid_valeur = 1000
        self.systeme.proprietes["User"] = "svc"
        self.assertEqual(self.lancer("--dry-run"), um.CODE_OK, self.sortie)
        self.assertEqual(self.systeme.lectures_activite, 0)
        self.assertNotIn(t("Busy site: {reason}").format(reason=""), self.sortie)
        self.assertIn(
            t(
                "Site activity: not read in simulation (requires sudo); the"
                " real run waits for a quiet site."
            ),
            self.sortie,
        )
        self.assertRienArrete()


class TestControleActivite(BaseCalme):
    def test_calme_code_0(self):
        self.assertEqual(self.lancer_sans_module("--check-activity"), um.CODE_OK)
        self.assertEqual(self.systeme.lectures_activite, 1)
        self.assertRienArrete()
        self.assertFalse(os.path.exists(self.journaux))
        self.assertIn(
            t("site activity check: one read-only reading, nothing stopped"),
            self.sortie,
        )

    def test_occupe_code_3(self):
        self.systeme.activite_lectures = [ACTIVITE_REQUETE]
        self.assertEqual(self.lancer_sans_module("--check-activity"), um.CODE_OCCUPE)
        self.assertEqual(self.systeme.lectures_activite, 1)
        self.assertEqual(self.systeme.dormi, [])
        self.assertRienArrete()
        self.assertIn(occupe_requete(), self.sortie)

    def test_sessions_cachees_code_3(self):
        self.systeme.activite_lectures = [dict(ACTIVITE_CALME, hidden=2)]
        self.assertEqual(self.lancer_sans_module("--check-activity"), um.CODE_OCCUPE)
        self.assertIn(occupe_cachees(2), self.sortie)

    def test_illisible_code_3(self):
        self.systeme.activite_lectures = [REFUS_PSQL]
        self.assertEqual(self.lancer_sans_module("--check-activity"), um.CODE_OCCUPE)
        self.assertRienArrete()

    def test_sans_root_pour_le_compte_de_l_unite(self):
        # Le compte courant est celui de l'unité : ni root ni verrou.
        self.systeme.euid_valeur = 1000
        verrou = mock.Mock(side_effect=AssertionError("verrou"))
        with mock.patch.object(self.systeme, "verrou", verrou):
            self.assertEqual(self.lancer_sans_module("--check-activity"), um.CODE_OK)

    def test_autre_compte_sans_root_code_2(self):
        self.systeme.euid_valeur = 1000
        self.systeme.proprietes["User"] = "svc"
        self.assertEqual(self.lancer_sans_module("--check-activity"), um.CODE_REFUS)
        self.assertEqual(self.systeme.lectures_activite, 0)
        self.assertIn(
            t(
                "Reading the activity of {database} needs the account {user}"
                " or root (sudo)."
            ).format(database="demo_db", user="svc"),
            self.erreurs,
        )

    def test_unite_arretee_lit_quand_meme(self):
        self.systeme.etat = "inactive"
        self.assertEqual(self.lancer_sans_module("--check-activity"), um.CODE_OK)
        self.assertEqual(self.systeme.lectures_activite, 1)


class TestOptions(BaseCalme):
    def refus(self, *argv):
        erreurs = io.StringIO()
        with contextlib.redirect_stderr(erreurs):
            with self.assertRaises(SystemExit) as ctx:
                um.analyser(["--service", "erplibre_demo"] + list(argv))
        return ctx.exception.code, erreurs.getvalue()

    def test_combinaisons_refusees(self):
        for argv, attendu in (
            (["--check-activity", "--module", "base"], "--check-activity"),
            (["--check-activity", "--restart-only"], "--check-activity"),
            (["--check-activity", "--update-list"], "--check-activity"),
            (["--check-activity", "--zip", "/tmp/x.zip"], "--check-activity"),
            (
                ["--check-activity", "--restart-postgresql"],
                "--restart-postgresql",
            ),
            (["--check-activity", "--rollback", "git"], "--rollback"),
            (["--module", "base", "--wait-quiet", "-1"], "--wait-quiet"),
            (["--module", "base", "--wait-quiet", "x"], "--wait-quiet"),
        ):
            with self.subTest(argv=argv):
                code, erreurs = self.refus(*argv)
                self.assertEqual(code, 2)
                self.assertIn(attendu, erreurs)

    def test_defaut_et_zero(self):
        args = um.analyser(["--service", "erplibre_demo", "--module", "base"])
        self.assertEqual(args.wait_quiet, um.DELAI_CALME)
        self.assertFalse(args.check_activity)
        args = um.analyser(
            ["--service", "erplibre_demo", "--module", "base"] + ["--wait-quiet", "0"]
        )
        self.assertEqual(args.wait_quiet, 0)

    def test_check_activity_sans_module(self):
        args = um.analyser(["--service", "erplibre_demo", "--check-activity"])
        self.assertTrue(args.check_activity)
        self.assertEqual(args.modules, [])


class TestProfilCalme(BaseCalme):
    """`wait_quiet` se lit dans le profil ; `--check-activity` jamais, et
    le `rollback` du profil s'écarte devant lui."""

    def setUp(self):
        super().setUp()
        self.profils = os.path.join(self.tmp, "production")
        os.makedirs(self.profils)
        rustine = mock.patch.object(profil, "RACINE_PROFILS", self.profils)
        rustine.start()
        self.addCleanup(rustine.stop)

    def ecrire_profil(self, groupe):
        chemin = os.path.join(self.profils, "erplibre_demo.service.json")
        doc = {"version": 1, "service": "erplibre_demo.service"}
        doc["update_module"] = groupe
        ecrire(chemin, json.dumps(doc))
        os.chmod(chemin, 0o644)

    def test_attente_du_profil(self):
        self.ecrire_profil({"wait_quiet": 0})
        self.systeme.activite_lectures = [ACTIVITE_REQUETE] * 5
        self.assertEqual(self.lancer(), um.CODE_REFUS)
        self.assertEqual(self.systeme.lectures_activite, 1)

    def test_ligne_de_commande_gagne(self):
        self.ecrire_profil({"wait_quiet": 0})
        self.systeme.activite_lectures = [ACTIVITE_REQUETE, ACTIVITE_CALME]
        self.assertEqual(self.lancer("--wait-quiet", "60"), um.CODE_OK)
        self.assertEqual(self.systeme.lectures_activite, 2)

    def test_rollback_du_profil_ecarte(self):
        self.ecrire_profil({"rollback": "git"})
        args = um.analyser(["--service", "erplibre_demo", "--check-activity"])
        self.assertTrue(args.check_activity)
        self.assertEqual(args.rollback, "none")


class TestRequete(unittest.TestCase):
    def test_requete_lecture_et_fenetre(self):
        sql = postgres.REQUETE_ACTIVITE
        actives, reste = sql.split("'recent',")
        recentes, cachees = reste.split("'hidden',")
        # La session de la lecture, toujours `active` pendant qu'elle lit,
        # est écartée de chacun des trois comptes.
        for partie in (actives, recentes, cachees):
            with self.subTest(partie=partie):
                self.assertIn("a.pid <> pg_backend_pid()", partie)
                self.assertIn("a.datname = current_database()", partie)
        self.assertIn("a.state <> 'idle'", actives)
        self.assertIn("a.state IS NOT NULL", actives)
        # Les transactions récentes sont celles du rôle de l'instance.
        self.assertIn("a.usename = current_user", recentes)
        self.assertIn("a.state = 'idle'", recentes)
        self.assertIn("a.state IS NULL", cachees)
        self.assertIn(f"'{postgres.FENETRE_ACTIVITE} seconds'", sql)
        # Aucun texte de requête des autres sessions n'est lu.
        self.assertNotIn("a.query", sql)
        self.assertLess(um.INTERVALLE_CALME, postgres.FENETRE_ACTIVITE)


if __name__ == "__main__":
    unittest.main()
