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
from script.todo import migration_state, tmux_session, todo_i18n, todo_prefs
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


def tui_path(chemin):
    from pathlib import Path

    return Path(chemin)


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
        # Les préférences (largeur des volets) vivent dans le dossier
        # temporaire, jamais dans ~/.erplibre.
        self.prefs = os.path.join(self.racine, "todo_prefs.json")
        patcher = mock.patch.object(
            todo_prefs, "_path", lambda: tui_path(self.prefs)
        )
        patcher.start()
        self.addCleanup(patcher.stop)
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
                "neutralize": True,
            },
        )
        # Une ligne de production part sans neutralisation.
        self.assertIs(
            tui.cli_preset([dict(row, production=True)])["neutralize"], False
        )
        self.assertIsNone(tui.cli_preset([row, dict(row)]))

    def test_zip_files(self):
        a = sauvegarde(os.path.join(self.racine, "d", "a.zip"))
        sauvegarde(os.path.join(self.racine, "d", "b.zip"))
        open(os.path.join(self.racine, "d", "notes.txt"), "w").close()
        self.assertEqual(len(tui.zip_files(os.path.join(self.racine, "d"))), 2)
        self.assertEqual(tui.zip_files(a), [a])
        self.assertEqual(tui.zip_files(os.path.join(self.racine, "nope")), [])

    def test_checked_targets(self):
        lot = [{"session": "a"}, {"session": "b"}, {"session": "c"}]
        st = [
            {"status": migration_batch.STATUS_RUNNING},
            {"status": migration_batch.STATUS_DONE},
            {"status": migration_batch.STATUS_WAITING},
        ]

        def sessions(coches, courante, finies):
            return [
                e["session"]
                for e in tui.checked_targets(lot, st, coches, courante, finies)
            ]

        # Cochées : elles seules, selon qu'elles tournent ou sont finies.
        self.assertEqual(sessions({"a", "b", "c"}, "a", False), ["a", "c"])
        self.assertEqual(sessions({"a", "b", "c"}, "a", True), ["b"])
        # Rien de coché : la ligne choisie, comme avant les cases.
        self.assertEqual(sessions(set(), "c", False), ["c"])
        self.assertEqual(sessions(set(), "c", True), [])

    def test_count_line(self):
        st = [
            {"status": migration_batch.STATUS_RUNNING},
            {"status": migration_batch.STATUS_RUNNING},
            {"status": migration_batch.STATUS_WAITING},
            {"status": migration_batch.STATUS_DONE},
            {"status": migration_batch.STATUS_FAILED},
        ]
        self.assertEqual(
            tui.count_line(st),
            "🗂 5 database(s) in the batch · 3 in progress"
            " — ▶ 2  ⏳ 1  ✅ 1  ❌ 1",
        )
        self.assertEqual(tui.count_line([]), "")

    def test_status_cells(self):
        cellules = tui.status_cells(
            {"database": "a"},
            {"status": "failed", "step": "2 - update", "exit_status": 3},
        )
        self.assertEqual(cellules[0], "a")
        self.assertIn("(3)", cellules[1])
        self.assertEqual(cellules[2], "")
        self.assertEqual(cellules[3], "")
        self.assertEqual(cellules[4], "2 - update")
        cellules = tui.status_cells(
            {"database": "a"},
            {"status": "done", "step": None},
            {"start": 0, "end": 4980, "seconds": 4980, "live": False},
        )
        self.assertEqual(cellules[3], "1 h 23 min")
        self.assertEqual(cellules[4], "")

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


