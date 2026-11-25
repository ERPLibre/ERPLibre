#!/usr/bin/env python3
# © 2021-2026 TechnoLibre (http://www.technolibre.ca)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl)

"""Le monitoring : ce qu'il refuse, et ce qu'il avoue ne pas savoir.

Deux propriétés valent d'être épinglées, et ce ne sont pas les plus
visibles.

La première est un refus. Toutes les analyses du dépôt lisent par psql en
`default_transaction_read_only=on` : c'est le SERVEUR qui interdit
d'écrire. Une session RPC n'a pas d'équivalent — rien n'empêche un
`write` sur la production d'un client. La liste blanche est donc appliquée
dans le passe-plat lui-même, et non chez l'appelant, pour qu'aucune
analyse à venir ne puisse s'en dispenser par distraction.

La seconde est un aveu. Une provenance qui ne permet pas une analyse doit
le DIRE. Une analyse muette qu'on prend pour rassurante est pire que pas
d'analyse : c'est la faute que ce dépôt a déjà corrigée trois fois.
"""

import io
import os
import sys
import unittest

REPO = os.path.normpath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, REPO)

from script.analyse import check_migration_residue as residue  # noqa: E402
from script.analyse import (
    monitoring,  # noqa: E402
    monitoring_tui,  # noqa: E402
)


class TestWhatTheProxyRefuses(unittest.TestCase):
    """Le passe-plat RPC n'accepte que la lecture."""

    def test_a_write_is_refused_before_any_network_call(self):
        # Aucune URL joignable ici : si l'appel partait, le test échouerait
        # par timeout au lieu de PermissionError. C'est le contrôle qu'on
        # veut — le refus vient AVANT le réseau.
        for methode in ("write", "create", "unlink", "execute", "load"):
            with self.assertRaises(PermissionError):
                monitoring.live_call(
                    "http://127.0.0.1:1", "db", 1, "x", "res.partner", methode
                )

    def test_the_allowlist_holds_nothing_that_writes(self):
        interdits = ("write", "create", "unlink", "copy", "load", "execute")
        for methode in monitoring.RPC_READ_ONLY:
            self.assertNotIn(methode, interdits)

    def test_the_refusal_names_the_method(self):
        with self.assertRaises(PermissionError) as capture:
            monitoring.live_call(
                "http://127.0.0.1:1", "db", 1, "x", "res.partner", "unlink"
            )
        self.assertIn("unlink", str(capture.exception))


class TestWhatASourceAdmits(unittest.TestCase):
    """Ce qu'une provenance ne permet pas doit être dit, pas caché."""

    def test_every_analysis_says_why_it_cannot_do_live(self):
        for analyse in monitoring.ANALYSES:
            self.assertTrue(analyse["why_not"].strip(), analyse["key"])

    def test_available_and_unavailable_cover_every_analysis(self):
        for genre in (monitoring.KIND_DATABASE, monitoring.KIND_LIVE):
            total = len(monitoring.available(genre)) + len(
                monitoring.unavailable(genre)
            )
            self.assertEqual(total, len(monitoring.ANALYSES))

    def test_a_restored_backup_and_a_database_are_the_same_thing(self):
        """Passé la restauration, la provenance ne se distingue plus."""
        self.assertTrue(monitoring.available(monitoring.KIND_DATABASE))

    def test_an_unknown_key_gives_none_rather_than_raising(self):
        self.assertIsNone(monitoring.analysis_by_key("pas_une_analyse"))

    def test_the_command_names_the_database(self):
        analyse = monitoring.ANALYSES[0]
        cmd = monitoring.command_for(analyse, "ma_base")
        self.assertIn("-d", cmd)
        self.assertEqual(cmd[cmd.index("-d") + 1], "ma_base")
        self.assertIn(analyse["script"], cmd)


