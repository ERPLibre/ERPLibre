#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)
"""La TUI du lot de migrations, pilotée dans un terminal simulé.

tmux n'est jamais appelé : `tmux_session` est remplacé par des Mock. Le
checkout principal est un dossier temporaire, qui porte ses sauvegardes
(image_db/) et son batch.json ; le catalogue des versions, les ressources de
la machine et l'interrogation du serveur PostgreSQL sont remplacés.
"""

import datetime
import json
import os
import shutil
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

from script.todo import auto_ask, migration_batch
from script.todo import migration_batch_tui as tui
from script.todo import migration_state, tmux_session, todo_i18n
from script.todo.todo_upgrade import TodoUpgrade

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from async_case import AsyncCase  # noqa: E402

VERSIONS = ["13.0", "14.0", "15.0", "16.0", "17.0", "18.0"]
RESSOURCES = {
    "mem_available": 8 * 1024**3,
    "mem_total": 16 * 1024**3,
    "cpus": 4,
    "load1": 0.5,
    "disk_free": 100 * 1024**3,
}


def sauvegarde(chemin, version="12.0"):
    """Un zip de sauvegarde minimal : manifest.json et dump.sql."""
    os.makedirs(os.path.dirname(chemin), exist_ok=True)
    with zipfile.ZipFile(chemin, "w") as zip_ref:
        zip_ref.writestr("manifest.json", json.dumps({"version": version}))
        zip_ref.writestr("dump.sql", "-- vide\n")
    return chemin


class Isolation:
    """Langue anglaise, checkout principal temporaire, rien de réel."""

    def isoler(self):
        self.addCleanup(
            setattr, todo_i18n, "_current_lang", todo_i18n._current_lang
        )
        todo_i18n._current_lang = "en"
        self.racine = tempfile.mkdtemp(prefix="batch_tui_")
        self.addCleanup(shutil.rmtree, self.racine, ignore_errors=True)
        remplacements = [
            (migration_batch, "catalogue_versions", lambda: list(VERSIONS)),
            (migration_batch, "resources", lambda principal=None: RESSOURCES),
            (migration_batch, "active_databases", lambda principal=None: []),
            (
                migration_batch,
                "first_here_allowed",
                lambda principal=None: False,
            ),
            (TodoUpgrade, "existing_databases", staticmethod(lambda n: [])),
            (tui, "first_here_default", lambda: False),
        ]
        for objet, nom, valeur in remplacements:
            patcher = mock.patch.object(objet, nom, valeur)
            patcher.start()
            self.addCleanup(patcher.stop)


class TestFonctionsPures(Isolation, unittest.TestCase):
    def setUp(self):
        self.isoler()

    def test_fallback(self):
        self.assertEqual(tui.fallback({"screen": "prepare"}), {})
        self.assertEqual(
            tui.fallback({"screen": "dashboard", "launch_here": True}),
            {"resume": "c"},
        )
        self.assertIsNone(tui.fallback({"screen": "dashboard"}))

    def test_cli_preset(self):
        self.assertEqual(tui.cli_preset([]), {})
        row = {
            "file": "/x/a.zip",
            "database": "a",
            "target": "18.0",
            "auto": True,
        }
        self.assertEqual(
            tui.cli_preset([row]),
            {
                "file": "/x/a.zip",
                "database": "a",
                "target": "18.0",
                "auto": True,
            },
        )
        self.assertIsNone(tui.cli_preset([row, dict(row)]))

    def test_zip_files(self):
        a = sauvegarde(os.path.join(self.racine, "d", "a.zip"))
        sauvegarde(os.path.join(self.racine, "d", "b.zip"))
        open(os.path.join(self.racine, "d", "notes.txt"), "w").close()
        self.assertEqual(len(tui.zip_files(os.path.join(self.racine, "d"))), 2)
        self.assertEqual(tui.zip_files(a), [a])
        self.assertEqual(tui.zip_files(os.path.join(self.racine, "nope")), [])

    def test_status_cells(self):
        cellules = tui.status_cells(
            {"database": "a"},
            {"status": "failed", "step": "2 - update", "exit_status": 3},
        )
        self.assertEqual(cellules[0], "a")
        self.assertIn("(3)", cellules[1])
        self.assertEqual(cellules[2], "")
        self.assertEqual(cellules[3], "2 - update")
        cellules = tui.status_cells(
            {"database": "a"},
            {"status": "done", "step": None},
            {"start": 0, "end": 4980, "seconds": 4980, "live": False},
        )
        self.assertEqual(cellules[2], "1 h 23 min")
        self.assertEqual(cellules[3], "")

    def test_duration_line(self):
        debut = datetime.datetime(2030, 5, 6, 7, 8, 9).timestamp()
        self.assertEqual(tui.duration_line(None), "")
        ligne = tui.duration_line(
            {"start": debut, "end": debut + 725, "seconds": 725, "live": True}
        )
        self.assertIn("Elapsed: 12 min 05 s", ligne)
        self.assertIn("2030-05-06 07:08:09", ligne)
        ligne = tui.duration_line(
            {
                "start": debut,
                "end": debut + 4980,
                "seconds": 4980,
                "live": False,
            }
        )
        self.assertIn("Duration: 1 h 23 min", ligne)
        self.assertIn("2030-05-06 07:08:09 → 08:31:09", ligne)
        ligne = tui.duration_line(
            {
                "start": debut,
                "end": debut + 86400,
                "seconds": 86400,
                "live": False,
            }
        )
        self.assertIn("→ 2030-05-07 07:08:09", ligne)
        ligne = tui.duration_line(
            {"start": debut, "end": None, "seconds": None, "live": False}
        )
        self.assertNotIn("Duration", ligne)
        self.assertIn("2030-05-06 07:08:09", ligne)