class TestFonctionsDesRaccourcis(Isolation, unittest.TestCase):
    def setUp(self):
        self.isoler()

    def test_clamp_width(self):
        self.assertEqual(tui.clamp_width(5), tui.PANE_MIN)
        self.assertEqual(tui.clamp_width(300), 300)
        self.assertEqual(tui.clamp_width(300, 200), 200 - tui.MAIN_MIN)
        self.assertEqual(tui.clamp_width(50, 200), 50)
        # Un conteneur plus étroit que les deux planchers : le volet
        # latéral garde le sien.
        self.assertEqual(tui.clamp_width(50, 30), tui.PANE_MIN)

    def test_largeur_gardee_et_retiree(self):
        self.assertEqual(tui.stored_width("dashboard"), 62)
        tui.store_width("dashboard", 70)
        self.assertEqual(tui.stored_width("dashboard"), 70)
        self.assertEqual(tui.stored_width("prepare"), 44)
        tui.store_width("dashboard", None)
        self.assertEqual(todo_prefs.get(tui.PANE_PREF), {})
        todo_prefs.set(tui.PANE_PREF, {"prepare": True, "dashboard": "x"})
        self.assertEqual(tui.stored_width("prepare"), 44)
        self.assertEqual(tui.stored_width("dashboard"), 62)

    def test_next_waiting_boucle(self):
        entrees = [{"session": s} for s in ("a", "b", "c", "d")]
        attente = migration_batch.STATUS_WAITING
        cours = migration_batch.STATUS_RUNNING
        etats = [{"status": x} for x in (attente, cours, attente, cours)]
        self.assertEqual(tui.next_waiting(entrees, etats, "a"), "c")
        self.assertEqual(tui.next_waiting(entrees, etats, "c"), "a")
        self.assertEqual(tui.next_waiting(entrees, etats, "d"), "a")
        self.assertEqual(tui.next_waiting(entrees, etats, None), "a")
        etats = [{"status": cours}] * 4
        self.assertIsNone(tui.next_waiting(entrees, etats, "a"))

    def test_filtre_et_chemins(self):
        self.assertTrue(tui.matches_filter({"database": "Alpha"}, "lph"))
        self.assertFalse(tui.matches_filter({"database": "beta"}, "lph"))
        self.assertTrue(tui.matches_filter({"database": "beta"}, " "))
        entree = {"database": "alpha", "worktree": "/wt/alpha"}
        self.assertEqual(
            tui.report_path(entree, "/principal"),
            "/wt/alpha/private/odoo/migration/alpha/report_migration"
            "/index.html",
        )
        entree["worktree"] = None
        self.assertTrue(
            tui.report_path(entree, "/principal").startswith("/principal/")
        )
        with mock.patch.object(
            tui.shutil, "which", side_effect=lambda n: n == "more"
        ):
            self.assertEqual(tui.pager_argv("/j.log"), ["more", "/j.log"])
        with mock.patch.object(tui.shutil, "which", return_value=None):
            self.assertIsNone(tui.pager_argv("/j.log"))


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

    async def test_beaucoup_d_avertissements_la_zone_defile(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            ecran = app.screen
            ecran.toggle_file(self.a)
            await pilot.pause()
            ecran.rows[0]["overwrite"] = [f"base_{i}" for i in range(30)]
            ecran.refresh_view()
            await pilot.pause()
            zone = ecran.query_one("#messages_scroll")
            texte = str(ecran.query_one("#messages").render())
            # La ligne nomme la sauvegarde et compte les bases.
            self.assertIn("alpha.zip", texte)
            self.assertIn("30", texte)
            self.assertLessEqual(zone.region.height, 10)
            for _ in range(15):
                ecran.rows.append(dict(ecran.rows[0], database=f"autre{_}"))
            ecran.refresh_view()
            await pilot.pause()
            self.assertGreater(zone.max_scroll_y, 0)
            zone.scroll_end(animate=False)
            await pilot.pause()
            self.assertGreater(zone.scroll_y, 0)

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
            await pilot.pause(0.2)
            await pilot.press("f5")
            await self.attendre(pilot, lambda: "gamma.zip" in noms(arbre))
            self.assertIn("gamma.zip", noms(arbre))
            # La sauvegarde déjà cochée reste dans le tableau.
            self.assertEqual(len(ecran.rows), 1)
            sauvegarde(os.path.join(self.image_db, "delta.zip"))
            await pilot.press("f5")
            await self.attendre(pilot, lambda: "delta.zip" in noms(arbre))
            self.assertIn("delta.zip", noms(arbre))

    def test_pas_de_bouton_de_rafraichissement(self):
        """F5 suffit : l'aide le présente, aucun bouton ne le double."""
        import inspect

        self.assertNotIn("b_reload", inspect.getsource(tui))

    async def test_f5_relit_les_bases_existantes(self):
        """Une base effacée à la main après l'ajout de la ligne : F5 retire
        l'alerte d'écrasement, sans rouvrir l'écran."""
        presentes = {"alpha"}
        app = self.app()
        with mock.patch.object(
            TodoUpgrade,
            "existing_databases",
            staticmethod(lambda lst: [n for n in lst if n in presentes]),
        ):
            async with app.run_test(size=(200, 50)) as pilot:
                ecran = app.screen
                ecran.toggle_file(self.a)
                await pilot.pause()
                self.assertTrue(ecran.rows[0]["overwrite"])
                self.assertTrue(migration_batch.check_rows(ecran.rows)[1])
                presentes.clear()
                await pilot.press("f5")
                await pilot.pause()
                self.assertEqual(ecran.rows[0]["overwrite"], [])
                self.assertEqual(migration_batch.check_rows(ecran.rows)[1], [])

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

    async def test_production_se_confirme_nommement(self):
        app = self.app()
        with mock.patch.object(
            migration_batch, "launch_all", return_value=[]
        ) as lance, mock.patch.object(
            migration_batch, "load", return_value=[]
        ):
            async with app.run_test(size=(200, 50)) as pilot:
                ecran = app.screen
                ecran.toggle_file(self.a)
                await pilot.pause()
                await pilot.click("#row_production")
                await pilot.pause()
                self.assertTrue(ecran.rows[0]["production"])
                await pilot.click("#b_launch")
                await pilot.pause(0.2)
                await pilot.click("#c_no")
                await pilot.pause(0.2)
                lance.assert_not_called()
                await pilot.click("#b_launch")
                await pilot.pause(0.2)
                await pilot.click("#c_yes")
                await pilot.pause(0.2)
        lance.assert_called_once()
        self.assertTrue(lance.call_args.args[0][0]["production"])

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

    async def test_f2_renomme_la_base_et_leve_l_alerte(self):
        """F2 met le nom sélectionné dans le champ : la frappe le
        remplace, Entrée relit les bases existantes et rend la main au
        tableau ; l'alerte d'écrasement et son conseil disparaissent."""
        app = self.app()
        with mock.patch.object(
            TodoUpgrade,
            "existing_databases",
            staticmethod(lambda lst: [n for n in lst if "existante" in n]),
        ):
            async with app.run_test(size=(200, 50)) as pilot:
                ecran = app.screen
                ecran.toggle_file(self.a)
                ecran.edit_name("existante", recompute=True)
                ecran.fill_edit()
                await pilot.pause()
                self.assertTrue(ecran.rows[0]["overwrite"])
                messages = str(ecran.query_one("#messages").render())
                self.assertIn(
                    "F2: rename the database to keep them.", messages
                )
                ecran.query_one("#rows").focus()
                await pilot.press("f2")
                nom = ecran.query_one("#name")
                self.assertIs(app.focused, nom)
                self.assertEqual(nom.selected_text, "existante")
                await pilot.press(*"nouvelle", "enter")
                await pilot.pause()
                self.assertEqual(ecran.rows[0]["database"], "nouvelle")
                self.assertEqual(ecran.rows[0]["overwrite"], [])
                self.assertIs(app.focused, ecran.query_one("#rows"))
                messages = str(ecran.query_one("#messages").render())
                self.assertNotIn(
                    "F2: rename the database to keep them.", messages
                )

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


class TestPreparerRaccourcis(TestPreparer):
    """h, + / - / 0, z, a et x sur l'écran « Préparer »."""

    async def test_aide_s_ouvre_et_se_ferme(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await pilot.pause()
            self.assertEqual(app.focused.id, "tree")
            await pilot.press("h")
            await pilot.pause()
            self.assertEqual(type(app.screen).__name__, "HelpScreen")
            touches = repr(app.screen.groups)
            for attendu in ("Remove the selected row", "Full screen", "+"):
                self.assertIn(attendu, touches)
            # Un second h ferme l'aide, il n'en empile pas une autre.
            await pilot.press("h")
            await pilot.pause()
            self.assertEqual(type(app.screen).__name__, "PrepareScreen")
            for touche in ("escape", "q"):
                await pilot.press("h")
                await pilot.pause()
                await pilot.press(touche)
                await pilot.pause()
                self.assertEqual(type(app.screen).__name__, "PrepareScreen")
            self.assertTrue(app.is_running)

    async def test_plus_moins_zero_et_preference(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await pilot.pause()
            volet = app.screen.query_one("#picker")
            self.assertEqual(volet.outer_size.width, 44)
            await pilot.press("plus", "plus")
            await pilot.pause()
            self.assertEqual(volet.outer_size.width, 44 + 2 * tui.PANE_STEP)
            self.assertEqual(tui.stored_width("prepare"), 52)
            for _ in range(60):
                await pilot.press("plus")
            await pilot.pause()
            self.assertEqual(volet.outer_size.width, 200 - tui.MAIN_MIN)
            for _ in range(60):
                await pilot.press("minus")
            await pilot.pause()
            self.assertEqual(volet.outer_size.width, tui.PANE_MIN)
            await pilot.press("0")
            await pilot.pause()
            self.assertEqual(volet.outer_size.width, 44)
            self.assertEqual(tui.stored_width("prepare"), 44)
            await pilot.press("plus")
            await pilot.pause()
        # La largeur choisie revient à la prochaine ouverture.
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await pilot.pause()
            self.assertEqual(
                app.screen.query_one("#picker").outer_size.width, 48
            )

    async def test_z_plein_ecran_et_echap(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await pilot.pause()
            await pilot.press("z")
            await pilot.pause()
            self.assertFalse(app.screen.query_one("#picker").display)
            self.assertTrue(app.screen.has_class("fullscreen"))
            await pilot.press("escape")
            await pilot.pause()
            self.assertFalse(app.screen.has_class("fullscreen"))
            self.assertTrue(app.screen.query_one("#picker").display)
            self.assertTrue(app.is_running)

    async def test_z_garde_les_lettres_hors_du_champ_masque(self):
        """En plein écran, le focus va à la liste des lignes et non au
        champ chemin masqué : z puis h agissent encore."""
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await pilot.pause()
            await pilot.press("z")
            await pilot.pause()
            self.assertEqual(app.focused.id, "rows")
            await pilot.press("z")
            await pilot.pause()
            self.assertFalse(app.screen.has_class("fullscreen"))
            self.assertEqual(app.focused.id, "tree")
            await pilot.press("z", "h")
            await pilot.pause()
            self.assertEqual(type(app.screen).__name__, "HelpScreen")
            self.assertEqual(app.screen_stack[-2].query_one("#path").value, "")

    async def test_terminal_etroit_le_volet_principal_reste_visible(self):
        app = self.app()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            droite = app.screen.query_one("#right").region
            self.assertLessEqual(droite.right, 80)
            self.assertGreaterEqual(droite.width, tui.MAIN_MIN)

    async def test_a_coche_toutes_les_lignes_puis_les_decoche(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            ecran = app.screen
            ecran.toggle_file(self.a)
            ecran.toggle_file(self.b)
            ecran.rows[0]["auto"] = True
            await pilot.pause()
            await pilot.press("a")
            await pilot.pause()
            self.assertEqual([r["auto"] for r in ecran.rows], [True, True])
            await pilot.press("a")
            await pilot.pause()
            self.assertEqual([r["auto"] for r in ecran.rows], [False, False])

    async def test_x_et_suppr_retirent_la_ligne(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            ecran = app.screen
            ecran.toggle_file(self.a)
            ecran.toggle_file(self.b)
            await pilot.pause()
            ecran.query_one("#rows").focus()
            ecran.query_one("#rows").move_cursor(row=0)
            await pilot.press("x")
            await pilot.pause()
            self.assertEqual([r["file"] for r in ecran.rows], [self.b])
            await pilot.press("delete")
            await pilot.pause()
            self.assertEqual(ecran.rows, [])

    async def test_une_lettre_dans_le_champ_chemin_s_y_tape(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            app.screen.toggle_file(self.a)
            await pilot.pause()
            await pilot.click("#path")
            await pilot.press("x", "a", "z", "h")
            await pilot.pause()
            self.assertEqual(app.screen.query_one("#path").value, "xazh")
            self.assertEqual(len(app.screen.rows), 1)
            self.assertFalse(app.screen.has_class("fullscreen"))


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
            self.assertIn("Waiting", str(table.get_row_at(0)[2]))
            sortie = str(app.screen.query_one("#output").render())
            self.assertIn("hello from the migration", sortie)
            self.assertIn(
                "Continue?", str(app.screen.query_one("#prompt").render())
            )

    async def test_le_compte_du_lot_au_dessus_de_la_liste(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await pilot.pause()
            compte = str(app.screen.query_one("#count").render())
            # alpha attend une réponse, beta tourne : deux à la fois.
            self.assertIn("2 database(s) in the batch", compte)
            self.assertIn("2 in progress", compte)
            self.assertIn("▶ 1", compte)
            self.assertIn("⏳ 1", compte)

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
                self.assertEqual(str(table.get_row_at(0)[4]), "12 min 05 s")
                ligne = str(app.screen.query_one("#elapsed").render())
                self.assertIn("Elapsed: 12 min 05 s", ligne)
                horloge.return_value = debut + 4980
                app.screen.refresh_all()
                await pilot.pause()
                self.assertEqual(str(table.get_row_at(0)[4]), "1 h 23 min")
                self.state.return_value = {
                    "alive": False,
                    "dead": True,
                    "exit_status": 0,
                }
                horloge.return_value = debut + 99999
                self.pane_dead_time.return_value = debut + 3600
                app.screen.refresh_all()
                await pilot.pause()
                self.assertEqual(str(table.get_row_at(0)[4]), "1 h 00 min")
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


class TestCasesCochees(TestNettoyage):
    """Les cases cochées : « Arrêter » et « Nettoyer » agissent sur toutes,
    sinon sur la ligne choisie."""

    async def test_tout_cocher_puis_arreter_les_deux(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await self.repondre(pilot, "#b_check_all")
            ecran = app.screen
            self.assertEqual(ecran.checked, {"mig_alpha", "mig_beta"})
            table = ecran.query_one("#entries")
            self.assertEqual(str(table.get_row_at(0)[0]), "☑")
            self.assertIn("2 checked", str(ecran.query_one("#count").render()))
            await self.repondre(pilot, "#b_stop")
            await self.repondre(pilot, "#c_yes")
            tuees = sorted(c.args[0] for c in self.kill.call_args_list)
            self.assertEqual(tuees, ["mig_alpha", "mig_beta"])
            # Une seule question pour les checkouts : seul alpha en a un.
            await self.repondre(pilot, "#c_yes")
            await app.workers.wait_for_complete()
            await pilot.pause()
        self.assertEqual(
            [c.args[0]["session"] for c in self.clean_entry.call_args_list],
            ["mig_alpha"],
        )

    async def test_espace_coche_et_tout_decocher(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await pilot.pause()
            app.screen.query_one("#entries").focus()
            await pilot.press("space")
            await pilot.pause()
            self.assertEqual(app.screen.checked, {"mig_alpha"})
            await pilot.press("space")
            await pilot.pause()
            self.assertEqual(app.screen.checked, set())
            await self.repondre(pilot, "#b_check_all")
            await self.repondre(pilot, "#b_uncheck_all")
            self.assertEqual(app.screen.checked, set())

    async def test_nettoyer_les_arretees_cochees(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            self.exists.return_value = False
            await self.repondre(pilot, "#b_check_all")
            self.assertFalse(app.screen.query_one("#b_clean").disabled)
            await self.repondre(pilot, "#b_clean")
            await self.repondre(pilot, "#c_yes")
            await app.workers.wait_for_complete()
            await pilot.pause()
        self.assertEqual(
            sorted(c.args[0]["session"] for c in self.clean_entry.call_args_list),
            ["mig_alpha", "mig_beta"],
        )


class TestReprendre(TestNettoyage):
    """« Reprendre » relance, dans leur checkout, les migrations finies en
    échec ; une migration qui tourne n'est pas touchée."""

    def setUp(self):
        super().setUp()
        os.makedirs(self.entries[0]["worktree"])
        patcher = mock.patch.object(migration_batch, "resume")
        self.resume = patcher.start()
        self.addCleanup(patcher.stop)

    def echouer(self):
        self.state.return_value = {
            "alive": False,
            "dead": True,
            "exit_status": 1,
        }

    async def test_une_migration_qui_tourne_ne_se_reprend_pas(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await pilot.pause()
            self.assertTrue(app.screen.query_one("#b_resume").disabled)

    async def test_reprendre_les_echouees_cochees(self):
        self.echouer()
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await self.repondre(pilot, "#b_check_all")
            self.assertFalse(app.screen.query_one("#b_resume").disabled)
            await self.repondre(pilot, "#b_resume")
            await self.repondre(pilot, "#c_yes")
        # beta n'a pas de checkout : seule alpha se reprend.
        self.assertEqual(
            [c.args[0]["session"] for c in self.resume.call_args_list],
            ["mig_alpha"],
        )

    async def test_non_ne_reprend_rien(self):
        self.echouer()
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await self.repondre(pilot, "#b_resume")
            await self.repondre(pilot, "#c_no")
        self.resume.assert_not_called()


class TestProblemes(TestTableauDeBord):
    """Le détecteur lit le journal de chaque session : la colonne
    « Problème détecté » le dit, l'onglet « Problèmes » en donne la
    liste, et p l'ouvre."""

    def setUp(self):
        super().setUp()
        with open(self.entries[0]["log"], "w") as fh:
            fh.write("🔷 6 - Migration finished\n❌ x_selenium_failed\n")

    async def test_terminee_avec_probleme_et_liste(self):
        self.state.return_value = {"alive": False, "dead": True, "exit_status": 0}
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await pilot.pause()
            await app.workers.wait_for_complete()
            await pilot.pause(0.3)
            ecran = app.screen
            table = ecran.query_one("#entries")
            # L'état reste celui de la session ; le problème a sa colonne.
            self.assertIn("Finished", str(table.get_row_at(0)[2]))
            self.assertIn("⚠", str(table.get_row_at(0)[3]))
            self.assertIn("Finished", str(table.get_row_at(1)[2]))
            self.assertEqual(str(table.get_row_at(1)[3]), "")
            self.assertIn("1 with a problem detected", str(ecran.query_one("#count").render()))
            ecran.query_one("#entries").focus()
            self.assertFalse(ecran.query("#b_problems"))
            await pilot.press("p")
            await pilot.pause(0.3)
            self.assertEqual(ecran.query_one("#tabs").active, "tab_problems")
            lignes = ecran.query_one("#problem_rows")
            self.assertIs(app.focused, lignes)
            self.assertEqual(lignes.row_count, 1)
            self.assertEqual(str(lignes.get_row_at(0)[0]), "6 - Migration finished")
            self.assertIn("x_selenium_failed", str(ecran.query_one("#problem_detail").render()))
            # La migration suivante : sa liste remplace la première.
            ecran.query_one("#entries").focus()
            await pilot.press("down")
            await pilot.pause(0.3)
            self.assertEqual(lignes.row_count, 0)
            self.assertEqual(type(app.screen).__name__, "DashboardScreen")

    def test_problems_have_their_own_column(self):
        etat = {
            "problems": {
                "x": {"severity": "error", "known": ""},
                "y": {"severity": "warning", "known": ""},
                "z": {"severity": "warning", "known": ""},
                "k": {"severity": "warning", "known": "benign"},
            }
        }
        entree = {"database": "x_base"}
        cellules = tui.status_cells(entree, {"status": migration_batch.STATUS_RUNNING}, None, etat)
        self.assertEqual(cellules[1], "▶ Running")
        self.assertEqual(cellules[2], "⚠ 1 error(s) · 2 warning(s)")
        cellules = tui.status_cells(entree, {"status": migration_batch.STATUS_DONE}, None, {})
        self.assertIn("Finished", cellules[1])
        self.assertEqual(cellules[2], "")
        connu = {"problems": {"k": {"severity": "warning", "known": "benign"}}}
        self.assertEqual(tui.problem_cell(connu), "")


class TestVuesEtModules(TestTableauDeBord):
    """Les onglets « Vues modifiées » et « Modules manquants »."""

    def test_missing_module_rows_put_the_code_to_provide_first(self):
        lignes = tui.missing_module_rows(
            {
                "lst_module_missing": ["x_own"],
                "state_4_lst_module_missing": ["x_hop"],
                "modules_reinstalled": {
                    "x_back": {"removed_at": "13.0", "reason": "r", "reinstalled_at": "18.0", "status": "ok", "detail": "reinstalled"},
                    "x_lost": {"removed_at": "14.0", "reason": "no code in Odoo 14.0", "reinstalled_at": None, "status": "no_code_at_target", "detail": ""},
                    "x_own": {"removed_at": "12.0", "reason": "no code in Odoo 12.0", "reinstalled_at": None, "status": "no_code_at_target", "detail": ""},
                },
            }
        )
        self.assertEqual(
            [(l["module"], l["situation"]) for l in lignes],
            [("x_own", "source"), ("x_hop", "hop"), ("x_lost", "no_code_at_target"), ("x_back", "ok")],
        )
        self.assertEqual(lignes[0]["removed_at"], "12.0")
        self.assertEqual(tui.missing_module_rows(None), [])

    def instantane(self, phase, vues):
        dossier = os.path.join(
            self.racine, "private", "odoo", "migration",
            "alpha_neutralize_upgrade_13", "cow_snapshots",
        )
        os.makedirs(dossier, exist_ok=True)
        with open(os.path.join(dossier, f"{phase}_13.json"), "w") as fh:
            json.dump({"views": vues}, fh)

    async def test_vues_modifiees_liste_diff_et_historique(self):
        std = '<t t-name="x_site.x_home"><div id="wrap"/></t>'
        def copie(arch, md5):
            return {"id": "7", "key": "x_site.x_home", "website_id": "1", "active": "True",
                    "mode": "primary", "arch_db": arch, "arch_md5": md5, "arch_len": "9",
                    "std_arch_db": std}
        self.instantane("before", [copie('<t><div id="wrap"><p>x_old</p></div></t>', "a")])
        self.instantane("after", [copie('<t><div id="wrap"><p>x_new</p></div></t>', "b")])
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            ecran = app.screen
            ecran.query_one("#tabs").active = "tab_views"
            await pilot.pause(0.3)
            lignes = ecran.query_one("#view_rows")
            self.assertEqual(lignes.row_count, 1)
            self.assertEqual(str(lignes.get_row_at(0)[0]), "x_site.x_home")
            self.assertEqual(str(lignes.get_row_at(0)[3]), "hop 13")
            detail = str(ecran.query_one("#view_detail").render())
            self.assertIn("+  <p>x_new</p>", detail)
            await pilot.click("#b_view_history")
            await pilot.pause()
            detail = str(ecran.query_one("#view_detail").render())
            self.assertIn("hop 13", detail)
            self.assertIn("-  <p>x_old</p>", detail)
            self.assertIn("+  <p>x_new</p>", detail)
            # La liste des vues ne change pas la migration choisie.
            self.assertEqual(ecran.session, "mig_alpha")

    async def test_modules_manquants_depuis_la_progression(self):
        worktree = os.path.join(self.racine, "wt_alpha")
        os.makedirs(worktree)
        chemin = migration_state.progression_path(worktree)
        os.makedirs(os.path.dirname(chemin), exist_ok=True)
        with open(chemin, "w") as fh:
            json.dump({"lst_module_missing": ["x_own"], "modules_reinstalled": {}}, fh)
        self.entries[0]["worktree"] = worktree
        migration_batch.save(self.entries, self.racine)
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            ecran = app.screen
            ecran.query_one("#tabs").active = "tab_modules"
            await pilot.pause(0.3)
            lignes = ecran.query_one("#module_rows")
            self.assertEqual(lignes.row_count, 1)
            self.assertEqual(str(lignes.get_row_at(0)[0]), "x_own")
            self.assertIn("code to provide", str(lignes.get_row_at(0)[1]))
            self.assertIn("x_own", str(ecran.query_one("#modules_head").render()))


class TestTableauDeBordRaccourcis(TestTableauDeBord):
    """Les raccourcis du tableau de bord ; alpha attend une réponse."""

    async def ouvrir(self, pilot):
        """L'écran s'ouvre sur la liste : ses lettres sont des raccourcis
        dès le départ, sans clic."""
        await pilot.pause()
        self.assertEqual(pilot.app.focused.id, "entries")

    async def test_aide_s_ouvre_et_se_ferme(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await self.ouvrir(pilot)
            await pilot.press("h")
            await pilot.pause()
            self.assertEqual(type(app.screen).__name__, "HelpScreen")
            touches = repr(app.screen.groups)
            for attendu in ("Next waiting migration", "Open the full log"):
                self.assertIn(attendu, touches)
            await pilot.press("escape")
            await pilot.pause()
            self.assertEqual(type(app.screen).__name__, "DashboardScreen")
            self.assertTrue(app.is_running)

    async def test_plus_moins_zero(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await self.ouvrir(pilot)
            volet = app.screen.query_one("#side")
            self.assertEqual(volet.outer_size.width, 62)
            await pilot.press("minus")
            await pilot.pause()
            self.assertEqual(volet.outer_size.width, 62 - tui.PANE_STEP)
            self.assertEqual(tui.stored_width("dashboard"), 58)
            await pilot.press("0")
            await pilot.pause()
            self.assertEqual(volet.outer_size.width, 62)
            self.assertEqual(todo_prefs.get(tui.PANE_PREF), {})

    async def test_z_plein_ecran_puis_echap_ne_quitte_pas(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await self.ouvrir(pilot)
            await pilot.press("z")
            await pilot.pause()
            self.assertFalse(app.screen.query_one("#side").display)
            self.assertFalse(app.screen.query_one("#dash_buttons").display)
            self.assertTrue(app.screen.query_one("#answer").display)
            await pilot.press("escape")
            await pilot.pause()
            self.assertTrue(app.screen.query_one("#side").display)
            self.assertTrue(app.is_running)

    async def test_z_rend_le_focus_et_le_filtre_quitte_le_plein_ecran(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await self.ouvrir(pilot)
            await pilot.press("z")
            await pilot.pause()
            self.assertEqual(app.focused.id, "out_scroll")
            await pilot.press("t")
            await pilot.pause()
            self.assertEqual(app.focused.id, "state_scroll")
            await pilot.press("escape")
            await pilot.pause()
            self.assertEqual(app.focused.id, "entries")
            await pilot.press("z", "slash", "b", "e")
            await pilot.pause()
            self.assertFalse(app.screen.has_class("fullscreen"))
            self.assertTrue(app.screen.query_one("#filter").display)
            self.assertEqual(app.screen.filter_text, "be")

    async def test_terminal_etroit_et_largeur_gardee_trop_grande(self):
        """Une largeur gardée sur un terminal large est bornée à
        l'ouverture sur un terminal étroit, sans perdre la préférence ;
        elle revient quand le terminal s'élargit."""
        tui.store_width("dashboard", 150)
        app = self.app()
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.pause()
            await pilot.pause()
            principal = app.screen.query_one("#main").region
            self.assertLessEqual(principal.right, 80)
            self.assertGreaterEqual(principal.width, tui.MAIN_MIN)
            self.assertEqual(tui.stored_width("dashboard"), 150)
            await pilot.resize_terminal(200, 50)
            await pilot.pause()
            await pilot.pause()
            self.assertEqual(
                app.screen.query_one("#side").outer_size.width, 150
            )

    async def test_w_va_a_la_migration_qui_attend(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await self.ouvrir(pilot)
            await pilot.press("down")
            await pilot.pause()
            self.assertEqual(app.screen.session, "mig_beta")
            await pilot.press("w")
            await pilot.pause()
            self.assertEqual(app.screen.session, "mig_alpha")
            self.assertEqual(app.screen.query_one("#entries").cursor_row, 0)

    async def test_e_envoie_entree_a_celle_qui_attend_seulement(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await self.ouvrir(pilot)
            await pilot.press("e")
            await pilot.pause()
            self.send_line.assert_called_once_with("mig_alpha", "")
            await pilot.press("down", "e")
            await pilot.pause()
        self.send_line.assert_called_once()

    async def test_a_bascule_l_auto_reponse(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await self.ouvrir(pilot)
            await pilot.press("a")
            await pilot.pause()
            self.assertTrue(auto_ask.read_auto(self.entries[0]["auto_file"]))
            self.assertTrue(app.screen.query_one("#auto").value)
            await pilot.press("a")
            await pilot.pause()
            self.assertFalse(auto_ask.read_auto(self.entries[0]["auto_file"]))
        self.assertFalse(auto_ask.read_auto(self.entries[1]["auto_file"]))

    async def test_majuscule_a_demande_puis_active_tout(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await self.ouvrir(pilot)
            await pilot.press("A")
            await pilot.pause()
            self.assertEqual(type(app.screen).__name__, "ConfirmScreen")
            await pilot.click("#c_no")
            await pilot.pause()
            self.assertFalse(auto_ask.read_auto(self.entries[0]["auto_file"]))
            await pilot.press("A")
            await pilot.pause()
            await pilot.click("#c_yes")
            await pilot.pause()
        for entree in self.entries:
            self.assertTrue(auto_ask.read_auto(entree["auto_file"]))

    async def test_t_change_d_onglet(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await self.ouvrir(pilot)
            onglets = app.screen.query_one("#tabs")
            self.assertEqual(onglets.active, "tab_out")
            await pilot.press("t")
            await pilot.pause()
            self.assertEqual(onglets.active, "tab_state")
            await pilot.press("t")
            await pilot.pause()
            self.assertEqual(onglets.active, "tab_problems")
            await pilot.press("t")
            await pilot.pause()
            self.assertEqual(onglets.active, "tab_views")
            await pilot.press("t")
            await pilot.pause()
            self.assertEqual(onglets.active, "tab_modules")
            await pilot.press("t")
            await pilot.pause()
            self.assertEqual(onglets.active, "tab_out")

    async def test_f_suit_ou_non_la_sortie(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await self.ouvrir(pilot)
            self.assertTrue(app.screen.follow)
            await pilot.press("f")
            await pilot.pause()
            self.assertFalse(app.screen.follow)
            modes = str(app.screen.query_one("#modes").render())
            self.assertIn("Follow the output: off", modes)

    async def test_slash_filtre_et_echap_efface(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await self.ouvrir(pilot)
            await pilot.press("slash")
            await pilot.pause()
            self.assertEqual(app.focused.id, "filter")
            await pilot.press("b", "e", "t")
            await pilot.pause()
            table = app.screen.query_one("#entries")
            self.assertEqual(table.row_count, 1)
            self.assertEqual(app.screen.session, "mig_beta")
            await pilot.press("enter")
            await pilot.pause()
            self.assertEqual(app.focused.id, "entries")
            self.assertEqual(table.row_count, 1)
            await pilot.press("escape")
            await pilot.pause()
            self.assertEqual(table.row_count, 2)
            self.assertFalse(app.screen.query_one("#filter").display)
            self.assertTrue(app.is_running)

    async def test_les_lettres_du_champ_reponse_ne_declenchent_rien(self):
        app = self.app()
        async with app.run_test(size=(200, 50)) as pilot:
            await self.ouvrir(pilot)
            await pilot.click("#answer")
            touches = ["h", "w", "e", "a", "A", "t", "f", "z", "r", "o"]
            await pilot.press(*touches, "plus", "minus", "0", "slash")
            await pilot.pause()
            ecran = app.screen
            self.assertEqual(type(ecran).__name__, "DashboardScreen")
            self.assertEqual(
                ecran.query_one("#answer").value, "hweaAtfzro+-0/"
            )
            self.assertEqual(ecran.query_one("#tabs").active, "tab_out")
            self.assertTrue(ecran.follow)
            self.assertFalse(ecran.has_class("fullscreen"))
            self.assertEqual(ecran.query_one("#side").outer_size.width, 62)
            self.assertFalse(auto_ask.read_auto(self.entries[0]["auto_file"]))
            self.send_line.assert_not_called()
            await pilot.press("enter")
            await pilot.pause()
        self.send_line.assert_called_once_with("mig_alpha", "hweaAtfzro+-0/")

    async def test_o_dit_ou_sera_le_rapport(self):
        app = self.app()
        with mock.patch.object(tui.subprocess, "Popen") as ouvre:
            async with app.run_test(size=(200, 50)) as pilot:
                await self.ouvrir(pilot)
                await pilot.press("o")
                await pilot.pause()
                ouvre.assert_not_called()
                chemin = tui.report_path(self.entries[0], self.racine)
                os.makedirs(os.path.dirname(chemin))
                open(chemin, "w").close()
                with mock.patch.object(
                    tui.shutil, "which", return_value="/bin/xdg-open"
                ):
                    await pilot.press("o")
                    await pilot.pause()
        self.assertEqual(ouvre.call_args.args[0], ["xdg-open", chemin])

    def test_o_prend_le_rapport_de_la_base_neutralisee(self):
        """Le lot nomme la base sans suffixe ; l'étape 1 écrit le rapport
        sous `<base>_neutralize`."""
        chemin = os.path.join(
            self.racine,
            "private",
            "odoo",
            "migration",
            "alpha_neutralize",
            "report_migration",
            "index.html",
        )
        os.makedirs(os.path.dirname(chemin))
        open(chemin, "w").close()
        self.assertEqual(tui.report_path(self.entries[0], self.racine), chemin)

    async def test_i_ouvre_l_index_des_rapports_du_principal(self):
        from script.odoo.migration import migration_archive

        app = self.app()
        with mock.patch.object(
            migration_archive, "open_in_browser", return_value=True
        ) as ouvre, mock.patch.object(
            migration_archive, "main_root", return_value=self.racine
        ) as principal:
            async with app.run_test(size=(200, 50)) as pilot:
                await self.ouvrir(pilot)
                await pilot.press("i")
                await pilot.pause()
                self.assertEqual(type(app.screen).__name__, "DashboardScreen")
        index = migration_archive.index_path(self.racine)
        self.assertTrue(os.path.isfile(index))
        principal.assert_called()
        ouvre.assert_called_once_with(index)

    async def test_i_sans_xdg_open_dit_le_chemin(self):
        from script.odoo.migration import migration_archive

        app = self.app()
        with mock.patch.object(
            migration_archive, "open_in_browser", return_value=False
        ), mock.patch.object(app, "notify") as note:
            async with app.run_test(size=(200, 50)) as pilot:
                await self.ouvrir(pilot)
                await pilot.press("i")
                await pilot.pause()
        self.assertIn("index.html", repr(note.call_args_list))

    async def test_i_est_dans_l_aide_et_s_ecrit_dans_le_filtre(self):
        from script.odoo.migration import migration_archive

        app = self.app()
        with mock.patch.object(migration_archive, "write_index") as ecrit:
            async with app.run_test(size=(200, 50)) as pilot:
                await self.ouvrir(pilot)
                await pilot.press("h")
                await pilot.pause()
                self.assertIn(
                    "Open the index of all migration reports",
                    repr(app.screen.groups),
                )
                await pilot.press("escape")
                await pilot.pause()
                await pilot.press("slash")
                await pilot.pause()
                await pilot.press("i")
                await pilot.pause()
                self.assertEqual(app.screen.query_one("#filter").value, "i")
        ecrit.assert_not_called()


if __name__ == "__main__":
    unittest.main()