class TestWhetherTheNeutralisationTook(unittest.TestCase):
    """Poser la question et ne pas vérifier, c'est l'illusion mesurée."""

    def test_a_missing_flag_is_reported_as_not_neutralised(self):
        rapport = monitoring.neutralize_report(
            {"flag": 0, "cron_active": 35, "mail_server": 0, "payment_live": 1}
        )
        self.assertIn("❌", rapport)
        self.assertIn("35", rapport)

    def test_no_mail_server_is_a_warning_and_never_a_reassurance(self):
        """Zéro serveur NE prouve PAS la sûreté : Odoo retombe sur la conf.

        C'est pour cela que le `neutralize.sql` d'Odoo INSÈRE un serveur
        bouchon au lieu de tout supprimer. Compter zéro et conclure « sûr »
        se tromperait dans le mauvais sens.
        """
        rapport = monitoring.neutralize_report(
            {"flag": 1, "cron_active": 0, "mail_server": 0, "payment_live": 0}
        )
        self.assertIn("⚠", rapport)
        self.assertIn("smtp_server", rapport)

    def test_a_table_that_does_not_exist_is_not_counted_as_zero(self):
        """Absent n'est pas nul, et surtout pas une bonne nouvelle."""
        appels = []

        class FauxLib:
            @staticmethod
            def run_psql(database, sql, config_path=None):
                appels.append(sql)
                raise RuntimeError("relation does not exist")

        # `from script.analyse import lib_analyse` lit l'ATTRIBUT du paquet :
        # remplacer l'entrée de sys.modules ne change rien, et le vrai psql
        # tourne. Le compteur d'appels est là pour le prouver — sans lui, ce
        # test passait au vert avec ZÉRO appel bouchonné.
        import script.analyse as paquet

        sauvegarde = paquet.lib_analyse
        paquet.lib_analyse = FauxLib
        try:
            etat = monitoring.neutralize_state("peu_importe")
        finally:
            paquet.lib_analyse = sauvegarde
        for valeur in etat.values():
            self.assertIsNone(valeur)
        self.assertEqual(len(appels), len(monitoring.NEUTRALIZE_SQL))

    def test_a_live_payment_provider_is_an_error_not_a_warning(self):
        rapport = monitoring.neutralize_report(
            {"flag": 1, "cron_active": 0, "mail_server": 1, "payment_live": 2}
        )
        ligne = [
            texte
            for texte in rapport.splitlines()
            if "payment" in texte or "paiement" in texte
        ]
        self.assertTrue(ligne)
        self.assertTrue(ligne[0].startswith("❌"))


class TestTheChooserScreen(unittest.TestCase):
    """L'écran ne fait que choisir — mais il doit choisir juste."""

    def test_every_analysis_is_shown_even_when_it_cannot_run(self):
        lignes = monitoring_tui.rows(monitoring.KIND_LIVE)
        self.assertEqual(len(lignes), len(monitoring.ANALYSES))

    def test_an_unusable_line_carries_its_reason(self):
        for _key, _label, utilisable, raison in monitoring_tui.rows(
            monitoring.KIND_LIVE
        ):
            if not utilisable:
                self.assertTrue(raison.strip())

    def test_a_usable_line_carries_no_excuse(self):
        for _key, _label, utilisable, raison in monitoring_tui.rows(
            monitoring.KIND_DATABASE
        ):
            if utilisable:
                self.assertEqual(raison, "")

    def test_the_detail_pane_says_when_a_source_cannot_serve(self):
        texte = monitoring_tui.detail(
            monitoring.ANALYSES[0]["key"], monitoring.KIND_LIVE
        )
        self.assertIn("✖", texte)

    def test_the_detail_pane_of_an_unknown_key_is_empty(self):
        self.assertEqual(
            monitoring_tui.detail("pas_une_analyse", monitoring.KIND_DATABASE),
            "",
        )