class TestTmuxAbsent(Isolation, unittest.TestCase):
    """L'installation se propose dans le terminal, AVANT Textual."""

    def setUp(self):
        self.isoler()

    def test_refus_retombe_sur_la_ligne_de_commande(self):
        with mock.patch.object(
            tmux_session, "available", return_value=False
        ), mock.patch.object(
            tmux_session, "offer_install", return_value=False
        ) as offre, mock.patch.object(
            tui, "build_app"
        ) as construit, mock.patch(
            "builtins.print"
        ):
            rendu = tui.run(
                {"screen": "prepare"}, ask=lambda q: "n", run_app=False
            )
        offre.assert_called_once()
        construit.assert_not_called()
        self.assertEqual(rendu, {})


class TestPreparer(Isolation, AsyncCase):
    def setUp(self):
        self.isoler()
        self.image_db = os.path.join(self.racine, "image_db")
        self.a = sauvegarde(os.path.join(self.image_db, "alpha.zip"))
        self.b = sauvegarde(os.path.join(self.image_db, "beta.zip"))

    def app(self):
        with mock.patch.object(tmux_session, "available", return_value=True):
            return tui.run(
                {"screen": "prepare"}, run_app=False, principal=self.racine
            )

    async def test_auto_acceptee_avant_coche_les_nouvelles_lignes(self):
        with mock.patch.object(tmux_session, "available", return_value=True):
            app = tui.run(
                {"screen": "prepare", "auto": True},
                run_app=False,
                principal=self.racine,
            )
        async with app.run_test(size=(200, 50)) as pilot:
            ecran = app.screen
            ecran.toggle_file(self.a)
            await pilot.pause()
            self.assertTrue(ecran.rows[0]["auto"])
            self.assertTrue(app.screen.query_one("#row_auto").value)

    async def test_sans_auto_les_lignes_restent_decochees(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            app.screen.toggle_file(self.a)
            await pilot.pause()
            self.assertFalse(app.screen.rows[0]["auto"])

    async def test_les_fichiers_cochés_font_des_lignes(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            ecran = app.screen
            ecran.toggle_file(self.a)
            ecran.toggle_file(self.b)
            await pilot.pause()
            self.assertEqual(len(ecran.rows), 2)
            self.assertEqual(ecran.rows[0]["source"], "12.0")
            self.assertEqual(ecran.rows[0]["target"], "18.0")
            table = app.screen.query_one("#rows")
            self.assertEqual(table.row_count, 2)
            self.assertFalse(app.screen.query_one("#b_launch").disabled)
            # Recocher retire.
            ecran.toggle_file(self.b)
            await pilot.pause()
            self.assertEqual(len(ecran.rows), 1)

    @staticmethod
    async def attendre(pilot, condition, essais=40):
        """L'arbre se relit dans un worker : attendre qu'il ait fini."""
        for _ in range(essais):
            if condition():
                return
            await pilot.pause(0.05)

    async def test_rafraichir_montre_un_zip_depose_apres(self):
        def noms(arbre):
            return {
                str(n.data.path.name)
                for n in arbre.root.children
                if getattr(n, "data", None)
            }

        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            arbre = app.screen.query_one("#tree")
            await pilot.pause(0.3)
            self.assertNotIn("gamma.zip", noms(arbre))
            sauvegarde(os.path.join(self.image_db, "gamma.zip"))
            ecran = app.screen
            ecran.toggle_file(self.a)
            # Cocher redessine l'écran : cliquer après, sur le bouton à sa
            # nouvelle place.
            await pilot.pause(0.2)
            await pilot.click("#b_reload")
            await self.attendre(pilot, lambda: "gamma.zip" in noms(arbre))
            self.assertIn("gamma.zip", noms(arbre))
            # La sauvegarde déjà cochée reste dans le tableau.
            self.assertEqual(len(ecran.rows), 1)
            sauvegarde(os.path.join(self.image_db, "delta.zip"))
            await pilot.press("f5")
            await self.attendre(pilot, lambda: "delta.zip" in noms(arbre))
            self.assertIn("delta.zip", noms(arbre))

    async def test_appliquer_la_cible_a_tous(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            ecran = app.screen
            ecran.toggle_file(self.a)
            ecran.toggle_file(self.b)
            await pilot.pause()
            ecran.query_one("#rows").move_cursor(row=0)
            ecran.rows[0]["target"] = "16.0"
            await pilot.click("#b_apply_all")
            await pilot.pause()
            self.assertEqual([r["target"] for r in ecran.rows], ["16.0"] * 2)

    async def test_un_doublon_de_nom_bloque_le_depart(self):
        app = self.app()
        with mock.patch.object(migration_batch, "launch_all") as lance:
            async with app.run_test(size=(200, 50)) as pilot:
                ecran = app.screen
                ecran.toggle_file(self.a)
                ecran.toggle_file(self.b)
                await pilot.pause()
                ecran.query_one("#rows").move_cursor(row=1)
                await pilot.pause()
                ecran.edit_name(ecran.rows[0]["database"], recompute=True)
                await pilot.pause()
                self.assertTrue(ecran.query_one("#b_launch").disabled)
                self.assertTrue(
                    any("twice" in e for e in ecran.errors), ecran.errors
                )
                ecran.action_launch()
                await pilot.pause()
        lance.assert_not_called()

    async def test_lancer_passe_au_tableau_de_bord(self):
        app = self.app()
        with mock.patch.object(
            migration_batch, "launch_all", return_value=[]
        ) as lance, mock.patch.object(
            migration_batch, "load", return_value=[]
        ):
            async with app.run_test(size=(200, 50)) as pilot:
                app.screen.toggle_file(self.a)
                await pilot.pause()
                await pilot.click("#b_launch")
                await pilot.pause()
                self.assertTrue(app.screen.query("#entries"))
        lance.assert_called_once()
        self.assertFalse(lance.call_args.args[1])

    async def test_continuer_en_cli_rend_les_preréglages(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            app.screen.toggle_file(self.a)
            await pilot.pause()
            await pilot.click("#b_cli")
            await pilot.pause()
        self.assertEqual(app.result["file"], self.a)
        self.assertEqual(app.result["target"], "18.0")
        self.assertIs(app.result["auto"], False)

    def progression_du_principal(self):
        os.makedirs(
            os.path.join(self.racine, "private", "migration"), exist_ok=True
        )
        with open(
            os.path.join(self.racine, migration_state.PROGRESSION), "w"
        ) as fichier:
            json.dump({"migration_file": "/backups/ancienne.zip"}, fichier)

    async def test_cli_sur_une_progression_demande_de_repartir(self):
        """Une progression dans le principal : « Continuer en CLI » se
        confirme, puis repart de zéro (resume « n ») avec ce fichier."""
        self.progression_du_principal()
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            app.screen.toggle_file(self.a)
            await pilot.pause()
            await pilot.click("#b_cli")
            await pilot.pause()
            await pilot.click("#c_yes")
            await pilot.pause()
        self.assertEqual(app.result["file"], self.a)
        self.assertEqual(app.result["resume"], "n")

    async def test_cli_sur_une_progression_refusee_reste_ici(self):
        self.progression_du_principal()
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            app.screen.toggle_file(self.a)
            await pilot.pause()
            await pilot.click("#b_cli")
            await pilot.pause()
            await pilot.click("#c_no")
            await pilot.pause()
            self.assertTrue(app.screen.query("#rows"))
        self.assertIsNone(getattr(app, "result", None))

    async def test_un_nom_tape_sans_entree_est_verifie_au_depart(self):
        """Le nom changé sans Entrée : « Lancer » relit les bases
        existantes, montre l'alerte d'écrasement et ne lance pas."""
        app = self.app()
        with mock.patch.object(
            migration_batch, "launch_all"
        ) as lance, mock.patch.object(
            TodoUpgrade,
            "existing_databases",
            staticmethod(lambda lst: [n for n in lst if "existante" in n]),
        ):
            async with app.run_test(size=(200, 50)) as pilot:
                ecran = app.screen
                ecran.toggle_file(self.a)
                await pilot.pause()
                ecran.edit_name("existante", recompute=False)
                ecran.action_launch()
                await pilot.pause()
                self.assertTrue(ecran.rows[0]["overwrite"])
                self.assertTrue(app.screen.query("#rows"))
        lance.assert_not_called()

    async def test_un_depart_partiel_passe_au_tableau_de_bord(self):
        app = self.app()
        actives = [[], ["alpha"]]

        def actifs(principal=None):
            return actives.pop(0) if actives else ["alpha"]

        with mock.patch.object(
            migration_batch,
            "launch_all",
            side_effect=migration_batch.BatchError("refus"),
        ), mock.patch.object(
            migration_batch, "active_databases", actifs
        ), mock.patch.object(
            migration_batch, "load", return_value=[]
        ):
            async with app.run_test(size=(200, 50)) as pilot:
                app.screen.toggle_file(self.a)
                await pilot.pause()
                app.screen.action_launch()
                await pilot.pause()
                self.assertTrue(app.screen.query("#entries"))

    async def test_annuler_depuis_le_tableau_de_bord_y_revient(self):
        app = self.app()
        with mock.patch.object(migration_batch, "load", return_value=[]):
            async with app.run_test(size=(200, 50)) as pilot:
                app.screen.query_one("#b_dashboard").press()
                await pilot.pause()
                await pilot.click("#b_new")
                await pilot.pause()
                self.assertTrue(app.screen.query("#rows"))
                await pilot.press("escape")
                await pilot.pause()
                self.assertTrue(app.screen.query("#entries"))
                self.assertTrue(app.is_running)


class TestTableauDeBord(Isolation, AsyncCase):
    def setUp(self):
        self.isoler()
        dossier = os.path.join(self.racine, migration_batch.SESSION_DIR)
        os.makedirs(dossier)
        self.entries = []
        for nom in ("alpha", "beta"):
            session = f"mig_{nom}"
            self.entries.append(
                {
                    "session": session,
                    "database": nom,
                    "file": f"/backups/{nom}.zip",
                    "target": "18.0",
                    "auto": False,
                    "here": False,
                    "worktree_name": nom,
                    "worktree": None,
                    "auto_file": os.path.join(dossier, f"{session}.auto"),
                    "prompt_file": os.path.join(
                        dossier, f"{session}.prompt.json"
                    ),
                    "log": os.path.join(dossier, f"{session}.log"),
                    "created": "2026-01-01T00:00:00",
                }
            )
            auto_ask.set_auto(self.entries[-1]["auto_file"], False)
        migration_batch.save(self.entries, self.racine)
        with open(self.entries[0]["prompt_file"], "w") as fichier:
            json.dump(
                {"prompt": "Continue? ", "default": "y", "since": 0}, fichier
            )
        for nom, valeur in (
            ("available", mock.Mock(return_value=True)),
            ("exists", mock.Mock(return_value=True)),
            (
                "state",
                mock.Mock(
                    return_value={
                        "alive": True,
                        "dead": False,
                        "exit_status": None,
                    }
                ),
            ),
            ("capture", mock.Mock(return_value="hello from the migration")),
            ("send_line", mock.Mock(return_value=True)),
            ("kill", mock.Mock(return_value=True)),
        ):
            patcher = mock.patch.object(tmux_session, nom, valeur)
            setattr(self, nom, patcher.start())
            self.addCleanup(patcher.stop)
        # Le rafraîchissement périodique ne doit jamais interroger le vrai
        # serveur tmux pour l'heure de mort d'un panneau.
        patcher = mock.patch.object(
            migration_batch, "pane_dead_time", mock.Mock(return_value=None)
        )
        self.pane_dead_time = patcher.start()
        self.addCleanup(patcher.stop)

    def app(self):
        return tui.run(
            {"screen": "dashboard"}, run_app=False, principal=self.racine
        )

    async def test_liste_les_entrees_et_leur_sortie(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await pilot.pause()
            table = app.screen.query_one("#entries")
            self.assertEqual(table.row_count, 2)
            self.assertIn("Waiting", str(table.get_row_at(0)[1]))
            sortie = str(app.screen.query_one("#output").render())
            self.assertIn("hello from the migration", sortie)
            self.assertIn(
                "Continue?", str(app.screen.query_one("#prompt").render())
            )

    async def test_la_reponse_part_dans_la_session(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await pilot.pause()
            await pilot.click("#answer")
            await pilot.press("y", "enter")
            await pilot.pause()
        self.send_line.assert_called_once_with("mig_alpha", "y")

    async def test_la_case_ecrit_le_drapeau(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await pilot.pause()
            await pilot.click("#auto")
            await pilot.pause()
            self.assertTrue(auto_ask.read_auto(self.entries[0]["auto_file"]))
        self.assertFalse(auto_ask.read_auto(self.entries[1]["auto_file"]))

    async def test_changer_de_ligne_change_de_session(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await pilot.pause()
            app.screen.query_one("#entries").focus()
            await pilot.press("down")
            await pilot.pause()
            self.assertEqual(app.screen.session, "mig_beta")
            await pilot.click("#answer")
            await pilot.press("n", "enter")
            await pilot.pause()
        self.send_line.assert_called_once_with("mig_beta", "n")

    async def test_la_duree_avance_puis_se_fige(self):
        """En cours, la colonne et la ligne de la session choisie disent le
        temps écoulé depuis `created` ; finie, la durée jusqu'à la mort du
        panneau."""
        debut = datetime.datetime(2026, 1, 1).timestamp()
        horloge = mock.Mock(return_value=debut + 725)
        with mock.patch.object(tui.migration_batch.time, "time", horloge):
            app = self.app()
            async with app.run_test(size=(200, 50)) as pilot:
                await pilot.pause()
                table = app.screen.query_one("#entries")
                self.assertEqual(str(table.get_row_at(0)[2]), "12 min 05 s")
                ligne = str(app.screen.query_one("#elapsed").render())
                self.assertIn("Elapsed: 12 min 05 s", ligne)
                horloge.return_value = debut + 4980
                app.screen.refresh_all()
                await pilot.pause()
                self.assertEqual(str(table.get_row_at(0)[2]), "1 h 23 min")
                self.state.return_value = {
                    "alive": False,
                    "dead": True,
                    "exit_status": 0,
                }
                horloge.return_value = debut + 99999
                self.pane_dead_time.return_value = debut + 3600
                app.screen.refresh_all()
                await pilot.pause()
                self.assertEqual(str(table.get_row_at(0)[2]), "1 h 00 min")
                ligne = str(app.screen.query_one("#elapsed").render())
                self.assertIn("Duration: 1 h 00 min", ligne)

    async def test_retirer_reste_grise_tant_que_ca_tourne(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await pilot.pause()
            self.assertTrue(app.screen.query_one("#b_forget").disabled)
            self.assertFalse(app.screen.query_one("#b_stop").disabled)

    def test_reprise_du_principal_dans_une_session(self):
        """« Continuer dans la TUI » : la progression du principal reprend
        dans une session tmux, inscrite au tableau, réponse « c »."""
        os.makedirs(
            os.path.join(self.racine, "private", "migration"), exist_ok=True
        )
        with open(
            os.path.join(self.racine, migration_state.PROGRESSION), "w"
        ) as fichier:
            json.dump(
                {
                    "config_database_name": "gamma",
                    "migration_file": "/backups/gamma.zip",
                    "target_odoo_version": "18.0",
                },
                fichier,
            )
        self.exists.return_value = False
        with mock.patch.object(
            tmux_session, "start", return_value=True
        ) as demarre:
            entry = tui.launch_resume_here(self.racine)
        self.assertEqual(entry["session"], "mig_gamma")
        self.assertTrue(entry["here"])
        argv = demarre.call_args.args[2]
        self.assertEqual(argv[1:4], ["migration", "--resume", "c"])
        self.assertEqual(demarre.call_args.args[1], self.racine)
        self.assertIn(
            "mig_gamma",
            [e["session"] for e in migration_batch.load(self.racine)],
        )
        self.assertFalse(auto_ask.read_auto(entry["auto_file"]))

    def test_une_reprise_finie_repart(self):
        """Une session de reprise finie (panneau mort) est retirée, puis
        la reprise repart ; une session vivante est rendue telle quelle."""
        os.makedirs(
            os.path.join(self.racine, "private", "migration"), exist_ok=True
        )
        with open(
            os.path.join(self.racine, migration_state.PROGRESSION), "w"
        ) as fichier:
            json.dump({"config_database_name": "gamma"}, fichier)
        self.state.return_value = {
            "alive": False,
            "dead": True,
            "exit_status": 1,
        }
        with mock.patch.object(
            tmux_session, "start", return_value=True
        ) as demarre:
            tui.launch_resume_here(self.racine)
            self.kill.assert_called_with("mig_gamma")
            demarre.assert_called_once()
            self.state.return_value = {
                "alive": True,
                "dead": False,
                "exit_status": None,
            }
            tui.launch_resume_here(self.racine)
            demarre.assert_called_once()


class TestEcranDeReprise(AsyncCase):
    """Les trois choix TUI de l'écran de reprise rendent les réponses que
    todo_upgrade.RESUME_TUI_SCREEN traduit en écran du lot."""

    async def test_chaque_bouton_rend_sa_reponse(self):
        from script.todo.migration_form import run_resume_tui
        from script.todo.todo_upgrade import RESUME_TUI_SCREEN

        ctx = TodoUpgrade.resume_context(
            TodoUpgrade,
            {
                "migration_file": "./image_db/exemple.zip",
                "config_database_name": "exemple",
                "target_odoo_version": "18.0",
                "state_0_install_odoo": True,
            },
        )
        for bouton, reponse in (
            ("#a_tui_new", "tui_new"),
            ("#a_tui_continue", "tui_continue"),
            ("#a_dashboard", "dashboard"),
            ("#a_new", "n"),
        ):
            with self.subTest(bouton=bouton):
                app = run_resume_tui(ctx, run_app=False)
                async with app.run_test(size=(200, 50)) as pilot:
                    await pilot.click(bouton)
                    await pilot.pause()
                self.assertEqual(app._result["answer"], reponse)
                if reponse != "n":
                    self.assertIn(reponse, RESUME_TUI_SCREEN)


class TestNettoyage(TestTableauDeBord):
    """Arrêter propose de retirer le checkout ; une migration arrêtée
    offre « Nettoyer l'environnement »."""

    def setUp(self):
        super().setUp()
        self.entries[0]["worktree"] = os.path.join(self.racine, "wt_alpha")
        migration_batch.save(self.entries, self.racine)
        patcher = mock.patch.object(migration_batch, "clean_entry")
        self.clean_entry = patcher.start()
        self.addCleanup(patcher.stop)

    async def repondre(self, pilot, bouton):
        await pilot.pause()
        await pilot.click(bouton)
        await pilot.pause(0.2)

    async def test_arreter_puis_retirer_le_checkout(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await self.repondre(pilot, "#b_stop")
            await self.repondre(pilot, "#c_yes")
            self.kill.assert_called_with("mig_alpha")
            await self.repondre(pilot, "#c_yes")
            await app.workers.wait_for_complete()
            await pilot.pause()
        self.assertEqual(
            self.clean_entry.call_args[0][0]["session"], "mig_alpha"
        )

    async def test_arreter_et_garder_le_checkout(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await self.repondre(pilot, "#b_stop")
            await self.repondre(pilot, "#c_yes")
            await self.repondre(pilot, "#c_no")
        self.clean_entry.assert_not_called()

    async def test_nettoyer_seulement_une_migration_arretee(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await pilot.pause()
            self.assertTrue(app.screen.query_one("#b_clean").disabled)
            self.exists.return_value = False
            app.screen.refresh_all()
            await pilot.pause()
            self.assertFalse(app.screen.query_one("#b_clean").disabled)
            self.assertIn(
                "Clean the environment",
                str(app.screen.query_one("#prompt").render()),
            )
            await self.repondre(pilot, "#b_clean")
            await self.repondre(pilot, "#c_yes")
            await app.workers.wait_for_complete()
            await pilot.pause()
        self.clean_entry.assert_called_once()


if __name__ == "__main__":
    unittest.main()