class TestWhatAMigrationLeftBehind(unittest.TestCase):
    """Le classement, et surtout ce qu'il refuse de taire."""

    def test_broken_is_read_before_watch(self):
        resultats = {c["key"]: 0 for c in residue.CONTROLES}
        resultats["duplicate_index"] = 400  # watch
        resultats["stuck_modules"] = 1  # broken
        trouve, _ = residue.judge(resultats)
        self.assertEqual(trouve[0][0]["key"], "stuck_modules")

    def test_a_check_that_could_not_run_is_not_a_check_that_found_nothing(
        self,
    ):
        resultats = {c["key"]: 0 for c in residue.CONTROLES}
        resultats["missing_pricelist"] = {"error": "relation absente"}
        trouve, illisibles = residue.judge(resultats)
        self.assertEqual(trouve, [])
        self.assertEqual(len(illisibles), 1)

    def test_the_report_shows_the_unreadable_ones(self):
        resultats = {c["key"]: 0 for c in residue.CONTROLES}
        resultats["missing_pricelist"] = {"error": "relation absente"}
        texte = residue.render("base", resultats, colour=False)
        self.assertIn("❔", texte)
        self.assertIn("relation absente", texte)

    def test_a_clean_database_states_what_it_could_not_see(self):
        """Un vert qui ne dit pas sa portée se lit comme une garantie."""
        resultats = {c["key"]: 0 for c in residue.CONTROLES}
        texte = residue.render("base", resultats, colour=False)
        self.assertIn("✅", texte)
        self.assertIn(
            residue.t("This reads one database on its own — it cannot see"),
            texte,
        )

    def test_every_finding_names_a_repair_or_says_there_is_none(self):
        resultats = {c["key"]: 1 for c in residue.CONTROLES}
        texte = residue.render("base", resultats, colour=False)
        for controle in residue.CONTROLES:
            attendu = controle["repair"] or residue.t("no repair tool yet")
            self.assertIn(attendu, texte)

    def test_each_check_is_declared_completely(self):
        cles = set()
        for controle in residue.CONTROLES:
            for champ in ("key", "title", "why", "sql", "gravity"):
                self.assertTrue(controle.get(champ), controle["key"])
            self.assertIn(controle["gravity"], ("broken", "watch"))
            self.assertNotIn(controle["key"], cles)
            cles.add(controle["key"])

    def test_each_query_reads_and_returns_one_number(self):
        """Une seule colonne, un seul SELECT : `inspect` en fait un int."""
        for controle in residue.CONTROLES:
            sql = " ".join(controle["sql"].split())
            self.assertTrue(sql.upper().startswith("SELECT"), controle["key"])
            for interdit in ("INSERT", "UPDATE", "DELETE", "DROP", "ALTER"):
                self.assertNotIn(f" {interdit} ", f" {sql.upper()} ")

    def test_the_exit_code_separates_nothing_from_something(self):
        vide = {c["key"]: 0 for c in residue.CONTROLES}
        self.assertEqual(residue.judge(vide)[0], [])
        plein = dict(vide, stuck_modules=3)
        self.assertTrue(residue.judge(plein)[0])


class TestTheScreenAnswersKeys(unittest.TestCase):
    """Presser les touches, et pas seulement lire les fonctions pures.

    `ListView` consomme Entrée pour émettre son propre `Selected` : la
    liaison de l'application ne la voit jamais. L'écran ne répondait donc
    pas à Entrée, et `rows()` comme `detail()` restaient parfaitement
    justes — aucun test de fonction pure ne pouvait le montrer.
    """

    def setUp(self):
        try:
            import textual  # noqa: F401
        except ImportError:
            self.skipTest("Textual absent de cet interpréteur")

    def _presser(self, kind, touches):
        import asyncio

        async def jouer():
            app = monitoring_tui.build_app(kind, "ma_base")
            async with app.run_test() as pilot:
                for touche in touches:
                    await pilot.press(touche)
                await pilot.pause()
            return app.return_value

        return asyncio.run(jouer())

    def test_enter_chooses_the_highlighted_analysis(self):
        self.assertEqual(
            self._presser(monitoring.KIND_DATABASE, ["enter"]),
            monitoring.ANALYSES[0]["key"],
        )

    def test_moving_down_then_enter_chooses_the_second(self):
        self.assertEqual(
            self._presser(monitoring.KIND_DATABASE, ["down", "enter"]),
            monitoring.ANALYSES[1]["key"],
        )

    def test_enter_on_an_unusable_line_chooses_nothing(self):
        """Et ne lève pas : un écran qui plante vaut moins qu'un refus."""
        self.assertIsNone(self._presser(monitoring.KIND_LIVE, ["enter"]))

    def test_q_gives_up(self):
        self.assertIsNone(self._presser(monitoring.KIND_DATABASE, ["q"]))


class TestTheSourceQuestion(unittest.TestCase):
    """Monitoring et Anonymiser posent une même question de provenance.

    Le port numérote la liste, et chaque numéro mène à la branche qu'il
    affiche : la base locale d'abord, comme la source d'une analyse du
    même menu, l'instance vivante en dernier, pour Monitoring seulement.
    Rien ne restaure, ne télécharge ni ne se connecte ici : le
    gestionnaire de bases et la restauration sont des doubles.
    """

    def setUp(self):
        from unittest import mock

        from script.todo import ui
        from script.todo.todo import TODO
        from script.todo.ui import port

        self.todo = TODO.__new__(TODO)
        self.todo.db_manager = mock.MagicMock()
        self.todo.db_manager.select_database.return_value = "forged_db"
        self.todo._monitoring_restore = mock.MagicMock()
        self.todo._monitoring_live = mock.MagicMock(
            return_value=(monitoring.KIND_LIVE, "forged", False)
        )
        self.port = port.ScriptedPort
        self.ui = ui
        sortie = io.StringIO()
        vrai = sys.stdout
        sys.stdout = sortie
        self.addCleanup(setattr, sys, "stdout", vrai)

    def repondre(self, reponses, live):
        scripted = self.port(reponses)
        with self.ui.bind(scripted):
            rendu = self.todo._database_source(live=live)
        return rendu, scripted.events

    def test_monitoring_offers_the_live_instance_last(self):
        _rendu, events = self.repondre(["0"], live=True)
        from script.todo.todo_i18n import t

        libelles = [o["label"] for o in events[0]["options"]]
        self.assertEqual(
            libelles,
            [
                t("A local database"),
                t("A local backup .zip"),
                t("A remote backup (https + master password)"),
                t("A live remote instance"),
                t("Back"),
            ],
        )

    def test_anonymise_offers_no_live_instance(self):
        _rendu, events = self.repondre(["0"], live=False)
        cles = [o["key"] for o in events[0]["options"]]
        self.assertEqual(cles, ["1", "2", "3", "0"])

    def test_each_number_reaches_its_branch(self):
        rendu, _events = self.repondre(["1"], live=True)
        self.assertEqual(rendu, (monitoring.KIND_DATABASE, "forged_db", False))
        rendu, _events = self.repondre(["4"], live=True)
        self.assertEqual(rendu, (monitoring.KIND_LIVE, "forged", False))
        self.todo._monitoring_live.assert_called_once_with()

    def test_back_an_empty_answer_or_ctrl_d_restore_nothing(self):
        for reponse in ("0", "", EOFError()):
            with self.subTest(reponse=reponse):
                rendu, _events = self.repondre([reponse], live=True)
                self.assertIsNone(rendu)
        self.todo.db_manager.select_database.assert_not_called()
        self.todo.db_manager.select_backup_path.assert_not_called()
        self.todo.db_manager.download_database_backup_cli.assert_not_called()
        self.todo._monitoring_restore.assert_not_called()
        self.todo._monitoring_live.assert_not_called()

    def test_ctrl_d_at_the_backup_path_restores_nothing(self):
        """Une sauvegarde locale, puis Ctrl+D au chemin tapé du vrai
        `select_backup_path`, sans le parcours : rien n'est restauré."""
        from unittest import mock

        from script.todo import database_manager

        gestion = database_manager.DatabaseManager(mock.MagicMock(), None)
        self.todo.db_manager.select_backup_path = gestion.select_backup_path
        for live in (True, False):
            with (
                self.subTest(live=live),
                mock.patch.object(database_manager, "todo_file_browser", None),
            ):
                rendu, events = self.repondre(["2", EOFError()], live=live)
                self.assertIsNone(rendu)
                kinds = [e.get("kind") for e in events]
                self.assertEqual(kinds, ["choose", "text"])
        self.todo._monitoring_restore.assert_not_called()

    def test_ctrl_d_at_the_database_name_restores_nothing(self):
        """Une sauvegarde locale choisie, puis Ctrl+D au nom de la base du
        vrai `_monitoring_restore` : rien n'est restauré, aucune question
        ne suit."""
        from unittest import mock

        del self.todo._monitoring_restore
        self.todo.db_manager.select_backup_path.return_value = "/forged.zip"
        self.todo._monitoring_image_name = lambda _chemin: "forged_db"
        self.todo.execute = mock.MagicMock()
        for live in (True, False):
            with self.subTest(live=live):
                rendu, events = self.repondre(["2", EOFError()], live=live)
                self.assertIsNone(rendu)
                kinds = [e.get("kind") for e in events]
                self.assertEqual(kinds, ["choose", "text"])
        self.todo.execute.exec_command_live.assert_not_called()

    def test_monitoring_goes_back_before_any_analysis(self):
        """[0], une réponse vide ou Ctrl+D à la provenance : ni
        description, ni écran des analyses. La réponse est lue : un retour
        qui viendrait avant la question ne passe pas pour elle."""
        from unittest import mock

        for reponse in ("0", "", EOFError()):
            with self.subTest(reponse=reponse):
                scripted = self.port([reponse])
                with (
                    self.ui.bind(scripted),
                    mock.patch.object(monitoring_tui, "run_tui") as ecran,
                    mock.patch.object(monitoring, "run_analysis") as analyse,
                ):
                    rendu = self.todo.execute_analyse_monitoring()
                self.assertIsNone(rendu)
                self.assertEqual(scripted.answers, [])
                ecran.assert_not_called()
                analyse.assert_not_called()


class TestAMissingPricelistOnlyCountsWhenTheFeatureIsOn(unittest.TestCase):
    """Une liste de prix absente n'est un défaut que si on l'a demandée.

    Des utilisateurs peuvent être membres DIRECTS de
    `product.group_product_pricelist` — hérité d'un palier de migration —
    alors que `base.group_user` ne l'implique pas. La case des réglages
    est alors décochée, et une réparation qui compterait les membres
    créerait quand même une liste, et Odoo annoncerait ensuite, à chaque
    ouverture des réglages, qu'il va l'archiver.

    `res.config.settings` lit ce que `base.group_user` IMPLIQUE ; le
    contrôle pose la même question.
    """

    def _controle(self):
        for controle in residue.CONTROLES:
            if controle["key"] == "missing_pricelist":
                return controle
        raise AssertionError("contrôle introuvable")

    def test_it_asks_whether_the_feature_is_implied(self):
        sql = " ".join(self._controle()["sql"].split())
        self.assertIn("res_groups_implied_rel", sql)
        self.assertIn("group_product_pricelist", sql)
        self.assertIn("group_user", sql)

    def test_it_does_not_settle_for_direct_membership(self):
        """`res_groups_users_rel` dirait « quelqu'un est dans le groupe »,
        ce qui serait vrai et mènerait au faux positif."""
        self.assertNotIn("res_groups_users_rel", self._controle()["sql"])

    def test_it_still_requires_the_module_and_the_table(self):
        sql = " ".join(self._controle()["sql"].split())
        self.assertIn("ir_module_module", sql)
        self.assertIn("to_regclass", sql)


class TestTheRepairAsksItsOwnDetector(unittest.TestCase):
    """Une réparation qui n'écoute pas son détecteur fabrique des doublons.

    Une liste de prix qui traverse les paliers peut être PARTAGÉE entre
    sociétés (company_id vide). `_activate_or_create_pricelists` ne
    compte pas une liste partagée comme appartenant à la société : seule,
    elle en créerait une seconde, vide, à côté de celle du client.

    Le détecteur `pricelist_missing`, lui, dit déjà « rien ne manque » :
    la réparation le lui demande.
    """

    def _source(self):
        from pathlib import Path

        chemin = (
            Path(__file__).resolve().parent.parent
            / "script"
            / "odoo"
            / "migration"
            / "restore_config_defaults.py"
        )
        return chemin.read_text(encoding="utf-8")

    def _garde(self):
        """Le texte qui précède l'APPEL, pas sa mention dans la docstring.

        `index` trouvait la PREMIÈRE occurrence — celle de l'en-tête du
        module, qui explique justement ce que fait cette méthode. Le test
        s'évaluait alors sur un extrait de prose et échouait. `rindex`
        prend la dernière, qui est l'appel.
        """
        source = self._source()
        debut = source.rindex("_activate_or_create_pricelists()")
        return source[max(0, debut - 400) : debut]

    def test_the_repair_is_gated_on_an_empty_count(self):
        self.assertIn("pricelist_before", self._garde())

    def test_the_feature_condition_is_still_there(self):
        self.assertIn("pricelist_group", self._garde())

    def test_the_feature_is_read_from_the_implication(self):
        """Et non de l'appartenance de celui qui exécute."""
        source = self._source()
        self.assertIn("implied_ids", source)
        self.assertNotIn(
            'env.user.has_group(\n            "product.group_product_pricelist"',
            source,
        )


def verdict(**champs):
    """Un événement du journal de progression, forme réelle."""
    brut = {
        "at": "2026-08-26 03:19:59.846453",
        "step": "4.1.I - Migrate database",
        "kind": "test",
        "name": "smoke_public_url",
        "status": 1,
        "detail": ".venv.erplibre/bin/python3"
        " ./script/odoo/migration/smoke_public_url.py"
        " -d test_neutralize_upgrade_14 --internal-required",
    }
    brut.update(champs)
    return brut


class TestTheStepLogInTheReport(unittest.TestCase):
    """La commande seule ne dit pas POURQUOI."""

    def setUp(self):
        import json
        import shutil
        import tempfile

        self.dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dossier)
        self.json = json
        self.progression = os.path.join(self.dossier, "progression.json")
        # `step_log_path` cherche sous private/odoo/migration/<base>/step_log
        self.ancien = residue.status.PATH_MIGRATION_PRIVATE
        residue.status.PATH_MIGRATION_PRIVATE = os.path.join(
            self.dossier, "private"
        )
        self.addCleanup(
            setattr,
            residue.status,
            "PATH_MIGRATION_PRIVATE",
            self.ancien,
        )

    def ecrire_progression(self, evenements):
        with io.open(self.progression, "w", encoding="utf-8") as handle:
            self.json.dump(
                {
                    "lst_event": evenements,
                    "config_database_name": "test_neutralize",
                    "target_odoo_version": "18.0",
                    "state_4_upgrade_odoo_lst": [1, 2, 3, 4, 5, 6],
                },
                handle,
            )
        return self.progression

    def ecrire_journal(self, step, lignes):
        dossier = os.path.join(
            residue.status.PATH_MIGRATION_PRIVATE,
            "test_neutralize",
            "step_log",
        )
        os.makedirs(dossier, exist_ok=True)
        chemin = os.path.join(dossier, residue.status.step_slug(step) + ".log")
        with io.open(chemin, "w", encoding="utf-8") as handle:
            handle.write("\n".join(lignes) + "\n")
        return chemin

    def bloc(self, **kw):
        return "\n".join(
            residue.verdicts_block(
                "test_neutralize_upgrade_14", False, self.progression, **kw
            )
        )

    def test_the_passage_around_the_failure_is_shown(self):
        self.ecrire_progression([verdict()])
        self.ecrire_journal(
            "4.1.I - Migrate database",
            [
                "odoo: ce qui precedait",
                "[2026-08-26 03:19:44.166204] $ .venv.erplibre/bin/python3"
                " ./script/odoo/migration/smoke_public_url.py"
                " -d test_neutralize_upgrade_14 --internal-required",
                "[2026-08-26 03:19:59.847489] [test] smoke_public_url -> 1",
                "odoo: ce qui suivait",
            ],
        )
        texte = self.bloc()
        self.assertIn("odoo: ce qui precedait", texte)
        self.assertIn("[test] smoke_public_url -> 1", texte)
        self.assertNotIn("odoo: ce qui suivait", texte)

    def test_the_log_path_is_named(self):
        self.ecrire_progression([verdict()])
        chemin = self.ecrire_journal(
            "4.1.I - Migrate database",
            [
                "[2026-08-26 03:19:44.166204] $ ./script/odoo/migration/"
                "smoke_public_url.py -d test_neutralize_upgrade_14",
                "[2026-08-26 03:19:59.847489] [test] smoke_public_url -> 1",
            ],
        )
        self.assertIn(chemin, self.bloc())

    def test_no_step_log_stays_silent(self):
        # Une ligne « pas de journal » par verdict noierait ceux qui
        # comptent.
        self.ecrire_progression([verdict()])
        texte = self.bloc()
        self.assertIn("smoke_public_url", texte)
        self.assertNotIn("step_log", texte)

    def test_asking_for_none_shows_none(self):
        self.ecrire_progression([verdict()])
        self.ecrire_journal(
            "4.1.I - Migrate database",
            [
                "[2026-08-26 03:19:44.166204] $ ./script/odoo/migration/"
                "smoke_public_url.py -d test_neutralize_upgrade_14",
                "[2026-08-26 03:19:59.847489] [test] smoke_public_url -> 1",
            ],
        )
        self.assertNotIn("[test]", self.bloc(lignes_avant=0))

    def test_the_report_stops_saying_it_once_the_output_is_captured(self):
        # Depuis que le pilote capture par pseudo-terminal, la sortie est
        # dans le journal : le dire encore serait faux.
        self.ecrire_progression([verdict()])
        self.ecrire_journal(
            "4.1.I - Migrate database",
            [
                "[2026-08-26 03:19:44.166204] $ .venv.erplibre/bin/python3"
                " ./script/odoo/migration/smoke_public_url.py"
                " -d test_neutralize_upgrade_14 --internal-required",
                "❌ 3 URL sur 37 rendent 500",
                "[2026-08-26 03:19:59.847489] [test] smoke_public_url -> 1",
            ],
        )
        texte = self.bloc()
        self.assertIn("3 URL sur 37", texte)
        self.assertNotIn(
            residue.t("the tool output is not in the step log: it goes"),
            texte,
        )

    def test_it_says_the_tool_output_is_elsewhere(self):
        # Sans cela on cherche dans le journal une sortie qui n'y a
        # jamais été écrite.
        self.ecrire_progression([verdict()])
        self.assertIn(
            residue.t("the tool output is not in the step log: it goes"),
            self.bloc(),
        )

    def test_an_all_green_run_does_not_carry_that_warning(self):
        self.ecrire_progression([verdict(status=0)])
        self.assertNotIn(
            residue.t("the tool output is not in the step log: it goes"),
            self.bloc(),
        )

    def test_the_step_shown_is_the_odoo_version(self):
        # « 4.1.I » est le compteur du pilote ; la migration en est au 14.
        self.ecrire_progression([verdict()])
        texte = self.bloc()
        self.assertIn("14  smoke_public_url", texte)


class TestTheControlsThemselves(unittest.TestCase):
    """Un contrôle retiré ne doit pas survivre dans les tests.

    « res_lang.active à NULL » a vécu ici avec la gravité « broken », et
    c'était un faux constat : Odoo écrit lui-même ce NULL, faute de défaut
    sur `active = fields.Boolean()`. Deux tests le nommaient encore après
    son retrait — ils passaient, en construisant un dictionnaire avec une
    clé inconnue de personne.
    """

    def test_every_key_a_test_names_still_exists(self):
        import re

        connues = {c["key"] for c in residue.CONTROLES}
        with io.open(__file__, encoding="utf-8") as handle:
            source = handle.read()
        nommees = set(re.findall(r'resultats\["([a-z_]+)"\]', source))
        nommees |= set(re.findall(r"dict\(vide, ([a-z_]+)=", source))
        self.assertTrue(nommees)
        self.assertEqual(set(), nommees - connues)

    def test_no_control_promises_a_repair_tool_that_is_missing(self):
        import os

        for controle in residue.CONTROLES:
            morceaux = (controle["repair"] or "").split()
            chemin = morceaux[0] if morceaux else ""
            if chemin.startswith("script/"):
                self.assertTrue(
                    os.path.isfile(os.path.join(REPO, chemin)),
                    f"{controle['key']} → {chemin}",
                )


class TestTheVerdictsSection(unittest.TestCase):
    """Ce que les contrôles SQL ne peuvent structurellement pas voir.

    Un test de fumée qui échoue n'écrit rien en base : rien n'est cassé,
    la requête suivante répond. Aucun contrôle lisant la base ne le
    retrouvera jamais — et c'était la moitié de ce qu'une migration peut
    rater.
    """

    def setUp(self):
        import json
        import shutil
        import tempfile

        self.dossier = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dossier)
        self.chemin = os.path.join(self.dossier, "progression.json")
        self.json = json

    def ecrire(self, evenements):
        with io.open(self.chemin, "w", encoding="utf-8") as handle:
            self.json.dump({"lst_event": evenements}, handle)
        return self.chemin

    def test_two_steps_of_one_migration_are_the_same_lineage(self):
        # Interroger la base 18 doit montrer l'échec du palier 14 : c'est
        # le seul endroit où il subsiste.
        self.assertEqual(
            residue.famille("test_neutralize_upgrade_14"),
            residue.famille("test_neutralize_upgrade_18"),
        )

    def test_a_plain_name_is_its_own_lineage(self):
        self.assertEqual("copy_garance3", residue.famille("copy_garance3"))

    def test_another_migration_verdicts_are_not_shown(self):
        # Deux migrations partagent le fichier. Attribuer l'échec de
        # l'une à l'autre enverrait chercher une panne qui n'existe pas.
        chemin = self.ecrire([verdict()])
        _tous, ratés = residue.verdicts("autre_client_upgrade_18", chemin)
        self.assertEqual([], ratés)

    def test_the_failure_of_an_earlier_step_is_shown(self):
        chemin = self.ecrire([verdict()])
        _tous, ratés = residue.verdicts("test_neutralize_upgrade_18", chemin)
        self.assertEqual(["smoke_public_url"], [e["name"] for e in ratés])

    def test_a_step_is_named_by_its_odoo_version(self):
        chemin = self.ecrire([verdict()])
        texte = "\n".join(
            residue.verdicts_block("test_neutralize_upgrade_18", False, chemin)
        )
        self.assertIn("14", texte)
        self.assertIn("smoke_public_url", texte)

    def test_no_file_says_nothing_at_all(self):
        # Devant la sauvegarde d'un client, il n'y a jamais eu de
        # migration locale : annoncer l'absence d'un fichier qu'on
        # n'attendait pas ne renseigne personne.
        absent = os.path.join(self.dossier, "jamais_ecrit.json")
        self.assertEqual([], residue.verdicts_block("base", False, absent))

    def test_all_green_is_stated_not_left_silent(self):
        chemin = self.ecrire([verdict(status=0), verdict(status=0)])
        texte = "\n".join(
            residue.verdicts_block("test_neutralize_upgrade_18", False, chemin)
        )
        self.assertIn("2", texte)
        self.assertIn(residue.t("checks, all passed"), texte)

    def test_the_report_says_these_are_not_from_the_database(self):
        # Sans cette phrase, un verdict d'il y a quatre paliers se lirait
        # comme un défaut présent de la base qu'on a sous les yeux.
        chemin = self.ecrire([verdict()])
        texte = "\n".join(
            residue.verdicts_block("test_neutralize_upgrade_18", False, chemin)
        )
        self.assertIn(
            residue.t("These come from the file, not the database:"), texte
        )

    def test_a_past_verdict_does_not_become_a_finding(self):
        # Le code de sortie dit « la BASE porte un défaut ». Y compter un
        # verdict passé rendrait 1 pour toujours, et le pilote traiterait
        # une base saine comme cassée à chaque appel.
        vide = {c["key"]: 0 for c in residue.CONTROLES}
        trouve, _illisibles = residue.judge(vide)
        self.assertEqual([], trouve)

    def test_the_clean_report_still_carries_the_verdicts(self):
        # Le cas qui compte : aucun résidu en base, et pourtant un test
        # de fumée a échoué en chemin. Le rapport « rien trouvé » ne doit
        # pas être le dernier mot.
        chemin = self.ecrire([verdict()])
        ancien = residue.quality.DEFAULT_PROGRESSION
        residue.quality.DEFAULT_PROGRESSION = chemin
        self.addCleanup(
            setattr, residue.quality, "DEFAULT_PROGRESSION", ancien
        )
        vide = {c["key"]: 0 for c in residue.CONTROLES}
        texte = residue.render(
            "test_neutralize_upgrade_18", vide, colour=False
        )
        self.assertIn(residue.t("None of the checks found anything."), texte)
        self.assertIn("smoke_public_url", texte)

    def test_the_colour_it_asks_for_exists(self):
        # `paint` retombe sur une chaîne vide suivie d'un RESET quand le
        # genre est inconnu : cela n'annule rien et ne teinte rien.
        chemin = self.ecrire([verdict()])
        for ligne in residue.verdicts_block(
            "test_neutralize_upgrade_18", True, chemin
        ):
            if ligne and ligne.endswith(residue.RESET):
                self.assertNotEqual(residue.RESET, ligne.strip())


if __name__ == "__main__":
    unittest.main()
